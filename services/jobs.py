"""Background jobs: expiry invoice, sinkronisasi status, backup otomatis."""

from __future__ import annotations

import html
import logging

from telegram.ext import ContextTypes

from config import ADMIN_IDS, BACKUP_INTERVAL_HOURS, BACKUP_SEND_TO_ADMIN
from services import (
    chatlog,
    deposits,
    deposit_pay as deposit_pay_service,
    notify,
    mutations,
    skp as skp_service,
    skp_pay as skp_pay_service,
    nokos as nokos_service,
    orders,
    sekalipay_flow as sekalipay_service,
    tokoshopp_flow as tokoshopp_service,
    zannpay_flow as zannpay_service,
    receipts,
    stock_alerts,
)
from utils import i18n
from utils.helpers import esc, utc_iso

logger = logging.getLogger(__name__)

EXPIRY_INTERVAL = 60
SYNC_BATCH = 20
# Pemulihan pesanan yang macet di status submitting/buying (proses mati saat
# memanggil provider). Interval pendek supaya admin cepat diberi tahu; jeda
# aman per pesanan diatur oleh grace di masing-masing service.
STUCK_INTERVAL = 120
# QRIS TOKOSHOPP hanya berlaku 5 menit, jadi diperiksa lebih sering.
TOKOSHOPP_INTERVAL = 20
# QRIS ZANNPAY berlaku 30 menit; cek tiap 20 detik agar lunas cepat diproses.
ZANNPAY_INTERVAL = 20
# Tagihan SekaliPay berlaku 30 menit; webhook tetap jalur utama.
SEKALIPAY_INTERVAL = 20
# Pesanan katalog SekaliPay Reseller: rekonsiliasi status & delta sync katalog.
SKP_POLL_INTERVAL = 60
SKP_CATALOG_INTERVAL = 6 * 3600
# Tagihan QRIS otomatis pesanan katalog diperiksa tiap 20 detik.
SKP_PAY_INTERVAL = 20
# Tagihan deposit otomatis diperiksa tiap 20 detik; webhook tetap jalur utama.
DEPOSIT_SYNC_INTERVAL = 20
# Deposit terbuka tanpa bukti ditutup agar antrean admin tidak menumpuk.
DEPOSIT_EXPIRE_INTERVAL = 60


async def skp_poll_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Rekonsiliasi pesanan SekaliPay Reseller yang belum final."""

    db = context.application.bot_data["db"]
    try:
        changed = await skp_service.poll_pending(context.bot, db)
        if changed:
            logger.info("%s pesanan SKP diperbarui.", changed)
    except Exception:  # noqa: BLE001 - job tidak boleh mematikan bot
        logger.exception("Job sinkronisasi pesanan SKP gagal.")


async def skp_topup_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Cocokkan kredit top up saldo reseller; kirim pesanan tertahan otomatis."""

    db = context.application.bot_data["db"]
    try:
        changed = await skp_service.poll_topups(context.bot, db)
        if changed:
            logger.info("%s top up SKP terverifikasi.", changed)
    except Exception:  # noqa: BLE001 - job tidak boleh mematikan bot
        logger.exception("Job top up SKP gagal.")


async def skp_pay_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Cek tagihan QRIS otomatis pesanan katalog SKP."""

    db = context.application.bot_data["db"]
    try:
        settled = await skp_pay_service.poll_pending(context.bot, db)
        if settled:
            logger.info("%s pembayaran QRIS SKP terverifikasi.", settled)
    except Exception:  # noqa: BLE001 - job tidak boleh mematikan bot
        logger.exception("Job pembayaran QRIS SKP gagal.")


async def deposit_sync_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Verifikasi otomatis tagihan deposit yang masih menunggu pembayaran."""

    db = context.application.bot_data["db"]
    try:
        settled = await deposit_pay_service.poll_pending(context.bot, db)
        if settled:
            logger.info("%s deposit otomatis terverifikasi.", settled)
    except Exception:  # noqa: BLE001 - job tidak boleh mematikan bot
        logger.exception("Job sinkronisasi deposit otomatis gagal.")


async def expire_deposits_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Kedaluwarsakan deposit terbuka yang tidak pernah dikirim buktinya."""

    db = context.application.bot_data["db"]
    try:
        minutes = await db.int_setting("deposit_expire_minutes", 60)
        expired = await deposits.expire_stale(db, minutes, 50)
        if not expired:
            return
        logger.info("%s deposit kedaluwarsa ditutup.", len(expired))
        for row in expired:
            deposit_id = int(row["id"])
            try:
                # Tutup juga tagihan gateway-nya bila ada.
                await deposit_pay_service.close(db, deposit_id)
            except Exception:  # noqa: BLE001 - satu tagihan gagal, lanjut
                logger.exception("Gagal menutup tagihan deposit %s.", deposit_id)
            try:
                user = await db.fetchone(
                    "SELECT lang FROM users WHERE telegram_id = ?",
                    (int(row["telegram_id"]),),
                )
                lang = i18n.normalize((user or {}).get("lang"))
                await notify.send(
                    context.bot,
                    int(row["telegram_id"]),
                    i18n.t(
                        lang,
                        "dep_expired",
                        code=esc(row["code"]),
                        minutes=int(minutes),
                    ),
                )
            except Exception:  # noqa: BLE001 - notifikasi gagal tidak fatal
                logger.warning(
                    "Gagal memberi tahu pengguna deposit %s kedaluwarsa.",
                    deposit_id,
                )
    except Exception:  # noqa: BLE001 - job tidak boleh mematikan bot
        logger.exception("Job kedaluwarsa deposit gagal.")


async def skp_catalog_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Delta sync katalog SekaliPay setiap beberapa jam."""

    db = context.application.bot_data["db"]
    try:
        if not await skp_service.is_configured(db):
            return
        result = await skp_service.sync_catalog(db)
        if result.get("variants"):
            logger.info("Katalog SKP tersinkronisasi: %s", result)
    except Exception:  # noqa: BLE001
        logger.exception("Job sinkronisasi katalog SKP gagal.")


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


