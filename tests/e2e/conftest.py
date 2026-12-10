"""Fixtures for the end-to-end tests.

The tests call a deployed stack: LocalStack in CI (see .github/workflows/ci.yml). They read
its address from the environment, which the CI job fills from `terraform output`:

- E2E_API_BASE_URL     terraform output -raw api_base_url
- E2E_API_KEY          terraform output -raw api_key
- E2E_ROLLUP_FUNCTION  terraform output -raw rollup_function_name
- AWS_ENDPOINT_URL     the LocalStack endpoint, used to invoke the rollup function

A missing variable fails the run instead of skipping it, so CI cannot pass by accident.
Both URLs must point at the local machine: this suite never talks to a real AWS account.
"""

from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING
from urllib.parse import urlparse

import boto3
import pytest
import requests
from botocore.config import Config

from tests.e2e.support import ApiClient, RollupFunction

if TYPE_CHECKING:
    from collections.abc import Iterator

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "localhost.localstack.cloud"})
WARM_UP_SECONDS = 120


def _required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        pytest.fail(f"{name} is not set. Apply infra/envs/local and export its outputs first.")
    return value


def _local_url(name: str) -> str:
    url = _required_env(name)
    if urlparse(url).hostname not in LOCAL_HOSTS:
        pytest.fail(f"{name} must point at LocalStack on this machine, got {url!r}.")
    return url.rstrip("/")


@pytest.fixture(scope="session")
def api() -> Iterator[ApiClient]:
    with requests.Session() as session:
        client = ApiClient(
            base_url=_local_url("E2E_API_BASE_URL"),
            api_key=_required_env("E2E_API_KEY"),
            session=session,
        )
        _wait_until_healthy(client)
        yield client


def _wait_until_healthy(client: ApiClient) -> None:
    """The first call starts a Lambda container, which can take a while on a CI runner."""
    deadline = time.monotonic() + WARM_UP_SECONDS
    last_error = "no response"
    while time.monotonic() < deadline:
        try:
            response = client.get("/health")
        except requests.RequestException as err:
            last_error = repr(err)
        else:
            if response.status_code == 200:
                return
            last_error = f"HTTP {response.status_code}: {response.text[:200]}"
        time.sleep(2)
    pytest.fail(f"API did not become healthy within {WARM_UP_SECONDS}s ({last_error}).")


@pytest.fixture(scope="session")
def rollup() -> RollupFunction:
    client = boto3.client(
        "lambda",
        endpoint_url=_local_url("AWS_ENDPOINT_URL"),
        region_name=os.environ.get("AWS_DEFAULT_REGION", "eu-central-1"),
        # A cold start can be slow; never retry, so every invoke runs exactly once.
        config=Config(read_timeout=180, retries={"mode": "standard", "total_max_attempts": 1}),
    )
    return RollupFunction(client=client, function_name=_required_env("E2E_ROLLUP_FUNCTION"))
