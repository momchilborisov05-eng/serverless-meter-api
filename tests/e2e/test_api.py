"""HTTP tests over the real path: API Gateway -> Lambda -> DynamoDB."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from meter_api import __version__
from tests.e2e.support import api_timestamp, reading_payload, unique_id

if TYPE_CHECKING:
    from tests.e2e.support import ApiClient

pytestmark = pytest.mark.e2e


def _an_hour_ago() -> datetime:
    return datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)


def test_health_reports_the_service_version(api: ApiClient) -> None:
    response = api.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "meter-api", "version": __version__}


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "not-the-key"}], ids=["missing", "wrong"])
def test_requests_without_a_valid_api_key_are_rejected(
    api: ApiClient, headers: dict[str, str]
) -> None:
    response = api.get("/health", headers=headers)

    assert response.status_code == 403


def test_reading_is_created_once_and_replayed_after_that(api: ApiClient) -> None:
    payload = reading_payload(meter_id=unique_id("heat"), taken_at=_an_hour_ago(), value=1234.5)

    created = api.post("/readings", payload)
    replayed = api.post("/readings", payload)

    assert created.status_code == 201
    body = created.json()
    assert body["readingId"] == payload["readingId"]
    assert body["meterId"] == payload["meterId"]
    assert body["takenAt"] == payload["takenAt"]
    assert body["value"] == 1234.5
    assert body["unit"] == "kWh"
    assert "Idempotent-Replayed" not in created.headers

    assert replayed.status_code == 200
    assert replayed.headers["Idempotent-Replayed"] == "true"
    assert replayed.json() == body  # the stored reading, including its first receivedAt


def test_reusing_a_reading_id_for_different_data_is_a_conflict(api: ApiClient) -> None:
    payload = reading_payload(meter_id=unique_id("water"), taken_at=_an_hour_ago(), value=10)
    payload["meterType"] = "water"
    assert api.post("/readings", payload).status_code == 201

    response = api.post("/readings", {**payload, "value": 11})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "READING_ID_CONFLICT"


def test_invalid_reading_gets_field_errors(api: ApiClient) -> None:
    payload = reading_payload(meter_id=unique_id("heat"), taken_at=_an_hour_ago(), value=-1)
    payload["meterType"] = "gas"

    response = api.post("/readings", payload)

    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert {detail["field"] for detail in error["details"]} == {"meterType", "value"}
    assert error["requestId"]


def test_reading_from_the_future_is_rejected(api: ApiClient) -> None:
    payload = reading_payload(
        meter_id=unique_id("heat"), taken_at=datetime.now(UTC) + timedelta(days=1), value=1
    )

    response = api.post("/readings", payload)

    assert response.status_code == 400
    assert response.json()["error"]["details"] == [
        {"field": "takenAt", "message": "must not be in the future"}
    ]


def test_readings_are_listed_in_time_order_across_pages(api: ApiClient) -> None:
    meter_id = unique_id("heat")
    start = _an_hour_ago() - timedelta(hours=10)
    payloads = [
        reading_payload(meter_id=meter_id, taken_at=start + timedelta(hours=hour), value=100 + hour)
        for hour in range(5)
    ]
    # Posted out of order: the API must still return them by takenAt.
    for payload in reversed(payloads):
        assert api.post("/readings", payload).status_code == 201

    pages: list[list[str]] = []
    params = {"limit": "2"}
    for _ in range(10):
        response = api.get(f"/meters/{meter_id}/readings", params=params)
        assert response.status_code == 200
        body = response.json()
        pages.append([item["readingId"] for item in body["items"]])
        if body["nextToken"] is None:
            break
        params = {"limit": "2", "nextToken": body["nextToken"]}
    else:
        pytest.fail("pagination did not finish within 10 pages")

    ids = [payload["readingId"] for payload in payloads]
    assert pages == [ids[0:2], ids[2:4], ids[4:5]]


def test_readings_can_be_filtered_by_time_range(api: ApiClient) -> None:
    meter_id = unique_id("water")
    start = _an_hour_ago() - timedelta(hours=10)
    payloads = [
        reading_payload(
            meter_id=meter_id,
            taken_at=start + timedelta(hours=hour),
            value=hour,
            meter_type="water",
        )
        for hour in range(4)
    ]
    for payload in payloads:
        assert api.post("/readings", payload).status_code == 201

    response = api.get(
        f"/meters/{meter_id}/readings",
        params={
            "from": api_timestamp(start + timedelta(hours=1)),
            "to": api_timestamp(start + timedelta(hours=3)),
        },
    )

    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["readingId"] for item in items] == [p["readingId"] for p in payloads[1:3]]
    assert {item["unit"] for item in items} == {"m3"}


def test_next_token_of_another_meter_is_rejected(api: ApiClient) -> None:
    meter_id = unique_id("heat")
    for hour in range(2):
        payload = reading_payload(
            meter_id=meter_id, taken_at=_an_hour_ago() - timedelta(hours=hour), value=50 - hour
        )
        assert api.post("/readings", payload).status_code == 201
    first_page = api.get(f"/meters/{meter_id}/readings", params={"limit": "1"}).json()
    assert first_page["nextToken"]

    response = api.get(
        f"/meters/{unique_id('heat')}/readings", params={"nextToken": first_page["nextToken"]}
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_NEXT_TOKEN"


def test_invalid_meter_id_is_rejected(api: ApiClient) -> None:
    response = api.get(f"/meters/{'m' * 65}/readings")

    assert response.status_code == 400
    assert [detail["field"] for detail in response.json()["error"]["details"]] == ["meterId"]


def test_meter_without_rollups_has_an_empty_daily_list(api: ApiClient) -> None:
    meter_id = unique_id("heat")

    response = api.get(f"/meters/{meter_id}/daily")

    assert response.status_code == 200
    assert response.json() == {"meterId": meter_id, "items": [], "nextToken": None}
