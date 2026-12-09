"""Objects shared by warm Lambda invocations.

Clients are created once per execution environment (on first use, not at import time),
which keeps warm invocations fast and lets tests swap the environment between cases.
"""

from __future__ import annotations

from datetime import UTC, datetime
from functools import cache

import boto3
from botocore.config import Config

from meter_api.config import Settings
from meter_api.repository import MeterRepository

_BOTO_CONFIG = Config(
    connect_timeout=2,
    read_timeout=5,
    retries={"mode": "standard", "max_attempts": 3},
)


@cache
def settings() -> Settings:
    return Settings.from_env()


@cache
def repository() -> MeterRepository:
    client = boto3.client("dynamodb", config=_BOTO_CONFIG)
    return MeterRepository(client, settings().table_name)


def utc_now() -> datetime:
    return datetime.now(UTC)


def reset() -> None:
    """Drop cached settings and clients (used by tests)."""
    settings.cache_clear()
    repository.cache_clear()
