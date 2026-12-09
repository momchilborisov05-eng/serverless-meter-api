"""Runtime settings read from Lambda environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

DEFAULT_SPIKE_FACTOR = Decimal(3)
DEFAULT_SPIKE_WINDOW_DAYS = 7
DEFAULT_SPIKE_MIN_HISTORY_DAYS = 3
DEFAULT_MAX_CLOCK_SKEW_SECONDS = 300


class ConfigError(RuntimeError):
    """Raised when a required environment variable is missing or invalid."""


@dataclass(frozen=True, slots=True)
class Settings:
    table_name: str
    spike_factor: Decimal = DEFAULT_SPIKE_FACTOR
    spike_window_days: int = DEFAULT_SPIKE_WINDOW_DAYS
    spike_min_history_days: int = DEFAULT_SPIKE_MIN_HISTORY_DAYS
    max_clock_skew_seconds: int = DEFAULT_MAX_CLOCK_SKEW_SECONDS

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env
        table_name = source.get("TABLE_NAME", "").strip()
        if not table_name:
            raise ConfigError("TABLE_NAME environment variable is required")
        settings = cls(
            table_name=table_name,
            spike_factor=_decimal(source, "SPIKE_FACTOR", DEFAULT_SPIKE_FACTOR),
            spike_window_days=_int(source, "SPIKE_WINDOW_DAYS", DEFAULT_SPIKE_WINDOW_DAYS),
            spike_min_history_days=_int(
                source, "SPIKE_MIN_HISTORY_DAYS", DEFAULT_SPIKE_MIN_HISTORY_DAYS
            ),
            max_clock_skew_seconds=_int(
                source, "MAX_CLOCK_SKEW_SECONDS", DEFAULT_MAX_CLOCK_SKEW_SECONDS
            ),
        )
        if settings.spike_factor <= 1:
            raise ConfigError("SPIKE_FACTOR must be greater than 1")
        if not 1 <= settings.spike_min_history_days <= settings.spike_window_days:
            raise ConfigError("SPIKE_MIN_HISTORY_DAYS must be between 1 and SPIKE_WINDOW_DAYS")
        if settings.max_clock_skew_seconds < 0:
            raise ConfigError("MAX_CLOCK_SKEW_SECONDS must not be negative")
        return settings


def _int(source: Mapping[str, str], name: str, default: int) -> int:
    raw = source.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from None


def _decimal(source: Mapping[str, str], name: str, default: Decimal) -> Decimal:
    raw = source.get(name, "").strip()
    if not raw:
        return default
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from None
    if not value.is_finite():
        raise ConfigError(f"{name} must be a finite number, got {raw!r}")
    return value
