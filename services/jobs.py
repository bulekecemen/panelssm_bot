"""Background jobs: expiry invoice, sinkronisasi status, backup otomatis."""

from __future__ import annotations

import logging

from telegram.ext import ContextTypes

from config import BACKUP_INTERVAL_HOURS
from services import orders
from utils.helpers import utc_iso

logger = logging.getLogger(__name__)

EXPIRY_INTERVAL = 60
SYNC_BATCH = 20


async def expire_invoices_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    db = context.application.bot_data["db"]
    try:
        count = await orders.expire_overdue_invoices(context.bot, db)
        if count:
            logger.info("%s invoice ditandai kedaluwarsa.", count)
    except Exception:  # noqa: BLE001 - job tidak boleh mematikan bot
        logger.exception("Job expiry invoice gagal.")


async def status_sync_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    db = context.application.bot_data["db"]
    try:
        rows = await db.fetchall(
            "SELECT id FROM orders WHERE provider_order_id IS NOT NULL "
            "AND order_status NOT IN ('completed','partial','canceled','failed',"
            "'payment_expired','payment_rejected','waiting_payment','waiting_verification') "
            "ORDER BY updated_at ASC LIMIT ?",
            (SYNC_BATCH,),
        )
        for row in rows:
            try:
                await orders.refresh_status(context.bot, db, row["id"])
            except Exception:  # noqa: BLE001 - satu pesanan gagal, lanjut sisanya
                logger.exception("Sinkronisasi status pesanan %s gagal.", row["id"])
    except Exception:  # noqa: BLE001
        logger.exception("Job sinkronisasi status gagal.")


async def backup_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    db = context.application.bot_data["db"]
    try:
        destination = await db.backup()
        logger.info("Backup otomatis selesai: %s (%s)", destination.name, utc_iso())
    except Exception:  # noqa: BLE001
        logger.exception("Backup otomatis gagal.")


def reschedule_status_sync(application, seconds: int) -> None:
    """Terapkan interval sinkronisasi baru tanpa restart bot."""

    job_queue = application.job_queue
    if job_queue is None:  # pragma: no cover
        return
    for job in job_queue.get_jobs_by_name("status_sync"):
        job.schedule_removal()
    job_queue.run_repeating(
        status_sync_job, interval=max(60, int(seconds)), first=15, name="status_sync"
    )
    logger.info("Interval sinkronisasi status diubah menjadi %s detik.", seconds)


def setup_jobs(application, sync_interval: int = 300) -> None:
    """Daftarkan job berkala. Dipanggil pada post_init."""

    job_queue = application.job_queue
    if job_queue is None:  # pragma: no cover - ekstra job-queue tidak terpasang
        logger.warning("JobQueue tidak tersedia; job berkala dinonaktifkan.")
        return

    job_queue.run_repeating(
        expire_invoices_job, interval=EXPIRY_INTERVAL, first=20, name="expire_invoices"
    )
    job_queue.run_repeating(
        status_sync_job,
        interval=max(60, int(sync_interval)),
        first=45,
        name="status_sync",
    )
    job_queue.run_repeating(
        backup_job,
        interval=max(1, int(BACKUP_INTERVAL_HOURS)) * 3600,
        first=600,
        name="auto_backup",
    )
    logger.info("Job berkala terdaftar.")
