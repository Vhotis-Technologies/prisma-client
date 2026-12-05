"""
Shared Celery failure handling: log at ERROR with traceback, then retry.

Tasks that previously ``return f"Failed …"`` looked like SUCCESS in Celery.
Use ``fail_and_retry`` (bound tasks) so failures surface and are retried
with sensible limits.
"""
from __future__ import annotations

import logging

from celery.exceptions import MaxRetriesExceededError

logger = logging.getLogger(__name__)

DEFAULT_MAX_RETRIES = 3
DEFAULT_COUNTDOWN = 30


def fail_and_retry(
    task_self,
    exc: BaseException,
    *,
    task_name: str,
    countdown: int = DEFAULT_COUNTDOWN,
    max_retries: int = DEFAULT_MAX_RETRIES,
    **ctx,
) -> None:
    """
    Log ``task_failed`` with traceback and retry; re-raise when exhausted.

    Args:
        task_self: Bound Celery task (``self`` from ``bind=True``).
        exc: The caught exception.
        task_name: Stable name for logs (not PII).
        countdown: Seconds before the next retry.
        max_retries: Retry budget (does not include the first attempt).
        **ctx: Extra structured fields (ids/refs only — no emails/tokens).
    """
    extra = " ".join(f"{key}={value}" for key, value in ctx.items() if value not in (None, ""))
    logger.exception("task_failed task=%s %s", task_name, extra)
    try:
        raise task_self.retry(exc=exc, countdown=countdown, max_retries=max_retries)
    except MaxRetriesExceededError:
        logger.error("task_retries_exhausted task=%s %s", task_name, extra)
        raise
