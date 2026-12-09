"""POST /readings: store one meter reading, idempotent on the client's readingId."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from aws_lambda_powertools.logging import correlation_paths

from meter_api import runtime
from meter_api.http import (
    ApiError,
    FieldError,
    LambdaResponse,
    handle_api,
    json_response,
    parse_body,
)
from meter_api.models import Reading, ReadingIn
from meter_api.observability import logger
from meter_api.repository import ReadingIdConflictError, WriteContentionError

if TYPE_CHECKING:
    from aws_lambda_powertools.utilities.data_classes import APIGatewayProxyEvent
    from aws_lambda_powertools.utilities.typing import LambdaContext


@logger.inject_lambda_context(
    correlation_id_path=correlation_paths.API_GATEWAY_REST, clear_state=True
)
def handler(event: dict[str, Any], context: LambdaContext) -> LambdaResponse:
    return handle_api(event, create_reading)


def create_reading(event: APIGatewayProxyEvent) -> LambdaResponse:
    now = runtime.utc_now()
    settings = runtime.settings()
    data = parse_body(ReadingIn, event)
    if data.taken_at > now + timedelta(seconds=settings.max_clock_skew_seconds):
        raise ApiError.validation([FieldError("takenAt", "must not be in the future")])

    logger.append_keys(meter_id=data.meter_id, reading_id=data.reading_id)
    reading = Reading.from_input(data, received_at=now)
    try:
        result = runtime.repository().save_reading(reading, data.fingerprint())
    except ReadingIdConflictError:
        raise ApiError(
            409,
            "READING_ID_CONFLICT",
            "This readingId is already stored with different data.",
        ) from None
    except WriteContentionError:
        raise ApiError(
            503,
            "WRITE_CONTENTION",
            "The reading could not be stored right now. Retry with the same readingId.",
            headers={"Retry-After": "1"},
        ) from None

    if result.created:
        logger.info("Reading stored")
        return json_response(201, result.reading.to_api())
    logger.info("Reading replayed")
    return json_response(200, result.reading.to_api(), {"Idempotent-Replayed": "true"})
