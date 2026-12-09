from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any, cast

import pytest
from botocore.exceptions import ClientError

from meter_api.models import DailyRollup, MeterType, Reading
from meter_api.repository import (
    InvalidStartKeyError,
    MeterRepository,
    ReadingIdConflictError,
    WriteContentionError,
)
from tests.unit.helpers import TABLE_NAME

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.client import DynamoDBClient

RECEIVED = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def reading(
    reading_id: str,
    taken_at: datetime,
    value: str = "100",
    meter_id: str = "m-1",
) -> Reading:
    return Reading(
        reading_id=reading_id,
        meter_id=meter_id,
        meter_type=MeterType.WATER,
        taken_at=taken_at,
        value=Decimal(value),
        unit="m3",
        received_at=RECEIVED,
    )


def rollup(day: date, consumption: str | None = "10", meter_id: str = "m-1") -> DailyRollup:
    return DailyRollup(
        meter_id=meter_id,
        day=day,
        unit="m3",
        consumption=None if consumption is None else Decimal(consumption),
        start_value=Decimal(100),
        end_value=Decimal(110),
        readings_count=2,
        quality="complete" if consumption is not None else "counter_decreased",
        spike=False,
        baseline_median=None,
        computed_at=RECEIVED,
    )


def t(day: int, hour: int = 12, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC)


