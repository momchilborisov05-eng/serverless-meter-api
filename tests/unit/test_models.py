from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from meter_api.models import (
    DailyQuery,
    MeterType,
    Reading,
    ReadingIn,
    ReadingsQuery,
    canonical_decimal,
    decimal_to_json,
    format_timestamp,
    parse_timestamp,
)
from tests.unit.helpers import reading_payload


def parse(payload: dict[str, Any]) -> ReadingIn:
    return ReadingIn.model_validate_json(json.dumps(payload))


class TestReadingIn:
    def test_parses_camel_case_json(self) -> None:
        reading = parse(reading_payload())

        assert reading.reading_id == "r-0001"
        assert reading.meter_id == "heat-001"
        assert reading.meter_type is MeterType.HEAT
        assert reading.taken_at == datetime(2026, 12, 8, 10, 15, tzinfo=UTC)
        assert reading.value == Decimal("1234.5")

    def test_converts_offsets_to_utc_and_truncates_to_milliseconds(self) -> None:
        reading = parse(reading_payload(takenAt="2026-12-08T12:15:00.123456+02:00"))

        assert reading.taken_at == datetime(2026, 12, 8, 10, 15, 0, 123000, tzinfo=UTC)

    @pytest.mark.parametrize(
        ("overrides", "field"),
        [
            ({"readingId": ""}, "readingId"),
            ({"readingId": "has space"}, "readingId"),
            ({"readingId": "a#b"}, "readingId"),
            ({"meterId": "x" * 65}, "meterId"),
            ({"meterType": "gas"}, "meterType"),
            ({"takenAt": "2026-12-08T10:15:00"}, "takenAt"),
            ({"takenAt": "yesterday"}, "takenAt"),
            ({"value": -1}, "value"),
            ({"value": 1.2345}, "value"),
            ({"value": "NaN"}, "value"),
            ({"value": 1e20}, "value"),
            ({"unexpected": 1}, "unexpected"),
        ],
    )
    def test_rejects_invalid_fields(self, overrides: dict[str, Any], field: str) -> None:
        with pytest.raises(ValidationError) as excinfo:
            parse(reading_payload(**overrides))

        assert [error["loc"][0] for error in excinfo.value.errors()] == [field]

    def test_missing_fields_are_reported_by_their_json_name(self) -> None:
        with pytest.raises(ValidationError) as excinfo:
            ReadingIn.model_validate_json("{}")

        assert {error["loc"][0] for error in excinfo.value.errors()} == {
            "readingId",
            "meterId",
            "meterType",
            "takenAt",
            "value",
        }

    def test_fingerprint_ignores_formatting_differences(self) -> None:
        a = parse(reading_payload(value=12.5, takenAt="2026-12-08T10:15:00Z"))
        b = parse(reading_payload(value="12.50", takenAt="2026-12-08T11:15:00+01:00"))

        assert a.fingerprint() == b.fingerprint()

    @pytest.mark.parametrize(
        "change",
        [
            {"value": 12.6},
            {"meterId": "heat-002"},
            {"meterType": "water"},
            {"takenAt": "2026-12-08T10:15:01Z"},
        ],
    )
    def test_fingerprint_changes_with_the_payload(self, change: dict[str, Any]) -> None:
        base = parse(reading_payload(value=12.5))

        changed = parse({**reading_payload(value=12.5), **change})

        assert changed.fingerprint() != base.fingerprint()


class TestReading:
    def test_from_input_adds_unit_and_receive_time(self) -> None:
        data = parse(reading_payload(meterType="water", value=7))
        received = datetime(2026, 12, 9, 8, 0, 0, 999999, tzinfo=UTC)

        api = Reading.from_input(data, received_at=received).to_api()

        assert api == {
            "readingId": "r-0001",
            "meterId": "heat-001",
            "meterType": "water",
            "takenAt": "2026-12-08T10:15:00.000Z",
            "value": 7,
            "unit": "m3",
            "receivedAt": "2026-12-09T08:00:00.999Z",
        }


class TestHelpers:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [(Decimal(10), 10), (Decimal("10.000"), 10), (Decimal("10.25"), 10.25)],
    )
    def test_decimal_to_json(self, value: Decimal, expected: float) -> None:
        result = decimal_to_json(value)

        assert result == expected
        assert type(result) is type(expected)

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (Decimal("12.50"), "12.5"),
            (Decimal("1.25E1"), "12.5"),
            (Decimal(100), "100"),
            (Decimal("0.000"), "0"),
        ],
    )
    def test_canonical_decimal(self, value: Decimal, expected: str) -> None:
        assert canonical_decimal(value) == expected

    def test_format_timestamp_is_fixed_width_utc(self) -> None:
        assert format_timestamp(datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)) == (
            "2026-01-02T03:04:05.000Z"
        )

    def test_parse_timestamp_treats_naive_values_as_utc(self) -> None:
        assert parse_timestamp("2026-12-09T00:15:00") == datetime(2026, 12, 9, 0, 15, tzinfo=UTC)
        assert parse_timestamp("2026-12-09T02:15:00+02:00") == datetime(
            2026, 12, 9, 0, 15, tzinfo=UTC
        )

    def test_meter_units(self) -> None:
        assert MeterType.HEAT.unit == "kWh"
        assert MeterType.WATER.unit == "m3"


class TestQueries:
    def test_readings_query_defaults(self) -> None:
        query = ReadingsQuery.model_validate({})

        assert (query.start, query.end, query.limit, query.next_token) == (None, None, 100, None)

    def test_readings_query_parses_strings_and_ignores_unknown_parameters(self) -> None:
        query = ReadingsQuery.model_validate(
            {"from": "2026-12-01T00:00:00Z", "to": "2026-12-02T00:00:00Z", "limit": "5", "_": "1"}
        )

        assert query.start == datetime(2026, 12, 1, tzinfo=UTC)
        assert query.limit == 5

    @pytest.mark.parametrize(
        "params",
        [
            {"from": "2026-12-02T00:00:00Z", "to": "2026-12-01T00:00:00Z"},
            {"from": "2026-12-02T00:00:00Z", "to": "2026-12-02T00:00:00Z"},
            {"limit": "0"},
            {"limit": "501"},
            {"from": "2026-12-02T00:00:00"},
            {"nextToken": ""},
        ],
    )
    def test_readings_query_rejects(self, params: dict[str, str]) -> None:
        with pytest.raises(ValidationError):
            ReadingsQuery.model_validate(params)

    def test_daily_query_allows_a_single_day(self) -> None:
        query = DailyQuery.model_validate({"from": "2026-12-01", "to": "2026-12-01"})

        assert query.start == query.end == date(2026, 12, 1)
        assert query.limit == 31

    @pytest.mark.parametrize(
        "params",
        [{"from": "2026-12-02", "to": "2026-12-01"}, {"limit": "367"}, {"from": "12/01/2026"}],
    )
    def test_daily_query_rejects(self, params: dict[str, str]) -> None:
        with pytest.raises(ValidationError):
            DailyQuery.model_validate(params)
