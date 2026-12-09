"""Single-table key design.

Reading           PK = METER#<meterId>        SK = READING#<takenAt>#<readingId>
                  GSI1PK = DAY#<date>         GSI1SK = METER#<meterId>#<takenAt>#<readingId>
Reading id guard  PK = READINGID#<readingId>  SK = READINGID
Daily rollup      PK = METER#<meterId>        SK = DAILY#<date>

- Readings of one meter in a time range: Query on PK with SK BETWEEN (strongly consistent).
- All readings of one UTC day for the rollup job: Query on GSI1 by DAY#<date>.
- The guard item makes POST /readings idempotent on the client-supplied reading id.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import date

GSI1_NAME = "GSI1"
READING_PREFIX = "READING#"
DAILY_PREFIX = "DAILY#"
READING_ID_SK = "READINGID"
SORT_KEY_MAX = "~"
"""Sorts after every timestamp and date, so it works as an open upper bound."""


def meter_pk(meter_id: str) -> str:
    return f"METER#{meter_id}"


def reading_sk(taken_at: str, reading_id: str) -> str:
    return f"{READING_PREFIX}{taken_at}#{reading_id}"


def reading_id_pk(reading_id: str) -> str:
    return f"READINGID#{reading_id}"


def daily_sk(day: date) -> str:
    return f"{DAILY_PREFIX}{day.isoformat()}"


def day_index_pk(day: date) -> str:
    return f"DAY#{day.isoformat()}"


def day_index_sk(meter_id: str, taken_at: str, reading_id: str) -> str:
    return f"METER#{meter_id}#{taken_at}#{reading_id}"
