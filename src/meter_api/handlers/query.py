"""GET /meters/{meterId}/readings and GET /meters/{meterId}/daily (read-only, Query only)."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from aws_lambda_powertools.logging import correlation_paths

from meter_api import keys, runtime
from meter_api.http import (
    ApiError,
    FieldError,
    LambdaResponse,
    Route,
    handle_api,
    json_response,
    parse_query,
)
from meter_api.models import IDENTIFIER_PATTERN, DailyQuery, ReadingsQuery
from meter_api.observability import logger
from meter_api.pagination import InvalidTokenError, decode_token, encode_token
from meter_api.repository import InvalidStartKeyError

if TYPE_CHECKING:
    from aws_lambda_powertools.utilities.data_classes import APIGatewayProxyEvent
    from aws_lambda_powertools.utilities.typing import LambdaContext


@logger.inject_lambda_context(
    correlation_id_path=correlation_paths.API_GATEWAY_REST, clear_state=True
)
def handler(event: dict[str, Any], context: LambdaContext) -> LambdaResponse:
    return handle_api(event, dispatch)


def dispatch(event: APIGatewayProxyEvent) -> LambdaResponse:
    route = _ROUTES.get(event.resource)
    if route is None:
        raise ApiError(404, "NOT_FOUND", "No such route.")
    return route(event)


def list_readings(event: APIGatewayProxyEvent) -> LambdaResponse:
    meter_id = _meter_id(event)
    query = parse_query(ReadingsQuery, event)
    start_key = _start_key(query.next_token, meter_id, keys.READING_PREFIX)
    try:
        page = runtime.repository().list_readings(
            meter_id, start=query.start, end=query.end, limit=query.limit, start_key=start_key
        )
    except InvalidStartKeyError:
        raise _invalid_token() from None
    return json_response(
        200,
        {
            "meterId": meter_id,
            "items": [reading.to_api() for reading in page.items],
            "nextToken": encode_token(page.next_key) if page.next_key else None,
        },
    )


def list_daily(event: APIGatewayProxyEvent) -> LambdaResponse:
    meter_id = _meter_id(event)
    query = parse_query(DailyQuery, event)
    start_key = _start_key(query.next_token, meter_id, keys.DAILY_PREFIX)
    try:
        page = runtime.repository().list_daily(
            meter_id, start=query.start, end=query.end, limit=query.limit, start_key=start_key
        )
    except InvalidStartKeyError:
        raise _invalid_token() from None
    return json_response(
        200,
        {
            "meterId": meter_id,
            "items": [rollup.to_api() for rollup in page.items],
            "nextToken": encode_token(page.next_key) if page.next_key else None,
        },
    )


_ROUTES: dict[str, Route] = {
    "/meters/{meterId}/readings": list_readings,
    "/meters/{meterId}/daily": list_daily,
}


def _meter_id(event: APIGatewayProxyEvent) -> str:
    meter_id = (event.path_parameters or {}).get("meterId", "")
    if not re.fullmatch(IDENTIFIER_PATTERN, meter_id):
        raise ApiError.validation(
            [FieldError("meterId", "must be 1-64 characters: letters, digits, '_', '.', '-'")]
        )
    return meter_id


def _start_key(token: str | None, meter_id: str, sort_prefix: str) -> dict[str, str] | None:
    if token is None:
        return None
    try:
        return decode_token(token, partition=keys.meter_pk(meter_id), sort_prefix=sort_prefix)
    except InvalidTokenError:
        raise _invalid_token() from None


def _invalid_token() -> ApiError:
    return ApiError(
        400,
        "INVALID_NEXT_TOKEN",
        "nextToken does not belong to this query. Repeat the query without it.",
    )
