"""Small clients for the end-to-end tests: the HTTP API and the rollup function."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping

    import requests
    from mypy_boto3_lambda.client import LambdaClient

REQUEST_TIMEOUT_SECONDS = 30


@dataclass(frozen=True, slots=True)
class ApiClient:
    """Calls the deployed REST API with the client API key unless told otherwise."""

    base_url: str
    api_key: str
    session: requests.Session

    def get(
        self,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> requests.Response:
        return self.session.get(
            self.base_url + path,
            params=params,
            headers=self._headers(headers),
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

    def post(
        self,
        path: str,
        body: Mapping[str, Any],
        *,
        headers: Mapping[str, str] | None = None,
    ) -> requests.Response:
        return self.session.post(
            self.base_url + path,
            json=body,
            headers=self._headers(headers),
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

    def _headers(self, headers: Mapping[str, str] | None) -> dict[str, str]:
        if headers is None:
            return {"X-API-Key": self.api_key}
        return dict(headers)


@dataclass(frozen=True, slots=True)
class InvokeResult:
    function_error: str | None
    payload: Any


@dataclass(frozen=True, slots=True)
class RollupFunction:
    """Invokes the rollup function synchronously, the way an operator runs a backfill."""

    client: LambdaClient
    function_name: str

    def run(self, event: Mapping[str, Any]) -> InvokeResult:
        response = self.client.invoke(
            FunctionName=self.function_name,
            InvocationType="RequestResponse",
            Payload=json.dumps(event).encode(),
        )
        return InvokeResult(
            function_error=response.get("FunctionError"),
            payload=json.loads(response["Payload"].read()),
        )


def unique_id(prefix: str) -> str:
    """Fresh id per test, so the suite can run again against the same stack."""
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def api_timestamp(value: datetime) -> str:
    """Timestamp in the API's canonical form, for example 2026-12-09T10:15:00.000Z."""
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def reading_payload(
    *,
    meter_id: str,
    taken_at: datetime,
    value: float,
    reading_id: str | None = None,
    meter_type: str = "heat",
) -> dict[str, Any]:
    return {
        "readingId": reading_id or unique_id("r"),
        "meterId": meter_id,
        "meterType": meter_type,
        "takenAt": api_timestamp(taken_at),
        "value": value,
    }
