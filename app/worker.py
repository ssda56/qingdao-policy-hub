from __future__ import annotations

import asyncio
import contextlib

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.cli import _check_validity, _dispatch_emails, _run
from app.core.logging import configure_logging

logger = structlog.get_logger(__name__)


async def run_daily_pipeline() -> None:
    logger.info("worker_daily_pipeline_started")
    await _run(50, 10, None, 5)
    await _check_validity()
    logger.info("worker_daily_pipeline_finished")


async def main() -> None:
    configure_logging()
    scheduler = AsyncIOScheduler(timezone="Asia/Shanghai")
    scheduler.add_job(
        run_daily_pipeline,
        CronTrigger(hour=3, minute=0, timezone="Asia/Shanghai"),
        id="daily-pipeline-and-validity",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        _dispatch_emails,
        IntervalTrigger(minutes=5),
        id="dispatch-pending-emails",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    logger.info("worker_started", timezone="Asia/Shanghai")
    try:
        await asyncio.Event().wait()
    finally:
        scheduler.shutdown(wait=False)


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
