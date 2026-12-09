from __future__ import annotations

import base64
import json

import pytest

from meter_api.pagination import InvalidTokenError, decode_token, encode_token

KEY = {"PK": "METER#m-1", "SK": "READING#2026-12-08T10:15:00.000Z#r-1"}


def raw_token(data: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


def test_round_trip() -> None:
    token = encode_token(KEY)

    assert "=" not in token
    assert decode_token(token, partition="METER#m-1", sort_prefix="READING#") == KEY


@pytest.mark.parametrize(
    "token",
    [
        "%%%not-base64%%%",
        raw_token(["PK", "SK"]),
        raw_token({"PK": "METER#m-1"}),
        raw_token({"PK": "METER#m-1", "SK": "READING#x", "extra": "1"}),
        raw_token({"PK": "METER#m-1", "SK": 5}),
        base64.urlsafe_b64encode(b"\xff\xfe").decode(),
    ],
)
def test_rejects_malformed_tokens(token: str) -> None:
    with pytest.raises(InvalidTokenError, match="malformed"):
        decode_token(token, partition="METER#m-1", sort_prefix="READING#")


@pytest.mark.parametrize(
    ("partition", "prefix"),
    [("METER#other", "READING#"), ("METER#m-1", "DAILY#")],
)
def test_rejects_tokens_from_another_query(partition: str, prefix: str) -> None:
    with pytest.raises(InvalidTokenError, match="different query"):
        decode_token(encode_token(KEY), partition=partition, sort_prefix=prefix)
