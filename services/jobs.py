"""Background jobs: expiry invoice, sinkronisasi status, backup otomatis."""

from __future__ import annotations

import logging

from telegram.ext import ContextTypes

from config import BACKUP_INTERVAL_HOURS
from services import (
    chatlog,
    mutations,
    nokos as nokos_service,
    orders,
    atlantic as atlantic_service,
    tokoshopp_flow as tokoshopp_service,
    zannpay_flow as zannpay_service,
    receipts,
)
from utils.helpers import utc_iso

logger = logging.getLogger(__name__)

EXPIRY_INTERVAL = 60
SYNC_BATCH = 20
# Pemulihan pesanan yang macet di status submitting/buying (proses mati saat
# memanggil provider). Interval pendek supaya admin cepat diberi tahu; jeda
# aman per pesanan diatur oleh grace di masing-masing service.
STUCK_INTERVAL = 120
# QRIS otomatis diperiksa cepat agar pesanan lunas langsung diproses.
ATLANTIC_INTERVAL = 30
# QRIS TOKOSHOPP hanya berlaku 5 menit, jadi diperiksa lebih sering.
TOKOSHOPP_INTERVAL = 20
# QRIS ZANNPAY berlaku 30 menit; cek tiap 20 detik agar lunas cepat diproses.
ZANNPAY_INTERVAL = 20
# Daftar metode deposit diambil ulang tiap 30 menit agar batas & biaya terbaru.
ATLANTIC_METHODS_INTERVAL = 1800


async def expire_invoices_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    db = context.application.bot_data["db"]
    try:
        count = await mutations.expire_old_orders(context.bot, db)
        if count:
            logger.info("%s invoice ditandai kedaluwarsa.", count)
    except Exception:  # noqa: BLE001 - job tidak boleh mematikan bot
        logger.exception("Job expiry invoice gagal.")


async def recover_stuck_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Tandai pesanan yang macet di submitting/buying sebagai gagal-kirim.

    Pesanan TIDAK dikirim ulang otomatis (bisa dobel di provider); admin hanya
    diberi tahu agar memeriksa dashboard provider lebih dulu.
    """

    db = context.application.bot_data["db"]
    try:
        count = await orders.recover_stuck_submissions(context.bot, db)
        count += await nokos_service.recover_stuck_purchases(context.bot, db)
        if count:
            logger.warning("%s pesanan macet dipulihkan menjadi gagal-kirim.", count)
    except Exception:  # noqa: BLE001 - job tidak boleh mematikan bot
        logger.exception("Job pemulihan pesanan macet gagal.")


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


async def atlantic_sync_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Verifikasi otomatis QRIS Atlantic yang masih menunggu pembayaran."""

    db = context.application.bot_data["db"]
    try:
        settled = await atlantic_service.poll_pending(context.bot, db)
        if settled:
            logger.info("%s pembayaran QRIS otomatis diverifikasi.", settled)
    except Exception:  # noqa: BLE001 - job tidak boleh mematikan bot
        logger.exception("Job sinkronisasi Atlantic gagal.")


async def tokoshopp_sync_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Verifikasi otomatis QRIS TOKOSHOPP yang masih menunggu pembayaran."""

    db = context.application.bot_data["db"]
    try:
        settled = await tokoshopp_service.poll_pending(context.bot, db)
        if settled:
            logger.info("%s pembayaran QRIS TOKOSHOPP terverifikasi.", settled)
    except Exception:  # noqa: BLE001 - job tidak boleh mematikan bot
        logger.exception("Job sinkronisasi TOKOSHOPP gagal.")


async def zannpay_sync_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Verifikasi otomatis QRIS ZANNPAY yang masih menunggu pembayaran."""

    db = context.application.bot_data["db"]
    try:
        settled = await zannpay_service.poll_pending(context.bot, db)
        if settled:
            logger.info("%s pembayaran QRIS ZANNPAY terverifikasi.", settled)
    except Exception:  # noqa: BLE001 - job tidak boleh mematikan bot
        logger.exception("Job sinkronisasi ZANNPAY gagal.")


