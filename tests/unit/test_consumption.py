from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from meter_api.consumption import (
    Consumption,
    DayReading,
    MeterDay,
    SpikeCheck,
    daily_consumption,
    detect_spike,
    group_by_meter,
)
from meter_api.models import MeterType, RollupQuality

DAY = date(2026, 12, 8)


def at(hour: int, day: int = 8) -> datetime:
    return datetime(2026, 12, day, hour, tzinfo=UTC)


def meter_day(first: str, last: str, *, monotonic: bool = True) -> MeterDay:
    return MeterDay(
        meter_id="m-1",
        meter_type=MeterType.WATER,
        first_value=Decimal(first),
        last_value=Decimal(last),
        count=2,
        monotonic=monotonic,
    )


class TestGroupByMeter:
    def test_groups_and_orders_by_time(self) -> None:
        readings = [
            DayReading("m-2", MeterType.HEAT, at(9), Decimal(50)),
            DayReading("m-1", MeterType.WATER, at(18), Decimal(30)),
            DayReading("m-1", MeterType.WATER, at(6), Decimal(10)),
            DayReading("m-1", MeterType.WATER, at(12), Decimal(20)),
        ]

        days = group_by_meter(readings)

        assert days["m-1"] == MeterDay("m-1", MeterType.WATER, Decimal(10), Decimal(30), 3, True)
        assert days["m-2"] == MeterDay("m-2", MeterType.HEAT, Decimal(50), Decimal(50), 1, True)

    def test_detects_a_register_that_went_down_during_the_day(self) -> None:
        readings = [
            DayReading("m-1", MeterType.WATER, at(6), Decimal(10)),
            DayReading("m-1", MeterType.WATER, at(12), Decimal(2)),
            DayReading("m-1", MeterType.WATER, at(18), Decimal(30)),
        ]

        assert group_by_meter(readings)["m-1"].monotonic is False

    def test_empty_input(self) -> None:
        assert group_by_meter([]) == {}


class TestDailyConsumption:
    def test_complete_when_the_previous_reading_is_from_the_day_before(self) -> None:
        result = daily_consumption(DAY, meter_day("105", "112"), Decimal(100), at(23, day=7))

        assert result == Consumption(Decimal(12), Decimal(100), "complete")

    def test_previous_reading_exactly_one_day_before_midnight_is_still_complete(self) -> None:
        result = daily_consumption(DAY, meter_day("105", "112"), Decimal(100), at(0, day=7))

        assert result.quality == "complete"

    def test_first_day_uses_only_readings_of_the_day(self) -> None:
        result = daily_consumption(DAY, meter_day("105", "112"), None, None)

        assert result == Consumption(Decimal(7), Decimal(105), "first_day")

    def test_old_previous_reading_marks_a_gap(self) -> None:
        result = daily_consumption(DAY, meter_day("105", "112"), Decimal(90), at(23, day=6))

        assert result == Consumption(Decimal(22), Decimal(90), "spans_gap")

    def test_register_lower_than_previous_reading(self) -> None:
        result = daily_consumption(DAY, meter_day("5", "8"), Decimal(100), at(23, day=7))

        assert result == Consumption(None, Decimal(100), "counter_decreased")

    def test_register_went_down_within_the_day(self) -> None:
        result = daily_consumption(
            DAY, meter_day("105", "112", monotonic=False), Decimal(100), at(23, day=7)
        )

        assert result.value is None
        assert result.quality == "counter_decreased"


class TestDetectSpike:
    HISTORY = (Decimal(10), Decimal(12), Decimal(9), Decimal(11), Decimal(100))

    def check(
        self,
        value: str | None,
        history: tuple[Decimal, ...],
        quality: RollupQuality = "complete",
    ) -> SpikeCheck:
        consumption = Consumption(None if value is None else Decimal(value), Decimal(0), quality)
        return detect_spike(consumption, history, factor=Decimal(3), min_history=3)

    def test_flags_day_above_factor_times_median(self) -> None:
        result = self.check("34", self.HISTORY)

        assert result.spike is True
        assert result.baseline_median == Decimal(11)

    def test_median_ignores_one_outlier_in_the_history(self) -> None:
        # The mean of the history is 28.4, the median is 11: a day of 33 is not a spike.
        assert self.check("33", self.HISTORY).spike is False

    def test_even_history_uses_the_middle_average(self) -> None:
        result = self.check("10", (Decimal(2), Decimal(4), Decimal(6), Decimal(8)))

        assert result.baseline_median == Decimal(5)

    def test_not_enough_history(self) -> None:
        result = self.check("1000", (Decimal(10), Decimal(10)))

        assert (result.spike, result.baseline_median) == (False, None)

    def test_zero_baseline_is_never_a_spike(self) -> None:
        result = self.check("5", (Decimal(0), Decimal(0), Decimal(0)))

        assert (result.spike, result.baseline_median) == (False, Decimal(0))

    @pytest.mark.parametrize("quality", ["first_day", "spans_gap", "counter_decreased"])
    def test_only_complete_days_can_be_spikes(self, quality: RollupQuality) -> None:
        value = None if quality == "counter_decreased" else "1000"

        assert self.check(value, self.HISTORY, quality).spike is False
