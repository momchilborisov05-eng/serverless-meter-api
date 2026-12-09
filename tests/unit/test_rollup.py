from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import pytest

from meter_api.config import Settings
from meter_api.handlers import rollup as rollup_handler
from meter_api.models import MeterType, Reading
from meter_api.rollup_job import InvalidRollupEventError, run_daily_rollup, target_day
from tests.unit.helpers import TABLE_NAME, lambda_context

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.client import DynamoDBClient

    from meter_api.repository import MeterRepository

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
SETTINGS = Settings(table_name=TABLE_NAME)


class TestTargetDay:
    def test_explicit_date(self) -> None:
        assert target_day({"date": "2026-12-01"}, NOW) == date(2026, 12, 1)

    def test_scheduled_event_rolls_up_the_previous_day(self) -> None:
        event = {"source": "aws.events", "time": "2026-12-09T00:15:00Z"}

        assert target_day(event, NOW) == date(2026, 12, 8)

    def test_retried_scheduled_event_keeps_its_day(self) -> None:
        later = NOW + timedelta(days=2)

        assert target_day({"time": "2026-12-09T00:15:00Z"}, later) == date(2026, 12, 8)

    @pytest.mark.parametrize(
        ("event", "message"),
        [
            ({}, "needs 'date'"),
            ({"date": 20261201}, "needs 'date'"),
            ({"date": "01.12.2026"}, "'date' has an invalid value"),
            ({"time": "soon"}, "'time' has an invalid value"),
            ({"date": "2026-12-09"}, "not over yet"),
            ({"date": "2027-01-01"}, "not over yet"),
        ],
    )
    def test_rejects(self, event: dict[str, Any], message: str) -> None:
        with pytest.raises(InvalidRollupEventError, match=message):
            target_day(event, NOW)


def add(repository: MeterRepository, meter_id: str, taken_at: datetime, value: str) -> None:
    reading_id = f"{meter_id}-{taken_at:%Y%m%dT%H%M}"
    repository.save_reading(
        Reading(
            reading_id=reading_id,
            meter_id=meter_id,
            meter_type=MeterType.HEAT,
            taken_at=taken_at,
            value=Decimal(value),
            unit="kWh",
            received_at=NOW,
        ),
        reading_id,
    )


def add_daily_series(
    repository: MeterRepository, meter_id: str, first_day: date, values: list[str]
) -> None:
    """One reading at 23:00 on each day, starting at first_day."""
    for offset, value in enumerate(values):
        day = first_day + timedelta(days=offset)
        add(repository, meter_id, datetime(day.year, day.month, day.day, 23, tzinfo=UTC), value)


def roll(repository: MeterRepository, first: date, last: date) -> None:
    day = first
    while day <= last:
        run_daily_rollup(repository, day, SETTINGS, NOW)
        day += timedelta(days=1)


class TestRunDailyRollup:
    def test_steady_usage_then_a_spike(self, repository: MeterRepository) -> None:
        # Cumulative register: +10 kWh a day for six days, then +50 on 2026-12-08.
        add_daily_series(
            repository,
            "heat-1",
            date(2026, 12, 1),
            ["100", "110", "120", "130", "140", "150", "160", "210"],
        )

        roll(repository, date(2026, 12, 1), date(2026, 12, 8))
        days = repository.daily_between("heat-1", date(2026, 12, 1), date(2026, 12, 8))

        assert [d.quality for d in days] == ["first_day"] + ["complete"] * 7
        assert [d.consumption for d in days] == [Decimal(0)] + [Decimal(10)] * 6 + [Decimal(50)]
        assert [d.spike for d in days] == [False] * 7 + [True]
        assert days[-1].baseline_median == Decimal(10)
        assert days[-1].start_value == Decimal(160)
        assert days[-1].end_value == Decimal(210)
        assert days[-1].unit == "kWh"
        assert days[-1].computed_at == NOW

    def test_summary_counts_meters_and_spikes(self, repository: MeterRepository) -> None:
        add_daily_series(repository, "heat-1", date(2026, 12, 4), ["0", "10", "20", "30", "80"])
        add_daily_series(repository, "heat-2", date(2026, 12, 7), ["5", "6"])
        roll(repository, date(2026, 12, 4), date(2026, 12, 7))

        summary = run_daily_rollup(repository, date(2026, 12, 8), SETTINGS, NOW)

        assert summary.as_dict() == {"date": "2026-12-08", "meters": 2, "spikes": 1}

    def test_day_without_readings_writes_nothing(self, repository: MeterRepository) -> None:
        summary = run_daily_rollup(repository, date(2026, 12, 8), SETTINGS, NOW)

        assert summary.meters == 0

    def test_rerun_overwrites_instead_of_duplicating(
        self, repository: MeterRepository, dynamodb: DynamoDBClient
    ) -> None:
        add_daily_series(repository, "heat-1", date(2026, 12, 7), ["100", "104"])
        roll(repository, date(2026, 12, 7), date(2026, 12, 8))
        items_before = dynamodb.scan(TableName=TABLE_NAME)["Count"]

        # A late reading for the 8th arrives, then the day is rolled up again.
        add(repository, "heat-1", datetime(2026, 12, 8, 23, 30, tzinfo=UTC), "107")
        run_daily_rollup(repository, date(2026, 12, 8), SETTINGS, NOW)

        day = repository.daily_between("heat-1", date(2026, 12, 8), date(2026, 12, 8))
        assert len(day) == 1
        assert (day[0].consumption, day[0].readings_count) == (Decimal(7), 2)
        assert dynamodb.scan(TableName=TABLE_NAME)["Count"] == items_before + 2  # reading + guard

    def test_gap_and_counter_reset_are_not_used_as_history(
        self, repository: MeterRepository
    ) -> None:
        add_daily_series(repository, "heat-1", date(2026, 12, 1), ["100", "110"])
        add_daily_series(repository, "heat-1", date(2026, 12, 4), ["150", "5", "15", "25"])

        roll(repository, date(2026, 12, 1), date(2026, 12, 7))
        days = {d.day: d for d in repository.daily_between("heat-1", date(2026, 12, 1), NOW.date())}

        assert days[date(2026, 12, 4)].quality == "spans_gap"
        assert days[date(2026, 12, 4)].consumption == Decimal(40)
        assert days[date(2026, 12, 5)].quality == "counter_decreased"
        assert days[date(2026, 12, 5)].consumption is None
        # Only 12-02 and 12-06 are complete before 12-07: below the 3 days needed for a baseline.
        assert days[date(2026, 12, 7)].baseline_median is None
        assert days[date(2026, 12, 7)].spike is False


@pytest.mark.usefixtures("dynamodb", "fixed_now")
class TestRollupHandler:
    def test_scheduled_invoke(self, repository: MeterRepository) -> None:
        add_daily_series(repository, "heat-1", date(2026, 12, 7), ["100", "112"])

        result = rollup_handler.handler(
            {"source": "aws.events", "time": "2026-12-09T00:15:00Z"}, lambda_context()
        )

        assert result == {"date": "2026-12-08", "meters": 1, "spikes": 0}
        stored = repository.daily_between("heat-1", date(2026, 12, 8), date(2026, 12, 8))
        assert stored[0].consumption == Decimal(12)

    def test_invalid_event_fails_the_invocation(self) -> None:
        with pytest.raises(InvalidRollupEventError):
            rollup_handler.handler({"date": "2026-12-09"}, lambda_context())
