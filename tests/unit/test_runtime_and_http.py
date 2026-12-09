from __future__ import annotations

import json
from datetime import UTC
from typing import TYPE_CHECKING

from meter_api import runtime
from meter_api.http import ApiError, FieldError, error_response

if TYPE_CHECKING:
    import pytest


def test_utc_now_is_timezone_aware() -> None:
    assert runtime.utc_now().tzinfo is UTC


def test_clients_are_created_once_per_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    first = runtime.repository()

    assert runtime.repository() is first
    assert runtime.settings().table_name == "meter-api-test"

    monkeypatch.setenv("TABLE_NAME", "other-table")
    runtime.reset()

    assert runtime.settings().table_name == "other-table"
    assert runtime.repository() is not first


def test_error_response_without_request_id_or_details() -> None:
    response = error_response(ApiError(404, "NOT_FOUND", "No such route."), request_id=None)

    assert json.loads(response["body"]) == {
        "error": {"code": "NOT_FOUND", "message": "No such route."}
    }


def test_error_response_keeps_extra_headers() -> None:
    error = ApiError(503, "BUSY", "Try again.", [FieldError("x", "y")], {"Retry-After": "2"})

    response = error_response(error, request_id="abc")

    assert response["headers"]["Retry-After"] == "2"
    assert response["headers"]["Cache-Control"] == "no-store"
    assert json.loads(response["body"])["error"]["details"] == [{"field": "x", "message": "y"}]
