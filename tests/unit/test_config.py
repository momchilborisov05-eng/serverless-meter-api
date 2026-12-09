from __future__ import annotations

from decimal import Decimal

import pytest

from meter_api.config import ConfigError, Settings


def test_defaults_need_only_the_table_name() -> None:
    settings = Settings.from_env({"TABLE_NAME": "readings"})

    assert settings == Settings(
        table_name="readings",
        spike_factor=Decimal(3),
        spike_window_days=7,
        spike_min_history_days=3,
        max_clock_skew_seconds=300,
    )


def test_reads_overrides_and_ignores_blank_values() -> None:
    settings = Settings.from_env(
        {
            "TABLE_NAME": " readings ",
            "SPIKE_FACTOR": "2.5",
            "SPIKE_WINDOW_DAYS": "14",
            "SPIKE_MIN_HISTORY_DAYS": "",
            "MAX_CLOCK_SKEW_SECONDS": "60",
        }
    )

    assert settings.table_name == "readings"
    assert settings.spike_factor == Decimal("2.5")
    assert settings.spike_window_days == 14
    assert settings.spike_min_history_days == 3
    assert settings.max_clock_skew_seconds == 60


def test_reads_os_environ_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TABLE_NAME", "from-env")

    assert Settings.from_env().table_name == "from-env"


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({}, "TABLE_NAME"),
        ({"TABLE_NAME": "  "}, "TABLE_NAME"),
        ({"SPIKE_WINDOW_DAYS": "seven"}, "must be an integer"),
        ({"SPIKE_FACTOR": "three"}, "must be a number"),
        ({"SPIKE_FACTOR": "Infinity"}, "finite"),
        ({"SPIKE_FACTOR": "1"}, "greater than 1"),
        ({"SPIKE_MIN_HISTORY_DAYS": "0"}, "between 1 and"),
        ({"SPIKE_MIN_HISTORY_DAYS": "8"}, "between 1 and"),
        ({"MAX_CLOCK_SKEW_SECONDS": "-1"}, "negative"),
    ],
)
def test_rejects_invalid_configuration(env: dict[str, str], message: str) -> None:
    full_env = {"TABLE_NAME": "readings", **env} if env and "TABLE_NAME" not in env else env

    with pytest.raises(ConfigError, match=message):
        Settings.from_env(full_env)