async def atlantic_methods_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Perbarui cache metode deposit Atlantic secara berkala."""

    db = context.application.bot_data["db"]
    try:
        settings = await db.get_settings()
        if not atlantic_service.is_ready(settings):
            return
        count = await atlantic_service.refresh_methods(db, settings)
        logger.info("%s metode deposit Atlantic disimpan.", count)
    except atlantic_service.AtlanticError as exc:
        logger.warning("Sinkron metode Atlantic gagal: %s", exc.message)
    except Exception:  # noqa: BLE001 - job tidak boleh mematikan bot
        logger.exception("Job metode deposit Atlantic gagal.")


async def nokos_sync_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Pantau kode SMS nokos yang masih aktif."""

    db = context.application.bot_data["db"]
    try:
        rows = await db.fetchall(
            "SELECT id FROM nokos_orders WHERE provider_order_id IS NOT NULL "
            "AND order_status IN ('pending','received') "
            "ORDER BY updated_at ASC LIMIT 10"
        )
        for row in rows:
            try:
                await nokos_service.refresh_order(context.bot, db, row["id"])
            except Exception:  # noqa: BLE001 - satu pesanan gagal, lanjut sisanya
                logger.exception("Sinkronisasi nokos %s gagal.", row["id"])
    except Exception:  # noqa: BLE001
        logger.exception("Job sinkronisasi nokos gagal.")


async def receipt_retry_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Kirim ulang struk yang belum terkirim (setelah restart / gangguan)."""

    db = context.application.bot_data["db"]
    try:
        count = await receipts.deliver_pending(context.bot, db, 3)
        if count:
            logger.info("%s struk berhasil dikirim ulang.", count)
    except Exception:  # noqa: BLE001 - job tidak boleh mematikan bot
        logger.exception("Job pengiriman ulang struk gagal.")


async def cleanup_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Buang catatan anti-duplikasi & riwayat chat yang sudah tua."""

    db = context.application.bot_data["db"]
    try:
        removed = await db.prune_updates(7)
        if removed:
            logger.info("%s catatan update lama dibersihkan.", removed)
    except Exception:  # noqa: BLE001 - job tidak boleh mematikan bot
        logger.exception("Job pembersihan catatan update gagal.")
    try:
        old_logs = await chatlog.prune(db, 30)
        if old_logs:
            logger.info("%s riwayat chat lama dibersihkan.", old_logs)
    except Exception:  # noqa: BLE001
        logger.exception("Job pembersihan riwayat chat gagal.")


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
        recover_stuck_job, interval=STUCK_INTERVAL, first=130, name="recover_stuck"
    )
    job_queue.run_repeating(
        status_sync_job,
        interval=max(60, int(sync_interval)),
        first=45,
        name="status_sync",
    )
    job_queue.run_repeating(
        nokos_sync_job, interval=60, first=75, name="nokos_sync"
    )
    job_queue.run_repeating(
        atlantic_sync_job, interval=ATLANTIC_INTERVAL, first=40, name="atlantic_sync"
    )
    job_queue.run_repeating(
        tokoshopp_sync_job,
        interval=TOKOSHOPP_INTERVAL,
        first=50,
        name="tokoshopp_sync",
    )
    job_queue.run_repeating(
        zannpay_sync_job,
        interval=ZANNPAY_INTERVAL,
        first=55,
        name="zannpay_sync",
    )
    job_queue.run_repeating(
        atlantic_methods_job,
        interval=ATLANTIC_METHODS_INTERVAL,
        first=90,
        name="atlantic_methods",
    )
    job_queue.run_repeating(
        receipt_retry_job, interval=120, first=100, name="receipt_retry"
    )
    job_queue.run_repeating(
        cleanup_job, interval=24 * 3600, first=900, name="cleanup_updates"
    )
    job_queue.run_repeating(
        backup_job,
        interval=max(1, int(BACKUP_INTERVAL_HOURS)) * 3600,
        first=600,
        name="auto_backup",
    )
    logger.info("Job berkala terdaftar.")