async def sekalipay_sync_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Verifikasi otomatis tagihan SekaliPay yang masih menunggu pembayaran."""

    db = context.application.bot_data["db"]
    try:
        settled = await sekalipay_service.poll_pending(context.bot, db)
        if settled:
            logger.info("%s pembayaran SekaliPay terverifikasi.", settled)
    except Exception:  # noqa: BLE001 - job tidak boleh mematikan bot
        logger.exception("Job sinkronisasi SekaliPay gagal.")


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


async def stock_alert_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Beri tahu pendaftar saat stok produk katalog tersedia lagi."""

    db = context.application.bot_data["db"]
    try:
        await stock_alerts.notify_available(db, context.bot)
    except Exception:  # noqa: BLE001 - job tidak boleh mematikan bot
        logger.exception("Job notifikasi stok gagal.")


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


# Batas unggah dokumen lewat Bot API adalah 50 MB; sisakan ruang aman.
TELEGRAM_DOC_LIMIT = 45 * 1024 * 1024


def _human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} GB"


async def _send_backup_to_admins(context: ContextTypes.DEFAULT_TYPE, path) -> None:
    """Kirim file backup ke chat pribadi setiap admin.

    Backup tetap tersimpan di folder ``backups/``. Bila file lebih besar dari
    batas Telegram, admin hanya diberi tahu agar mengambil file dari server.
    """

    try:
        size = path.stat().st_size
    except OSError:
        logger.warning("File backup %s tidak dapat dibaca.", path)
        return

    if size > TELEGRAM_DOC_LIMIT:
        text = (
            "💾 <b>Backup otomatis selesai</b>\n\n"
            f"File: <code>{html.escape(path.name)}</code>\n"
            f"Ukuran: {_human_size(size)} (terlalu besar untuk dikirim ke Telegram)\n"
            "Ambil file dari folder <code>backups/</code> di server."
        )
        for admin_id in ADMIN_IDS:
            try:
                await context.bot.send_message(
                    chat_id=admin_id, text=text, parse_mode="HTML"
                )
            except Exception:  # noqa: BLE001
                logger.warning("Gagal memberi tahu admin %s soal backup.", admin_id)
        return

    caption = (
        "💾 <b>Backup otomatis</b>\n\n"
        f"File: <code>{html.escape(path.name)}</code>\n"
        f"Ukuran: {_human_size(size)}\n"
        f"Waktu: {utc_iso()}"
    )
    for admin_id in ADMIN_IDS:
        try:
            with open(path, "rb") as handle:
                await context.bot.send_document(
                    chat_id=admin_id,
                    document=handle,
                    filename=path.name,
                    caption=caption,
                    parse_mode="HTML",
                )
        except Exception:  # noqa: BLE001 - satu admin gagal, lanjut admin lain
            logger.warning(
                "Gagal mengirim backup ke admin %s.", admin_id, exc_info=True
            )


async def backup_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    db = context.application.bot_data["db"]
    try:
        destination = await db.backup()
        logger.info("Backup otomatis selesai: %s (%s)", destination.name, utc_iso())
    except Exception:  # noqa: BLE001
        logger.exception("Backup otomatis gagal.")
        return

    if BACKUP_SEND_TO_ADMIN and ADMIN_IDS:
        await _send_backup_to_admins(context, destination)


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
        sekalipay_sync_job,
        interval=SEKALIPAY_INTERVAL,
        first=65,
        name="sekalipay_sync",
    )
    job_queue.run_repeating(
        skp_poll_job, interval=SKP_POLL_INTERVAL, first=80, name="skp_poll"
    )
    job_queue.run_repeating(
        skp_pay_job, interval=SKP_PAY_INTERVAL, first=40, name="skp_pay"
    )
    job_queue.run_repeating(
        skp_topup_job, interval=60, first=95, name="skp_topup"
    )
    job_queue.run_repeating(
        deposit_sync_job,
        interval=DEPOSIT_SYNC_INTERVAL,
        first=70,
        name="deposit_sync",
    )
    job_queue.run_repeating(
        expire_deposits_job,
        interval=DEPOSIT_EXPIRE_INTERVAL,
        first=120,
        name="expire_deposits",
    )
    job_queue.run_repeating(
        skp_catalog_job,
        interval=SKP_CATALOG_INTERVAL,
        first=300,
        name="skp_catalog",
    )
    job_queue.run_repeating(
        receipt_retry_job, interval=120, first=100, name="receipt_retry"
    )
    job_queue.run_repeating(
        stock_alert_job, interval=600, first=180, name="stock_alerts"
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
