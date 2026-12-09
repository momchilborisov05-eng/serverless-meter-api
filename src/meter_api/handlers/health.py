"""GET /health: liveness only. This function has no DynamoDB permissions at all."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aws_lambda_powertools.logging import correlation_paths

from meter_api import __version__
from meter_api.http import LambdaResponse, handle_api, json_response
from meter_api.observability import logger

if TYPE_CHECKING:
    from aws_lambda_powertools.utilities.data_classes import APIGatewayProxyEvent
    from aws_lambda_powertools.utilities.typing import LambdaContext


@logger.inject_lambda_context(
    correlation_id_path=correlation_paths.API_GATEWAY_REST, clear_state=True
)
def handler(event: dict[str, Any], context: LambdaContext) -> LambdaResponse:
    return handle_api(event, health)


def health(_event: APIGatewayProxyEvent) -> LambdaResponse:
    return json_response(200, {"status": "ok", "service": "meter-api", "version": __version__})
