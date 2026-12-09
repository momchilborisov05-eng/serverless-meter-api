"""The daily rollup job: one run computes and stores one UTC day for every meter that reported."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from meter_api.consumption import daily_consumption, detect_spike, group_by_meter, start_of_day
from meter_api.models import DailyRollup, parse_timestamp

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from meter_api.config import Settings
    from meter_api.repository import MeterRepository


class InvalidRollupEventError(ValueError):
    """The invocation event does not name a day that can be rolled up."""


@dataclass(frozen=True, slots=True)
class RollupSummary:
    day: date
    meters: int
    spikes: int

    def as_dict(self) -> dict[str, Any]:
        return {"date": self.day.isoformat(), "meters": self.meters, "spikes": self.spikes}


def target_day(event: Mapping[str, Any], now: datetime) -> date:
    """Pick the day to roll up.

    - Manual run or backfill: {"date": "YYYY-MM-DD"}.
    - EventBridge schedule: the day before the event's scheduled 'time'. Using the event
      time instead of the wall clock keeps retries of the same event on the same day.
    """
    raw_date = event.get("date")
    raw_time = event.get("time")
    if isinstance(raw_date, str):
        day = _parse(date.fromisoformat, raw_date, "date")
    elif isinstance(raw_time, str):
        day = (_parse(parse_timestamp, raw_time, "time") - timedelta(days=1)).date()
    else:
        raise InvalidRollupEventError("event needs 'date' (YYYY-MM-DD) or an EventBridge 'time'")
    if day >= now.date():
        raise InvalidRollupEventError(f"{day.isoformat()} is not over yet (UTC)")
    return day


def _parse[T](parser: Callable[[str], T], raw: str, field: str) -> T:
    try:
        return parser(raw)
    except ValueError:
        raise InvalidRollupEventError(f"'{field}' has an invalid value: {raw!r}") from None


def run_daily_rollup(
    repository: MeterRepository, day: date, settings: Settings, now: datetime
) -> RollupSummary:
    """Compute and store the rollup of every meter that has readings on `day`.

    Idempotent: each rollup item is overwritten, so re-running a day (for example after
    late readings arrive) replaces the earlier result instead of adding to it.
    """
    meter_days = group_by_meter(repository.readings_for_day(day))
    window_start = day - timedelta(days=settings.spike_window_days)
    previous_day = day - timedelta(days=1)
    spikes = 0
    for meter_id in sorted(meter_days):
        meter_day = meter_days[meter_id]
        previous = repository.last_reading_before(meter_id, start_of_day(day))
        consumption = daily_consumption(
            day,
            meter_day,
            previous.value if previous else None,
            previous.taken_at if previous else None,
        )
        history = [
            rollup.consumption
            for rollup in repository.daily_between(meter_id, window_start, previous_day)
            if rollup.quality == "complete" and rollup.consumption is not None
        ]
        check = detect_spike(
            consumption,
            history,
            factor=settings.spike_factor,
            min_history=settings.spike_min_history_days,
        )
        repository.put_daily(
            DailyRollup(
                meter_id=meter_id,
                day=day,
                unit=meter_day.meter_type.unit,
                consumption=consumption.value,
                start_value=consumption.start_value,
                end_value=meter_day.last_value,
                readings_count=meter_day.count,
                quality=consumption.quality,
                spike=check.spike,
                baseline_median=check.baseline_median,
                computed_at=now,
            )
        )
        spikes += check.spike
    return RollupSummary(day=day, meters=len(meter_days), spikes=spikes)
