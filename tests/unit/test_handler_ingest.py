from __future__ import annotations

import base64
import json
from typing import TYPE_CHECKING, Any

import pytest

from meter_api import runtime
from meter_api.handlers import ingest
from meter_api.repository import WriteContentionError
from tests.unit.helpers import REQUEST_ID, api_event, body_of, lambda_context, reading_payload

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.client import DynamoDBClient

pytestmark = pytest.mark.usefixtures("dynamodb", "fixed_now")


def post(body: str | None, *, base64_encoded: bool = False) -> dict[str, Any]:
    event = api_event("POST", "/readings", body=body, base64_encoded=base64_encoded)
    return ingest.handler(event, lambda_context())


def post_json(payload: dict[str, Any]) -> dict[str, Any]:
    return post(json.dumps(payload))


def test_creates_a_reading() -> None:
    response = post_json(reading_payload())

    assert response["statusCode"] == 201
    assert response["headers"]["Content-Type"] == "application/json"
    assert body_of(response) == {
        "readingId": "r-0001",
        "meterId": "heat-001",
        "meterType": "heat",
        "takenAt": "2026-12-08T10:15:00.000Z",
        "value": 1234.5,
        "unit": "kWh",
        "receivedAt": "2026-12-09T12:00:00.000Z",
    }


def test_replaying_the_same_reading_returns_200_and_the_stored_copy(
    dynamodb: DynamoDBClient,
) -> None:
    first = post_json(reading_payload())
    replay = post_json(reading_payload(value="1234.50"))  # same number, different spelling

    assert replay["statusCode"] == 200
    assert replay["headers"]["Idempotent-Replayed"] == "true"
    assert body_of(replay) == body_of(first)
    assert dynamodb.scan(TableName="meter-api-test")["Count"] == 2


def test_reusing_a_reading_id_for_other_data_is_a_conflict() -> None:
    post_json(reading_payload())

    response = post_json(reading_payload(value=9999))

    assert response["statusCode"] == 409
    assert body_of(response)["error"]["code"] == "READING_ID_CONFLICT"


def test_base64_encoded_body() -> None:
    body = base64.b64encode(json.dumps(reading_payload()).encode()).decode()

    assert post(body, base64_encoded=True)["statusCode"] == 201


@pytest.mark.parametrize("body", [None, ""])
def test_empty_body(body: str | None) -> None:
    response = post(body)

    assert response["statusCode"] == 400
    assert body_of(response)["error"] == {
        "code": "EMPTY_BODY",
        "message": "A JSON request body is required.",
        "requestId": REQUEST_ID,
    }


def test_malformed_json() -> None:
    response = post("{not json")

    error = body_of(response)["error"]
    assert response["statusCode"] == 400
    assert error["code"] == "VALIDATION_ERROR"
    assert error["details"][0]["field"] == "body"


def test_validation_errors_list_every_bad_field_without_echoing_input() -> None:
    response = post_json(reading_payload(value=-5, meterType="gas", secret="do-not-echo"))

    error = body_of(response)["error"]
    assert response["statusCode"] == 400
    assert error["code"] == "VALIDATION_ERROR"
    assert sorted(detail["field"] for detail in error["details"]) == [
        "meterType",
        "secret",
        "value",
    ]
    assert "do-not-echo" not in response["body"]


def test_rejects_readings_from_the_future() -> None:
    # fixed_now is 2026-12-09T12:00:00Z and the allowed clock skew is 300 seconds.
    response = post_json(reading_payload(takenAt="2026-12-09T12:05:01Z"))

    assert response["statusCode"] == 400
    assert body_of(response)["error"]["details"] == [
        {"field": "takenAt", "message": "must not be in the future"}
    ]


def test_allows_small_clock_skew() -> None:
    assert post_json(reading_payload(takenAt="2026-12-09T12:05:00Z"))["statusCode"] == 201


def test_contention_returns_503_with_retry_after(monkeypatch: pytest.MonkeyPatch) -> None:
    def contended(*_: Any) -> None:
        raise WriteContentionError("r-0001")

    monkeypatch.setattr(runtime.repository(), "save_reading", contended)

    response = post_json(reading_payload())

    assert response["statusCode"] == 503
    assert response["headers"]["Retry-After"] == "1"
    assert body_of(response)["error"]["code"] == "WRITE_CONTENTION"


def test_unexpected_errors_return_a_generic_500(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: Any) -> None:
        raise RuntimeError("table is on fire")

    monkeypatch.setattr(runtime.repository(), "save_reading", broken)

    response = post_json(reading_payload())

    assert response["statusCode"] == 500
    assert body_of(response) == {
        "error": {
            "code": "INTERNAL_ERROR",
            "message": "Something went wrong on our side.",
            "requestId": REQUEST_ID,
        }
    }
    assert "fire" not in response["body"]
