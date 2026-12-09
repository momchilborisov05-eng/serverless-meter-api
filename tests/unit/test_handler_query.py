from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import pytest

from meter_api.handlers import query
from meter_api.models import DailyRollup, MeterType, Reading
from meter_api.pagination import encode_token
from tests.unit.helpers import api_event, body_of, lambda_context

if TYPE_CHECKING:
    from meter_api.repository import MeterRepository

READINGS = "/meters/{meterId}/readings"
DAILY = "/meters/{meterId}/daily"


def get(resource: str, meter_id: str, params: dict[str, str] | None = None) -> dict[str, Any]:
    event = api_event(
        "GET",
        resource,
        path=resource.replace("{meterId}", meter_id),
        path_parameters={"meterId": meter_id},
        query=params,
    )
    return query.handler(event, lambda_context())


@pytest.fixture
def stored(repository: MeterRepository) -> MeterRepository:
    received = datetime(2026, 12, 9, tzinfo=UTC)
    for hour in range(5):
        repository.save_reading(
            Reading(
                reading_id=f"r-{hour}",
                meter_id="m-1",
                meter_type=MeterType.HEAT,
                taken_at=datetime(2026, 12, 8, hour, tzinfo=UTC),
                value=Decimal(100 + hour),
                unit="kWh",
                received_at=received,
            ),
            f"fp-{hour}",
        )
    for offset in range(3):
        repository.put_daily(
            DailyRollup(
                meter_id="m-1",
                day=date(2026, 12, 5) + timedelta(days=offset),
                unit="kWh",
                consumption=Decimal("12.5"),
                start_value=Decimal(100),
                end_value=Decimal("112.5"),
                readings_count=4,
                quality="complete",
                spike=offset == 2,
                baseline_median=Decimal(4) if offset == 2 else None,
                computed_at=received,
            )
        )
    return repository


@pytest.mark.usefixtures("stored")
class TestListReadings:
    def test_lists_readings(self) -> None:
        response = get(READINGS, "m-1")

        body = body_of(response)
        assert response["statusCode"] == 200
        assert body["meterId"] == "m-1"
        assert [item["readingId"] for item in body["items"]] == [f"r-{n}" for n in range(5)]
        assert body["items"][0]["value"] == 100
        assert body["nextToken"] is None

    def test_time_range(self) -> None:
        response = get(
            READINGS, "m-1", {"from": "2026-12-08T01:00:00Z", "to": "2026-12-08T03:00:00Z"}
        )

        assert [item["readingId"] for item in body_of(response)["items"]] == ["r-1", "r-2"]

    def test_paginates_with_next_token(self) -> None:
        seen: list[str] = []
        params = {"limit": "2"}
        for _ in range(5):
            body = body_of(get(READINGS, "m-1", params))
            seen += [item["readingId"] for item in body["items"]]
            if body["nextToken"] is None:
                break
            params = {"limit": "2", "nextToken": body["nextToken"]}

        assert seen == [f"r-{n}" for n in range(5)]

    def test_unknown_meter_returns_an_empty_list(self) -> None:
        assert body_of(get(READINGS, "nobody"))["items"] == []

    @pytest.mark.parametrize(
        "token",
        [
            "garbage",
            encode_token({"PK": "METER#m-2", "SK": "READING#2026-12-08T00:00:00.000Z#r-0"}),
            encode_token({"PK": "METER#m-1", "SK": "DAILY#2026-12-05"}),
        ],
    )
    def test_rejects_foreign_or_broken_tokens(self, token: str) -> None:
        response = get(READINGS, "m-1", {"nextToken": token})

        assert response["statusCode"] == 400
        assert body_of(response)["error"]["code"] == "INVALID_NEXT_TOKEN"

    def test_rejects_a_token_outside_the_new_range(self) -> None:
        token = encode_token({"PK": "METER#m-1", "SK": "READING#2026-12-08T00:00:00.000Z#r-0"})

        response = get(READINGS, "m-1", {"from": "2026-12-08T02:00:00Z", "nextToken": token})

        assert response["statusCode"] == 400
        assert body_of(response)["error"]["code"] == "INVALID_NEXT_TOKEN"

    @pytest.mark.parametrize(
        ("params", "field"),
        [
            ({"limit": "1000"}, "limit"),
            ({"from": "2026-12-08"}, "from"),
            ({"from": "2026-12-08T05:00:00Z", "to": "2026-12-08T01:00:00Z"}, "query"),
        ],
    )
    def test_invalid_query_parameters(self, params: dict[str, str], field: str) -> None:
        response = get(READINGS, "m-1", params)

        error = body_of(response)["error"]
        assert response["statusCode"] == 400
        assert error["details"][0]["field"] == field

    def test_invalid_meter_id(self) -> None:
        response = get(READINGS, "bad#id")

        assert response["statusCode"] == 400
        assert body_of(response)["error"]["details"][0]["field"] == "meterId"


@pytest.mark.usefixtures("stored")
class TestListDaily:
    def test_lists_rollups(self) -> None:
        body = body_of(get(DAILY, "m-1"))

        assert [item["date"] for item in body["items"]] == [
            "2026-12-05",
            "2026-12-06",
            "2026-12-07",
        ]
        assert body["items"][2] == {
            "meterId": "m-1",
            "date": "2026-12-07",
            "unit": "kWh",
            "consumption": 12.5,
            "startValue": 100,
            "endValue": 112.5,
            "readingsCount": 4,
            "quality": "complete",
            "spike": True,
            "baselineMedian": 4,
            "computedAt": "2026-12-09T00:00:00.000Z",
        }

    def test_date_range_and_pagination(self) -> None:
        first = body_of(get(DAILY, "m-1", {"from": "2026-12-06", "to": "2026-12-07", "limit": "1"}))
        second = body_of(
            get(
                DAILY,
                "m-1",
                {
                    "from": "2026-12-06",
                    "to": "2026-12-07",
                    "limit": "1",
                    "nextToken": first["nextToken"],
                },
            )
        )

        assert [first["items"][0]["date"], second["items"][0]["date"]] == [
            "2026-12-06",
            "2026-12-07",
        ]

    def test_rejects_a_readings_token(self) -> None:
        token = encode_token({"PK": "METER#m-1", "SK": "READING#2026-12-08T00:00:00.000Z#r-0"})

        assert get(DAILY, "m-1", {"nextToken": token})["statusCode"] == 400

    def test_rejects_a_token_outside_the_range(self) -> None:
        token = encode_token({"PK": "METER#m-1", "SK": "DAILY#2026-12-05"})

        response = get(DAILY, "m-1", {"from": "2026-12-06", "nextToken": token})

        assert body_of(response)["error"]["code"] == "INVALID_NEXT_TOKEN"

    def test_rejects_reversed_dates(self) -> None:
        response = get(DAILY, "m-1", {"from": "2026-12-07", "to": "2026-12-06"})

        assert response["statusCode"] == 400


@pytest.mark.usefixtures("dynamodb")
def test_unknown_route_is_404() -> None:
    response = get("/meters/{meterId}/something", "m-1")

    assert response["statusCode"] == 404
    assert body_of(response)["error"]["code"] == "NOT_FOUND"
