"""Daily consumption and spike detection. Pure functions, no I/O.

Meters report a cumulative register (like a car odometer), so the consumption of a day
is the difference between two register values, not a sum of readings.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from itertools import pairwise
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from datetime import date
    from decimal import Decimal

    from meter_api.models import MeterType, RollupQuality


@dataclass(frozen=True, slots=True)
class DayReading:
    """The part of a reading the rollup needs (what GSI1 projects)."""

    meter_id: str
    meter_type: MeterType
    taken_at: datetime
    value: Decimal


@dataclass(frozen=True, slots=True)
class MeterDay:
    """All readings of one meter on one day, reduced to what the rollup needs."""

    meter_id: str
    meter_type: MeterType
    first_value: Decimal
    last_value: Decimal
    count: int
    monotonic: bool


@dataclass(frozen=True, slots=True)
class Consumption:
    value: Decimal | None
    start_value: Decimal
    quality: RollupQuality


@dataclass(frozen=True, slots=True)
class SpikeCheck:
    spike: bool
    baseline_median: Decimal | None


def group_by_meter(readings: Iterable[DayReading]) -> dict[str, MeterDay]:
    buckets: dict[str, list[DayReading]] = defaultdict(list)
    for reading in readings:
        buckets[reading.meter_id].append(reading)
    days: dict[str, MeterDay] = {}
    for meter_id, items in buckets.items():
        items.sort(key=lambda r: r.taken_at)
        days[meter_id] = MeterDay(
            meter_id=meter_id,
            meter_type=items[-1].meter_type,
            first_value=items[0].value,
            last_value=items[-1].value,
            count=len(items),
            monotonic=all(b.value >= a.value for a, b in pairwise(items)),
        )
    return days


def start_of_day(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=UTC)


def daily_consumption(
    day: date,
    meter_day: MeterDay,
    previous_value: Decimal | None,
    previous_taken_at: datetime | None,
) -> Consumption:
    """Consumption of one meter on one day.

    Measured from the last reading before the day (if any) to the last reading of the day.
    """
    quality: RollupQuality
    if previous_value is None or previous_taken_at is None:
        start_value, quality = meter_day.first_value, "first_day"
    elif previous_taken_at < start_of_day(day) - timedelta(days=1):
        start_value, quality = previous_value, "spans_gap"
    else:
        start_value, quality = previous_value, "complete"

    if not meter_day.monotonic or meter_day.last_value < start_value:
        return Consumption(value=None, start_value=start_value, quality="counter_decreased")
    return Consumption(
        value=meter_day.last_value - start_value, start_value=start_value, quality=quality
    )


def detect_spike(
    consumption: Consumption,
    history: Sequence[Decimal],
    *,
    factor: Decimal,
    min_history: int,
) -> SpikeCheck:
    """Flag a day whose consumption is above factor x the median of recent complete days.

    The median ignores a single odd day in the history, unlike the mean. Days without
    enough history, with a zero baseline, or with a non-complete quality are never flagged.
    """
    if len(history) < min_history:
        return SpikeCheck(spike=False, baseline_median=None)
    baseline = statistics.median(history)
    if consumption.quality != "complete" or consumption.value is None or baseline <= 0:
        return SpikeCheck(spike=False, baseline_median=baseline)
    return SpikeCheck(spike=consumption.value > factor * baseline, baseline_median=baseline)
