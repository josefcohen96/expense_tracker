"""
APScheduler-based CronService for materializing recurring transactions.

Runs `apply_recurring` once at startup and then daily at 03:15.
The recurrence algorithm is idempotent (unique (recurrence_id, period_key)),
so multiple invocations won't duplicate data.

When VAPID keys are configured it also sends the arena pushes (services/push_service.py):
morning 08:40 and evening 21:00, Asia/Jerusalem. Each run is idempotent per day.

נטו: at 23:30 Asia/Jerusalem (after the US close) it refreshes the wealth price cache,
only when the wealth ledger has rows. The engine (pandas, yfinance) is imported inside the job.
"""

import logging
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from .. import recurrence
from . import push_service

logger = logging.getLogger(__name__)

WEALTH_REFRESH_TIME = (23, 30)  # Asia/Jerusalem, after the US close


class CronService:
    """Background scheduler for recurring jobs."""

    def __init__(self) -> None:
        self._scheduler: BackgroundScheduler | None = None
        self._daily_job_id = "apply_recurring_daily"
        self._startup_job_id = "apply_recurring_startup"

    def start(self) -> None:
        if self._scheduler is not None:
            logger.info("CronService already started; ignoring duplicate start.")
            return

        scheduler = BackgroundScheduler()

        # Immediate run on startup
        scheduler.add_job(
            self._run_apply_recurring,
            id=self._startup_job_id,
            next_run_time=datetime.now(),
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=3600,
        )

        # Daily schedule at 03:15 (server local time)
        daily_trigger = CronTrigger(hour=3, minute=15)
        scheduler.add_job(
            self._run_apply_recurring,
            id=self._daily_job_id,
            trigger=daily_trigger,
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=3600,
        )

        # קריאה לזירה: only when the VAPID keys are set
        if push_service.is_enabled():
            for kind, (hour, minute) in (("morning", push_service.MORNING_TIME),
                                         ("evening", push_service.EVENING_TIME)):
                scheduler.add_job(
                    self._run_push,
                    args=[kind],
                    id=f"arena_push_{kind}",
                    trigger=CronTrigger(hour=hour, minute=minute, timezone=push_service.TIMEZONE),
                    replace_existing=True,
                    coalesce=True,
                    max_instances=1,
                    misfire_grace_time=1800,
                )

        # נטו: nightly price refresh (a no-op while the wealth ledger is empty)
        scheduler.add_job(
            self._run_wealth_refresh,
            id="wealth_prices_refresh",
            trigger=CronTrigger(hour=WEALTH_REFRESH_TIME[0], minute=WEALTH_REFRESH_TIME[1],
                                timezone=push_service.TIMEZONE),
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=3600,
        )

        scheduler.start()
        self._scheduler = scheduler
        logger.info("CronService started: startup and daily recurrence jobs scheduled.")

    def stop(self) -> None:
        if self._scheduler is None:
            return
        try:
            self._scheduler.shutdown(wait=False)
            logger.info("CronService stopped.")
        finally:
            self._scheduler = None

    @staticmethod
    def _run_apply_recurring() -> None:
        try:
            inserted = recurrence.apply_recurring()
            logger.info("apply_recurring executed: inserted=%s", inserted)
        except Exception:
            logger.exception("apply_recurring failed")

    @staticmethod
    def _run_wealth_refresh() -> int | None:
        """Same refresh as POST /api/wealth/market/refresh. Failures are logged, never raised."""
        try:
            from ..db import get_connection

            conn = get_connection()
            try:
                if conn.execute("SELECT 1 FROM wealth_transactions LIMIT 1").fetchone() is None:
                    return None
                from .wealth import market  # lazy: pandas / yfinance

                written = market.refresh_all(conn)
                total = sum(written.values())
                logger.info("wealth price refresh executed: rows=%s", total)
                return total
            finally:
                conn.close()
        except Exception:
            logger.exception("wealth price refresh failed")
            return None

    @staticmethod
    def _run_push(kind: str) -> None:
        try:
            sent = push_service.run_daily(kind)
            logger.info("arena push %s executed: sent=%s", kind, sent)
        except Exception:
            logger.exception("arena push %s failed", kind)
