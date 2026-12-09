"""DynamoDB access for readings and daily rollups (single table, see keys.py)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from botocore.exceptions import ClientError
from pydantic import TypeAdapter

from meter_api import keys
from meter_api.consumption import DayReading
from meter_api.models import (
    DailyRollup,
    MeterType,
    Reading,
    RollupQuality,
    format_timestamp,
    parse_timestamp,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from mypy_boto3_dynamodb.client import DynamoDBClient
    from mypy_boto3_dynamodb.type_defs import AttributeValueTypeDef, QueryInputTypeDef

type Item = dict[str, AttributeValueTypeDef]

_QUALITY: TypeAdapter[RollupQuality] = TypeAdapter(RollupQuality)


class ReadingIdConflictError(Exception):
    """The reading id is already stored with a different payload."""

    def __init__(self, reading_id: str) -> None:
        super().__init__(f"reading id {reading_id!r} is already used by a different reading")
        self.reading_id = reading_id


class WriteContentionError(Exception):
    """The write was cancelled by a concurrent transaction. Safe to retry with the same id."""


class InvalidStartKeyError(ValueError):
    """A pagination start key does not belong to the requested partition or range."""


@dataclass(frozen=True, slots=True)
class SaveResult:
    reading: Reading
    created: bool


@dataclass(frozen=True, slots=True)
class Page[T]:
    items: list[T]
    next_key: dict[str, str] | None


class MeterRepository:
    def __init__(self, client: DynamoDBClient, table_name: str) -> None:
        self._client = client
        self._table = table_name

    # ----------------------------------------------------------------- writes

    def save_reading(self, reading: Reading, fingerprint: str) -> SaveResult:
        """Store a reading exactly once per reading id.

        One transaction writes a guard item keyed by the reading id (conditional on it not
        existing) and the reading item itself. If the guard already exists, the stored
        fingerprint decides between an idempotent replay and a conflict.
        """
        taken_at = format_timestamp(reading.taken_at)
        attributes = _reading_attributes(reading)
        guard: Item = {
            "PK": _s(keys.reading_id_pk(reading.reading_id)),
            "SK": _s(keys.READING_ID_SK),
            "entityType": _s("ReadingIdGuard"),
            "fingerprint": _s(fingerprint),
            **attributes,
        }
        item: Item = {
            "PK": _s(keys.meter_pk(reading.meter_id)),
            "SK": _s(keys.reading_sk(taken_at, reading.reading_id)),
            "GSI1PK": _s(keys.day_index_pk(reading.taken_at.astimezone(UTC).date())),
            "GSI1SK": _s(keys.day_index_sk(reading.meter_id, taken_at, reading.reading_id)),
            "entityType": _s("Reading"),
            **attributes,
        }
        try:
            self._client.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self._table,
                            "Item": guard,
                            "ConditionExpression": "attribute_not_exists(PK)",
                        }
                    },
                    {"Put": {"TableName": self._table, "Item": item}},
                ]
            )
        except ClientError as err:
            if _error_code(err) != "TransactionCanceledException":
                raise
            return self._resolve_existing(reading.reading_id, fingerprint)
        return SaveResult(reading=reading, created=True)

    def _resolve_existing(self, reading_id: str, fingerprint: str) -> SaveResult:
        response = self._client.get_item(
            TableName=self._table,
            Key={"PK": _s(keys.reading_id_pk(reading_id)), "SK": _s(keys.READING_ID_SK)},
            ConsistentRead=True,
        )
        existing = response.get("Item")
        if existing is None:
            # Cancelled for a reason other than our condition, e.g. a concurrent transaction.
            raise WriteContentionError(reading_id)
        if existing["fingerprint"]["S"] != fingerprint:
            raise ReadingIdConflictError(reading_id)
        return SaveResult(reading=_reading_from_item(existing), created=False)

    def put_daily(self, rollup: DailyRollup) -> None:
        """Overwrite the rollup for (meter, day). Re-running a day replaces the old result."""
        item: Item = {
            "PK": _s(keys.meter_pk(rollup.meter_id)),
            "SK": _s(keys.daily_sk(rollup.day)),
            "entityType": _s("DailyRollup"),
            "meterId": _s(rollup.meter_id),
            "date": _s(rollup.day.isoformat()),
            "unit": _s(rollup.unit),
            "consumption": _n_or_null(rollup.consumption),
            "startValue": _n(rollup.start_value),
            "endValue": _n(rollup.end_value),
            "readingsCount": _n(rollup.readings_count),
            "quality": _s(rollup.quality),
            "spike": {"BOOL": rollup.spike},
            "baselineMedian": _n_or_null(rollup.baseline_median),
            "computedAt": _s(format_timestamp(rollup.computed_at)),
        }
        self._client.put_item(TableName=self._table, Item=item)

    # ------------------------------------------------------------------ reads

    def list_readings(
        self,
        meter_id: str,
        *,
        start: datetime | None,
        end: datetime | None,
        limit: int,
        start_key: Mapping[str, str] | None = None,
    ) -> Page[Reading]:
        """Readings of one meter with start <= takenAt < end, oldest first."""
        return self._query_partition(
            keys.meter_pk(meter_id),
            lower=keys.READING_PREFIX + (format_timestamp(start) if start else ""),
            upper=keys.READING_PREFIX + (format_timestamp(end) if end else keys.SORT_KEY_MAX),
            limit=limit,
            start_key=start_key,
            parse=_reading_from_item,
        )

    def list_daily(
        self,
        meter_id: str,
        *,
        start: date | None,
        end: date | None,
        limit: int,
        start_key: Mapping[str, str] | None = None,
    ) -> Page[DailyRollup]:
        """Daily rollups of one meter with start <= date <= end, oldest first."""
        return self._query_partition(
            keys.meter_pk(meter_id),
            lower=keys.DAILY_PREFIX + (start.isoformat() if start else ""),
            upper=keys.DAILY_PREFIX + (end.isoformat() if end else keys.SORT_KEY_MAX),
            limit=limit,
            start_key=start_key,
            parse=_daily_from_item,
        )

    def daily_between(self, meter_id: str, start: date, end: date) -> list[DailyRollup]:
        """All daily rollups of one meter in [start, end], following every page."""
        rollups: list[DailyRollup] = []
        start_key: dict[str, str] | None = None
        while True:
            page = self.list_daily(meter_id, start=start, end=end, limit=100, start_key=start_key)
            rollups.extend(page.items)
            if page.next_key is None:
                return rollups
            start_key = page.next_key

    def last_reading_before(self, meter_id: str, instant: datetime) -> Reading | None:
        response = self._client.query(
            TableName=self._table,
            KeyConditionExpression="PK = :pk AND SK BETWEEN :lower AND :upper",
            ExpressionAttributeValues={
                ":pk": _s(keys.meter_pk(meter_id)),
                ":lower": _s(keys.READING_PREFIX),
                ":upper": _s(keys.READING_PREFIX + format_timestamp(instant)),
            },
            ScanIndexForward=False,
            Limit=1,
            ConsistentRead=True,
        )
        items = response["Items"]
        return _reading_from_item(items[0]) if items else None

    def readings_for_day(self, day: date) -> Iterator[DayReading]:
        """Every reading taken on a UTC day, from GSI1 (eventually consistent).

        The index projects only the attributes the rollup needs.
        """
        params: QueryInputTypeDef = {
            "TableName": self._table,
            "IndexName": keys.GSI1_NAME,
            "KeyConditionExpression": "GSI1PK = :day",
            "ExpressionAttributeValues": {":day": _s(keys.day_index_pk(day))},
        }
        while True:
            response = self._client.query(**params)
            for item in response["Items"]:
                yield DayReading(
                    meter_id=item["meterId"]["S"],
                    meter_type=MeterType(item["meterType"]["S"]),
                    taken_at=parse_timestamp(item["takenAt"]["S"]),
                    value=Decimal(item["value"]["N"]),
                )
            last_key = response.get("LastEvaluatedKey")
            if not last_key:
                return
            params["ExclusiveStartKey"] = last_key

    def _query_partition[T](
        self,
        pk: str,
        *,
        lower: str,
        upper: str,
        limit: int,
        start_key: Mapping[str, str] | None,
        parse: Callable[[Item], T],
    ) -> Page[T]:
        params: QueryInputTypeDef = {
            "TableName": self._table,
            "KeyConditionExpression": "PK = :pk AND SK BETWEEN :lower AND :upper",
            "ExpressionAttributeValues": {":pk": _s(pk), ":lower": _s(lower), ":upper": _s(upper)},
            "Limit": limit,
            "ConsistentRead": True,
        }
        if start_key is not None:
            if start_key.get("PK") != pk or not lower <= start_key.get("SK", "") <= upper:
                raise InvalidStartKeyError("start key is outside the requested range")
            params["ExclusiveStartKey"] = {"PK": _s(pk), "SK": _s(start_key["SK"])}
        response = self._client.query(**params)
        last_key = response.get("LastEvaluatedKey")
        return Page(
            items=[parse(item) for item in response["Items"]],
            next_key={"PK": last_key["PK"]["S"], "SK": last_key["SK"]["S"]} if last_key else None,
        )


# --------------------------------------------------------------------- item mapping


def _s(value: str) -> AttributeValueTypeDef:
    return {"S": value}


def _n(value: Decimal | int) -> AttributeValueTypeDef:
    return {"N": str(value)}


def _n_or_null(value: Decimal | None) -> AttributeValueTypeDef:
    return {"NULL": True} if value is None else _n(value)


def _decimal_or_none(attribute: AttributeValueTypeDef) -> Decimal | None:
    return Decimal(attribute["N"]) if "N" in attribute else None


def _error_code(err: ClientError) -> str:
    return str(err.response.get("Error", {}).get("Code", ""))


def _reading_attributes(reading: Reading) -> Item:
    return {
        "readingId": _s(reading.reading_id),
        "meterId": _s(reading.meter_id),
        "meterType": _s(reading.meter_type.value),
        "takenAt": _s(format_timestamp(reading.taken_at)),
        "value": _n(reading.value),
        "unit": _s(reading.unit),
        "receivedAt": _s(format_timestamp(reading.received_at)),
    }


def _reading_from_item(item: Item) -> Reading:
    return Reading(
        reading_id=item["readingId"]["S"],
        meter_id=item["meterId"]["S"],
        meter_type=MeterType(item["meterType"]["S"]),
        taken_at=parse_timestamp(item["takenAt"]["S"]),
        value=Decimal(item["value"]["N"]),
        unit=item["unit"]["S"],
        received_at=parse_timestamp(item["receivedAt"]["S"]),
    )


def _daily_from_item(item: Item) -> DailyRollup:
    return DailyRollup(
        meter_id=item["meterId"]["S"],
        day=date.fromisoformat(item["date"]["S"]),
        unit=item["unit"]["S"],
        consumption=_decimal_or_none(item["consumption"]),
        start_value=Decimal(item["startValue"]["N"]),
        end_value=Decimal(item["endValue"]["N"]),
        readings_count=int(item["readingsCount"]["N"]),
        quality=_QUALITY.validate_python(item["quality"]["S"]),
        spike=item["spike"]["BOOL"],
        baseline_median=_decimal_or_none(item["baselineMedian"]),
        computed_at=parse_timestamp(item["computedAt"]["S"]),
    )
