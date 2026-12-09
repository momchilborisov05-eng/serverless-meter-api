from __future__ import annotations

from meter_api import __version__
from meter_api.handlers import health
from tests.unit.helpers import api_event, body_of, lambda_context


def test_health_needs_no_aws_access() -> None:
    response = health.handler(api_event("GET", "/health"), lambda_context())

    assert response["statusCode"] == 200
    assert body_of(response) == {"status": "ok", "service": "meter-api", "version": __version__}
