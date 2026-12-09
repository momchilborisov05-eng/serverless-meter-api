"""Helpers for API Gateway REST API Lambda proxy integrations.

Every error leaves the API in one shape:

    {"error": {"code": "VALIDATION_ERROR", "message": "...", "details": [...], "requestId": "..."}}
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from aws_lambda_powertools.utilities.data_classes import APIGatewayProxyEvent
from pydantic import BaseModel, ValidationError

from meter_api.observability import logger

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

type LambdaResponse = dict[str, Any]
type Route = Callable[[APIGatewayProxyEvent], LambdaResponse]

_BASE_HEADERS = {"Content-Type": "application/json", "Cache-Control": "no-store"}


@dataclass(frozen=True, slots=True)
class FieldError:
    field: str
    message: str


class ApiError(Exception):
    """An expected failure that maps to a 4xx/5xx response."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: Sequence[FieldError] = (),
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.details = tuple(details)
        self.headers = dict(headers or {})

    @classmethod
    def validation(cls, details: Sequence[FieldError]) -> ApiError:
        return cls(400, "VALIDATION_ERROR", "The request is not valid.", details)


INTERNAL_ERROR = ApiError(500, "INTERNAL_ERROR", "Something went wrong on our side.")


def json_response(
    status: int, body: Mapping[str, Any], headers: Mapping[str, str] | None = None
) -> LambdaResponse:
    return {
        "statusCode": status,
        "headers": {**_BASE_HEADERS, **(headers or {})},
        "body": json.dumps(body, separators=(",", ":")),
    }


def error_response(error: ApiError, request_id: str | None) -> LambdaResponse:
    payload: dict[str, Any] = {"code": error.code, "message": error.message}
    if error.details:
        payload["details"] = [{"field": d.field, "message": d.message} for d in error.details]
    if request_id:
        payload["requestId"] = request_id
    return json_response(error.status, {"error": payload}, error.headers)


def handle_api(raw_event: Mapping[str, Any], route: Route) -> LambdaResponse:
    """Run a route and turn every failure into a JSON error response."""
    event = APIGatewayProxyEvent(dict(raw_event))
    request_id = event.request_context.request_id
    try:
        return route(event)
    except ApiError as err:
        logger.info("Request rejected", extra={"status": err.status, "code": err.code})
        return error_response(err, request_id)
    except Exception:
        # Unknown failure: log the stack trace, but never leak internals to the client.
        logger.exception("Unhandled error")
        return error_response(INTERNAL_ERROR, request_id)


def parse_body[M: BaseModel](model: type[M], event: APIGatewayProxyEvent) -> M:
    body = event.decoded_body
    if not body:
        raise ApiError(400, "EMPTY_BODY", "A JSON request body is required.")
    try:
        return model.model_validate_json(body)
    except ValidationError as err:
        raise ApiError.validation(field_errors(err, default_field="body")) from None


def parse_query[M: BaseModel](model: type[M], event: APIGatewayProxyEvent) -> M:
    try:
        return model.model_validate(event.query_string_parameters or {})
    except ValidationError as err:
        raise ApiError.validation(field_errors(err, default_field="query")) from None


def field_errors(err: ValidationError, *, default_field: str) -> list[FieldError]:
    """Map pydantic errors to field messages. Input values are not echoed back."""
    return [
        FieldError(
            field=".".join(str(part) for part in error["loc"]) or default_field,
            message=error["msg"],
        )
        for error in err.errors(include_url=False, include_input=False, include_context=False)
    ]
