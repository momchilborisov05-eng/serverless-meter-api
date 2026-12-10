"""Daily rollup on the deployed stack: readings in through the API, rollups out through it."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING

import pytest

from tests.e2e.support import reading_payload, unique_id

if TYPE_CHECKING:
    from tests.e2e.support import ApiClient, RollupFunction

pytestmark = pytest.mark.e2e


def _at(day: date, hour: int) -> datetime:
    return datetime.combine(day, time(hour), tzinfo=UTC)


def test_rollup_computes_daily_consumption_and_flags_a_spike(
    api: ApiClient, rollup: RollupFunction
) -> None:
    meter_id = unique_id("heat")
    today = datetime.now(UTC).date()
    day1, day2, day3, day4, day5 = (today - timedelta(days=n) for n in range(5, 0, -1))
    # Cumulative register values: 5 on the first day, 10 a day for three days, then 50.
    readings = [
        (_at(day1, 8), 100),
        (_at(day1, 20), 105),
        (_at(day2, 12), 115),
        (_at(day3, 12), 125),
        (_at(day4, 12), 135),
        (_at(day5, 12), 185),
    ]
    for taken_at, value in readings:
        payload = reading_payload(meter_id=meter_id, taken_at=taken_at, value=value)
        assert api.post("/readings", payload).status_code == 201

    # Backfill the first four days by date, oldest first: each day's baseline needs the
    # days before it. The last day uses the event EventBridge sends at 00:15 UTC today.
    for day in (day1, day2, day3, day4):
        result = rollup.run({"date": day.isoformat()})
        assert result.function_error is None, result.payload
        assert result.payload["date"] == day.isoformat()
        assert result.payload["meters"] >= 1
    scheduled = rollup.run(
        {
            "version": "0",
            "detail-type": "Scheduled Event",
            "source": "aws.events",
            "time": f"{today.isoformat()}T00:15:00Z",
            "detail": {},
        }
    )
    assert scheduled.function_error is None, scheduled.payload
    assert scheduled.payload["date"] == day5.isoformat()
    assert scheduled.payload["spikes"] >= 1

    response = api.get(
        f"/meters/{meter_id}/daily", params={"from": day1.isoformat(), "to": day5.isoformat()}
    )

    assert response.status_code == 200
    items = response.json()["items"]
    summary = [
        (
            item["date"],
            item["quality"],
            item["consumption"],
            item["spike"],
            item["baselineMedian"],
        )
        for item in items
    ]
    assert summary == [
        (day1.isoformat(), "first_day", 5, False, None),
        (day2.isoformat(), "complete", 10, False, None),
        (day3.isoformat(), "complete", 10, False, None),
        (day4.isoformat(), "complete", 10, False, None),
        (day5.isoformat(), "complete", 50, True, 10),
    ]
    first, last = items[0], items[-1]
    assert (first["startValue"], first["endValue"], first["readingsCount"]) == (100, 105, 2)
    assert (last["startValue"], last["endValue"], last["readingsCount"]) == (135, 185, 1)
    assert {item["unit"] for item in items} == {"kWh"}


def test_rollup_refuses_a_day_that_is_not_over(rollup: RollupFunction) -> None:
    result = rollup.run({"date": datetime.now(UTC).date().isoformat()})

    assert result.function_error == "Unhandled"
    assert result.payload["errorType"] == "InvalidRollupEventError"
