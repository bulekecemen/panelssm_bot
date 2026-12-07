"""Background jobs: expiry invoice, sinkronisasi status, backup otomatis."""

from __future__ import annotations

import logging

from telegram.ext import ContextTypes

from config import BACKUP_INTERVAL_HOURS
from services import chatlog, doku, nokos as nokos_service, orders, receipts, reconciliation
from utils.helpers import utc_iso

logger = logging.getLogger(__name__)

EXPIRY_INTERVAL = 60
SYNC_BATCH = 20
# Pemulihan pesanan yang macet di status submitting/buying (proses mati saat
# memanggil provider). Interval pendek supaya admin cepat diberi tahu; jeda
# aman per pesanan diatur oleh grace di masing-masing service.
STUCK_INTERVAL = 120


async def expire_invoices_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    db = context.application.bot_data["db"]
    try:
        count = await orders.expire_overdue_invoices(context.bot, db)
        count += await nokos_service.expire_overdue_invoices(context.bot, db)
        if count:
            logger.info("%s invoice ditandai kedaluwarsa.", count)
    except Exception:  # noqa: BLE001 - job tidak boleh mematikan bot
        logger.exception("Job expiry invoice gagal.")


async def recover_stuck_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Tandai pesanan yang macet di submitting/buying sebagai gagal-kirim.

    Pesanan TIDAK dikirim ulang otomatis (bisa dobel di provider); admin hanya
    diberi tahu agar memeriksa panel provider lebih dulu.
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


async def doku_sync_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Cek status invoice yang dibayar lewat DOKU Checkout.

    Tanpa webhook: status ditanyakan berkala ke Check Status API. Semua invoice
    pending yang punya link DOKU ikut dicek pada setiap putaran, diurutkan dari
    yang paling lama tidak dicek (``doku_checked_at``), supaya tidak ada invoice
    yang tertinggal hanya karena jumlahnya lebih dari satu batch. Invoice yang
    sudah SUCCESS langsung ditandai lunas lalu diteruskan ke provider.
    """

    db = context.application.bot_data["db"]
    try:
        settings = await db.get_settings()
        if not doku.is_enabled(settings):
            return
        for table, service in (
            ("orders", orders),
            ("nokos_orders", nokos_service),
        ):
            rows = await db.fetchall(
                f"SELECT * FROM {table} WHERE payment_status = 'pending_payment' "
                "AND ((payment_url IS NOT NULL AND payment_url <> '') "
                "OR (payment_va IS NOT NULL AND payment_va <> '')) "
                "ORDER BY COALESCE(doku_checked_at, '') ASC, id ASC"
            )
            for row in rows:
                try:
                    result = await doku.check_payment(db, row)
                    if result["status"] not in doku.PAID_STATUSES:
                        continue
                    paid_amount = result.get("amount")
                    if paid_amount is not None and int(paid_amount) != int(
                        row["total_price"]
                    ):
                        logger.warning(
                            "Nominal DOKU %s tidak cocok: %s != %s",
                            row["invoice"],
                            paid_amount,
                            row["total_price"],
                        )
                        await db.audit(
                            None,
                            "doku_amount_mismatch",
                            f"{row['invoice']} doku={paid_amount} order={row['total_price']}",
                        )
                        continue
                    await service.confirm_online_payment(
                        context.bot, db, int(row["id"]), "DOKU Checkout"
                    )
                except doku.DokuError as exc:
                    logger.info("Cek status DOKU %s: %s", row["invoice"], exc)
                except Exception:  # noqa: BLE001 - satu invoice gagal, lanjut
                    logger.exception(
                        "Sinkronisasi pembayaran DOKU %s gagal.", row["invoice"]
                    )
                finally:
                    # Catat waktu cek (berhasil maupun gagal) supaya invoice
                    # yang bermasalah tidak selalu didahulukan tiap putaran.
                    try:
                        await db.execute(
                            f"UPDATE {table} SET doku_checked_at = ? WHERE id = ?",
                            (utc_iso(), int(row["id"])),
                        )
                    except Exception:  # noqa: BLE001
                        logger.exception(
                            "Gagal mencatat waktu cek DOKU %s.", row["invoice"]
                        )
    except Exception:  # noqa: BLE001
        logger.exception("Job sinkronisasi DOKU gagal.")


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


async def doku_reconcile_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Rekonsiliasi status pembayaran DOKU vs. data internal."""

    db = context.application.bot_data["db"]
    try:
        summary = await reconciliation.reconcile_doku(db, context.bot)
        if summary.get("confirmed") or summary.get("amount_mismatch") or summary.get(
            "status_mismatch"
        ):
            logger.info("Rekonsiliasi DOKU: %s", summary)
    except Exception:  # noqa: BLE001
        logger.exception("Job rekonsiliasi DOKU gagal.")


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
        doku_sync_job, interval=60, first=30, name="doku_sync"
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
    job_queue.run_repeating(
        doku_reconcile_job, interval=6 * 3600, first=300, name="doku_reconcile"
    )
    logger.info("Job berkala terdaftar.")