class TestSaveReading:
    def test_first_write_creates_the_reading_and_the_guard(
        self, repository: MeterRepository, dynamodb: DynamoDBClient
    ) -> None:
        result = repository.save_reading(reading("r-1", t(8)), "fp-1")

        assert result.created is True
        items = dynamodb.scan(TableName=TABLE_NAME)["Items"]
        assert sorted(item["SK"]["S"] for item in items) == [
            "READING#2026-12-08T12:00:00.000Z#r-1",
            "READINGID",
        ]
        stored = next(item for item in items if item["SK"]["S"].startswith("READING#"))
        assert stored["GSI1PK"] == {"S": "DAY#2026-12-08"}
        assert stored["GSI1SK"] == {"S": "METER#m-1#2026-12-08T12:00:00.000Z#r-1"}

    def test_same_payload_again_is_a_replay(
        self, repository: MeterRepository, dynamodb: DynamoDBClient
    ) -> None:
        original = reading("r-1", t(8))
        repository.save_reading(original, "fp-1")

        again = repository.save_reading(original.model_copy(update={"received_at": t(9)}), "fp-1")

        assert again.created is False
        assert again.reading == original  # the stored copy, including its first receive time
        assert dynamodb.scan(TableName=TABLE_NAME)["Count"] == 2

    def test_same_id_with_other_data_is_a_conflict(self, repository: MeterRepository) -> None:
        repository.save_reading(reading("r-1", t(8)), "fp-1")

        with pytest.raises(ReadingIdConflictError) as excinfo:
            repository.save_reading(reading("r-1", t(8), value="999"), "fp-2")

        assert excinfo.value.reading_id == "r-1"

    def test_cancelled_transaction_without_a_guard_is_contention(
        self, repository: MeterRepository, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def cancelled(**_: Any) -> None:
            raise ClientError(
                {"Error": {"Code": "TransactionCanceledException", "Message": "conflict"}},
                "TransactWriteItems",
            )

        monkeypatch.setattr(repository._client, "transact_write_items", cancelled)

        with pytest.raises(WriteContentionError):
            repository.save_reading(reading("r-1", t(8)), "fp-1")

    def test_other_client_errors_propagate(
        self, repository: MeterRepository, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def throttled(**_: Any) -> None:
            raise ClientError(
                {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "slow"}},
                "TransactWriteItems",
            )

        monkeypatch.setattr(repository._client, "transact_write_items", throttled)

        with pytest.raises(ClientError):
            repository.save_reading(reading("r-1", t(8)), "fp-1")


class TestListReadings:
    @pytest.fixture
    def stored(self, repository: MeterRepository) -> MeterRepository:
        for index, hour in enumerate((0, 6, 12, 18)):
            repository.save_reading(reading(f"r-{index}", t(8, hour)), f"fp-{index}")
        repository.save_reading(reading("other", t(8, 6), meter_id="m-2"), "fp-other")
        repository.put_daily(rollup(date(2026, 12, 8)))
        return repository

    def ids(self, page_items: list[Reading]) -> list[str]:
        return [item.reading_id for item in page_items]

    def test_returns_only_this_meters_readings_oldest_first(self, stored: MeterRepository) -> None:
        page = stored.list_readings("m-1", start=None, end=None, limit=100)

        assert self.ids(page.items) == ["r-0", "r-1", "r-2", "r-3"]
        assert page.next_key is None

    def test_range_includes_start_and_excludes_end(self, stored: MeterRepository) -> None:
        page = stored.list_readings("m-1", start=t(8, 6), end=t(8, 18), limit=100)

        assert self.ids(page.items) == ["r-1", "r-2"]

    def test_open_ended_ranges(self, stored: MeterRepository) -> None:
        assert self.ids(stored.list_readings("m-1", start=t(8, 12), end=None, limit=9).items) == [
            "r-2",
            "r-3",
        ]
        assert self.ids(stored.list_readings("m-1", start=None, end=t(8, 6), limit=9).items) == [
            "r-0"
        ]

    def test_pages_follow_each_other(self, stored: MeterRepository) -> None:
        first = stored.list_readings("m-1", start=None, end=None, limit=3)
        assert first.next_key is not None

        second = stored.list_readings(
            "m-1", start=None, end=None, limit=3, start_key=first.next_key
        )

        assert self.ids(first.items) + self.ids(second.items) == ["r-0", "r-1", "r-2", "r-3"]

    @pytest.mark.parametrize(
        "start_key",
        [
            {"PK": "METER#m-2", "SK": "READING#2026-12-08T06:00:00.000Z#other"},
            {"PK": "METER#m-1", "SK": "READING#2026-12-01T00:00:00.000Z#r-x"},
            {"PK": "METER#m-1"},
        ],
    )
    def test_rejects_start_keys_outside_the_query(
        self, stored: MeterRepository, start_key: dict[str, str]
    ) -> None:
        with pytest.raises(InvalidStartKeyError):
            stored.list_readings("m-1", start=t(8), end=None, limit=10, start_key=start_key)


class TestDailyRollups:
    def test_put_and_list(self, repository: MeterRepository) -> None:
        days = [date(2026, 12, 1) + timedelta(days=n) for n in range(5)]
        for day in days:
            repository.put_daily(rollup(day))
        repository.put_daily(rollup(days[2], consumption=None))  # overwrite, not a duplicate

        page = repository.list_daily("m-1", start=days[1], end=days[3], limit=10)

        assert [item.day for item in page.items] == days[1:4]
        assert page.items[1].consumption is None
        assert page.items[1].quality == "counter_decreased"
        assert page.items[0] == rollup(days[1])

    def test_daily_between_follows_pages(self, repository: MeterRepository) -> None:
        start = date(2026, 1, 1)
        for n in range(150):
            repository.put_daily(rollup(start + timedelta(days=n)))

        result = repository.daily_between("m-1", start, start + timedelta(days=149))

        assert len(result) == 150


class TestRollupReads:
    def test_last_reading_before_ignores_later_and_equal_times(
        self, repository: MeterRepository
    ) -> None:
        repository.put_daily(rollup(date(2026, 12, 1)))  # DAILY# items sort before READING#
        assert repository.last_reading_before("m-1", t(8, 0)) is None

        repository.save_reading(reading("r-early", t(7, 22), value="90"), "a")
        repository.save_reading(reading("r-midnight", t(8, 0), value="95"), "b")
        repository.save_reading(reading("r-late", t(8, 9), value="99"), "c")

        found = repository.last_reading_before("m-1", t(8, 0))

        assert found is not None
        assert found.reading_id == "r-early"

    def test_readings_for_day_uses_the_day_index(self, repository: MeterRepository) -> None:
        repository.save_reading(reading("a", t(8, 1), value="1"), "a")
        repository.save_reading(reading("b", t(8, 23), value="2", meter_id="m-2"), "b")
        repository.save_reading(reading("c", t(9, 0), value="3"), "c")

        found = list(repository.readings_for_day(date(2026, 12, 8)))

        assert sorted((r.meter_id, r.value) for r in found) == [
            ("m-1", Decimal(1)),
            ("m-2", Decimal(2)),
        ]

    def test_readings_for_day_follows_pages(self) -> None:
        item = {
            "meterId": {"S": "m-1"},
            "meterType": {"S": "heat"},
            "takenAt": {"S": "2026-12-08T01:00:00.000Z"},
            "value": {"N": "5"},
        }
        pages: list[dict[str, Any]] = [
            {"Items": [item], "LastEvaluatedKey": {"PK": {"S": "x"}}},
            {"Items": [item]},
        ]
        calls: list[dict[str, Any]] = []

        class PagedClient:
            def query(self, **kwargs: Any) -> dict[str, Any]:
                calls.append(kwargs)
                return pages[len(calls) - 1]

        repo = MeterRepository(cast("DynamoDBClient", PagedClient()), TABLE_NAME)

        assert len(list(repo.readings_for_day(date(2026, 12, 8)))) == 2
        assert calls[1]["ExclusiveStartKey"] == {"PK": {"S": "x"}}
        assert calls[0]["IndexName"] == "GSI1"
