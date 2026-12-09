"""Scheduled daily rollup (EventBridge rule, or a manual invoke with {"date": "YYYY-MM-DD"}).

Failures are raised, not swallowed: Lambda retries the async invoke, then sends the event to
the dead-letter queue, and the CloudWatch alarms fire.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from meter_api import runtime
from meter_api.observability import logger
from meter_api.rollup_job import run_daily_rollup, target_day

if TYPE_CHECKING:
    from aws_lambda_powertools.utilities.typing import LambdaContext


@logger.inject_lambda_context(clear_state=True)
def handler(event: dict[str, Any], context: LambdaContext) -> dict[str, Any]:
    now = runtime.utc_now()
    day = target_day(event, now)
    logger.append_keys(rollup_date=day.isoformat())
    summary = run_daily_rollup(runtime.repository(), day, runtime.settings(), now)
    logger.info("Daily rollup finished", extra=summary.as_dict())
    return summary.as_dict()
