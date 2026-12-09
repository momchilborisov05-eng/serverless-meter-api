"""API and domain models (pydantic v2).

Wire format is camelCase JSON. Python code uses snake_case attributes.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic.alias_generators import to_camel

IDENTIFIER_PATTERN = r"^[A-Za-z0-9_.-]{1,64}$"
"""Meter and reading ids: 1-64 characters, no '#' so they are safe inside DynamoDB keys."""

Identifier = Annotated[str, StringConstraints(pattern=IDENTIFIER_PATTERN)]


def format_timestamp(value: datetime) -> str:
    """Canonical UTC timestamp with millisecond precision, for example 2026-12-09T10:15:00.000Z.

    Every stored timestamp uses this exact shape, so string order equals time order.
    """
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_timestamp(value: str) -> datetime:
    """Parse an ISO 8601 timestamp. A value without an offset is taken as UTC."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def decimal_to_json(value: Decimal) -> int | float:
    """Serialize a Decimal as a JSON number: integers stay integers."""
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def canonical_decimal(value: Decimal) -> str:
    """Stable text form of a Decimal: 12.50, 12.5 and 1.25E1 all become '12.5'."""
    normalized = value.normalize()
    return format(normalized, "f") if normalized != 0 else "0"


JsonDecimal = Annotated[
    Decimal, PlainSerializer(decimal_to_json, return_type=int | float, when_used="json")
]
UtcTimestamp = Annotated[
    datetime, PlainSerializer(format_timestamp, return_type=str, when_used="json")
]


class MeterType(StrEnum):
    HEAT = "heat"
    WATER = "water"

    @property
    def unit(self) -> str:
        return "kWh" if self is MeterType.HEAT else "m3"


class ApiModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
        frozen=True,
        extra="forbid",
    )

    def to_api(self) -> dict[str, Any]:
        return self.model_dump(mode="json", by_alias=True)


class ReadingIn(ApiModel):
    """Body of POST /readings. The value is the meter's cumulative register."""

    reading_id: Identifier
    meter_id: Identifier
    meter_type: MeterType
    taken_at: AwareDatetime
    value: Annotated[Decimal, Field(ge=0, max_digits=15, decimal_places=3, allow_inf_nan=False)]

    @field_validator("taken_at")
    @classmethod
    def _normalize_taken_at(cls, value: datetime) -> datetime:
        utc = value.astimezone(UTC)
        return utc.replace(microsecond=utc.microsecond // 1000 * 1000)

    def fingerprint(self) -> str:
        """Hash of the payload, used to tell an exact replay from a conflicting reuse of an id."""
        canonical = "|".join(
            (
                self.meter_id,
                self.meter_type.value,
                format_timestamp(self.taken_at),
                canonical_decimal(self.value),
            )
        )
        return hashlib.sha256(canonical.encode()).hexdigest()


class Reading(ApiModel):
    reading_id: str
    meter_id: str
    meter_type: MeterType
    taken_at: UtcTimestamp
    value: JsonDecimal
    unit: str
    received_at: UtcTimestamp

    @classmethod
    def from_input(cls, data: ReadingIn, received_at: datetime) -> Reading:
        return cls(
            reading_id=data.reading_id,
            meter_id=data.meter_id,
            meter_type=data.meter_type,
            taken_at=data.taken_at,
            value=data.value,
            unit=data.meter_type.unit,
            received_at=received_at.astimezone(UTC),
        )


RollupQuality = Literal["complete", "first_day", "spans_gap", "counter_decreased"]
"""How trustworthy a day's consumption is.

- complete: measured from the last reading of the previous day to the last reading of this day.
- first_day: no earlier reading exists, so only usage between this day's readings is counted.
- spans_gap: the previous reading is older than the previous day, so the number covers a gap.
- counter_decreased: the register went down (reset or replaced meter); consumption is unknown.

Only complete days can be flagged as spikes and only complete days feed the baseline.
"""


class DailyRollup(ApiModel):
    """Consumption of one meter on one UTC day."""

    meter_id: str
    day: date = Field(alias="date")
    unit: str
    consumption: JsonDecimal | None
    start_value: JsonDecimal
    end_value: JsonDecimal
    readings_count: int
    quality: RollupQuality
    spike: bool
    baseline_median: JsonDecimal | None
    computed_at: UtcTimestamp


class _QueryModel(ApiModel):
    # Unknown query parameters (cache busters, tracking ids) are ignored, not rejected.
    model_config = ConfigDict(extra="ignore")

    next_token: Annotated[str, StringConstraints(min_length=1, max_length=2048)] | None = None


class ReadingsQuery(_QueryModel):
    """Query string of GET /meters/{meterId}/readings. The time range is [from, to)."""

    start: AwareDatetime | None = Field(default=None, alias="from")
    end: AwareDatetime | None = Field(default=None, alias="to")
    limit: int = Field(default=100, ge=1, le=500)

    @model_validator(mode="after")
    def _check_range(self) -> Self:
        if self.start is not None and self.end is not None and self.start >= self.end:
            raise ValueError("'from' must be earlier than 'to'")
        return self


class DailyQuery(_QueryModel):
    """Query string of GET /meters/{meterId}/daily. Both dates are inclusive."""

    start: date | None = Field(default=None, alias="from")
    end: date | None = Field(default=None, alias="to")
    limit: int = Field(default=31, ge=1, le=366)

    @model_validator(mode="after")
    def _check_range(self) -> Self:
        if self.start is not None and self.end is not None and self.start > self.end:
            raise ValueError("'from' must not be later than 'to'")
        return self
