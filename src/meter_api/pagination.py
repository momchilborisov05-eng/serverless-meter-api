"""Opaque pagination tokens.

A token is the DynamoDB LastEvaluatedKey as base64url JSON. It is not secret, but it is
checked against the requested meter and item type before it is used, so a token cannot
be used to read another partition.
"""

from __future__ import annotations

import base64
import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping


class InvalidTokenError(ValueError):
    """The next token is malformed or belongs to a different query."""


def encode_token(key: Mapping[str, str]) -> str:
    raw = json.dumps(dict(key), separators=(",", ":"), sort_keys=True).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_token(token: str, *, partition: str, sort_prefix: str) -> dict[str, str]:
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        data = json.loads(raw)
    except ValueError:
        raise InvalidTokenError("next token is malformed") from None
    if (
        not isinstance(data, dict)
        or set(data) != {"PK", "SK"}
        or not all(isinstance(value, str) for value in data.values())
    ):
        raise InvalidTokenError("next token is malformed")
    if data["PK"] != partition or not data["SK"].startswith(sort_prefix):
        raise InvalidTokenError("next token belongs to a different query")
    return {"PK": data["PK"], "SK": data["SK"]}
