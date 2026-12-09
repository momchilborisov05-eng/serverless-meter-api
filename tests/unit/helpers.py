"""Builders shared by the unit tests."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from aws_lambda_powertools.utilities.typing import LambdaContext
    from mypy_boto3_dynamodb.client import DynamoDBClient

TABLE_NAME = "meter-api-test"
REQUEST_ID = "c6af9ac6-7b61-11e6-9a41-93e8deadbeef"


def create_table(client: DynamoDBClient, name: str = TABLE_NAME) -> None:
    """Same key schema and index as infra/modules/dynamodb."""
    client.create_table(
        TableName=name,
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[
            {"AttributeName": "PK", "AttributeType": "S"},
            {"AttributeName": "SK", "AttributeType": "S"},
            {"AttributeName": "GSI1PK", "AttributeType": "S"},
            {"AttributeName": "GSI1SK", "AttributeType": "S"},
        ],
        KeySchema=[
            {"AttributeName": "PK", "KeyType": "HASH"},
            {"AttributeName": "SK", "KeyType": "RANGE"},
        ],
        GlobalSecondaryIndexes=[
            {
                "IndexName": "GSI1",
                "KeySchema": [
                    {"AttributeName": "GSI1PK", "KeyType": "HASH"},
                    {"AttributeName": "GSI1SK", "KeyType": "RANGE"},
                ],
                "Projection": {
                    "ProjectionType": "INCLUDE",
                    "NonKeyAttributes": ["meterId", "meterType", "takenAt", "value"],
                },
            }
        ],
    )


@dataclass
class FakeLambdaContext:
    function_name: str = "meter-api-test"
    function_version: str = "$LATEST"
    invoked_function_arn: str = "arn:aws:lambda:eu-central-1:123456789012:function:meter-api-test"
    memory_limit_in_mb: int = 256
    aws_request_id: str = "8f5bd2f4-7d5c-4b3a-9a43-1f1f0a5d1f00"
    log_group_name: str = "/aws/lambda/meter-api-test"
    log_stream_name: str = "2026/12/09/[$LATEST]abc"

    def get_remaining_time_in_millis(self) -> int:
        return 30_000


def lambda_context() -> LambdaContext:
    return cast("LambdaContext", FakeLambdaContext())


def api_event(
    method: str,
    resource: str,
    *,
    path: str | None = None,
    body: str | None = None,
    path_parameters: dict[str, str] | None = None,
    query: dict[str, str] | None = None,
    base64_encoded: bool = False,
) -> dict[str, Any]:
    """A REST API (v1) Lambda proxy integration event."""
    return {
        "resource": resource,
        "path": path or resource,
        "httpMethod": method,
        "headers": {"Content-Type": "application/json"},
        "multiValueHeaders": {"Content-Type": ["application/json"]},
        "queryStringParameters": query,
        "multiValueQueryStringParameters": (
            {key: [value] for key, value in query.items()} if query else None
        ),
        "pathParameters": path_parameters,
        "stageVariables": None,
        "requestContext": {
            "requestId": REQUEST_ID,
            "resourcePath": resource,
            "httpMethod": method,
            "stage": "v1",
            "identity": {"sourceIp": "203.0.113.10"},
        },
        "body": body,
        "isBase64Encoded": base64_encoded,
    }


def body_of(response: dict[str, Any]) -> Any:
    return json.loads(response["body"])


def reading_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "readingId": "r-0001",
        "meterId": "heat-001",
        "meterType": "heat",
        "takenAt": "2026-12-08T10:15:00Z",
        "value": 1234.5,
    }
    payload.update(overrides)
    return payload
