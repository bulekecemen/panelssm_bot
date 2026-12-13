"""Panel admin Telegram (hanya Telegram ID di ADMIN_IDS)."""

from __future__ import annotations

import json
import logging
import math
import re
import time
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import ADMIN_IDS, BACKUP_DIR, is_admin, is_owner, owner_id
from database import Database
from keyboards import admin_kb
from services import (
    admins as admins_service,
    animations as animations_service,
    catalog,
    forcejoin,
    history as history_service,
    jobs as jobs_service,
    mutations as mutations_service,
    notify,
    orders as order_service,
    pricing,
    receipts,
    sekalipay_pay as sekalipay_service,
    userbot as userbot_service,
    tokoshopp_pay as tokoshopp_service,
    wallet as wallet_service,
    zannpay_pay as zannpay_service,
)
from services.smm_api import ProviderError, get_adapter, mask_key
from utils import helpers, secretbox, validators
from utils.helpers import (
    LOCAL_TZ,
    esc,
    fmt_dt,
    format_price,
    format_rupiah,
    utc_iso,
)

logger = logging.getLogger(__name__)

PER_PAGE = 6
# Jeda minimum antar pesan progres broadcast agar tidak membanjiri chat admin.
BROADCAST_PROGRESS_INTERVAL = 10.0
PUSATPANEL_URL = "https://pusatpanelsmm.com/api/json.php"
ORDER_FILTERS = {
    "all": ("1 = 1", ()),
    "verify": ("payment_status = 'awaiting_verification'", ()),
    "active": (
        "payment_status = 'paid' AND order_status NOT IN "
        "('completed','partial','canceled','failed')",
        (),
    ),
    "done": ("order_status IN ('completed','partial','canceled','failed')", ()),
}

ANIMATION_LABELS = {
    "welcome": "Sambutan /start",
    "loading": "Menyiapkan menu",
    "catalog": "Membuka katalog",
    "processing": "Pesanan diproses",
    "verifying": "Memeriksa pembayaran",
    "success": "Transaksi berhasil",
    "failed": "Transaksi gagal",
    "celebration": "Confetti perayaan",
}

ANIMATION_STICKERS = {
    "welcome",
    "loading",
    "processing",
    "success",
    "failed",
    "celebration",
}

SETTING_HINTS = {
    "bot_name": "Kirim nama toko (contoh: PENELSSMSTORE).",
    "menu_tagline": "Kirim tagline di bawah nama toko (contoh: ⭐ Trusted & High Quality Product).",
    "store_info": "Kirim deskripsi singkat toko untuk tampilan menu utama.",
    "contact_admin": "Kirim username admin (contoh: @adminkamu) atau ID Telegram.",
    "contact_links": (
        "Kirim kontak tambahan, satu per baris, format Label|URL.\n"
        "Contoh:\nWhatsApp|https://wa.me/628123456789\n"
        "Instagram|https://instagram.com/tokomu\n"
        "Maksimal 6 kontak. Kirim - untuk mengosongkan."
    ),
    "guide_text": "Kirim teks panduan pembelian (boleh beberapa baris).",
    "payment_expire_minutes": "Kirim masa berlaku nominal berkode dalam menit (5 - 1440).",
    "status_sync_interval": "Kirim interval sinkronisasi status dalam detik (60 - 86400).",
    "bank_name": "Kirim nama bank tujuan transfer (contoh: BCA).",
    "bank_account_number": "Kirim nomor rekening tujuan (angka saja, tanpa spasi).",
    "bank_account_holder": "Kirim nama pemilik rekening persis seperti di buku tabungan.",
    "unique_code_min": "Kirim batas bawah kode unik 3 digit (1 - 999).",
    "unique_code_max": "Kirim batas atas kode unik 3 digit (1 - 999, harus di atas batas bawah).",
    "notice_autodelete_seconds": (
        "Kirim lama tampil pesan sementara dalam detik (0 = jangan hapus "
        "otomatis, 5 - 600)."
    ),
    "mini_app_url": (
        "Kirim URL https halaman Mini App (contoh: https://domain.com/miniapp). "
        "Tombol Mini App muncul di menu utama. Kirim - untuk mematikan."
    ),
    "deposit_manual_enabled": (
        "Kirim 1 untuk mengaktifkan deposit manual pengguna, atau 0 untuk "
        "mematikan. Saldo hanya masuk setelah admin menyetujui bukti."
    ),
    "deposit_auto_enabled": (
        "Kirim 1 untuk mengaktifkan deposit otomatis QRIS, atau 0 untuk "
        "mematikan. Metode hanya muncul bila gateway (ZANNPAY/SekaliPay/"
        "TOKOSHOPP) sudah diatur dan webhook/polling siap."
    ),
    "deposit_min": "Kirim nominal deposit terkecil dalam rupiah (contoh: 10000).",
    "deposit_max": "Kirim nominal deposit terbesar dalam rupiah (contoh: 10000000).",
    "deposit_expire_minutes": (
        "Kirim batas waktu deposit terbuka dalam menit (0 = tanpa batas, "
        "1 - 1440). Deposit tanpa bukti ditutup otomatis. Deposit yang sudah "
        "mengirim bukti tidak disentuh."
    ),
    "deposit_max_open": (
        "Kirim jumlah maksimum deposit terbuka per pengguna (1 - 10). "
        "Pengguna harus menyelesaikan atau membatalkan deposit lama dulu."
    ),
    "deposit_instructions": (
        "Kirim instruksi transfer manual (rekening/QRIS milik owner). Boleh "
        "memakai {code} untuk kode deposit. Kirim - untuk memakai data "
        "Rekening Transfer yang sudah diatur."
    ),
    "force_join_enabled": (
        "Kirim 1 untuk mewajibkan bergabung ke channel sebelum membeli, "
        "atau 0 untuk mematikan syarat ini."
    ),
    "store_channel_id": (
        "Kirim ID atau username Channel Store. Contoh: -1001234567890 "
        "atau @toko_akszyn. Bot harus menjadi admin channel."
    ),
    "store_channel_url": (
        "Kirim tautan Channel Store, contoh https://t.me/toko_akszyn."
    ),
    "testimoni_channel_id": (
        "Kirim ID atau username Channel Testimoni. Contoh: -1009876543210 "
        "atau @testi_akszyn. Bot harus menjadi admin channel."
    ),
    "testimoni_channel_url": (
        "Kirim tautan Channel Testimoni, contoh https://t.me/testi_akszyn."
    ),
}

KIND_LABELS = {
    "bank": "🏦 Bank",
    "qris": "📱 QRIS",
    "ewallet": "💳 E-Wallet",
    "other": "💠 Lainnya",
}

# QRIS statis siap pakai: admin cukup mengunggah gambar QR miliknya sendiri,
# tidak ada data rekening/QR yang ditanam di kode.
QRIS_DEFAULT_LABEL = "QRIS All Payment"
QRIS_DEFAULT_DETAILS = (
    "Scan gambar QRIS di pesan ini dengan aplikasi bank atau e-wallet "
    "(GoPay, OVO, DANA, ShopeePay, BCA mobile, dan lainnya)."
)
QRIS_DEFAULT_INSTRUCTIONS = (
    "1. Buka aplikasi bank/e-wallet, pilih menu Scan QRIS.\n"
    "2. Scan gambar QRIS di atas, lalu masukkan nominal bayar TEPAT seperti "
    "yang tertera (termasuk kode unik bila ada).\n"
    "3. Simpan bukti pembayaran, lalu tekan tombol Kirim Bukti Pembayaran.\n"
    "Pembayaran diverifikasi manual oleh admin."
)


async def create_qris_method(db) -> "tuple[int, bool]":
    """Pastikan ada satu metode QRIS; kembalikan ``(id, baru_dibuat)``."""

    existing = await db.fetchone(
        "SELECT id FROM payment_methods WHERE kind = 'qris' "
        "ORDER BY sort_order, id LIMIT 1"
    )
    if existing:
        return int(existing["id"]), False
    order = int(await db.scalar("SELECT COUNT(*) FROM payment_methods", default=0))
    await db.execute(
        "INSERT INTO payment_methods(kind, label, details, instructions, is_active, "
        "sort_order, created_at) VALUES('qris', ?, ?, ?, 1, ?, ?)",
        (
            QRIS_DEFAULT_LABEL,
            QRIS_DEFAULT_DETAILS,
            QRIS_DEFAULT_INSTRUCTIONS,
            order,
            utc_iso(),
        ),
    )
    method_id = int(
        await db.scalar(
            "SELECT id FROM payment_methods ORDER BY id DESC LIMIT 1", default=0
        )
    )
    return method_id, True

PROVIDER_ADAPTERS = (
    "standard",
    "perfectpanel",
    "pusatpanel",
    "custom",
)


def _detect_adapter(url: str) -> str:
    """Tebak adapter dari host URL agar input provider lebih singkat."""

    host = (urlsplit(url).hostname or "").lower()
    if "pusatpanel" in host:
        return "pusatpanel"
    return "standard"


def get_db(context: ContextTypes.DEFAULT_TYPE) -> Database:
    return context.application.bot_data["db"]


def _dec(value: Any) -> str:
    return format(Decimal(str(value)), "f")


def _valid_url(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme in ("http", "https") and bool(parts.netloc)


async def _reply(update: Update, text: str, kb=None) -> None:
    await update.effective_message.reply_text(
        text,
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def _delete_secret_input(update: Update) -> bool:
    """Hapus pesan admin yang berisi rahasia (mis. API key provider).

    Telegram bisa menolak penghapusan pesan lama atau pesan di chat tertentu,
    jadi kegagalan di sini hanya dicatat dan tidak menggagalkan alur. Nilai
    baliknya menunjukkan apakah pesan benar-benar terhapus.
    """

    message = update.effective_message
    if message is None:
        return False
    try:
        await message.delete()
        return True
    except Exception:  # noqa: BLE001 - izin hapus bergantung pada Telegram
        logger.info("Pesan rahasia tidak dapat dihapus otomatis dari chat.")
        return False


async def _finish_secret_input(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    label: str,
    kb=None,
) -> None:
    """Hapus pesan berisi kunci lalu kirim konfirmasi sebagai pesan baru.

    Balasan dikirim lewat ``send_message`` (bukan reply) karena Telegram
    menolak reply ke pesan yang sudah dihapus.
    """

    chat_id = update.effective_message.chat_id
    removed = await _delete_secret_input(update)
    context.user_data.pop("admin_input", None)
    context.user_data.pop("state", None)
    note = (
        f"✅ {label} disimpan dan pesan berisi rahasia sudah dihapus."
        if removed
        else f"✅ {label} disimpan, tetapi pesan berisi rahasia gagal dihapus "
        "otomatis. Hapus pesan itu manual sekarang."
    )
    await context.bot.send_message(
        chat_id,
        note,
        parse_mode=ParseMode.HTML,
        reply_markup=kb or admin_kb.back_admin(),
    )
    await _saved_animation(update, context)


async def _saved_animation(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Animasi sukses setelah admin menyimpan sesuatu (tidak wajib berhasil)."""

    try:
        settings = await get_db(context).get_settings()
        await animations_service.success(
            context.bot,
            int(update.effective_user.id) if update.effective_user else None,
            settings,
        )
    except Exception:  # noqa: BLE001 - animasi tidak boleh menggagalkan simpan
        logger.debug("Animasi simpan admin gagal.", exc_info=True)


# -------------------------------------------------------------------- masuk
async def admin_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update.effective_user.id):
        await update.effective_message.reply_text(
            "⛔ Perintah ini hanya untuk admin."
        )
        return
    context.user_data.pop("admin_input", None)
    context.user_data.pop("state", None)
    await _show_dashboard(update, context, query=False)


# ---------------------------------------------------------------- dashboard
async def _dashboard_data(db: Database) -> "dict[str, Any]":
    month_start = utc_iso(
        datetime.now(LOCAL_TZ).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    )
    active_statuses = "('completed','partial','canceled','failed','payment_expired')"
    data = {
        "users": int(await db.scalar("SELECT COUNT(*) FROM users", default=0)),
        "orders": int(await db.scalar("SELECT COUNT(*) FROM orders", default=0)),
        "pending_verify": int(
            await db.scalar(
                "SELECT COUNT(*) FROM orders WHERE payment_status = 'awaiting_verification'",
                default=0,
            )
        ),
        "active": int(
            await db.scalar(
                f"SELECT COUNT(*) FROM orders WHERE payment_status = 'paid' "
                f"AND order_status NOT IN {active_statuses}",
                default=0,
            )
        ),
        "completed": int(
            await db.scalar(
                "SELECT COUNT(*) FROM orders WHERE order_status = 'completed'", default=0
            )
        ),
        "revenue": int(
            await db.scalar(
                "SELECT COALESCE(SUM(total_price), 0) FROM orders "
                "WHERE payment_status = 'paid' AND paid_at >= ?",
                (month_start,),
                default=0,
            )
        ),
        "cost": int(
            await db.scalar(
                "SELECT COALESCE(SUM(provider_cost), 0) FROM orders "
                "WHERE payment_status = 'paid' AND paid_at >= ?",
                (month_start,),
                default=0,
            )
        ),
        "providers": int(
            await db.scalar(
                "SELECT COUNT(*) FROM providers WHERE is_active = 1", default=0
            )
        ),
        "methods": int(
            await db.scalar(
                "SELECT COUNT(*) FROM payment_methods WHERE is_active = 1", default=0
            )
        ),
    }
    data["profit"] = data["revenue"] - data["cost"]
    services = await catalog.service_stats(db)
    data["services_total"] = services["total"]
    data["services_active"] = services["active"]
    data["categories"] = services["categories"]
    return data


async def _show_dashboard(
    update: Update, context: ContextTypes.DEFAULT_TYPE, query: bool = True
) -> None:
    db = get_db(context)
    data = await _dashboard_data(db)
    settings = await db.get_settings()
    warnings: "list[str]" = []
    if not data["providers"]:
        warnings.append("⚠️ Belum ada API SMM aktif — buka 🔌 API SMM.")
    if not data["methods"]:
        warnings.append("⚠️ Belum ada metode pembayaran aktif — buka 💳 Metode Pembayaran.")
    if not data["services_active"]:
        warnings.append("ℹ️ Belum ada layanan aktif — lakukan sinkronisasi layanan.")

    text = (
        f"📊 <b>Dashboard {esc(settings.get('bot_name'))}</b>\n\n"
        f"👥 Pengguna: <b>{data['users']}</b>\n"
        f"🧾 Total Pesanan: <b>{data['orders']}</b>\n"
        f"💳 Menunggu Verifikasi: <b>{data['pending_verify']}</b>\n"
        f"⏳ Sedang Diproses: <b>{data['active']}</b>\n"
        f"✅ Selesai: <b>{data['completed']}</b>\n\n"
        f"💰 Pendapatan Bulan Ini: <b>{format_rupiah(data['revenue'])}</b>\n"
        f"📈 Keuntungan Bulan Ini: <b>{format_rupiah(data['profit'])}</b>\n\n"
        f"🛍️ Layanan Aktif: <b>{data['services_active']}</b>"
        f" (total {data['services_total']})\n"
        f"📂 Kategori: <b>{data['categories']}</b>\n"
        f"🔌 API SMM Aktif: <b>{data['providers']}</b>\n"
        f"💳 Metode Pembayaran: <b>{data['methods']}</b>\n"
    )
    if warnings:
        text += "\n" + "\n".join(warnings)

    uid = int(update.effective_user.id) if update.effective_user else 0
    show_userbot = is_owner(uid)
    active = False
    if show_userbot:
        try:
            active = (await userbot_service.status(db))["status"] == userbot_service.STATUS_ACTIVE
        except Exception:  # noqa: BLE001 - dashboard tetap tampil
            logger.debug("Status userbot gagal dibaca.", exc_info=True)
    kb = admin_kb.admin_home(show_userbot, active)
    if query and update.callback_query:
        await helpers.render(update.callback_query, text, kb)
    else:
        await _reply(update, text, kb)


# ------------------------------------------------------------------ laporan
async def _report_data(db: Database, days: int) -> "dict[str, Any]":
    where = "payment_status = 'paid'"
    created_where = "1 = 1"
    params: "list[Any]" = []
    created_params: "list[Any]" = []
    if days > 0:
        start = utc_iso(datetime.now(LOCAL_TZ) - timedelta(days=days))
        where += " AND paid_at >= ?"
        created_where += " AND created_at >= ?"
        params.append(start)
        created_params.append(start)

    summary = await db.fetchone(
        f"SELECT COUNT(*) AS orders, COALESCE(SUM(total_price), 0) AS revenue, "
        f"COALESCE(SUM(provider_cost), 0) AS cost FROM orders WHERE {where}",
        tuple(params),
    )
    all_orders = int(
        await db.scalar(
            f"SELECT COUNT(*) FROM orders WHERE {created_where}",
            tuple(created_params),
            default=0,
        )
    )
    new_users = int(
        await db.scalar(
            f"SELECT COUNT(*) FROM users WHERE {created_where}",
            tuple(created_params),
            default=0,
        )
    )
    statuses = await db.fetchall(
        f"SELECT order_status, COUNT(*) AS c FROM orders WHERE {created_where} "
        f"GROUP BY order_status ORDER BY c DESC",
        tuple(created_params),
    )
    top = await db.fetchall(
        f"SELECT service_name, COUNT(*) AS c, COALESCE(SUM(total_price),0) AS revenue "
        f"FROM orders WHERE {where} GROUP BY service_name ORDER BY c DESC LIMIT 5",
        tuple(params),
    )
    revenue = int(summary["revenue"] or 0) if summary else 0
    cost = int(summary["cost"] or 0) if summary else 0
    orders_paid = int(summary["orders"] or 0) if summary else 0
    return {
        "orders": orders_paid,
        "revenue": revenue,
        "cost": cost,
        "profit": revenue - cost,
        "average": int(revenue / orders_paid) if orders_paid else 0,
        "all_orders": all_orders,
        "new_users": new_users,
        "statuses": statuses,
        "top": top,
    }


async def _show_report(
    update: Update, context: ContextTypes.DEFAULT_TYPE, days: int
) -> None:
    db = get_db(context)
    data = await _report_data(db, days)
    period = {0: "Semua Waktu", 1: "Hari Ini", 7: "7 Hari Terakhir", 30: "30 Hari Terakhir"}.get(
        days, f"{days} Hari Terakhir"
    )
    lines = [
        f"📑 <b>Laporan Transaksi — {period}</b>",
        "",
        f"🧾 Pesanan dibuat: <b>{data['all_orders']}</b>",
        f"✅ Pesanan terbayar: <b>{data['orders']}</b>",
        f"👥 Pengguna baru: <b>{data['new_users']}</b>",
        "",
        f"💰 Total pendapatan: <b>{format_rupiah(data['revenue'])}</b>",
        f"🧮 Modal: {format_rupiah(data['cost'])}",
        f"📈 Keuntungan bersih: <b>{format_rupiah(data['profit'])}</b>",
        f"📊 Rata-rata transaksi: {format_rupiah(data['average'])}",
    ]
    if data["top"]:
        lines.append("")
        lines.append("🏆 <b>Layanan Terlaris</b>")
        for index, row in enumerate(data["top"], start=1):
            lines.append(
                f"{index}. {esc(row['service_name'])[:48]} — {int(row['c'])}x "
                f"({format_rupiah(row['revenue'])})"
            )
    if data["statuses"]:
        lines.append("")
        lines.append("📌 <b>Rincian Status Pesanan</b>")
        for row in data["statuses"][:10]:
            lines.append(
                f"• {order_service.order_label(row['order_status'])}: {int(row['c'])}"
            )
    await helpers.render(update.callback_query, "\n".join(lines), admin_kb.stats_menu())


# ------------------------------------------------------------------ pesanan
async def _show_orders(
    update: Update, context: ContextTypes.DEFAULT_TYPE, filter_key: str, page: int
) -> None:
    db = get_db(context)
    condition, params = ORDER_FILTERS.get(filter_key, ORDER_FILTERS["all"])
    total = int(
        await db.scalar(
            f"SELECT COUNT(*) FROM orders WHERE {condition}", tuple(params), default=0
        )
    )
    pages = max(1, math.ceil(total / PER_PAGE)) if total else 1
    page = max(0, min(page, pages - 1))
    rows = await db.fetchall(
        f"SELECT * FROM orders WHERE {condition} ORDER BY created_at DESC LIMIT ? OFFSET ?",
        tuple(params) + (PER_PAGE, page * PER_PAGE),
    )
    label = {
        "all": "Semua",
        "verify": "Menunggu Verifikasi",
        "active": "Sedang Diproses",
        "done": "Selesai",
    }.get(filter_key, filter_key)

    if not rows:
        text = f"🧾 <b>Daftar Pesanan — {label}</b>\n\nTidak ada pesanan pada filter ini."
    else:
        lines = [f"🧾 <b>Daftar Pesanan — {label}</b>", f"Total: {total}", ""]
        for row in rows:
            lines.append(
                f"• <code>{esc(row['invoice'])}</code> — {format_rupiah(row['total_price'])}\n"
                f"  {esc(row['service_name'])[:46]}\n"
                f"  {order_service.payment_label(row['payment_status'])} / "
                f"{order_service.order_label(row['order_status'])}"
            )
        text = "\n".join(lines)

    list_rows = [
        {
            "id": row["id"],
            "invoice": row["invoice"],
            "headline": f"{format_rupiah(row['total_price'])} • "
            f"{order_service.payment_label(row['payment_status'])[:18]}",
        }
        for row in rows
    ]
    await helpers.render(
        update.callback_query,
        text,
        admin_kb.admin_orders_list(list_rows, filter_key, page, pages),
    )


async def _show_order(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order_id: int,
    note: str = "",
    query: bool = True,
) -> None:
    db = get_db(context)
    order = await db.fetchone(
        "SELECT o.*, u.full_name AS user_name, u.username AS user_username, "
        "p.name AS provider_name FROM orders o "
        "LEFT JOIN users u ON u.id = o.user_id "
        "LEFT JOIN providers p ON p.id = o.provider_id WHERE o.id = ?",
        (order_id,),
    )
    if not order:
        if query and update.callback_query:
            await helpers.render(
                update.callback_query, "Pesanan tidak ditemukan.", admin_kb.back_admin()
            )
        else:
            await _reply(update, "Pesanan tidak ditemukan.", admin_kb.back_admin())
        return

    payments = await db.fetchall(
        "SELECT * FROM payments WHERE order_id = ? ORDER BY id DESC", (order_id,)
    )
    checks = await order_service.precheck_proofs(db, [order_id])
    profit = pricing.profit(order["total_price"], order["provider_cost"])
    lines = [
        "🧾 <b>Detail Pesanan (Admin)</b>",
        "",
        f"Invoice: <code>{esc(order['invoice'])}</code>",
        f"Pelanggan: {esc(order.get('user_name') or '-')} "
        f"(@{esc(order.get('user_username') or '-')}) — <code>{order['user_telegram_id']}</code>",
        f"Layanan: {esc(order['service_name'])}",
        f"ID Layanan: <code>{esc(order['provider_service_id'])}</code>",
        f"Sumber: {esc(order.get('provider_name') or '-')}",
        f"Target: {esc(order['target'])}",
        f"Jumlah: {int(order['quantity']):,}".replace(",", ".")
        + f"\nHarga Jual / 1K: {format_price(order['unit_price'])}",
        f"Total: <b>{format_rupiah(order['total_price'])}</b>",
        f"Modal: {format_rupiah(order['provider_cost'])}",
        f"Keuntungan: <b>{format_rupiah(profit)}</b>",
        "",
        f"Status Pembayaran: <b>{order_service.payment_label(order['payment_status'])}</b>",
        f"Status Pesanan: <b>{order_service.order_label(order['order_status'])}</b>",
        f"Dibuat: {fmt_dt(order['created_at'])}",
        f"Batas Bayar: {fmt_dt(order.get('payment_deadline'))}",
    ]
    if order.get("paid_at"):
        lines.append(f"Dibayar: {fmt_dt(order['paid_at'])}")
    if order.get("provider_order_id"):
        lines.append(f"ID Pesanan: <code>{esc(order['provider_order_id'])}</code>")
    if order.get("submitted_at"):
        lines.append(f"Dikirim: {fmt_dt(order['submitted_at'])}")
    if order.get("provider_message"):
        lines.append(f"Pesan Sistem: {helpers.clip_html(order['provider_message'], 200)}")
    if order.get("admin_note"):
        lines.append(f"Catatan Admin: {helpers.clip_html(order['admin_note'], 200)}")
    if payments:
        latest = payments[0]
        lines.append("")
        lines.append(f"💳 Riwayat bukti: <b>{len(payments)}</b> pengiriman")
        for payment in reversed(payments):
            lines.append(
                f"  • ke-{int(payment.get('attempt') or 1)} "
                f"{fmt_dt(payment.get('submitted_at'))} "
                f"{esc(payment.get('status') or '-')}"
            )
        lines.append(
            f"💳 Bukti terakhir: {esc(latest.get('method_label') or '-')} • "
            f"{fmt_dt(latest.get('submitted_at'))} • {esc(latest.get('status'))}"
        )
        lines.append(
            f"👤 Pengirim bukti: <code>{esc(latest.get('sender_id') or latest.get('proof_chat_id') or '-')}</code> • "
            f"Nominal tercatat: {format_rupiah(latest.get('amount'))}"
        )
        lines.extend(order_service.precheck_lines(checks.get(order_id)))

    status_rows = await history_service.recent(db, "smm", order_id, 6)
    if status_rows:
        lines.append("")
        lines.append("🕘 Riwayat status:")
        for row in status_rows:
            lines.append(
                f"  • {fmt_dt(row.get('created_at'))} "
                f"{esc(row.get('old_payment') or '-')} → "
                f"{esc(row.get('new_payment') or '-')}"
            )

    if note:
        lines.insert(0, esc(note) + "\n")

    has_proof = any(payment.get("proof_file_id") for payment in payments)
    paid_by_balance = await order_service.paid_with_balance(db, order_id)
    # Tampilkan bukti transfer terbaru (jika ada) di chat admin.
    if has_proof:
        latest = payments[0]
        chat_id = latest.get("proof_chat_id")
        message_id = latest.get("proof_message_id")
        lines.append(
            "🖼️ Bukti foto tersedia — tekan <b>Lihat Bukti Pembayaran</b> "
            "untuk membuka ukuran penuh."
        )
        if chat_id and message_id:
            try:
                await context.bot.copy_message(
                    chat_id=update.effective_chat.id,
                    from_chat_id=int(chat_id),
                    message_id=int(message_id),
                )
            except Exception:  # noqa: BLE001 - bukti lama bisa tak tersedia
                logger.info("Bukti pembayaran %s tidak dapat disalin.", order_id)

    if query and update.callback_query:
        await helpers.render(
            update.callback_query,
            "\n".join(lines),
            admin_kb.order_actions(order, has_proof, paid_by_balance),
        )
    else:
        await _reply(
            update,
            "\n".join(lines),
            admin_kb.order_actions(order, has_proof, paid_by_balance),
        )


async def _pending_payments(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = get_db(context)
    rows = await db.fetchall(
        "SELECT * FROM orders WHERE payment_status = 'awaiting_verification' "
        "ORDER BY updated_at ASC LIMIT 20"
    )
    if not rows:
        text = "💳 <b>Verifikasi Pembayaran</b>\n\n✅ Tidak ada pembayaran yang menunggu verifikasi."
    else:
        checks = await order_service.precheck_proofs(
            db, [int(row["id"]) for row in rows]
        )
        lines = [
            "💳 <b>Verifikasi Pembayaran</b>",
            f"Menunggu: <b>{len(rows)}</b>",
            "",
        ]
        for row in rows:
            amount = row.get("pay_amount") or row["total_price"]
            lines.append(
                f"• <code>{esc(row['invoice'])}</code> — {format_rupiah(amount)}\n"
                f"  {esc(row['service_name'])[:44]}\n"
                f"  Dikirim: {fmt_dt(row['updated_at'])}"
            )
            badge = order_service.precheck_badge(checks.get(int(row["id"])))
            if badge:
                lines.append(f"  {badge}")
        text = "\n".join(lines)
    data = [
        {
            "id": row["id"],
            "invoice": row["invoice"],
            "total_text": format_rupiah(row.get("pay_amount") or row["total_price"]),
        }
        for row in rows
    ]
    await helpers.render(
        update.callback_query, text, admin_kb.pending_payments_list(data)
    )


# ----------------------------------------------------------------- layanan
async def _show_services(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    page: int,
    mode: str = "all",
) -> None:
    db = get_db(context)
    query_text = str(context.user_data.get("admin_svc_query") or "") if mode == "search" else ""
    where = ""
    params: "tuple[Any, ...]" = ()
    if query_text:
        where = " WHERE s.name LIKE ? OR s.provider_service_id LIKE ?"
        params = (f"%{query_text}%", f"%{query_text}%")

    total = int(
        await db.scalar(f"SELECT COUNT(*) FROM services s{where}", params, default=0)
    )
    pages = max(1, math.ceil(total / PER_PAGE)) if total else 1
    page = max(0, min(page, pages - 1))
    rows = await db.fetchall(
        "SELECT s.*, c.name AS category_name FROM services s "
        "LEFT JOIN categories c ON c.id = s.category_id"
        + where
        + " ORDER BY s.id DESC LIMIT ? OFFSET ?",
        params + (PER_PAGE, page * PER_PAGE),
    )

    header = "🔍 Hasil Pencarian Layanan" if query_text else "🛍️ Kelola Layanan"
    if not rows:
        text = f"{header}\n\nTidak ada layanan ditemukan."
    else:
        lines = [f"<b>{header}</b>", f"Total: {total} layanan", ""]
        for row in rows:
            icon = "🟢" if row["is_active"] else "🔴"
            lines.append(
                f"{icon} <b>{esc(row['name'])[:48]}</b>\n"
                f"   ID: <code>{esc(row['provider_service_id'])}</code> • "
                f"Kategori: {esc(row['category_name'] or '-')}"
            )
        text = "\n".join(lines)
    if update.callback_query:
        await helpers.render(
            update.callback_query,
            text,
            admin_kb.services_list(rows, page, pages, mode),
        )
    else:
        await _reply(update, text, admin_kb.services_list(rows, page, pages, mode))


async def _show_service(
    update: Update, context: ContextTypes.DEFAULT_TYPE, service_id: int
) -> None:
    db = get_db(context)
    service = await db.fetchone(
        "SELECT s.*, c.name AS category_name, "
        "c.markup_percent AS category_markup_percent, "
        "c.markup_fixed AS category_markup_fixed "
        "FROM services s LEFT JOIN categories c ON c.id = s.category_id WHERE s.id = ?",
        (service_id,),
    )
    if not service:
        await helpers.render(
            update.callback_query, "Layanan tidak ditemukan.", admin_kb.back_admin("adm:svc:0:all")
        )
        return
    settings = await db.get_settings()
    unit = pricing.service_unit_price(service, settings)
    percent, fixed = pricing.effective_markup(service, settings)
    text = (
        "🛍️ <b>Detail Layanan</b>\n\n"
        f"Nama: <b>{esc(service['name'])}</b>\n"
        f"ID Layanan: <code>{esc(service['provider_service_id'])}</code>\n"
        f"Kategori: {esc(service.get('category_name') or '-')}\n"
        f"ID API SMM: {service['provider_id']}\n"
        f"Tipe: {esc(service.get('type') or '-')}\n"
        f"Harga Modal / 1K: {format_price(service['provider_rate'])}\n"
        f"Harga Jual / 1K: <b>{format_price(unit)}</b>\n"
        f"Markup Aktif: {percent}% + {format_rupiah(fixed)}\n"
        f"Markup Layanan: {service.get('markup_percent') or '-'}% / "
        f"{format_rupiah(service.get('markup_fixed') or 0)}\n"
        f"Harga Manual: {format_price(service['manual_price']) if service.get('manual_price') else '-'}\n"
        f"Min / Max: {int(service['min_order']):,}".replace(",", ".")
        + f" / {int(service['max_order']):,}".replace(",", ".")
        + f"\nEstimasi: {esc(service.get('avg_time') or '-')}\n"
        f"Status: <b>{'Aktif' if service['is_active'] else 'Nonaktif'}</b>\n"
        f"Update Terakhir: {fmt_dt(service['updated_at'])}"
    )
    await helpers.render(update.callback_query, text, admin_kb.service_actions(service))


async def _toggle_service(
    update: Update, context: ContextTypes.DEFAULT_TYPE, service_id: int
) -> None:
    db = get_db(context)
    service = await db.fetchone("SELECT * FROM services WHERE id = ?", (service_id,))
    if not service:
        await helpers.render(
            update.callback_query, "Layanan tidak ditemukan.", admin_kb.back_admin("adm:svc:0:all")
        )
        return
    new_state = 0 if service["is_active"] else 1
    await db.execute(
        "UPDATE services SET is_active = ? WHERE id = ?", (new_state, service_id)
    )
    await db.audit(
        update.effective_user.id,
        "service_toggle",
        f"{service_id} -> {new_state}",
    )
    await _show_service(update, context, service_id)


# ---------------------------------------------------------------- kategori
async def _show_categories(
    update: Update, context: ContextTypes.DEFAULT_TYPE, page: int = 0
) -> None:
    db = get_db(context)
    rows = await db.fetchall(
        "SELECT c.*, (SELECT COUNT(*) FROM services s WHERE s.category_id = c.id) AS total "
        "FROM categories c ORDER BY c.sort_order ASC, c.name COLLATE NOCASE ASC"
    )
    if not rows:
        text = "📂 <b>Kelola Kategori</b>\n\nBelum ada kategori. Sinkronkan layanan terlebih dahulu."
        await helpers.render(update.callback_query, text, admin_kb.back_admin("adm:prov"))
        return
    pages = max(1, math.ceil(len(rows) / PER_PAGE))
    page = max(0, min(page, pages - 1))
    page_rows = rows[page * PER_PAGE : (page + 1) * PER_PAGE]
    lines = [
        "📂 <b>Kelola Kategori</b>",
        f"Total: {len(rows)} kategori",
        "",
        "Pilih kategori untuk mengatur markup khusus kategori.",
    ]
    await helpers.render(
        update.callback_query, "\n".join(lines), admin_kb.categories_list(page_rows, page, pages)
    )


async def _show_category(
    update: Update, context: ContextTypes.DEFAULT_TYPE, category_id: int
) -> None:
    db = get_db(context)
    category = await db.fetchone(
        "SELECT c.*, p.name AS provider_name, "
        "(SELECT COUNT(*) FROM services s WHERE s.category_id = c.id) AS total, "
        "(SELECT COUNT(*) FROM services s WHERE s.category_id = c.id AND s.is_active = 1) AS active "
        "FROM categories c LEFT JOIN providers p ON p.id = c.provider_id WHERE c.id = ?",
        (category_id,),
    )
    if not category:
        await helpers.render(
            update.callback_query, "Kategori tidak ditemukan.", admin_kb.back_admin("adm:cats:0")
        )
        return
    text = (
        "📂 <b>Detail Kategori</b>\n\n"
        f"Nama: <b>{esc(category['name'])}</b>\n"
        f"Sumber: {esc(category.get('provider_name') or '-')}\n"
        f"Jumlah Layanan: {int(category['total'])} "
        f"(aktif {int(category['active'])})\n"
        f"Markup Persen: {category.get('markup_percent') or '— global —'}\n"
        f"Markup Nominal: "
        f"{format_rupiah(category['markup_fixed']) if category.get('markup_fixed') else '— global —'}\n"
        f"Status: <b>{'Aktif' if category['is_active'] else 'Nonaktif'}</b>"
    )
    await helpers.render(
        update.callback_query, text, admin_kb.category_actions(category)
    )


async def _toggle_category(
    update: Update, context: ContextTypes.DEFAULT_TYPE, category_id: int
) -> None:
    db = get_db(context)
    category = await db.fetchone(
        "SELECT * FROM categories WHERE id = ?", (category_id,)
    )
    if not category:
        await helpers.render(
            update.callback_query, "Kategori tidak ditemukan.", admin_kb.back_admin("adm:cats:0")
        )
        return
    new_state = 0 if category["is_active"] else 1
    await db.execute(
        "UPDATE categories SET is_active = ? WHERE id = ?", (new_state, category_id)
    )
    await db.audit(
        update.effective_user.id, "category_toggle", f"{category_id} -> {new_state}"
    )
    await _show_category(update, context, category_id)


# ------------------------------------------------------------------- harga
async def _show_pricing(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = get_db(context)
    settings = await db.get_settings()
    overrides = await db.scalar(
        "SELECT COUNT(*) FROM services WHERE manual_price IS NOT NULL "
        "OR markup_percent IS NOT NULL OR markup_fixed IS NOT NULL",
        default=0,
    )
    category_overrides = await db.scalar(
        "SELECT COUNT(*) FROM categories WHERE markup_percent IS NOT NULL "
        "OR markup_fixed IS NOT NULL",
        default=0,
    )
    text = (
        "🏷️ <b>Harga &amp; Markup</b>\n\n"
        f"Markup global persen: <b>{settings.get('markup_percent')}%</b>\n"
        f"Markup global nominal: <b>{format_rupiah(settings.get('markup_fixed') or 0)}</b>\n\n"
        f"Kategori dengan markup khusus: <b>{category_overrides}</b>\n"
        f"Layanan dengan markup/harga khusus: <b>{overrides}</b>\n\n"
        "Urutan prioritas markup:\n"
        "1. Harga manual layanan\n"
        "2. Markup layanan\n"
        "3. Markup kategori\n"
        "4. Markup global\n\n"
        "Rumus: harga jual = harga modal × (1 + persen/100) + nominal.\n"
        "Total pesanan = harga jual ÷ 1000 × jumlah (dibulatkan ke atas)."
    )
    await helpers.render(update.callback_query, text, admin_kb.pricing_menu())


# ----------------------------------------------------------------- provider
async def _show_providers(
    update: Update, context: ContextTypes.DEFAULT_TYPE, page: int = 0
) -> None:
    db = get_db(context)
    rows = await db.fetchall("SELECT * FROM providers ORDER BY id ASC")
    if not rows:
        text = (
            "🔌 <b>API SMM</b>\n\n"
            "Belum ada API SMM. Tekan ➕ Tambah API SMM untuk menambahkan sumber layanan."
        )
        await helpers.render(update.callback_query, text, admin_kb.providers_list([], 0, 1))
        return
    pages = max(1, math.ceil(len(rows) / PER_PAGE))
    page = max(0, min(page, pages - 1))
    page_rows = rows[page * PER_PAGE : (page + 1) * PER_PAGE]
    lines = ["🔌 <b>API SMM</b>", f"Total: {len(rows)} sumber", ""]
    for row in rows:
        lines.append(
            f"{'🟢' if row['is_active'] else '🔴'} {esc(row['name'])}"
            + (" ⭐" if row["is_default"] else "")
        )
    lines.append("")
    lines.append("Pilih API SMM untuk tes koneksi, sinkron layanan, atau ubah konfigurasi.")
    await helpers.render(
        update.callback_query, "\n".join(lines), admin_kb.providers_list(page_rows, page, pages)
    )


async def _show_provider(
    update: Update, context: ContextTypes.DEFAULT_TYPE, provider_id: int
) -> None:
    db = get_db(context)
    provider = await db.fetchone("SELECT * FROM providers WHERE id = ?", (provider_id,))
    if not provider:
        await helpers.render(
            update.callback_query, "API SMM tidak ditemukan.", admin_kb.back_admin("adm:prov")
        )
        return
    service_count = await db.scalar(
        "SELECT COUNT(*) FROM services WHERE provider_id = ?", (provider_id,), default=0
    )
    text = (
        "🔌 <b>Detail API SMM</b>\n\n"
        f"Nama: <b>{esc(provider['name'])}</b>\n"
        f"Adapter: {esc(provider['adapter'])}\n"
        f"API URL: <code>{esc(provider['api_url'])}</code>\n"
        f"API Key: <code>{esc(mask_key(provider['api_key']))}</code>\n"
        f"Secret Key: <code>{esc(mask_key(provider.get('api_secret')) if provider.get('api_secret') else '-')}</code>\n"
        f"Status: <b>{'Aktif' if provider['is_active'] else 'Nonaktif'}</b>\n"
        f"Default: {'Ya ⭐' if provider['is_default'] else 'Tidak'}\n"
        f"Saldo: {format_rupiah(provider['balance']) if provider.get('balance') else '-'}\n"
        f"Cek Saldo Terakhir: {fmt_dt(provider.get('last_checked'))}\n"
        f"Jumlah Layanan: {int(service_count)}\n\n"
        f"Extra Config:\n<pre>{esc(helpers.clip(provider.get('extra_config') or '{}', 700))}</pre>"
    )
    await helpers.render(update.callback_query, text, admin_kb.provider_actions(provider))


async def _test_provider(
    update: Update, context: ContextTypes.DEFAULT_TYPE, provider_id: int
) -> None:
    db = get_db(context)
    provider = await db.fetchone("SELECT * FROM providers WHERE id = ?", (provider_id,))
    if not provider:
        await helpers.render(
            update.callback_query, "API SMM tidak ditemukan.", admin_kb.back_admin("adm:prov")
        )
        return
    adapter = get_adapter(provider)
    try:
        report = await adapter.test_connection()
    except ProviderError as exc:
        report = {"ok": False, "balance_error": str(exc)}

    lines = ["🧪 <b>Hasil Tes Koneksi</b>", f"Nama: {esc(provider['name'])}", ""]
    if report.get("services") is not None:
        lines.append(f"✅ Layanan terbaca: {report['services']}")
    if report.get("services_error"):
        lines.append(f"❌ Layanan: {esc(report['services_error'])}")
    if report.get("balance") is not None:
        lines.append(f"✅ Saldo: {format_rupiah(report['balance'])} {esc(report.get('currency') or '')}")
    if report.get("balance_error"):
        lines.append(f"ℹ️ Saldo: {esc(report['balance_error'])}")
    lines.append("")
    lines.append(
        "Kesimpulan: "
        + ("<b>Koneksi berhasil</b>." if report.get("ok") else "<b>Koneksi gagal</b>.")
    )
    if report.get("ok"):
        await db.execute(
            "UPDATE providers SET last_checked = ? WHERE id = ?", (utc_iso(), provider_id)
        )
    await helpers.render(
        update.callback_query,
        "\n".join(lines),
        admin_kb.back_admin(f"adm:prov:d:{provider_id}", "⬅️ Detail API SMM"),
    )


async def _sync_provider(
    update: Update, context: ContextTypes.DEFAULT_TYPE, provider_id: int
) -> None:
    db = get_db(context)
    try:
        result = await catalog.sync_provider_services(db, provider_id)
    except ProviderError as exc:
        await helpers.render(
            update.callback_query,
            f"❌ Sinkronisasi gagal: {esc(exc)}",
            admin_kb.back_admin(f"adm:prov:d:{provider_id}", "⬅️ Detail API SMM"),
        )
        return
    await db.audit(
        update.effective_user.id, "provider_sync", f"{provider_id} -> {result}"
    )
    text = (
        "✅ <b>Sinkronisasi Berhasil</b>\n\n"
        f"Kategori: {result['categories']}\n"
        f"Layanan baru: {result['created']}\n"
        f"Layanan diperbarui: {result['updated']}\n"
        f"Layanan dinonaktifkan (tidak ada di API): {result['deactivated']}\n"
        f"Total layanan API: {result['total']}"
    )
    await helpers.render(
        update.callback_query,
        text,
        admin_kb.back_admin(f"adm:prov:d:{provider_id}", "⬅️ Detail API SMM"),
    )


async def _provider_balance(
    update: Update, context: ContextTypes.DEFAULT_TYPE, provider_id: int
) -> None:
    db = get_db(context)
    provider = await db.fetchone("SELECT * FROM providers WHERE id = ?", (provider_id,))
    if not provider:
        await helpers.render(
            update.callback_query, "API SMM tidak ditemukan.", admin_kb.back_admin("adm:prov")
        )
        return
    adapter = get_adapter(provider)
    try:
        info = await adapter.balance()
    except ProviderError as exc:
        await helpers.render(
            update.callback_query,
            f"❌ Gagal mengambil saldo: {esc(exc)}",
            admin_kb.back_admin(f"adm:prov:d:{provider_id}", "⬅️ Detail API SMM"),
        )
        return
    await db.execute(
        "UPDATE providers SET balance = ?, currency = ?, last_checked = ? WHERE id = ?",
        (info["balance"], info.get("currency") or "IDR", utc_iso(), provider_id),
    )
    await helpers.render(
        update.callback_query,
        f"💰 <b>Saldo API SMM</b>\n\n"
        f"Nama: {esc(provider['name'])}\n"
        f"Saldo: <b>{format_rupiah(info['balance'])}</b> {esc(info.get('currency') or '')}",
        admin_kb.back_admin(f"adm:prov:d:{provider_id}", "⬅️ Detail API SMM"),
    )


async def _show_proof_history(
    update: Update, context: ContextTypes.DEFAULT_TYPE, order_id: int
) -> None:
    """Tampilkan seluruh riwayat bukti pembayaran satu pesanan SMM."""

    db = get_db(context)
    order = await db.fetchone("SELECT * FROM orders WHERE id = ?", (order_id,))
    rows = await history_service.proofs(db, "smm", order_id)
    back = admin_kb.back_admin(f"adm:order:{order_id}", "⬅️ Detail Pesanan")
    if not rows:
        await helpers.render(
            update.callback_query,
            "🖼️ <b>Riwayat Bukti</b>\n\nBelum ada bukti pembayaran untuk pesanan ini.",
            back,
        )
        return

    lines = [
        "🖼️ <b>Riwayat Bukti Pembayaran</b>",
        "",
        f"Invoice: <code>{esc((order or {}).get('invoice') or '-')}</code>",
        f"Jumlah pengiriman: <b>{len(rows)}</b>",
        "",
    ]
    for row in rows:
        lines.append(
            f"Bukti ke-{int(row.get('attempt') or 1)} • "
            f"{fmt_dt(row.get('submitted_at'))} • "
            f"{esc(row.get('status') or '-')} • "
            f"{format_rupiah(row.get('amount'))} • "
            f"{esc(row.get('method_label') or '-')}"
        )
    lines.append("")
    lines.append("Setiap foto dikirim terpisah di bawah ini.")
    await helpers.render(update.callback_query, "\n".join(lines), back)

    for row in rows:
        caption = (
            f"Bukti ke-{int(row.get('attempt') or 1)} • "
            f"{esc(row.get('status') or '-')}\n"
            f"Metode: {esc(row.get('method_label') or '-')}\n"
            f"Nominal: {format_rupiah(row.get('amount'))}\n"
            f"Dikirim: {fmt_dt(row.get('submitted_at'))}"
        )
        if not row.get("proof_file_id"):
            await notify.send(
                context.bot,
                update.effective_chat.id,
                f"📝 <b>Bukti tanpa foto</b>\n\n{caption}",
                None,
            )
            continue
        try:
            await context.bot.send_photo(
                chat_id=update.effective_chat.id,
                photo=str(row["proof_file_id"]),
                caption=helpers.clip_html_text(caption, 1000),
                parse_mode=ParseMode.HTML,
            )
        except Exception:  # noqa: BLE001 - file lama bisa tidak tersedia
            logger.info("Bukti %s/%s tidak dapat dikirim.", order_id, row.get("id"))


# -------------------------------------------------------- metode pembayaran
async def _add_qris_method(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Tombol 📱 Tambah QRIS: buat metodenya lalu langsung minta gambar QR."""

    db = get_db(context)
    method_id, created = await create_qris_method(db)
    if not created:
        await helpers.render(
            update.callback_query,
            "📱 <b>QRIS sudah terdaftar</b>\n\n"
            "Metode QRIS sudah ada. Unggah atau ganti gambar QR-nya lewat detail "
            "metode agar pembeli bisa scan.",
            admin_kb.back_admin(f"adm:pm:d:{method_id}", "⬅️ Detail QRIS"),
        )
        return
    await db.audit(
        update.effective_user.id, "payment_method_added", f"qris:{method_id}"
    )
    context.user_data["admin_input"] = {"kind": "pm_image", "id": method_id}
    context.user_data["state"] = "admin_input"
    await helpers.render(
        update.callback_query,
        "📱 <b>QRIS ditambahkan</b>\n\n"
        "Sekarang kirim FOTO/gambar QRIS statis toko (screenshot QR dari aplikasi "
        "bank/e-wallet). Gambar ini yang tampil ke pembeli.\n\n"
        "Bisa juga diunggah nanti lewat detail metode → 🖼️ Ganti Gambar QRIS.",
        admin_kb.back_admin(f"adm:pm:d:{method_id}", "⬅️ Detail Metode"),
    )


async def _show_tokoshopp(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Pengaturan gateway TOKOSHOPP (API key, status, base URL)."""

    db = get_db(context)
    settings = await db.get_settings()
    key = tokoshopp_service.api_key(settings)
    updated = settings.get("tokoshopp_api_key_updated_at") or ""
    checked = settings.get("tokoshopp_checked_at") or ""
    status = str(settings.get("tokoshopp_status") or "").strip()
    label = {
        "connected": "Terhubung 🟢",
        "error": "Gagal 🔴",
    }.get(status, "Siap (belum dites) ⚪")
    text = (
        "🛍️ <b>Payment Gateway TOKOSHOPP</b>\n\n"
        f"🔑 API Key: <b>{esc(tokoshopp_service.mask(settings))}</b>\n"
        f"🌐 Base URL: <code>{esc(tokoshopp_service.base_url(settings))}</code>\n"
        f"📡 Status koneksi: <b>{esc(label)}</b>\n"
        f"🕒 API key diperbarui: {esc(fmt_dt(updated) if updated else '-')}\n"
        f"🧪 Tes terakhir: {esc(fmt_dt(checked) if checked else '-')}\n\n"
        "API key disimpan terenkripsi di database dan hanya ditampilkan "
        "sebagian. Salin key dari dashboard TOKOSHOPP, lalu kirim lewat "
        "tombol di bawah. Pesan berisi key dihapus otomatis setelah disimpan."
    )
    await helpers.render(
        update.callback_query, text, admin_kb.tokoshopp_menu(bool(key))
    )


async def _test_tokoshopp(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Uji API key TOKOSHOPP dengan membaca saldo, tanpa transaksi."""

    db = get_db(context)
    settings = await db.get_settings()
    ok, message = await tokoshopp_service.check_connection(settings)
    await db.set_setting("tokoshopp_status", "connected" if ok else "error")
    await db.set_setting("tokoshopp_checked_at", utc_iso())
    await db.audit(
        int(update.effective_user.id), "tokoshopp_test", "ok" if ok else message[:200]
    )
    text = (
        "✅ <b>Koneksi TOKOSHOPP berhasil</b>"
        if ok
        else "❌ <b>Koneksi TOKOSHOPP gagal</b>"
    )
    await helpers.render(
        update.callback_query,
        f"{text}\n\n{esc(message)}",
        admin_kb.back_admin("adm:tks", "⬅️ TOKOSHOPP"),
    )


async def _enable_tokoshopp_method(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Buat atau aktifkan metode pembayaran QRIS otomatis TOKOSHOPP."""

    db = get_db(context)
    settings = await db.get_settings()
    if not tokoshopp_service.is_configured(settings):
        await helpers.render(
            update.callback_query,
            "⚠️ Isi API key TOKOSHOPP lebih dulu lewat tombol "
            "🔑 Simpan / Perbarui API Key.",
            admin_kb.back_admin("adm:tks", "⬅️ TOKOSHOPP"),
        )
        return

    existing = await db.fetchone(
        "SELECT * FROM payment_methods WHERE kind = 'tokoshopp' ORDER BY id LIMIT 1"
    )
    if existing is not None:
        await db.execute(
            "UPDATE payment_methods SET is_active = 1 WHERE id = ?",
            (int(existing["id"]),),
        )
        message = "Metode QRIS TOKOSHOPP diaktifkan kembali."
    else:
        await db.execute(
            "INSERT INTO payment_methods(kind, label, details, instructions, "
            "is_active, sort_order, created_at) VALUES('tokoshopp', ?, ?, ?, 1, 0, ?)",
            (
                "Pembayaran Otomatis (TOKOSHOPP)",
                "QRIS dinamis dari gateway TOKOSHOPP",
                "Scan QRIS yang dikirim bot. Nominal terisi otomatis.",
                utc_iso(),
            ),
        )
        message = "Metode QRIS TOKOSHOPP ditambahkan ke daftar pembayaran."
    await db.audit(
        int(update.effective_user.id), "tokoshopp_method", "aktif"
    )
    await helpers.render(
        update.callback_query,
        "✅ <b>Metode pembayaran aktif</b>\n\n"
        f"{esc(message)}\n\n"
        "Pembeli sekarang melihat <b>Pembayaran Otomatis → "
        "Pembayaran Otomatis (TOKOSHOPP)</b> saat membayar pesanan.",
        admin_kb.back_admin("adm:tks", "⬅️ TOKOSHOPP"),
    )


async def _show_zannpay(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Pengaturan gateway ZANNPAY (merchant, secret key, PIN, status)."""

    db = get_db(context)
    settings = await db.get_settings()
    updated = settings.get("zannpay_secret_key_updated_at") or ""
    checked = settings.get("zannpay_checked_at") or ""
    status = str(settings.get("zannpay_status") or "").strip()
    label = {
        "connected": "Terhubung 🟢",
        "error": "Gagal 🔴",
    }.get(status, "Siap (belum dites) ⚪")
    pin_state = "tersimpan" if zannpay_service.pin(settings) else "belum diisi"
    merchant = zannpay_service.merchant(settings) or "belum diisi"
    text = (
        "💠 <b>Payment Gateway ZANNPAY</b>\n\n"
        f"🏷️ Merchant ID: <code>{esc(merchant)}</code>\n"
        f"🔑 Secret Key: <b>{esc(zannpay_service.mask(settings))}</b>\n"
        f"🔢 PIN: <b>{esc(pin_state)}</b>\n"
        f"🌐 Base URL: <code>{esc(zannpay_service.base_url(settings))}</code>\n"
        f"💳 Kode QRIS: <code>{esc(zannpay_service.payment_code(settings))}</code>\n"
        f"📡 Status koneksi: <b>{esc(label)}</b>\n"
        f"🕒 Secret diperbarui: {esc(fmt_dt(updated) if updated else '-')}\n"
        f"🧪 Tes terakhir: {esc(fmt_dt(checked) if checked else '-')}\n\n"
        "Secret key dan PIN disimpan terenkripsi dan hanya ditampilkan "
        "sebagian. Pesan berisi rahasia dihapus otomatis setelah disimpan.\n\n"
        "PIN hanya dipakai untuk tes koneksi (baca profil & saldo), bukan "
        "untuk transaksi."
    )
    await helpers.render(
        update.callback_query,
        text,
        admin_kb.zannpay_menu(zannpay_service.is_configured(settings)),
    )


async def _test_zannpay(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Uji merchant & secret key ZANNPAY tanpa membuat transaksi."""

    db = get_db(context)
    settings = await db.get_settings()
    ok, message = await zannpay_service.check_connection(settings)
    await db.set_setting("zannpay_status", "connected" if ok else "error")
    await db.set_setting("zannpay_checked_at", utc_iso())
    await db.audit(
        int(update.effective_user.id), "zannpay_test", "ok" if ok else message[:200]
    )
    text = (
        "✅ <b>Koneksi ZANNPAY berhasil</b>"
        if ok
        else "❌ <b>Koneksi ZANNPAY gagal</b>"
    )
    await helpers.render(
        update.callback_query,
        f"{text}\n\n{esc(message)}",
        admin_kb.back_admin("adm:znp", "⬅️ ZANNPAY"),
    )


async def _enable_zannpay_method(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Buat atau aktifkan metode pembayaran QRIS otomatis ZANNPAY."""

    db = get_db(context)
    settings = await db.get_settings()
    if not zannpay_service.is_configured(settings):
        await helpers.render(
            update.callback_query,
            "⚠️ Isi Merchant ID dan Secret Key ZANNPAY lebih dulu lewat "
            "tombol di bawah.",
            admin_kb.back_admin("adm:znp", "⬅️ ZANNPAY"),
        )
        return

    existing = await db.fetchone(
        "SELECT * FROM payment_methods WHERE kind = 'zannpay' ORDER BY id LIMIT 1"
    )
    if existing is not None:
        await db.execute(
            "UPDATE payment_methods SET is_active = 1 WHERE id = ?",
            (int(existing["id"]),),
        )
        message = "Metode pembayaran ZANNPAY diaktifkan kembali."
    else:
        await db.execute(
            "INSERT INTO payment_methods(kind, label, details, instructions, "
            "is_active, sort_order, created_at) VALUES('zannpay', ?, ?, ?, 1, 0, ?)",
            (
                "Pembayaran Otomatis (ZANNPAY)",
                "Pembayaran otomatis dari gateway ZANNPAY (QRIS atau kanal lain)",
                "Pilih QRIS atau kanal lain yang tersedia, lalu bayar sesuai nominal.",
                utc_iso(),
            ),
        )
        message = "Metode pembayaran ZANNPAY ditambahkan ke daftar pembayaran."
    if not zannpay_service.callback_url(settings):
        message += (
            "\n\n⚠️ WEBHOOK_URL atau ZANNPAY_CALLBACK_URL belum diisi. "
            "Pembayaran tetap dicek berkala, tetapi webhook tidak aktif."
        )
    await db.audit(int(update.effective_user.id), "zannpay_method", "aktif")
    await helpers.render(
        update.callback_query,
        "✅ <b>Metode pembayaran aktif</b>\n\n"
        f"{esc(message)}\n\n"
        "Pembeli sekarang melihat <b>Pembayaran Otomatis → "
        "Pembayaran Otomatis (ZANNPAY)</b> saat membayar pesanan.",
        admin_kb.back_admin("adm:znp", "⬅️ ZANNPAY"),
    )


async def _show_sekalipay(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Pengaturan gateway SekaliPay (API key, secret, metode, URL)."""

    db = get_db(context)
    settings = await db.get_settings()
    updated = settings.get("sekalipay_secret_key_updated_at") or ""
    checked = settings.get("sekalipay_checked_at") or ""
    status = str(settings.get("sekalipay_status") or "").strip()
    label = {
        "connected": "Terhubung 🟢",
        "error": "Gagal 🔴",
    }.get(status, "Siap (belum dites) ⚪")
    callback = sekalipay_service.callback_url(settings) or "belum diatur"
    kembali = sekalipay_service.return_url(settings) or "bawaan dashboard"
    text = (
        "💳 <b>Payment Gateway SekaliPay</b>\n\n"
        f"🔑 API Key: <b>{esc(secretbox.mask(sekalipay_service.api_key(settings)) if sekalipay_service.api_key(settings) else 'belum diisi')}</b>\n"
        f"🔒 Secret Key: <b>{esc(sekalipay_service.mask(settings))}</b>\n"
        f"💳 Kode Metode: <code>{esc(sekalipay_service.payment_code(settings))}</code>\n"
        f"🔗 Callback URL: <code>{esc(callback)}</code>\n"
        f"↩️ Return URL: <code>{esc(kembali)}</code>\n"
        f"📡 Status koneksi: <b>{esc(label)}</b>\n"
        f"🕒 Secret diperbarui: {esc(fmt_dt(updated) if updated else '-')}\n"
        f"🧪 Tes terakhir: {esc(fmt_dt(checked) if checked else '-')}\n\n"
        "API key dan secret key disimpan terenkripsi dan hanya ditampilkan "
        "sebagian. Pesan berisi rahasia dihapus otomatis setelah disimpan.\n\n"
        "Callback URL di atas otomatis dipakai saat bot membuat tagihan. "
        "Isi juga URL yang sama di dashboard SekaliPay bila perlu."
    )
    await helpers.render(
        update.callback_query,
        text,
        admin_kb.sekalipay_menu(sekalipay_service.is_configured(settings)),
    )


async def _test_sekalipay(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Uji API key & secret key SekaliPay tanpa membuat tagihan."""

    db = get_db(context)
    settings = await db.get_settings()
    ok, message = await sekalipay_service.check_connection(settings)
    await db.set_setting("sekalipay_status", "connected" if ok else "error")
    await db.set_setting("sekalipay_checked_at", utc_iso())
    await db.audit(
        int(update.effective_user.id), "sekalipay_test", "ok" if ok else message[:200]
    )
    text = (
        "✅ <b>Koneksi SekaliPay berhasil</b>"
        if ok
        else "❌ <b>Koneksi SekaliPay gagal</b>"
    )
    await helpers.render(
        update.callback_query,
        f"{text}\n\n{esc(message)}",
        admin_kb.back_admin("adm:skp", "⬅️ SEKALIPAY"),
    )


async def _enable_sekalipay_method(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Buat atau aktifkan metode pembayaran otomatis SekaliPay."""

    db = get_db(context)
    settings = await db.get_settings()
    if not sekalipay_service.is_configured(settings):
        await helpers.render(
            update.callback_query,
            "⚠️ Isi API key dan secret key SekaliPay lebih dulu.",
            admin_kb.back_admin("adm:skp", "⬅️ SEKALIPAY"),
        )
        return

    existing = await db.fetchone(
        "SELECT * FROM payment_methods WHERE kind = 'sekalipay' ORDER BY id LIMIT 1"
    )
    if existing is not None:
        await db.execute(
            "UPDATE payment_methods SET is_active = 1 WHERE id = ?",
            (int(existing["id"]),),
        )
        message = "Metode pembayaran SekaliPay diaktifkan kembali."
    else:
        await db.execute(
            "INSERT INTO payment_methods(kind, label, details, instructions, "
            "is_active, sort_order, created_at) VALUES('sekalipay', ?, ?, ?, 1, 0, ?)",
            (
                "Pembayaran Otomatis (SEKALIPAY)",
                "Tagihan QRIS/VA/e-wallet dari gateway SekaliPay",
                "Buka link pembayaran, lalu bayar sesuai nominal.",
                utc_iso(),
            ),
        )
        message = "Metode pembayaran SekaliPay ditambahkan ke daftar pembayaran."
    if not sekalipay_service.callback_url(settings):
        message += (
            "\n\n⚠️ Callback URL belum diatur. Isi lewat tombol "
            "🔗 Atur Callback & Return URL atau dashboard SekaliPay."
        )
    await db.audit(int(update.effective_user.id), "sekalipay_method", "aktif")
    await helpers.render(
        update.callback_query,
        "✅ <b>Metode pembayaran aktif</b>\n\n"
        f"{esc(message)}\n\n"
        "Pembeli sekarang melihat <b>Pembayaran Otomatis → "
        "Pembayaran Otomatis (SEKALIPAY)</b> saat membayar pesanan.",
        admin_kb.back_admin("adm:skp", "⬅️ SEKALIPAY"),
    )


async def _show_methods(
    update: Update, context: ContextTypes.DEFAULT_TYPE, page: int = 0
) -> None:
    db = get_db(context)
    rows = await db.fetchall(
        "SELECT * FROM payment_methods ORDER BY sort_order ASC, id ASC"
    )
    if not rows:
        text = (
            "💳 <b>Metode Pembayaran</b>\n\n"
            "Belum ada metode pembayaran. Tambahkan minimal satu agar pelanggan "
            "dapat membayar: tekan <b>📱 Tambah QRIS</b> untuk QRIS statis atau "
            "<b>➕ Tambah Metode</b> untuk bank/e-wallet."
        )
        await helpers.render(
            update.callback_query, text, admin_kb.payment_methods_list([], 0, 1)
        )
        return
    pages = max(1, math.ceil(len(rows) / PER_PAGE))
    page = max(0, min(page, pages - 1))
    page_rows = rows[page * PER_PAGE : (page + 1) * PER_PAGE]
    lines = ["💳 <b>Metode Pembayaran</b>", f"Total: {len(rows)} metode", ""]
    automatic = [row for row in rows if row["kind"] in ("tokoshopp", "zannpay")]
    manual = [row for row in rows if row["kind"] not in ("tokoshopp", "zannpay")]
    if automatic:
        lines.append("⚡ <b>Pembayaran Otomatis</b>")
        for row in automatic:
            lines.append(f"{'🟢' if row['is_active'] else '🔴'} {esc(row['label'])}")
        lines.append("")
    if manual:
        lines.append("💳 <b>Manual (Transfer/QRIS)</b>")
        for row in manual:
            lines.append(
                f"{'🟢' if row['is_active'] else '🔴'} "
                f"{KIND_LABELS.get(row['kind'], row['kind'])} — {esc(row['label'])}"
            )
        lines.append("")
    lines.append("Pilih metode untuk mengubah detail atau mengganti gambar QRIS.")
    await helpers.render(
        update.callback_query, "\n".join(lines), admin_kb.payment_methods_list(page_rows, page, pages)
    )


async def _show_method(
    update: Update, context: ContextTypes.DEFAULT_TYPE, method_id: int
) -> None:
    db = get_db(context)
    method = await db.fetchone(
        "SELECT * FROM payment_methods WHERE id = ?", (method_id,)
    )
    if not method:
        await helpers.render(
            update.callback_query, "Metode tidak ditemukan.", admin_kb.back_admin("adm:pm")
        )
        return
    instructions = str(method.get("instructions") or "").strip()
    image_status = "Ada ✅" if method.get("image_file_id") else "Tidak ada"
    text = (
        "💳 <b>Detail Metode Pembayaran</b>\n\n"
        f"Jenis: {KIND_LABELS.get(method['kind'], esc(method['kind']))}\n"
        f"Label: <b>{esc(method['label'])}</b>\n"
        f"Detail:\n<pre>{esc(helpers.clip(method['details'], 900))}</pre>\n"
        f"Instruksi:\n<pre>{esc(helpers.clip(instructions or '-', 500))}</pre>\n"
        f"Gambar QRIS: {image_status}\n"
        f"Status: <b>{'Aktif' if method['is_active'] else 'Nonaktif'}</b>\n"
        f"Urutan: {method['sort_order']}"
    )
    if method["kind"] == "qris" and not method.get("image_file_id"):
        text += (
            "\n\n⚠️ <b>Gambar QRIS belum diunggah.</b> Pembeli belum bisa scan; "
            "kirim foto QRIS lewat tombol 🖼️ Ganti Gambar QRIS."
        )
    await helpers.render(update.callback_query, text, admin_kb.payment_method_actions(method))


# ------------------------------------------------------------------ pengguna
async def _show_users(
    update: Update, context: ContextTypes.DEFAULT_TYPE, page: int = 0
) -> None:
    db = get_db(context)
    total = int(await db.scalar("SELECT COUNT(*) FROM users", default=0))
    pages = max(1, math.ceil(total / PER_PAGE)) if total else 1
    page = max(0, min(page, pages - 1))
    rows = await db.fetchall(
        "SELECT u.*, (SELECT COUNT(*) FROM orders o WHERE o.user_id = u.id) AS order_count "
        "FROM users u ORDER BY u.created_at DESC LIMIT ? OFFSET ?",
        (PER_PAGE, page * PER_PAGE),
    )
    list_rows = []
    for row in rows:
        list_rows.append(
            {
                "id": row["id"],
                "is_blocked": row["is_blocked"],
                "name": row["full_name"] or row["username"] or str(row["telegram_id"]),
            }
        )
    text = (
        "👥 <b>Kelola Pengguna</b>\n\n"
        f"Total pengguna: <b>{total}</b>\n"
        "Pilih pengguna untuk melihat statistik atau memblokir."
    )
    await helpers.render(
        update.callback_query, text, admin_kb.users_list(list_rows, page, pages)
    )


async def _show_user(
    update: Update, context: ContextTypes.DEFAULT_TYPE, user_id: int
) -> None:
    db = get_db(context)
    user = await db.fetchone("SELECT * FROM users WHERE id = ?", (user_id,))
    if not user:
        await helpers.render(
            update.callback_query, "Pengguna tidak ditemukan.", admin_kb.back_admin("adm:users:0")
        )
        return
    stats = await db.fetchone(
        "SELECT COUNT(*) AS total, COALESCE(SUM(CASE WHEN payment_status='paid' "
        "THEN total_price ELSE 0 END),0) AS spent FROM orders WHERE user_id = ?",
        (user_id,),
    )
    text = (
        "👤 <b>Detail Pengguna</b>\n\n"
        f"Nama: <b>{esc(user['full_name'] or '-')}</b>\n"
        f"Username: @{esc(user['username'] or '-')}\n"
        f"Telegram ID: <code>{user['telegram_id']}</code>\n"
        f"Total Pesanan: {int(stats['total']) if stats else 0}\n"
        f"Total Pembayaran: {format_rupiah(stats['spent'] if stats else 0)}\n"
        f"Saldo: <b>{format_rupiah(user['balance'] or 0)}</b>\n"
        f"Terdaftar: {fmt_dt(user['created_at'])}\n"
        f"Terakhir Aktif: {fmt_dt(user['last_seen'])}\n"
        f"Status: <b>{'Diblokir 🚫' if user['is_blocked'] else 'Aktif ✅'}</b>"
    )
    await helpers.render(update.callback_query, text, admin_kb.user_actions(user))


async def _admin_label(db: Database, admin_id: Any) -> str:
    """Nama admin dari ID Telegram, atau label sistem."""

    if not admin_id:
        return "Sistem / pembayaran"
    row = await db.fetchone(
        "SELECT full_name, username FROM users WHERE telegram_id = ?",
        (int(admin_id),),
    )
    if row:
        return str(row["full_name"] or row["username"] or admin_id)
    return f"Admin {admin_id}"


async def _show_balance_history(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    page: int = 0,
    view: str = "list",
) -> None:
    """Riwayat penyesuaian saldo dan rekap per admin."""

    db = get_db(context)
    per_page = 10
    total = int(await db.scalar("SELECT COUNT(*) FROM balance_logs", default=0))
    if view == "rekap":
        rows = await db.fetchall(
            "SELECT admin_id, COUNT(*) AS jumlah, "
            "COALESCE(SUM(CASE WHEN amount > 0 THEN amount ELSE 0 END),0) AS masuk, "
            "COALESCE(SUM(CASE WHEN amount < 0 THEN -amount ELSE 0 END),0) AS keluar "
            "FROM balance_logs GROUP BY admin_id ORDER BY jumlah DESC"
        )
        lines = [
            "💰 <b>Rekap Penyesuaian Saldo per Admin</b>",
            "",
            f"Total mutasi: <b>{total}</b>",
            "",
        ]
        if not rows:
            lines.append("Belum ada mutasi saldo.")
        for row in rows:
            who = await _admin_label(db, row["admin_id"])
            lines.append(
                f"• <b>{esc(who)}</b> — {int(row['jumlah'])} mutasi\n"
                f"  Masuk {format_rupiah(row['masuk'])} • "
                f"Keluar {format_rupiah(row['keluar'])}"
            )
        text = "\n".join(lines)
        kb = admin_kb.balance_history_list(0, 1, "rekap")
    else:
        pages = max(1, math.ceil(total / per_page)) if total else 1
        page = max(0, min(page, pages - 1))
        rows = await db.fetchall(
            "SELECT b.*, u.full_name, u.username FROM balance_logs b "
            "LEFT JOIN users u ON u.telegram_id = b.telegram_id "
            "ORDER BY b.id DESC LIMIT ? OFFSET ?",
            (per_page, page * per_page),
        )
        lines = [
            "💰 <b>Riwayat Penyesuaian Saldo</b>",
            "",
            f"Total mutasi: <b>{total}</b>",
            "",
        ]
        if not rows:
            lines.append("Belum ada mutasi saldo.")
        for row in rows:
            user_name = str(
                row["full_name"] or row["username"] or row["telegram_id"]
            )
            who = await _admin_label(db, row["admin_id"])
            note = str(row["note"] or "").strip()
            lines.append(
                f"• <b>{esc(wallet_service.format_signed(int(row['amount'] or 0)))}</b>"
                f" — {esc(user_name)} (<code>{row['telegram_id']}</code>)\n"
                f"  Oleh: {esc(who)} • {esc(fmt_dt(row['created_at']))}"
                + (f"\n  <i>{esc(note[:120])}</i>" if note else "")
            )
        text = "\n".join(lines)
        kb = admin_kb.balance_history_list(page, pages, "list")
    await helpers.render(update.callback_query, text, kb)


async def _show_system_logs(
    update: Update, context: ContextTypes.DEFAULT_TYPE, page: int = 0
) -> None:
    """Log sistem dari tabel audit_log."""

    db = get_db(context)
    per_page = 12
    total = int(await db.scalar("SELECT COUNT(*) FROM audit_log", default=0))
    pages = max(1, math.ceil(total / per_page)) if total else 1
    page = max(0, min(page, pages - 1))
    rows = await db.fetchall(
        "SELECT * FROM audit_log ORDER BY id DESC LIMIT ? OFFSET ?",
        (per_page, page * per_page),
    )
    lines = [
        "🗂️ <b>Log Sistem</b>",
        "",
        f"Total catatan: <b>{total}</b>",
        "",
    ]
    if not rows:
        lines.append("Belum ada catatan.")
    for row in rows:
        detail = str(row["detail"] or "").strip()
        actor = f" • <code>{row['actor_id']}</code>" if row["actor_id"] else ""
        lines.append(
            f"<code>{esc(fmt_dt(row['created_at'], '%d/%m %H:%M'))}</code> "
            f"<b>{esc(row['action'])}</b>{actor}"
            + (f"\n  {esc(detail[:160])}" if detail else "")
        )
    await helpers.render(
        update.callback_query, "\n".join(lines), admin_kb.system_logs_list(page, pages)
    )


# ---------------------------------------------------------------- pengaturan
async def _show_settings(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = get_db(context)
    settings = await db.get_settings()
    banner = str(settings.get("menu_banner") or "").strip()
    banner_status = "Tersimpan ✅" if banner else "Bawaan proyek (assets/banner.jpg)"
    bank = mutations_service.bank_config(settings)
    text = (
        "⚙️ <b>Pengaturan Bot</b>\n\n"
        f"🏷️ Nama Toko: <b>{esc(settings.get('bot_name'))}</b>\n"
        f"⭐ Tagline Menu: <b>{esc(settings.get('menu_tagline'))}</b>\n"
        f"🖼️ Banner Menu: <b>{banner_status}</b>\n"
        f"📞 Kontak Admin: <b>{esc(settings.get('contact_admin'))}</b>\n"
        f"🔗 Kontak Tambahan: <b>{len(helpers.read_contact_links(settings.get('contact_links')))} tautan</b>\n"
        f"🏦 Rekening: <b>{esc(bank['bank_name'])} {esc(mutations_service.mask_account(bank['account_number']))}</b>\n"
        f"👤 Atas Nama: <b>{esc(bank['account_holder'] or 'Belum diisi')}</b>\n"
        f"➕ Kode Unik: <b>{bank['code_min']}-{bank['code_max']}</b>\n"
        f"⏰ Batas Bayar: <b>{bank['expire_minutes']} menit</b>\n"
        f"🔄 Interval Sinkron Status: <b>{esc(settings.get('status_sync_interval'))} detik</b>\n"
        f"⏱️ Auto Hapus Pesan: <b>"
        f"{helpers.auto_delete_seconds(settings) or 'Mati'}"
        f"{' detik' if helpers.auto_delete_seconds(settings) else ''}</b>\n"
        f"🎬 Animasi: <b>"
        f"{'Aktif' if animations_service.is_enabled(settings) else 'Mati'}</b>\n"
        f"🔒 Wajib Join Channel: <b>"
        f"{'Aktif' if forcejoin.is_enabled(settings) else 'Mati'}</b>\n"
        f"📢 Channel wajib: <b>{len(forcejoin.channels(settings))} channel</b>\n\n"
        f"📝 Info Toko:\n<pre>{esc(helpers.clip(settings.get('store_info'), 400))}</pre>\n\n"
        f"📖 Panduan:\n<pre>{esc(helpers.clip(settings.get('guide_text'), 500))}</pre>"
    )
    await helpers.render(update.callback_query, text, admin_kb.settings_menu())


async def _show_animations(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Media animasi: admin mengunggah GIF/sticker sendiri (tanpa file_id palsu)."""

    db = get_db(context)
    settings = await db.get_settings()
    lines = [
        "🎬 <b>Animasi Bot</b>",
        "",
        f"Status: <b>{'Aktif ✅' if animations_service.is_enabled(settings) else 'Mati 🚫'}</b>",
        "",
        "Tekan tombol GIF atau Sticker, lalu kirim medianya ke bot ini. "
        "Boleh juga kirim URL https. Ketik <code>-</code> untuk mengosongkan.",
        "",
        "<b>Daftar media</b>",
    ]
    for event, label in ANIMATION_LABELS.items():
        gif = animations_service.media_id(event, "gif", settings)
        sticker = animations_service.media_id(event, "sticker", settings)
        lines.append(
            f"• {label}: GIF {'✅' if gif else '—'}"
            + (f" • Sticker {'✅' if sticker else '—'}" if event in ANIMATION_STICKERS else "")
        )
    lines.extend(
        [
            "",
            "GIF dan sticker hanya dikirim setelah admin mengisi media di atas. "
            "Confetti memakai media <b>Confetti perayaan</b> (cadangan: Transaksi berhasil).",
        ]
    )
    await helpers.render(
        update.callback_query, "\n".join(lines), admin_kb.animations_menu(settings)
    )


async def _show_bank_panel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Rekening tujuan transfer (semua bisa diubah di sini)."""

    db = get_db(context)
    settings = await db.get_settings()
    bank = mutations_service.bank_config(settings)
    text = (
        "🏦 <b>Rekening Transfer</b>\n\n"
        f"Bank: <b>{esc(bank['bank_name'])}</b>\n"
        f"No. Rekening: <code>{esc(bank['account_number'] or 'BELUM DIATUR')}</code>\n"
        f"Atas Nama: <b>{esc(bank['account_holder'] or 'BELUM DIATUR')}</b>\n"
        f"Kode Unik: <b>{bank['code_min']}-{bank['code_max']}</b>\n"
        f"Batas Bayar: <b>{bank['expire_minutes']} menit</b>\n\n"
        "Nominal transfer = total belanja + kode unik. Pembayaran diverifikasi "
        "manual oleh admin setelah pembeli mengunggah bukti transfer."
    )
    await helpers.render(update.callback_query, text, admin_kb.bank_menu())


# ------------------------------------------------------- struk transaksi lama
async def _show_receipt_backfill(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    execute: bool = False,
) -> None:
    db = get_db(context)
    if not execute:
        count = await receipts.count_missing(db)
        if count == 0:
            text = (
                "🧾 <b>Struk Transaksi Lama</b>\n\n"
                "Semua transaksi lunas & selesai sudah punya struk. "
                "Tidak ada yang perlu dibuat."
            )
        else:
            text = (
                "🧾 <b>Struk Transaksi Lama</b>\n\n"
                f"Ada <b>{count}</b> transaksi lunas & selesai yang belum punya "
                "struk.\n\n"
                "Mekanisme ini aman:\n"
                "• hanya membuat baris <code>receipts</code> yang belum ada;\n"
                "• <code>UNIQUE(order_kind, order_id)</code> + nomor struk unik "
                "mencegah duplikasi;\n"
                "• struk yang sudah ada tidak diubah;\n"
                "• tidak mengirim foto struk otomatis ke pembeli/channel "
                "(mencegah spam).\n\n"
                "Pembeli tetap bisa membukanya lewat "
                "<b>Riwayat Transaksi → Lihat Struk</b>. "
                "Maksimal 50 struk per sekali jalan."
            )
        await helpers.render(
            update.callback_query, text, admin_kb.receipt_backfill(count)
        )
        return

    result = await receipts.backfill_missing(context.bot, db, limit=50, notify=False)
    lines = [
        "✅ <b>Laporan Pembuatan Struk</b>",
        "",
        f"Transaksi diperiksa: <b>{result['scanned']}</b>",
        f"Struk dibuat: <b>{result['created']}</b>",
        f"Dilewati (sudah ada/tidak memenuhi syarat): <b>{result['skipped']}</b>",
        f"Gagal: <b>{result['failed']}</b>",
        f"Sisa transaksi tanpa struk: <b>{result['remaining']}</b>",
        "",
    ]
    if result["remaining"] > 0:
        lines.append(
            "Tekan tombol di bawah sekali lagi untuk memproses 50 transaksi "
            "berikutnya."
        )
    else:
        lines.append("Semua transaksi lama yang memenuhi syarat sudah punya struk.")
    lines.append("Tidak ada struk yang dikirim otomatis pada proses ini.")
    await helpers.render(
        update.callback_query,
        "\n".join(lines),
        admin_kb.receipt_backfill(result["remaining"]),
    )


# ------------------------------------------------------------------- router
# Bentuk data callback tombol halaman (⬅️/➡️) yang benar-benar ada di panel.
# Data lain dengan angka di dalamnya, misalnya <code>adm:nks:d:12</code>,
# adalah ID pesanan, bukan halaman, jadi tetap memutar animasi loading.
PAGE_CALLBACKS: "dict[str, tuple[int, ...]]" = {
    "cats": (0,),
    "orders": (1,),
    "prov": (0,),
    "pm": (0,),
    "svc": (0,),
    "users": (0,),
    "nks": (0,),
}
PAGE_ARG_COUNTS: "dict[str, tuple[int, ...]]" = {
    "orders": (2,),
    "svc": (1, 2),
}


def _is_page_button(section: str, args: "list[str]") -> bool:
    """True bila callback ini tombol halaman, bukan layar lain.

    Hanya data yang bentuknya sama dengan tombol halaman panel admin yang
    dianggap halaman, jadi ID pesanan tidak ikut dilewati animasinya.
    """

    positions = PAGE_CALLBACKS.get(section)
    if not positions:
        return False
    counts = PAGE_ARG_COUNTS.get(section, (1,))
    if len(args) not in counts:
        return False
    for position in positions:
        if len(args) <= position or not args[position].isdigit():
            return False
        if int(args[position]) > 0:
            return True
    return False


async def cb_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not is_admin(update.effective_user.id if update.effective_user else None):
        await helpers.safe_answer(query, "Akses ditolak. Menu ini hanya untuk admin.", True)
        # Akses mencurigakan: beri tahu owner lewat userbot (maks. sekali/jam).
        try:
            uid = int(update.effective_user.id) if update.effective_user else 0
            if uid:
                db = get_db(context)
                name = (
                    update.effective_user.full_name
                    or update.effective_user.username
                    or str(uid)
                )
                await userbot_service.notify_message(
                    db,
                    "🚨 AKSES ADMIN DITOLAK\n\n"
                    f"Pengguna: {name} ({uid})\n"
                    "Aksi: " + str(query.data)[:200],
                    key=f"suspicious:{uid}:{int(time.time() // 3600)}",
                )
        except Exception:  # noqa: BLE001 - peringatan tidak boleh mengganggu
            logger.debug("Peringatan akses admin gagal dikirim.", exc_info=True)
        return
    await helpers.safe_answer(query)
    context.user_data.pop("admin_input", None)
    context.user_data.pop("state", None)

    parts = query.data.split(":")
    section = parts[1] if len(parts) > 1 else "home"
    args = parts[2:]

    # Animasi loading hanya saat pindah layar. Tombol halaman tidak memutar
    # animasi supaya tombol kecil tetap terasa cepat.
    if not _is_page_button(section, args):
        try:
            settings = await get_db(context).get_settings()
            await animations_service.loading(
                context.bot, int(update.effective_user.id), settings
            )
        except Exception:  # noqa: BLE001 - animasi tidak boleh memblokir panel
            logger.debug("Animasi loading admin gagal.", exc_info=True)
    try:
        await _route(update, context, section, args)
    except Exception:  # noqa: BLE001 - satu aksi gagal tidak mematikan bot
        logger.exception("Aksi admin gagal: %s", query.data)
        await helpers.render(
            query,
            "❌ Terjadi kesalahan saat memproses aksi. Detail tercatat di log.",
            admin_kb.back_admin(),
        )


USERBOT_RULES_TEXT = (
    "🤖 <b>JADI USERBOT — Syarat &amp; Peringatan</b>\n\n"
    "Userbot adalah akun Telegram pribadi (bukan akun bot) yang dihubungkan ke "
    "bot lewat session, khusus untuk <b>owner</b> mengurus layanan dan admin."
    "\n\n<b>Yang perlu disiapkan</b>\n"
    "1. Nomor Telegram aktif yang bisa menerima kode login.\n"
    "2. Server/VPS yang menyala 24 jam; userbot mati bila server mati.\n"
    "3. Password 2FA bila akun memakainya.\n"
    "4. Beberapa menit untuk proses login.\n\n"
    "<b>Peringatan</b>\n"
    "⚠️ Userbot memakai akun Telegram asli. Spam, join grup otomatis, atau "
    "klik berlebihan bisa membuat akun dibatasi atau diblokir Telegram.\n"
    "⚠️ Session string adalah kunci penuh akun. Jangan bagikan ke siapa pun. "
    "Bot menyimpannya terenkripsi dan tidak pernah menampilkannya di chat.\n"
    "⚠️ Login di perangkat lain menggantikan session lama; logout menghapus "
    "session dan userbot berhenti.\n"
    "⚠️ Hanya owner yang boleh memakai fitur ini.\n"
    "⚠️ Gunakan sesuai ketentuan Telegram; risiko pembatasan akun ditanggung "
    "pemilik nomor.\n"
    "⚠️ Cadangkan data bot secara berkala. Userbot hanya alat bantu, bukan "
    "penyimpanan data.\n\n"
    "Dengan menekan tombol di bawah, kamu menyatakan sudah membaca dan setuju."
)


def _mask_phone(phone: str) -> str:
    text = str(phone or "").strip()
    if len(text) <= 7:
        return text or "-"
    return f"{text[:5]}••••{text[-2:]}"


async def _show_userbot(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = get_db(context)
    data = await userbot_service.status(db)
    status = data["status"]
    if status == userbot_service.STATUS_ACTIVE:
        label = "🟢 Aktif"
    elif status == userbot_service.STATUS_OFFLINE:
        label = "🟠 Terputus (session tersimpan)"
    elif status == userbot_service.STATUS_ERROR:
        label = "🔴 Error"
    else:
        label = "⚪ Nonaktif"

    notify_on = await userbot_service.notifications_enabled(db)
    lines = ["🤖 <b>Userbot Owner</b>", "", f"Status: <b>{label}</b>"]
    lines.append(f"Notifikasi pesanan: <b>{'Aktif' if notify_on else 'Mati'}</b>")
    lines.append(f"API ID: <b>{data['api_id'] or 'belum diatur'}</b>")
    lines.append(
        f"API Hash: <b>{'tersimpan ✅' if data.get('has_hash') else 'belum diatur'}</b>"
    )
    lines.append(f"Owner: <code>{data.get('owner') or '-'}</code>")
    if data.get("pending_login"):
        lines.append("Login sedang berjalan. Tekan Batal untuk menyambung ulang session lama.")
    elif status == userbot_service.STATUS_OFFLINE:
        lines.append("Tekan Cek Koneksi untuk menyambung ulang session tersimpan.")
    elif not data["has_session"]:
        lines.append(
            "API ID & Hash sudah siap, tetapi login belum. Tekan "
            "<b>🤖 JADI USERBOT</b>, lalu kirim nomor dan kode OTP."
        )
    if data["phone"]:
        lines.append(f"Nomor: <code>{esc(_mask_phone(data['phone']))}</code>")
    if data["device"]:
        lines.append(f"Perangkat: {esc(data['device'])}")
    if data["updated_at"]:
        lines.append(f"Terakhir: {esc(fmt_dt(data['updated_at']))}")
    if data["last_error"]:
        lines.append(f"Pesan terakhir: {esc(helpers.clip(data['last_error'], 200))}")
    if not data["configured"]:
        lines.append(
            "\n⚠️ Atur API ID & API Hash lewat tombol <b>🔑 API ID & Hash</b>. "
            "Buat aplikasi di my.telegram.org → API development tools. "
            "Tidak perlu mengubah .env."
        )
    if not data["telethon"]:
        lines.append(
            "\n⚠️ Paket Telethon belum terpasang. Jalankan "
            "<code>pip install -r requirements.txt</code> lalu restart."
        )
    lines.append("\nSession disimpan terenkripsi dan tidak pernah dikirim ke chat.")

    active = status == userbot_service.STATUS_ACTIVE
    custom_owner = bool(await userbot_service.get_saved_owner(db))
    menu = admin_kb.userbot_menu(active, notify_on, custom_owner)
    if update.callback_query:
        await helpers.render(update.callback_query, "\n".join(lines), menu)
    else:
        await _reply(update, "\n".join(lines), menu)


async def _route_userbot(
    update: Update, context: ContextTypes.DEFAULT_TYPE, args: "list[str]"
) -> None:
    user = update.effective_user
    uid = int(user.id) if user else 0
    db = get_db(context)
    action = args[0] if args else ""

    if not is_owner(uid):
        await helpers.render(
            update.callback_query,
            "⛔ Userbot hanya untuk owner.",
            admin_kb.back_admin("adm:home", "⬅️ Admin"),
        )
        return

    if action == "rules":
        await helpers.render(
            update.callback_query, USERBOT_RULES_TEXT, admin_kb.userbot_rules()
        )
        return

    if action == "api":
        context.user_data["admin_input"] = {"kind": "ub_api_id"}
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            "🔑 <b>API ID & API Hash</b>\n\n"
            "Langkah 1: kirim <b>API ID</b> (angka) dari my.telegram.org → "
            "API development tools.\n"
            "Data hanya disimpan di database bot. API Hash disimpan terenkripsi "
            "dan tidak pernah ditampilkan lagi.",
            admin_kb.back_admin("adm:ub", "❌ Batal"),
        )
        return

    if action == "ownerset":
        value = args[1] if len(args) >= 2 else ""
        candidate, error = await userbot_service.owner_candidate(db, value)
        if candidate is None:
            await helpers.render(
                update.callback_query,
                f"❌ {esc(error)}",
                admin_kb.back_admin("adm:ub", "⬅️ Userbot"),
            )
            return
        ok, message = await userbot_service.set_owner(db, uid, str(candidate["id"]))
        await helpers.render(
            update.callback_query,
            ("✅ " if ok else "❌ ") + esc(message),
            admin_kb.back_admin("adm:ub", "⬅️ Userbot"),
        )
        return

    if action == "ownerreset":
        if len(args) >= 2 and args[1] == "yes":
            ok, message = await userbot_service.reset_owner(db, uid)
            await helpers.render(
                update.callback_query,
                ("✅ " if ok else "❌ ") + esc(message),
                admin_kb.back_admin("adm:ub", "⬅️ Userbot"),
            )
            return
        saved = await userbot_service.get_saved_owner(db)
        await helpers.render(
            update.callback_query,
            "♻️ <b>Reset ID Owner?</b>\n\n"
            f"ID owner di database: <code>{saved or '-'}</code>\n"
            "Owner kembali ke nilai .env / admin pertama.\n"
            "Gunakan ini bila ID owner salah ketik.",
            admin_kb.confirm_delete("adm:ub", "adm:ub:ownerreset:yes"),
        )
        return

    if action == "owner":
        context.user_data["admin_input"] = {"kind": "ub_owner"}
        context.user_data["state"] = "admin_input"
        current = await userbot_service.get_owner_id(db)
        await helpers.render(
            update.callback_query,
            "👤 <b>ID Owner</b>\n\n"
            f"Owner sekarang: <code>{current or '-'}</code>\n\n"
            "Kirim Telegram ID owner baru (angka, contoh <code>123456789</code>).\n"
            "ID owner otomatis mendapat akses admin penuh dan userbot.\n"
            "Ketik <code>0</code> untuk kembali ke nilai .env / admin pertama.",
            admin_kb.back_admin("adm:ub", "❌ Batal"),
        )
        return

    if action == "go":
        data = await userbot_service.status(db)
        if not data["configured"] or not data["telethon"]:
            if not data["configured"]:
                await helpers.render(
                    update.callback_query,
                    "⚠️ <b>Userbot belum siap</b>\n\n"
                    "Atur <b>API ID & API Hash</b> dulu. Tidak perlu mengubah .env.",
                    admin_kb.back_admin("adm:ub:api", "🔑 Atur API ID & Hash"),
                )
                return
            await helpers.render(
                update.callback_query,
                "⚠️ <b>Userbot belum siap</b>\n\n"
                "Paket Telethon belum terpasang; jalankan pip install -r requirements.txt.",
                admin_kb.back_admin("adm:ub", "⬅️ Userbot"),
            )
            return
        context.user_data["admin_input"] = {"kind": "ub_phone"}
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            "📱 <b>Login Userbot — Langkah 1</b>\n\n"
            "Kirim nomor Telegram akun owner dengan format internasional.\n"
            "Contoh: <code>+628123456789</code>\n\n"
            "Kode OTP dikirim ke aplikasi Telegram nomor itu.\n\n"
            "⚠️ Bila Telegram menolak kode OTP (pesan <i>sign in was not "
            "allowed</i>), pakai <b>📷 Login QR (Tanpa OTP)</b>.",
            admin_kb.userbot_phone_step(),
        )
        return

    if action == "qr":
        data = await userbot_service.status(db)
        if not data["configured"]:
            await helpers.render(
                update.callback_query,
                "⚠️ <b>Userbot belum siap</b>\n\n"
                "Atur <b>API ID & API Hash</b> dulu. Tidak perlu mengubah .env.",
                admin_kb.back_admin("adm:ub:api", "🔑 Atur API ID & Hash"),
            )
            return
        if not data["telethon"]:
            await helpers.render(
                update.callback_query,
                "⚠️ <b>Userbot belum siap</b>\n\n"
                "Paket Telethon belum terpasang; jalankan pip install -r requirements.txt.",
                admin_kb.back_admin("adm:ub", "⬅️ Userbot"),
            )
            return
        # Login dengan nomor tidak dipakai di jalur QR: batalkan input yang ada.
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        ok, message = await userbot_service.request_qr(db, uid, context.bot)
        if not ok:
            await helpers.render(
                update.callback_query,
                f"❌ {esc(message)}",
                admin_kb.userbot_qr(),
            )
            return
        await helpers.render(
            update.callback_query,
            "📷 <b>Login QR — Tanpa Kode OTP</b>\n\n"
            "Cara ini dipakai bila Telegram menolak kode OTP.\n\n"
            "1. Ketuk tautan di bawah (bila tidak bisa diketuk, salin lalu buka "
            "di aplikasi Telegram akun owner).\n"
            "2. Setujui <b>Masuk ke perangkat ini</b>.\n"
            "3. Bot mengirim pesan setelah session aktif.\n\n"
            f"<code>{esc(message)}</code>\n\n"
            "Token QR berlaku ±30 detik. Bila kedaluwarsa, bot mengirim tautan "
            "baru ke chat ini. Bila akun memakai password 2FA, tekan tombol "
            "🔐 Password 2FA setelah menyetujui QR.",
            admin_kb.userbot_qr(),
        )
        return

    if action == "qrpass":
        if not userbot_service.has_pending_login(uid):
            await helpers.render(
                update.callback_query,
                "⚠️ Tidak ada login QR yang berjalan. Tekan 📷 Login QR dulu.",
                admin_kb.userbot_qr(),
            )
            return
        context.user_data["admin_input"] = {"kind": "ub_pass"}
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            "🔐 <b>Password 2FA</b>\n\n"
            "Kirim password verifikasi dua langkah akun owner. "
            "Pesan ini dihapus setelah dipakai.",
            admin_kb.back_admin("adm:ub", "❌ Batal"),
        )
        return

    if action == "notify":
        current = await userbot_service.notifications_enabled(db)
        await db.set_setting(
            userbot_service.NOTIFY_SETTING, "0" if current else "1"
        )
        await db.audit(uid, "userbot_notify", "off" if current else "on")
        await _show_userbot(update, context)
        return

    if action == "check":
        if userbot_service.has_pending_login(uid):
            await userbot_service.cancel_login(db, context.bot, uid)
        await userbot_service.resume(context.bot, db)
        await _show_userbot(update, context)
        return

    if action == "logout":
        if len(args) >= 2 and args[1] == "yes":
            ok, message = await userbot_service.logout(db, uid)
            await helpers.render(
                update.callback_query,
                ("✅ " if ok else "❌ ") + esc(message),
                admin_kb.userbot_menu(False),
            )
            return
        await helpers.render(
            update.callback_query,
            "🔌 <b>Putuskan Userbot?</b>\n\n"
            "Session dihapus dari database dan userbot berhenti. "
            "Data transaksi tetap aman di bot utama.",
            admin_kb.userbot_logout(True),
        )
        return

    # Masuk layar status (mis. tombol Batal) = batalkan login yang berjalan dan
    # sambungkan lagi session lama.
    if userbot_service.has_pending_login(uid):
        await userbot_service.cancel_login(db, context.bot, uid)
    await _show_userbot(update, context)


ADMIN_SECTION_PERMS = {
    "orders": "orders",
    "order": "orders",
    "pay": "orders",
    "proof": "orders",
    "nks": "orders",
    "fillid": "orders",
    "retry": "orders",
    "sync": "orders",
    "os": "orders",
    "refund": "orders",
    "cancel": "orders",
    "stats": "orders",
    "report": "orders",
    "addsaldo": "balance",
    "bal": "balance",
    "balhist": "balance",
    "users": "users",
    "user": "users",
    "svc": "services",
    "cats": "services",
    "price": "services",
    "prov": "services",
    "pk": "payments",
    "pm": "payments",
    "tks": "payments",
    "znp": "payments",
    "skp": "payments",
    "skpc": "payments",
    "set": "settings",
    "ch": "settings",
    "chat": "settings",
    "mut": "settings",
    "rbf": "settings",
    "backup": "settings",
    "bcast": "broadcast",
    "logs": "logs",
}

# Hak yang wajib dipakai untuk menyelesaikan input teks/foto admin. Tanpa peta
# ini, admin yang haknya sudah dicabut masih bisa menyelesaikan aksi yang
# dimulainya sebelum hak itu diubah.
ADMIN_INPUT_PERMS = {
    "resend_reason": "orders",
    "received_amount": "orders",
    "reject_reason": "orders",
    "provider_id": "orders",
    "cancel_reason": "orders",
    "user_balance": "balance",
    "global_percent": "services",
    "global_fixed": "services",
    "svc_search": "services",
    "svc_percent": "services",
    "svc_fixed": "services",
    "svc_manual": "services",
    "cat_percent": "services",
    "cat_fixed": "services",
    "provider_add": "services",
    "provider_url": "services",
    "provider_key": "services",
    "provider_secret": "services",
    "provider_config": "services",
    "pm_image": "payments",
    "pm_add": "payments",
    "pm_edit": "payments",
    "pm_instructions": "payments",
    "tokoshopp_key": "payments",
    "zannpay_merchant": "payments",
    "zannpay_secret": "payments",
    "zannpay_pin": "payments",
    "sekalipay_key": "payments",
    "sekalipay_secret": "payments",
    "sekalipay_webhook_secret": "payments",
    "sekalipay_code": "payments",
    "sekalipay_callback": "payments",
    "sekalipay_return": "payments",
    "broadcast": "broadcast",
    "setting": "settings",
    "menu_banner": "settings",
    "anim_media": "settings",
    "channel_set": "settings",
    "channel_caption": "settings",
    "chat_user": "settings",
}


def _input_perm(kind: str) -> "str | None":
    """Nama hak untuk satu jenis input admin, atau ``None`` bila tak dikenal."""

    kind = str(kind or "")
    if kind.startswith("ub_"):
        return None
    if kind.startswith(("nks_", "nokos_")):
        return "orders"
    if kind.startswith("skp_"):
        return "payments"
    return ADMIN_INPUT_PERMS.get(kind)


async def _input_allowed(db, uid: int, kind: str) -> bool:
    """True bila admin masih punya hak untuk menyelesaikan input ``kind``."""

    if str(kind or "").startswith("ub_"):
        return is_owner(uid)
    perm = _input_perm(kind)
    if perm is None:
        # Jenis input tak dikenal: hanya admin dengan semua hak yang boleh.
        return await admins_service.has_all(db, uid)
    return await admins_service.has(db, uid, perm)


async def _show_roles(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Daftar admin dan ringkasan haknya (khusus owner)."""

    db = get_db(context)
    rows = []
    admin_ids = [int(x) for x in ADMIN_IDS]
    # Owner dari menu bot bisa tidak ada di ADMIN_IDS; tetap tampilkan di sini.
    owner = int(owner_id() or 0)
    if owner and owner not in admin_ids:
        admin_ids.append(owner)
    for admin_id in admin_ids:
        perms = await admins_service.get_perms(db, int(admin_id))
        rows.append(
            {
                "telegram_id": int(admin_id),
                "name": await _admin_label(db, admin_id),
                "summary": (
                    "👑 Owner — semua hak"
                    if is_owner(admin_id)
                    else admins_service.summary(perms)
                ),
            }
        )
    text = (
        "👥 <b>Hak Admin</b>\n\n"
        f"Admin terdaftar: <b>{len(rows)}</b>\n"
        "Pilih admin untuk mengatur bagian menu yang boleh dibuka.\n"
        "Owner selalu punya semua hak."
    )
    await helpers.render(update.callback_query, text, admin_kb.roles_list(rows))


async def _show_role(
    update: Update, context: ContextTypes.DEFAULT_TYPE, telegram_id: int
) -> None:
    """Atur hak satu admin dengan tombol aktif/mati."""

    db = get_db(context)
    perms = await admins_service.get_perms(db, telegram_id)
    name = await _admin_label(db, telegram_id)
    is_owner_row = is_owner(telegram_id)
    if is_owner_row:
        lines = [
            "👑 <b>Hak Admin</b>",
            "",
            f"Admin: <b>{esc(name)}</b> (<code>{telegram_id}</code>)",
            "",
            "Owner selalu punya semua hak dan tidak dapat dibatasi.",
        ]
        kb = admin_kb.back_admin("adm:roles", "⬅️ Daftar Admin")
    else:
        lines = [
            "👤 <b>Hak Admin</b>",
            "",
            f"Admin: <b>{esc(name)}</b> (<code>{telegram_id}</code>)",
            f"Hak aktif: <b>{admins_service.summary(perms)}</b>",
            "",
            "Tekan tombol untuk mengaktifkan atau mematikan bagian menu.",
        ]
        items = [
            (key, label, key in perms)
            for key, label in admins_service.PERMS.items()
        ]
        kb = admin_kb.role_actions(telegram_id, items)
    await helpers.render(update.callback_query, "\n".join(lines), kb)


async def _route(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    section: str,
    args: "list[str]",
) -> None:
    db = get_db(context)
    uid = int(update.effective_user.id)

    if section in ("roles", "ub") and not is_owner(uid):
        await helpers.render(
            update.callback_query,
            "⛔ Menu ini hanya untuk owner.",
            admin_kb.back_admin(),
        )
        return

    required = ADMIN_SECTION_PERMS.get(section)
    if required and not await admins_service.has(db, uid, required):
        await helpers.render(
            update.callback_query,
            "⛔ Kamu tidak punya hak untuk membuka menu ini.\n"
            "Hubungi owner untuk mengatur hak admin.",
            admin_kb.back_admin(),
        )
        return

    if section == "roles":
        if args and args[0].isdigit():
            telegram_id = int(args[0])
            if len(args) >= 2:
                ok, message = await admins_service.set_perm(
                    db, uid, telegram_id, args[1], args[1] not in await admins_service.get_perms(db, telegram_id)
                )
                await helpers.safe_answer(
                    update.callback_query, message, show_alert=not ok
                )
            await _show_role(update, context, telegram_id)
            return
        await _show_roles(update, context)
        return

    if section == "ub":
        await _route_userbot(update, context, args)
        return

    if section == "addsaldo":
        context.user_data.pop("addsaldo_draft", None)
        context.user_data["state"] = "addsaldo_target"
        await helpers.render(
            update.callback_query,
            "➕ <b>Tambah Saldo User</b>\n\n"
            "Kirim username atau ID pengguna.\n"
            "Contoh: <code>@budi123</code> atau <code>123456789</code>",
            admin_kb.back_admin("adm:home", "❌ Batal"),
        )
        return

    if section == "nks":
        from admin import nokos_panel

        await nokos_panel.route(update, context, args)
        return

    if section == "skpc":
        from admin import skp_panel

        await skp_panel.route(update, context, args)
        return

    if section in ("ch", "chat"):
        from admin import channel_panel

        await channel_panel.route(update, context, section, args)
        return

    if section == "rbf":
        await _show_receipt_backfill(
            update, context, execute=bool(args and args[0] == "do")
        )
        return

    if section == "proof" and args and args[0].isdigit():
        order_id = int(args[0])
        payment = await db.fetchone(
            "SELECT * FROM payments WHERE order_id = ? AND proof_file_id IS NOT NULL "
            "ORDER BY id DESC LIMIT 1",
            (order_id,),
        )
        back = admin_kb.back_admin(f"adm:order:{order_id}", "⬅️ Detail Pesanan")
        if payment is None:
            await helpers.render(
                update.callback_query,
                "🖼️ <b>Bukti Pembayaran</b>\n\n"
                "Belum ada foto bukti untuk pesanan ini.",
                back,
            )
            return
        order = await db.fetchone(
            "SELECT invoice, total_price FROM orders WHERE id = ?", (order_id,)
        )
        caption = (
            "🖼️ <b>Bukti Pembayaran</b>\n\n"
            f"Invoice: <code>{esc(payment.get('invoice') or (order or {}).get('invoice') or '-')}</code>\n"
            f"Pengirim: <code>{esc(payment.get('sender_id') or payment.get('proof_chat_id') or '-')}</code>\n"
            f"Nominal: <b>{format_rupiah(payment.get('amount'))}</b>\n"
            f"Dikirim: {fmt_dt(payment.get('submitted_at'))}\n"
            f"Status: {esc(payment.get('status') or '-')}\n\n"
            "Tekan foto untuk memperbesar, lalu simpan bila perlu."
        )
        try:
            await context.bot.send_photo(
                chat_id=update.effective_chat.id,
                photo=str(payment["proof_file_id"]),
                caption=helpers.clip_html_text(caption, 1000),
                parse_mode=ParseMode.HTML,
            )
        except Exception:  # noqa: BLE001 - file lama bisa tidak tersedia
            logger.exception("Bukti pembayaran pesanan %s gagal dibuka.", order_id)
            await helpers.render(
                update.callback_query,
                "❌ <b>Bukti tidak dapat dibuka</b>\n\n"
                "File Telegram untuk bukti ini sudah tidak tersedia.",
                back,
            )
            return
        await helpers.render(
            update.callback_query,
            "🖼️ <b>Bukti Pembayaran Dikirim</b>\n\n"
            f"Invoice: <code>{esc((order or {}).get('invoice') or '-')}</code>\n"
            "Gunakan tombol di bawah untuk memverifikasi atau menolak pembayaran.",
            admin_kb.payment_review(order_id),
        )
        return

    if section == "home":
        await _show_dashboard(update, context)
        return

    if section == "stats":
        text = (
            "📈 <b>Statistik Penjualan</b>\n\n"
            "Pilih rentang laporan yang ingin dilihat. Angka dihitung dari "
            "pesanan yang pembayarannya sudah diverifikasi."
        )
        await helpers.render(update.callback_query, text, admin_kb.stats_menu())
        return

    if section == "report":
        days = int(args[0]) if args and args[0].isdigit() else 30
        await _show_report(update, context, days)
        return

    if section == "orders":
        if not args:
            await helpers.render(
                update.callback_query,
                "🔎 <b>Filter Pesanan</b>\n\nPilih filter daftar pesanan.",
                admin_kb.orders_filter(),
            )
            return
        filter_key = args[0]
        page = int(args[1]) if len(args) > 1 and args[1].isdigit() else 0
        await _show_orders(update, context, filter_key, page)
        return

    if section == "order" and args and args[0].isdigit():
        await _show_order(update, context, int(args[0]))
        return

    if section == "pay":
        if len(args) >= 2 and args[0] in ("ok", "no", "rs", "hist", "amt") and args[1].isdigit():
            action = args[0]
            order_id = int(args[1])
            if action == "hist":
                await _show_proof_history(update, context, order_id)
                return
            if action == "rs":
                context.user_data["admin_input"] = {
                    "kind": "resend_reason",
                    "order_id": order_id,
                }
                context.user_data["state"] = "admin_input"
                await helpers.render(
                    update.callback_query,
                    "🔁 <b>Minta Kirim Ulang Bukti</b>\n\n"
                    "Kirim catatan untuk pelanggan (contoh: <i>Foto bukti buram / "
                    "nominal tidak terbaca</i>).\n"
                    "Kirim <b>-</b> untuk catatan bawaan.\n\n"
                    "Pesanan tetap menunggu bukti baru pada invoice yang sama; "
                    "tidak ada pesanan atau struk baru.",
                    admin_kb.back_admin(f"adm:order:{order_id}", "⬅️ Detail Pesanan"),
                )
                return
            if action == "amt":
                context.user_data["admin_input"] = {
                    "kind": "received_amount",
                    "order_id": order_id,
                }
                context.user_data["state"] = "admin_input"
                await helpers.render(
                    update.callback_query,
                    "💵 <b>Catat Nominal Diterima</b>\n\n"
                    "Buka mutasi rekening/e-wallet, lalu kirim nominal yang "
                    "benar-benar masuk untuk invoice ini (contoh: "
                    "<code>30147</code>).\n\n"
                    "Bot akan membandingkannya dengan tagihan dan menandai "
                    "kekurangan atau kelebihan sebelum kamu menekan Verifikasi. "
                    "Foto bukti tetap harus diperiksa.",
                    admin_kb.back_admin(f"adm:order:{order_id}", "⬅️ Detail Pesanan"),
                )
                return
            if action == "ok":
                ok, message = await order_service.approve_payment(
                    context.bot, db, order_id, uid
                )
                await _show_order(
                    update, context, order_id, note=("✅ " if ok else "⚠️ ") + message
                )
            elif action == "no":
                context.user_data["admin_input"] = {
                    "kind": "reject_reason",
                    "order_id": order_id,
                }
                context.user_data["state"] = "admin_input"
                await helpers.render(
                    update.callback_query,
                    "❌ <b>Tolak Pembayaran</b>\n\n"
                    "Kirim alasan penolakan (contoh: <i>Bukti tidak sesuai / dana tidak masuk</i>).\n"
                    "Kirim <b>-</b> untuk alasan default.\n\n"
                    "Pesanan TIDAK akan diproses setelah ditolak.",
                    admin_kb.back_admin(f"adm:order:{order_id}", "⬅️ Detail Pesanan"),
                )
            else:
                await _show_order(update, context, order_id)
            return
        await _pending_payments(update, context)
        return

    if section == "fillid" and args and args[0].isdigit():
        order_id = int(args[0])
        context.user_data["admin_input"] = {
            "kind": "provider_id",
            "order_id": order_id,
        }
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            "🔵 <b>Isi ID Pesanan</b>\n\n"
            "Pakai aksi ini bila pesanan ternyata SUDAH ada di dashboard provider "
            "(hasil pemulihan pesanan macet). ID yang disimpan membuat pesanan "
            "tidak bisa dikirim ulang, jadi tidak terjadi pesanan dobel.\n\n"
            "Kirim ID pesanan provider, contoh: <code>12345678</code>.\n"
            "Ketik <b>batal</b> untuk membatalkan.",
            admin_kb.back_admin(f"adm:order:{order_id}", "⬅️ Detail Pesanan"),
        )
        return

    if section == "retry" and args and args[0].isdigit():
        order_id = int(args[0])
        ok, message = await order_service.submit_to_provider(context.bot, db, order_id)
        await _show_order(
            update, context, order_id, note=("✅ " if ok else "❌ ") + message
        )
        return

    if section == "sync" and args and args[0].isdigit():
        order_id = int(args[0])
        ok, message = await order_service.refresh_status(context.bot, db, order_id)
        await _show_order(
            update, context, order_id, note=("✅ " if ok else "⚠️ ") + message
        )
        return

    if section == "os" and len(args) >= 2 and args[0].isdigit():
        order_id = int(args[0])
        status = args[1]
        ok, message = await order_service.set_order_status(
            context.bot, db, order_id, status, uid
        )
        await _show_order(
            update, context, order_id, note=("✅ " if ok else "⚠️ ") + message
        )
        return

    if section == "refund" and args and args[0].isdigit():
        order_id = int(args[0])
        ok, message = await order_service.refund_balance(
            context.bot, db, order_id, uid, "Dikembalikan admin"
        )
        await _show_order(
            update, context, order_id, note=("✅ " if ok else "⚠️ ") + message
        )
        return

    if section == "cancel" and args and args[0].isdigit():
        order_id = int(args[0])
        context.user_data["admin_input"] = {
            "kind": "cancel_reason",
            "order_id": order_id,
        }
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            "⛔ <b>Batalkan Pesanan</b>\n\nKirim alasan pembatalan (atau <b>-</b> untuk default).",
            admin_kb.back_admin(f"adm:order:{order_id}", "⬅️ Detail Pesanan"),
        )
        return

    if section == "svc":
        await _route_services(update, context, args)
        return

    if section == "cats":
        await _route_categories(update, context, args)
        return

    if section == "price":
        if args and args[0] == "percent":
            context.user_data["admin_input"] = {"kind": "global_percent"}
            context.user_data["state"] = "admin_input"
            await helpers.render(
                update.callback_query,
                "％ <b>Markup Global Persen</b>\n\nKirim angka persen, contoh: <code>20</code> "
                "atau <code>12.5</code>.",
                admin_kb.back_admin("adm:price"),
            )
            return
        if args and args[0] == "fixed":
            context.user_data["admin_input"] = {"kind": "global_fixed"}
            context.user_data["state"] = "admin_input"
            await helpers.render(
                update.callback_query,
                "＋ <b>Markup Global Nominal</b>\n\nKirim nominal rupiah per 1.000, "
                "contoh: <code>500</code>.",
                admin_kb.back_admin("adm:price"),
            )
            return
        await _show_pricing(update, context)
        return

    if section == "prov":
        await _route_providers(update, context, args)
        return

    if section == "pm":
        await _route_methods(update, context, args)
        return

    if section == "users":
        page = int(args[0]) if args and args[0].isdigit() else 0
        await _show_users(update, context, page)
        return

    if section == "balhist":
        page = int(args[0]) if args and args[0].isdigit() else 0
        view = args[1] if len(args) > 1 and args[1] in ("list", "rekap") else "list"
        await _show_balance_history(update, context, page, view)
        return

    if section == "logs":
        page = int(args[0]) if args and args[0].isdigit() else 0
        await _show_system_logs(update, context, page)
        return

    if section == "user" and args and args[0].isdigit():
        await _show_user(update, context, int(args[0]))
        return

    if section == "bal" and args and args[0].isdigit():
        user_id = int(args[0])
        user = await db.fetchone("SELECT * FROM users WHERE id = ?", (user_id,))
        if not user:
            await helpers.render(
                update.callback_query, "Pengguna tidak ditemukan.", admin_kb.back_admin("adm:users:0")
            )
            return
        context.user_data["admin_input"] = {
            "kind": "user_balance",
            "user_id": user_id,
        }
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            "💰 <b>Tambah / Kurangi Saldo</b>\n\n"
            f"Pengguna: <b>{esc(user['full_name'] or user['username'] or user['telegram_id'])}"
            "</b>\n"
            f"Saldo sekarang: <b>{format_rupiah(user['balance'] or 0)}</b>\n\n"
            "Kirim nominal yang ditambahkan, contoh: <code>50000</code>.\n"
            "Untuk mengurangi saldo, beri tanda minus: <code>-10000</code>.\n"
            "Ketik <b>batal</b> untuk membatalkan.",
            admin_kb.back_admin(f"adm:user:{user_id}", "⬅️ Detail Pengguna"),
        )
        return

    if section == "user" and len(args) >= 2 and args[0] in ("b", "block") and args[1].isdigit():
        user_id = int(args[1])
        user = await db.fetchone("SELECT * FROM users WHERE id = ?", (user_id,))
        if user:
            new_state = 0 if user["is_blocked"] else 1
            await db.execute(
                "UPDATE users SET is_blocked = ? WHERE id = ?", (new_state, user_id)
            )
            await db.audit(uid, "user_block", f"{user_id} -> {new_state}")
        await _show_user(update, context, user_id)
        return

    if section == "bcast":
        count = int(
            await db.scalar("SELECT COUNT(*) FROM users WHERE is_blocked = 0", default=0)
        )
        context.user_data["admin_input"] = {"kind": "broadcast"}
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            "📢 <b>Broadcast Pesan</b>\n\n"
            f"Pesan akan dikirim ke <b>{count}</b> pengguna aktif.\n\n"
            "Kirim teks pesan sekarang (boleh memakai HTML dasar: <b>, <i>, <code>).\n"
            "Contoh: <code>🔧 Maintenance 22.00–23.00 WIB. Bot kembali normal "
            "setelah selesai.</code>\n"
            "Broadcast diproses di latar belakang, jadi kamu tetap bisa memakai "
            "menu admin sambil menunggu.",
            admin_kb.back_admin(),
        )
        return

    if section == "mut":
        await _show_bank_panel(update, context)
        return

    if section == "tks":
        action = args[0] if args else "home"
        if action == "key":
            context.user_data["admin_input"] = {"kind": "tokoshopp_key"}
            context.user_data["state"] = "admin_input"
            await helpers.render(
                update.callback_query,
                "🔑 <b>API Key TOKOSHOPP</b>\n\n"
                "Kirim API key dari dashboard TOKOSHOPP. Salin apa adanya, "
                "tanpa spasi.\n\n"
                "Pesan berisi key akan dihapus otomatis setelah disimpan.",
                admin_kb.back_admin("adm:tks", "⬅️ TOKOSHOPP"),
            )
            return
        if action == "test":
            await _test_tokoshopp(update, context)
            return
        if action == "add":
            await _enable_tokoshopp_method(update, context)
            return
        if action == "cara":
            await helpers.render(
                update.callback_query,
                "📖 <b>Cara Mendapatkan API Key TOKOSHOPP</b>\n\n"
                "1. Buka <a href=\"https://tokoshopp.web.id\">tokoshopp.web.id</a> "
                "dan masuk ke akun merchant.\n"
                "2. Buka menu API / Developer, lalu buat atau salin API key.\n"
                "3. Kirim key ke bot ini lewat tombol 🔑 Simpan / Perbarui API Key.\n"
                "4. Tekan 🧪 Tes Koneksi API untuk memastikan key diterima.\n\n"
                "Jangan pernah menempelkan API key ke chat selain lewat menu ini.",
                admin_kb.back_admin("adm:tks", "⬅️ TOKOSHOPP"),
            )
            return
        await _show_tokoshopp(update, context)
        return

    if section == "znp":
        action = args[0] if args else "home"
        prompts = {
            "merchant": (
                "zannpay_merchant",
                "🏷️ <b>Merchant ID ZANNPAY</b>\n\n"
                "Kirim Merchant ID dari dashboard ZANNPAY (contoh: ZNCLLIRA). "
                "Huruf besar dan angka, tanpa spasi.",
            ),
            "secret": (
                "zannpay_secret",
                "🔑 <b>Secret Key ZANNPAY</b>\n\n"
                "Kirim Secret Key dari dashboard ZANNPAY. Salin apa adanya, "
                "tanpa spasi.",
            ),
            "pin": (
                "zannpay_pin",
                "🔢 <b>PIN ZANNPAY</b>\n\n"
                "Kirim PIN 6 digit akun merchant. PIN hanya dipakai untuk "
                "membaca profil dan saldo saat tes koneksi.",
            ),
        }
        if action in prompts:
            kind, text = prompts[action]
            context.user_data["admin_input"] = {"kind": kind}
            context.user_data["state"] = "admin_input"
            await helpers.render(
                update.callback_query,
                text + "\n\nPesan berisi rahasia dihapus otomatis setelah disimpan.",
                admin_kb.back_admin("adm:znp", "⬅️ ZANNPAY"),
            )
            return
        if action == "test":
            await _test_zannpay(update, context)
            return
        if action == "add":
            await _enable_zannpay_method(update, context)
            return
        if action == "cara":
            await helpers.render(
                update.callback_query,
                "📖 <b>Cara Mendapatkan Kredensial ZANNPAY</b>\n\n"
                "1. Buka <a href=\"https://zannpay.com\">zannpay.com</a> dan "
                "masuk ke akun merchant.\n"
                "2. Buka menu API / Developer. Salin Merchant ID dan Secret Key.\n"
                "3. Kirim keduanya ke bot ini lewat tombol di menu ZANNPAY.\n"
                "4. Tekan 🧪 Tes Koneksi API untuk memastikan kredensial diterima.\n"
                "5. Isi WEBHOOK_URL atau ZANNPAY_CALLBACK_URL agar webhook "
                "pembayaran aktif. Tanpa URL publik, pembayaran tetap dicek "
                "berkala oleh bot.\n\n"
                "Jangan pernah menempelkan secret key ke chat selain lewat menu ini.",
                admin_kb.back_admin("adm:znp", "⬅️ ZANNPAY"),
            )
            return
        await _show_zannpay(update, context)
        return

    if section == "skp":
        action = args[0] if args else "home"
        prompts = {
            "key": (
                "sekalipay_key",
                "🔑 <b>API Key SekaliPay</b>\n\n"
                "Kirim API key dari dashboard SekaliPay (biasanya diawali "
                "<code>mk_</code>). Salin apa adanya, tanpa spasi.",
            ),
            "secret": (
                "sekalipay_secret",
                "🔒 <b>Secret Key SekaliPay</b>\n\n"
                "Kirim secret key dari dashboard SekaliPay (biasanya diawali "
                "<code>sk_</code>). Secret ini juga dipakai memeriksa webhook.",
            ),
            "whsec": (
                "sekalipay_webhook_secret",
                "🔐 <b>Webhook Secret SekaliPay</b> (opsional)\n\n"
                "Isi hanya bila halaman webhook SekaliPay menampilkan secret "
                "berbeda dari secret key API. Kosongkan bila memakai secret key API.",
            ),
            "code": (
                "sekalipay_code",
                "💳 <b>Kode Metode SekaliPay</b>\n\n"
                "Kirim kode metode yang aktif di akun merchant, misalnya "
                "<code>QRIS</code> atau <code>QRIS_SP</code>. Lihat daftar "
                "metode di dashboard SekaliPay.",
            ),
            "callback": (
                "sekalipay_callback",
                "🔗 <b>Callback URL SekaliPay</b>\n\n"
                "Kirim URL webhook publik, contoh "
                "<code>https://pay.domainanda.com/webhook/pay/sekalipay</code>.",
            ),
            "return": (
                "sekalipay_return",
                "↩️ <b>Return URL SekaliPay</b>\n\n"
                "Kirim URL halaman kembali setelah pembeli membayar. Alamat "
                "harus memakai domain yang terdaftar di SekaliPay.",
            ),
        }
        if action in prompts:
            kind, text = prompts[action]
            context.user_data["admin_input"] = {"kind": kind}
            context.user_data["state"] = "admin_input"
            await helpers.render(
                update.callback_query,
                text + "\n\nKetik /cancel untuk membatalkan.",
                admin_kb.back_admin("adm:skp", "⬅️ SEKALIPAY"),
            )
            return
        if action == "url":
            settings = await db.get_settings()
            callback = sekalipay_service.callback_url(settings) or "belum diatur"
            kembali = sekalipay_service.return_url(settings) or "bawaan dashboard"
            rows = [
                [admin_kb.btn("🔗 Callback URL", "adm:skp:callback", style="primary")],
                [admin_kb.btn("↩️ Return URL", "adm:skp:return", style="primary")],
                [admin_kb.btn("⬅️ SEKALIPAY", "adm:skp", style="primary")],
            ]
            await helpers.render(
                update.callback_query,
                "🔗 <b>Callback & Return URL</b>\n\n"
                f"Callback URL: <code>{esc(callback)}</code>\n"
                f"Return URL: <code>{esc(kembali)}</code>\n\n"
                "Callback menerima notifikasi pembayaran. Return mengembalikan "
                "pembeli ke toko setelah membayar.",
                admin_kb.kb(rows),
            )
            return
        if action == "test":
            await _test_sekalipay(update, context)
            return
        if action == "add":
            await _enable_sekalipay_method(update, context)
            return
        if action == "cara":
            await helpers.render(
                update.callback_query,
                "📖 <b>Cara Mendapatkan Kredensial SekaliPay</b>\n\n"
                "1. Buka <a href=\"https://merchant.sekalipay.com\">"
                "merchant.sekalipay.com</a> dan masuk ke akun merchant.\n"
                "2. Buka menu API Settings. Salin API key dan secret key.\n"
                "3. Kirim keduanya lewat tombol di menu SekaliPay.\n"
                "4. Tekan 🧪 Tes Koneksi API.\n"
                "5. Isi Callback URL publik agar pembayaran masuk otomatis.\n"
                "6. Aktifkan webhook pembayaran di tab Startup panel "
                "(PAY_WEBHOOK_ENABLED=1) dan buka port webhook.\n\n"
                "Jangan pernah menempelkan secret key ke chat selain lewat menu ini.",
                admin_kb.back_admin("adm:skp", "⬅️ SEKALIPAY"),
            )
            return
        await _show_sekalipay(update, context)
        return

    if section == "pk":
        await helpers.render(
            update.callback_query,
            "⚙️ <b>Payment Gateway</b>\n\n"
            "Pilih gateway pembayaran otomatis yang ingin diatur.",
            admin_kb.gateway_menu(),
        )
        return

    if section == "set":
        if args and args[0] == "anim":
            if len(args) == 1:
                await _show_animations(update, context)
                return
            anim_settings = await db.get_settings()
            if args[1] == "toggle":
                current = animations_service.is_enabled(anim_settings)
                await db.set_setting("animations_enabled", "0" if current else "1")
                await db.audit(uid, "animations_toggle", "off" if current else "on")
                await _show_animations(update, context)
                return
            if args[1] == "test":
                await animations_service.welcome(
                    context.bot, int(uid), anim_settings
                )
                await helpers.render(
                    update.callback_query,
                    "🎬 Media sambutan dicoba dikirim. Bila tidak muncul, isi dulu "
                    "GIF/sticker Sambutan /start dan pastikan animasi aktif.",
                    admin_kb.back_admin("adm:set:anim", "⬅️ Animasi"),
                )
                return
            if (
                len(args) >= 3
                and args[1] in ANIMATION_LABELS
                and args[2] in ("gif", "sticker")
            ):
                event, media_kind = args[1], args[2]
                if media_kind == "sticker" and event not in ANIMATION_STICKERS:
                    await helpers.render(
                        update.callback_query,
                        "Event ini hanya memakai GIF.",
                        admin_kb.back_admin("adm:set:anim", "⬅️ Animasi"),
                    )
                    return
                context.user_data["admin_input"] = {
                    "kind": "anim_media",
                    "media_event": event,
                    "media_kind": media_kind,
                }
                context.user_data["state"] = "admin_input"
                await helpers.render(
                    update.callback_query,
                    f"🎬 <b>Media {ANIMATION_LABELS[event]}</b>\n\n"
                    f"Jenis: <b>{'GIF' if media_kind == 'gif' else 'Sticker'}</b>\n\n"
                    "Kirim file medianya sekarang, atau kirim URL <code>https://…</code>.\n"
                    "Ketik <code>-</code> untuk mengosongkan media ini.",
                    admin_kb.back_admin("adm:set:anim", "⬅️ Animasi"),
                )
                return
            await _show_animations(update, context)
            return
        if args and args[0] == "banner":
            context.user_data["admin_input"] = {"kind": "menu_banner"}
            context.user_data["state"] = "admin_input"
            await helpers.render(
                update.callback_query,
                "🖼️ <b>Banner Menu Utama</b>\n\n"
                "Kirim <b>FOTO</b> (atau file gambar) yang mau dipakai sebagai banner "
                "menu utama. Boleh juga kirim URL <code>https://…</code>.\n\n"
                "Ketik <code>-</code> untuk kembali memakai banner bawaan proyek.",
                admin_kb.back_admin("adm:set", "⬅️ Pengaturan"),
            )
            return
        if args and args[0] == "banner_reset":
            await db.set_setting("menu_banner", "")
            await db.audit(uid, "menu_banner_reset")
            await _show_settings(update, context)
            return
        if args and args[0] == "k" and len(args) >= 2:
            key = args[1]
            if key not in SETTING_HINTS:
                await helpers.render(
                    update.callback_query, "Pengaturan tidak dikenal.", admin_kb.back_admin("adm:set")
                )
                return
            context.user_data["admin_input"] = {"kind": "setting", "key": key}
            context.user_data["state"] = "admin_input"
            await helpers.render(
                update.callback_query,
                f"⚙️ <b>Ubah Pengaturan</b>\n\n{SETTING_HINTS[key]}",
                admin_kb.back_admin("adm:set"),
            )
            return
        await _show_settings(update, context)
        return

    if section == "backup":
        try:
            path = await db.backup()
            await db.audit(uid, "db_backup", str(path.name))
            text = (
                "💾 <b>Backup Berhasil</b>\n\n"
                f"File: <code>{esc(path.name)}</code>\n"
                f"Folder: <code>{esc(str(BACKUP_DIR))}</code>"
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("Backup manual gagal.")
            text = f"❌ Backup gagal: {esc(exc)}"
        await helpers.render(update.callback_query, text, admin_kb.back_admin())
        return

    await _show_dashboard(update, context)


async def _route_services(
    update: Update, context: ContextTypes.DEFAULT_TYPE, args: "list[str]"
) -> None:
    db = get_db(context)
    if not args:
        await _show_services(update, context, 0, "all")
        return

    first = args[0]
    if first.isdigit():
        page = int(first)
        mode = args[1] if len(args) > 1 else "all"
        await _show_services(update, context, page, mode)
        return

    if first == "search":
        context.user_data["admin_input"] = {"kind": "svc_search"}
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            "🔍 Kirim kata kunci untuk mencari layanan (nama atau ID layanan).",
            admin_kb.back_admin("adm:svc:0:all"),
        )
        return

    if len(args) < 2 or not args[1].isdigit():
        await _show_services(update, context, 0, "all")
        return

    service_id = int(args[1])
    action = first

    if action == "d":
        await _show_service(update, context, service_id)
        return
    if action == "t":
        await _toggle_service(update, context, service_id)
        return
    if action in ("mp", "mf", "man"):
        kinds = {
            "mp": ("svc_percent", "Kirim markup persen untuk layanan ini (contoh: 15)."),
            "mf": ("svc_fixed", "Kirim markup nominal rupiah untuk layanan ini (contoh: 500)."),
            "man": ("svc_manual", "Kirim harga jual manual per 1.000 (contoh: 15000)."),
        }
        kind, hint = kinds[action]
        context.user_data["admin_input"] = {"kind": kind, "id": service_id}
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            f"✏️ <b>Pengaturan Layanan</b>\n\n{hint}",
            admin_kb.back_admin(f"adm:svc:d:{service_id}", "⬅️ Detail Layanan"),
        )
        return
    if action == "reset":
        await db.execute(
            "UPDATE services SET markup_percent = NULL, markup_fixed = NULL, "
            "manual_price = NULL WHERE id = ?",
            (service_id,),
        )
        await db.audit(update.effective_user.id, "service_markup_reset", str(service_id))
        await _show_service(update, context, service_id)
        return

    await _show_services(update, context, 0, "all")


async def _route_categories(
    update: Update, context: ContextTypes.DEFAULT_TYPE, args: "list[str]"
) -> None:
    db = get_db(context)
    if not args:
        await _show_categories(update, context, 0)
        return
    if args[0].isdigit():
        await _show_categories(update, context, int(args[0]))
        return
    if len(args) < 2 or not args[1].isdigit():
        await _show_categories(update, context, 0)
        return

    category_id = int(args[1])
    action = args[0]
    if action == "d":
        await _show_category(update, context, category_id)
        return
    if action == "t":
        await _toggle_category(update, context, category_id)
        return
    if action in ("mp", "mf"):
        kind = "cat_percent" if action == "mp" else "cat_fixed"
        hint = (
            "Kirim markup persen untuk kategori ini (contoh: 10)."
            if action == "mp"
            else "Kirim markup nominal rupiah untuk kategori ini (contoh: 250)."
        )
        context.user_data["admin_input"] = {"kind": kind, "id": category_id}
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            f"✏️ <b>Markup Kategori</b>\n\n{hint}",
            admin_kb.back_admin(f"adm:cats:d:{category_id}", "⬅️ Detail Kategori"),
        )
        return
    if action == "reset":
        await db.execute(
            "UPDATE categories SET markup_percent = NULL, markup_fixed = NULL WHERE id = ?",
            (category_id,),
        )
        await db.audit(
            update.effective_user.id, "category_markup_reset", str(category_id)
        )
        await _show_category(update, context, category_id)
        return
    await _show_categories(update, context, 0)


async def _show_key_picker(
    update: Update, context: ContextTypes.DEFAULT_TYPE, kind: str
) -> None:
    """Pilih provider yang API/Secret Key-nya mau diisi lewat tombol."""

    db = get_db(context)
    rows = await db.fetchall(
        "SELECT * FROM providers ORDER BY is_default DESC, name ASC LIMIT 20"
    )
    label = "API Key" if kind == "key" else "Secret Key"
    text = (
        f"🔑 <b>Tambah/Perbarui {label}</b>\n\n"
        "Pilih API SMM di bawah, lalu kirim nilainya sebagai pesan biasa. "
        "Pesan berisi kunci akan dihapus otomatis setelah disimpan."
    )
    if not rows:
        text += "\n\nBelum ada API SMM. Tambahkan dulu lewat tombol ➕ Tambah API SMM."
    await helpers.render(
        update.callback_query, text, admin_kb.provider_key_picker(rows, kind)
    )


async def _route_providers(
    update: Update, context: ContextTypes.DEFAULT_TYPE, args: "list[str]"
) -> None:
    db = get_db(context)
    if not args:
        await _show_providers(update, context, 0)
        return
    if args[0].isdigit():
        await _show_providers(update, context, int(args[0]))
        return
    if args[0] == "add":
        context.user_data["admin_input"] = {"kind": "provider_add"}
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            "➕ <b>Tambah API SMM</b>\n\n"
            "Pintasan API SMM bawaan — cukup kirim API Key dan Secret Key:\n"
            "<code>API_KEY|SECRET_KEY</code>\n"
            "(nama, URL, dan adapter diisi otomatis)\n\n"
            "Format lengkap (API SMM lain):\n"
            "<code>Nama|URL|API_KEY|SECRET_KEY|adapter|config_json</code>\n\n"
            "• SECRET_KEY hanya untuk API SMM yang memerlukannya.\n"
            "• adapter opsional: <code>standard</code>, <code>perfectpanel</code>, "
            "atau <code>custom</code>.\n"
            "• URL <code>pusatpanelsmm.com</code> otomatis memakai adapter bawaan.\n"
            "• config_json opsional, contoh:\n"
            '<code>{"actions": {"services": "services", "add": "order"}}</code>\n\n'
            "Contoh API SMM bawaan:\n"
            "<code>SMMUtama|https://pusatpanelsmm.com/api/json.php|API_KEY|SECRET_KEY|pusatpanel</code>\n\n"
            "Contoh minimal:\n<code>TokoSMM|https://smm.com/api/v2|abc123</code>",
            admin_kb.back_admin("adm:prov"),
        )
        return

    if args[0] == "pick" and len(args) >= 2 and args[1] in ("key", "secret"):
        await _show_key_picker(update, context, args[1])
        return

    if len(args) < 2 or not args[1].isdigit():
        await _show_providers(update, context, 0)
        return

    provider_id = int(args[1])
    action = args[0]
    if action == "d":
        await _show_provider(update, context, provider_id)
        return
    if action == "test":
        await _test_provider(update, context, provider_id)
        return
    if action == "sync":
        await _sync_provider(update, context, provider_id)
        return
    if action == "bal":
        await _provider_balance(update, context, provider_id)
        return
    if action in ("url", "key", "secret", "cfg"):
        kind_map = {
            "url": ("provider_url", "Kirim URL API SMM (https://...)."),
            "key": (
                "provider_key",
                "Kirim API Key yang baru. Pesan berisi kunci akan "
                "dihapus otomatis setelah disimpan.",
            ),
            "secret": (
                "provider_secret",
                "Kirim SECRET KEY yang baru. Pesan berisi kunci akan "
                "dihapus otomatis setelah disimpan.",
            ),
            "cfg": (
                "provider_config",
                "Kirim nama adapter saja (<code>standard</code> / <code>perfectpanel</code>) "
                "atau JSON config lengkap.",
            ),
        }
        kind, hint = kind_map[action]
        context.user_data["admin_input"] = {"kind": kind, "id": provider_id}
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            f"✏️ <b>Ubah API SMM</b>\n\n{hint}",
            admin_kb.back_admin(f"adm:prov:d:{provider_id}", "⬅️ Detail API SMM"),
        )
        return
    if action == "def":
        await db.execute("UPDATE providers SET is_default = 0")
        await db.execute(
            "UPDATE providers SET is_default = 1 WHERE id = ?", (provider_id,)
        )
        await db.audit(update.effective_user.id, "provider_default", str(provider_id))
        await _show_provider(update, context, provider_id)
        return
    if action == "t":
        provider = await db.fetchone(
            "SELECT * FROM providers WHERE id = ?", (provider_id,)
        )
        if provider:
            new_state = 0 if provider["is_active"] else 1
            await db.execute(
                "UPDATE providers SET is_active = ? WHERE id = ?", (new_state, provider_id)
            )
            await db.audit(
                update.effective_user.id, "provider_toggle", f"{provider_id} -> {new_state}"
            )
        await _show_provider(update, context, provider_id)
        return

    await _show_providers(update, context, 0)


async def _route_methods(
    update: Update, context: ContextTypes.DEFAULT_TYPE, args: "list[str]"
) -> None:
    db = get_db(context)
    if not args:
        await _show_methods(update, context, 0)
        return
    if args[0].isdigit():
        await _show_methods(update, context, int(args[0]))
        return
    if args[0] == "qris":
        await _add_qris_method(update, context)
        return
    if args[0] == "add":
        context.user_data["admin_input"] = {"kind": "pm_add"}
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            "➕ <b>Tambah Metode Pembayaran</b>\n\n"
            "Format: <code>jenis|label|detail|instruksi</code>\n"
            "Jenis: <code>bank</code>, <code>qris</code>, <code>ewallet</code>, <code>other</code>\n"
            "Instruksi opsional (dipakai bila diisi).\n\n"
            "Contoh:\n"
            "<code>bank|BCA 1234567890|a.n. Nama Pemilik|Transfer sesuai nominal lalu kirim bukti</code>\n"
            "<code>qris|QRIS All Payment|Scan QRIS di bawah ini</code>",
            admin_kb.back_admin("adm:pm"),
        )
        return

    if len(args) < 2 or not args[1].isdigit():
        await _show_methods(update, context, 0)
        return

    method_id = int(args[1])
    action = args[0]
    if action == "d":
        await _show_method(update, context, method_id)
        return
    if action == "t":
        method = await db.fetchone(
            "SELECT * FROM payment_methods WHERE id = ?", (method_id,)
        )
        if method:
            new_state = 0 if method["is_active"] else 1
            await db.execute(
                "UPDATE payment_methods SET is_active = ? WHERE id = ?",
                (new_state, method_id),
            )
            await db.audit(
                update.effective_user.id, "payment_method_toggle", f"{method_id} -> {new_state}"
            )
        await _show_method(update, context, method_id)
        return
    if action == "e":
        context.user_data["admin_input"] = {"kind": "pm_edit", "id": method_id}
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            "✏️ <b>Ubah Metode</b>\n\n"
            "Kirim <code>label|detail</code>.\n"
            "Contoh: <code>BCA|No. Rek 9876543210 a.n. Nama Pemilik</code>",
            admin_kb.back_admin(f"adm:pm:d:{method_id}", "⬅️ Detail Metode"),
        )
        return
    if action == "instr":
        context.user_data["admin_input"] = {"kind": "pm_instructions", "id": method_id}
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            "📝 <b>Instruksi Pembayaran</b>\n\n"
            "Kirim instruksi yang akan ditampilkan ke pembeli untuk metode ini.\n"
            "Kirim <b>-</b> untuk mengosongkan (memakai instruksi bawaan).",
            admin_kb.back_admin(f"adm:pm:d:{method_id}", "⬅️ Detail Metode"),
        )
        return
    if action == "img":
        context.user_data["admin_input"] = {"kind": "pm_image", "id": method_id}
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            "🖼️ <b>Ganti Gambar QRIS</b>\n\nKirim FOTO/gambar QRIS ke chat ini.",
            admin_kb.back_admin(f"adm:pm:d:{method_id}", "⬅️ Detail Metode"),
        )
        return
    if action == "del":
        await helpers.render(
            update.callback_query,
            "🗑️ <b>Hapus Metode?</b>\n\nMetode akan dihapus permanen. Pesanan lama "
            "tetap menyimpan label metode yang dipakai.",
            admin_kb.confirm_delete(
                f"adm:pm:d:{method_id}", f"adm:pm:delok:{method_id}"
            ),
        )
        return
    if action == "delok":
        await db.execute("DELETE FROM payment_methods WHERE id = ?", (method_id,))
        await db.audit(update.effective_user.id, "payment_method_deleted", str(method_id))
        await _show_methods(update, context, 0)
        return

    await _show_methods(update, context, 0)


async def _userbot_input(
    update: Update, context: ContextTypes.DEFAULT_TYPE, kind: str, text: str
) -> None:
    """Terima nomor, kode OTP, atau password 2FA untuk login userbot."""

    db = get_db(context)
    uid = int(update.effective_user.id)
    back = admin_kb.back_admin("adm:ub", "⬅️ Userbot")

    if kind == "ub_api_id":
        ok, message = await userbot_service.set_api_id(db, uid, text)
        if not ok:
            await _reply(update, f"❌ {esc(message)}", back)
            return
        context.user_data["admin_input"] = {"kind": "ub_api_hash"}
        context.user_data["state"] = "admin_input"
        await _reply(
            update,
            "✅ " + esc(message) + "\n\n🔑 <b>Langkah 2</b>\nKirim <b>API Hash</b> "
            "(32 huruf/angka) dari halaman yang sama. Pesan ini akan dihapus.",
            back,
        )
        return

    if kind == "ub_api_hash":
        await _delete_secret_input(update)
        ok, message = await userbot_service.set_api_hash(db, uid, text)
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        if not ok:
            await _reply(update, f"❌ {esc(message)}", back)
            return
        await _show_userbot(update, context)
        return

    if kind == "ub_owner":
        candidate, error = await userbot_service.owner_candidate(db, text)
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        if candidate is None:
            await _reply(update, f"❌ {esc(error)}", back)
            return
        owner_value = int(candidate["id"])
        if not owner_value:
            await _reply(
                update,
                "♻️ <b>Konfirmasi Reset Owner</b>\n\n"
                "ID owner akan dikembalikan ke nilai .env / admin pertama.",
                admin_kb.confirm_owner("adm:ub:ownerset:0", reset=True),
            )
            return
        name = esc(candidate["full_name"] or "-")
        username = (
            "@" + esc(candidate["username"])
            if candidate["username"]
            else "-"
        )
        await _reply(
            update,
            "👤 <b>Konfirmasi Owner</b>\n\n"
            f"ID: <code>{owner_value}</code>\n"
            f"Nama: <b>{name}</b>\n"
            f"Username: {username}\n\n"
            "Periksa lagi. Setelah disimpan, akun ini menjadi owner dan "
            "mendapat semua hak admin.",
            admin_kb.confirm_owner(f"adm:ub:ownerset:{owner_value}"),
        )
        return

    if kind == "ub_phone":
        phone = "".join(ch for ch in text if ch.isdigit() or ch == "+")
        if not (
            phone.startswith("+")
            and phone[1:].isdigit()
            and 8 <= len(phone[1:]) <= 15
        ):
            await _reply(
                update,
                "❌ Nomor tidak valid. Pakai format internasional, contoh "
                "<code>+628123456789</code>.",
                back,
            )
            return
        await _delete_secret_input(update)
        ok, message = await userbot_service.request_code(db, uid, phone)
        if not ok:
            await _reply(update, f"❌ {esc(message)}", admin_kb.userbot_qr())
            return
        context.user_data["ub_phone"] = phone
        context.user_data["admin_input"] = {"kind": "ub_code"}
        context.user_data["state"] = "admin_input"
        await _reply(
            update,
            "✅ "
            + esc(message)
            + "\n\n📨 <b>Langkah 2</b>\nKirim kode OTP dari aplikasi Telegram.",
            back,
        )
        return

    if kind == "ub_code":
        code = "".join(ch for ch in text if ch.isdigit())
        await _delete_secret_input(update)
        if not 3 <= len(code) <= 10:
            await _reply(update, "❌ Kode OTP tidak valid. Coba lagi.", back)
            return
        state, message = await userbot_service.submit_code(
            db, uid, code, context.bot
        )
        if state == "password":
            context.user_data["admin_input"] = {"kind": "ub_pass"}
            context.user_data["state"] = "admin_input"
            await _reply(
                update,
                "🔐 <b>Langkah 3</b>\n\n"
                + esc(message)
                + "\nKirim password 2FA akun tersebut.",
                back,
            )
            return
        if state == "active":
            context.user_data.pop("admin_input", None)
            context.user_data.pop("state", None)
            context.user_data.pop("ub_phone", None)
            await _reply(update, esc(message), admin_kb.userbot_menu(True))
            return
        await _reply(update, "❌ " + esc(message), admin_kb.userbot_qr())
        return

    if kind == "ub_pass":
        password = text
        await _delete_secret_input(update)
        if not password:
            await _reply(update, "❌ Password kosong. Coba lagi.", back)
            return
        state, message = await userbot_service.submit_password(
            db, uid, password, context.bot
        )
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        context.user_data.pop("ub_phone", None)
        if state == "active":
            await _reply(update, esc(message), admin_kb.userbot_menu(True))
            return
        await _reply(update, "❌ " + esc(message), admin_kb.userbot_qr())


# --------------------------------------------------------- input teks admin
async def handle_admin_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    pending = context.user_data.get("admin_input") or {}
    if not is_admin(update.effective_user.id) or not pending:
        return False

    db = get_db(context)
    uid = int(update.effective_user.id)
    text = (update.effective_message.text or "").strip()
    kind = pending.get("kind")

    if text.lower() in ("/cancel", "cancel", "batal"):
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        if str(kind or "").startswith("ub_"):
            await userbot_service.cancel_login(db, context.bot, uid)
        await _reply(update, "❌ Dibatalkan.", admin_kb.back_admin())
        return True

    async def done(message: str, kb=None) -> None:
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await _reply(update, f"✅ {message}", kb or admin_kb.back_admin())
        await db.audit(uid, kind or "admin_input", message[:200])
        await _saved_animation(update, context)


    async def fail(message: str, kb=None) -> None:
        await _reply(update, f"❌ {message}", kb or admin_kb.back_admin())

    if not await _input_allowed(db, uid, str(kind or "")):
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await fail("Kamu tidak punya hak untuk menyelesaikan aksi ini.")
        return True

    if kind in (
        "ub_api_id",
        "ub_api_hash",
        "ub_owner",
        "ub_phone",
        "ub_code",
        "ub_pass",
    ):
        if not is_owner(uid):
            await fail("Userbot hanya untuk owner.")
            return True
        await _userbot_input(update, context, kind, text)
        return True

    # Input khusus layanan nokos (API key, kurs, markup, alasan).
    from admin import nokos_panel

    if await nokos_panel.handle_text(update, context):
        return True

    # Input pengaturan channel & kelola chat.
    from admin import channel_panel

    if await channel_panel.handle_text(update, context):
        return True

    # ------------------------------------- SekaliPay Reseller (katalog & order)
    from admin import skp_panel

    if kind and str(kind).startswith("skp_"):
        if await skp_panel.handle_text(update, context):
            return True

    # ------------------------------------------------------------ TOKOSHOPP
    if kind == "tokoshopp_key":
        key = tokoshopp_service.clean_api_key(text)
        if not tokoshopp_service.is_valid_api_key(key):
            await fail(
                "API key tidak valid. Salin API key dari dashboard TOKOSHOPP "
                "lalu kirim ulang.",
                admin_kb.back_admin("adm:tks", "⬅️ TOKOSHOPP"),
            )
            return True
        # Key baru menimpa key lama; disimpan terenkripsi, tidak pernah di log.
        await db.set_setting("tokoshopp_api_key", secretbox.seal(key))
        await db.set_setting("tokoshopp_api_key_updated_at", utc_iso())
        await db.set_setting("tokoshopp_status", "")
        await db.audit(uid, "tokoshopp_api_key", "diperbarui")
        await _finish_secret_input(
            update,
            context,
            "API key TOKOSHOPP",
            admin_kb.back_admin("adm:tks", "⬅️ TOKOSHOPP"),
        )
        return True

    # -------------------------------------------------------------- ZANNPAY
    if kind == "zannpay_merchant":
        merchant = zannpay_service.clean_merchant(text)
        if not zannpay_service.is_valid_merchant(merchant):
            await fail(
                "Merchant ID tidak valid. Gunakan huruf dan angka, 3-32 "
                "karakter (contoh: ZNCLLIRA).",
                admin_kb.back_admin("adm:znp", "⬅️ ZANNPAY"),
            )
            return True
        await db.set_setting("zannpay_merchant", merchant)
        await db.set_setting("zannpay_status", "")
        await db.audit(uid, "zannpay_merchant", "diperbarui")
        await _finish_secret_input(
            update,
            context,
            "Merchant ID ZANNPAY",
            admin_kb.back_admin("adm:znp", "⬅️ ZANNPAY"),
        )
        return True

    if kind == "zannpay_secret":
        secret = zannpay_service.clean_text(text)
        if not zannpay_service.is_valid_secret(secret):
            await fail(
                "Secret key tidak valid. Salin Secret Key dari dashboard "
                "ZANNPAY lalu kirim ulang.",
                admin_kb.back_admin("adm:znp", "⬅️ ZANNPAY"),
            )
            return True
        await db.set_setting("zannpay_secret_key", secretbox.seal(secret))
        await db.set_setting("zannpay_secret_key_updated_at", utc_iso())
        await db.set_setting("zannpay_status", "")
        await db.audit(uid, "zannpay_secret_key", "diperbarui")
        await _finish_secret_input(
            update,
            context,
            "Secret Key ZANNPAY",
            admin_kb.back_admin("adm:znp", "⬅️ ZANNPAY"),
        )
        return True

    if kind == "zannpay_pin":
        pin = zannpay_service.clean_text(text)
        if not zannpay_service.is_valid_pin(pin):
            await fail(
                "PIN harus 6 angka.",
                admin_kb.back_admin("adm:znp", "⬅️ ZANNPAY"),
            )
            return True
        await db.set_setting("zannpay_pin", secretbox.seal(pin))
        await db.set_setting("zannpay_status", "")
        await db.audit(uid, "zannpay_pin", "diperbarui")
        await _finish_secret_input(
            update,
            context,
            "PIN ZANNPAY",
            admin_kb.back_admin("adm:znp", "⬅️ ZANNPAY"),
        )
        return True

    # ------------------------------------------------------------ SEKALIPAY
    if kind in ("sekalipay_key", "sekalipay_secret", "sekalipay_webhook_secret"):
        value = sekalipay_service.clean_text(text)
        if not sekalipay_service.is_valid_key(value):
            await fail(
                "Kunci tidak valid. Salin API/secret key SekaliPay lalu kirim ulang.",
                admin_kb.back_admin("adm:skp", "⬅️ SEKALIPAY"),
            )
            return True
        setting = {
            "sekalipay_key": "sekalipay_api_key",
            "sekalipay_secret": "sekalipay_secret_key",
            "sekalipay_webhook_secret": "sekalipay_webhook_secret",
        }[kind]
        label = {
            "sekalipay_key": "API key SekaliPay",
            "sekalipay_secret": "Secret key SekaliPay",
            "sekalipay_webhook_secret": "Webhook secret SekaliPay",
        }[kind]
        await db.set_setting(setting, secretbox.seal(value))
        await db.set_setting(f"{setting}_updated_at", utc_iso())
        await db.set_setting("sekalipay_status", "")
        await db.audit(uid, kind, "diperbarui")
        await _finish_secret_input(
            update,
            context,
            label,
            admin_kb.back_admin("adm:skp", "⬅️ SEKALIPAY"),
        )
        return True

    if kind == "sekalipay_code":
        code = sekalipay_service.clean_text(text).upper()
        if not re.fullmatch(r"[A-Z0-9_]{2,32}", code):
            await fail(
                "Kode metode tidak valid. Contoh: QRIS atau QRIS_SP.",
                admin_kb.back_admin("adm:skp", "⬅️ SEKALIPAY"),
            )
            return True
        await db.set_setting("sekalipay_payment_code", code)
        await db.set_setting("sekalipay_status", "")
        await done(
            "Kode metode SekaliPay disimpan.",
            admin_kb.back_admin("adm:skp", "⬅️ SEKALIPAY"),
        )
        return True

    if kind in ("sekalipay_callback", "sekalipay_return"):
        url = text.strip()
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.netloc:
            await fail(
                "URL harus memakai https dan lengkap, contoh "
                "https://pay.domainanda.com/webhook/pay/sekalipay.",
                admin_kb.back_admin("adm:skp", "⬅️ SEKALIPAY"),
            )
            return True
        setting = (
            "sekalipay_callback_url"
            if kind == "sekalipay_callback"
            else "sekalipay_return_url"
        )
        await db.set_setting(setting, url)
        await db.set_setting("sekalipay_status", "")
        await done(
            "URL SekaliPay disimpan.",
            admin_kb.back_admin("adm:skp", "⬅️ SEKALIPAY"),
        )
        return True

    # ------------------------------------------------------------- markup    # ------------------------------------------------------------- markup
    if kind == "global_percent":
        value = validators.parse_percent(text)
        if value is None:
            await fail("Persen tidak valid. Contoh: 20 atau 12.5")
            return True
        await db.set_setting("markup_percent", _dec(value))
        await done("Markup global persen disimpan.", admin_kb.back_admin("adm:price"))
        return True

    if kind == "global_fixed":
        value = validators.parse_amount(text)
        if value is None:
            await fail("Nominal tidak valid. Contoh: 500")
            return True
        await db.set_setting("markup_fixed", _dec(value))
        await done("Markup global nominal disimpan.", admin_kb.back_admin("adm:price"))
        return True

    if kind in ("cat_percent", "cat_fixed", "svc_percent", "svc_fixed", "svc_manual"):
        target_id = int(pending.get("id") or 0)
        table = "categories" if kind.startswith("cat_") else "services"
        column_map = {
            "cat_percent": "markup_percent",
            "cat_fixed": "markup_fixed",
            "svc_percent": "markup_percent",
            "svc_fixed": "markup_fixed",
            "svc_manual": "manual_price",
        }
        column = column_map[kind]
        if kind.endswith("_percent"):
            value = validators.parse_percent(text)
            if value is None:
                await fail("Persen tidak valid. Contoh: 15")
                return True
        elif kind == "svc_manual":
            value = validators.parse_price(text)
            if value is None:
                await fail("Harga manual tidak valid. Contoh: 15000")
                return True
        else:
            value = validators.parse_amount(text)
            if value is None:
                await fail("Nominal tidak valid. Contoh: 500")
                return True

        exists = await db.fetchone(f"SELECT id FROM {table} WHERE id = ?", (target_id,))
        if not exists:
            await fail("Data tidak ditemukan.")
            return True
        await db.execute(
            f"UPDATE {table} SET {column} = ? WHERE id = ?", (_dec(value), target_id)
        )
        back = (
            f"adm:cats:d:{target_id}"
            if table == "categories"
            else f"adm:svc:d:{target_id}"
        )
        await done(
            f"Pengaturan disimpan ({column} = {_dec(value)}).",
            admin_kb.back_admin(back, "⬅️ Kembali"),
        )
        return True

    # ----------------------------------------------------------- provider
    if kind == "provider_add":
        parts = [part.strip() for part in text.split("|")]
        api_secret = ""
        adapter = ""
        config_raw = "{}"
        if len(parts) == 1:
            await fail(
                "Format salah. Untuk API SMM bawaan cukup: API_KEY|SECRET_KEY\n"
                "Untuk API SMM lain: Nama|URL|API_KEY|SECRET_KEY|adapter|config_json",
                admin_kb.back_admin("adm:prov"),
            )
            return True
        if len(parts) == 2:
            # Pintasan PusatPanelSMM: cukup API key + secret key.
            name, url, api_key = "SMMUtama", PUSATPANEL_URL, parts[0]
            api_secret, adapter = parts[1], "pusatpanel"
        else:
            name, url, api_key = parts[0], parts[1], parts[2]
            rest = parts[3:]
            if rest:
                if rest[0].lower() in PROVIDER_ADAPTERS:
                    # Format lama: Nama|URL|KEY|adapter|config
                    adapter = rest[0].lower()
                    if len(rest) > 1 and rest[1]:
                        config_raw = rest[1]
                else:
                    # Format baru: Nama|URL|KEY|secret|adapter|config
                    api_secret = rest[0]
                    if len(rest) > 1 and rest[1]:
                        adapter = rest[1].lower()
                    if len(rest) > 2 and rest[2]:
                        config_raw = rest[2]
            if not adapter:
                adapter = _detect_adapter(url)
        if not name or len(name) > 80:
            await fail("Nama API SMM tidak valid.")
            return True
        if not _valid_url(url):
            await fail("URL API tidak valid (harus http:// atau https://).")
            return True
        if len(api_key) < 4:
            await fail("API Key terlalu pendek.")
            return True
        if adapter not in PROVIDER_ADAPTERS:
            await fail(
                "Adapter tidak dikenal. Gunakan " + " / ".join(PROVIDER_ADAPTERS) + "."
            )
            return True
        if adapter == "pusatpanel" and len(api_secret) < 4:
            await fail(
                "Adapter API SMM bawaan membutuhkan SECRET KEY.\n"
                "Format: Nama|URL|API_KEY|SECRET_KEY|adapter"
            )
            return True
        try:
            config = json.loads(config_raw)
        except ValueError:
            await fail("config_json bukan JSON valid.")
            return True
        if not isinstance(config, dict):
            await fail("config_json harus berupa objek JSON.")
            return True

        count = int(await db.scalar("SELECT COUNT(*) FROM providers", default=0))
        await db.execute(
            "INSERT INTO providers(name, api_url, api_key, api_secret, adapter, extra_config, "
            "is_active, is_default, created_at) VALUES(?, ?, ?, ?, ?, ?, 1, ?, ?)",
            (
                name,
                url,
                api_key,
                api_secret or None,
                adapter,
                json.dumps(config),
                1 if count == 0 else 0,
                utc_iso(),
            ),
        )
        await done(
            "API SMM ditambahkan. Lakukan Tes Koneksi lalu Sinkron Layanan.",
            admin_kb.back_admin("adm:prov"),
        )
        return True

    if kind in ("provider_url", "provider_key", "provider_secret", "provider_config"):
        provider_id = int(pending.get("id") or 0)
        provider = await db.fetchone(
            "SELECT * FROM providers WHERE id = ?", (provider_id,)
        )
        if not provider:
            await fail("API SMM tidak ditemukan.")
            return True
        if kind == "provider_url":
            if not _valid_url(text):
                await fail("URL tidak valid (harus http:// atau https://).")
                return True
            await db.execute(
                "UPDATE providers SET api_url = ? WHERE id = ?", (text, provider_id)
            )
            message = "URL API diperbarui."
        elif kind in ("provider_key", "provider_secret"):
            column = "api_key" if kind == "provider_key" else "api_secret"
            label = "API Key" if kind == "provider_key" else "Secret Key"
            if len(text) < 4:
                await fail(f"{label} terlalu pendek.")
                return True
            await db.execute(
                f"UPDATE providers SET {column} = ? WHERE id = ?", (text, provider_id)
            )
            await db.audit(uid, f"{kind}_updated", f"provider:{provider_id}")
            await _finish_secret_input(
                update,
                context,
                f"{label} provider",
                admin_kb.back_admin(f"adm:prov:d:{provider_id}", "⬅️ Detail API SMM"),
            )
            return True
        else:
            adapter = text.strip().lower()
            config_text = None
            if text.startswith("{"):
                try:
                    parsed = json.loads(text)
                except ValueError:
                    await fail("JSON config tidak valid.")
                    return True
                if not isinstance(parsed, dict):
                    await fail("Config harus berupa objek JSON.")
                    return True
                config_text = json.dumps(parsed)
                adapter = str(provider["adapter"])
            elif adapter not in PROVIDER_ADAPTERS:
                await fail(
                    "Gunakan " + " / ".join(PROVIDER_ADAPTERS) + " atau JSON config."
                )
                return True
            if config_text is None:
                await db.execute(
                    "UPDATE providers SET adapter = ? WHERE id = ?", (adapter, provider_id)
                )
            else:
                await db.execute(
                    "UPDATE providers SET extra_config = ? WHERE id = ?",
                    (config_text, provider_id),
                )
            message = "Konfigurasi provider diperbarui."
        await done(
            message, admin_kb.back_admin(f"adm:prov:d:{provider_id}", "⬅️ Detail API SMM")
        )
        return True

    # ------------------------------------------------------ payment methods
    if kind == "pm_add":
        parts = text.split("|", 3)
        if len(parts) < 3:
            await fail(
                "Format salah. Gunakan: jenis|label|detail|instruksi",
                admin_kb.back_admin("adm:pm"),
            )
            return True
        instructions = parts[3].strip() if len(parts) > 3 else ""
        method_kind, label, details = (part.strip() for part in parts[:3])
        if method_kind not in ("bank", "qris", "ewallet", "other"):
            await fail("Jenis harus bank / qris / ewallet / other.")
            return True
        if not label or not details:
            await fail("Label dan detail wajib diisi.")
            return True
        order = int(await db.scalar("SELECT COUNT(*) FROM payment_methods", default=0))
        await db.execute(
            "INSERT INTO payment_methods(kind, label, details, instructions, is_active, "
            "sort_order, created_at) VALUES(?, ?, ?, ?, 1, ?, ?)",
            (
                method_kind,
                label[:80],
                details[:1000],
                instructions[:1000],
                order,
                utc_iso(),
            ),
        )
        await done(
            "Metode pembayaran ditambahkan.",
            admin_kb.back_admin("adm:pm", "⬅️ Metode Pembayaran"),
        )
        return True

    if kind == "pm_edit":
        method_id = int(pending.get("id") or 0)
        parts = text.split("|", 1)
        if len(parts) < 2:
            await fail("Format salah. Gunakan: label|detail")
            return True
        label, details = parts[0].strip(), parts[1].strip()
        if not label or not details:
            await fail("Label dan detail wajib diisi.")
            return True
        await db.execute(
            "UPDATE payment_methods SET label = ?, details = ? WHERE id = ?",
            (label[:80], details[:1000], method_id),
        )
        await done(
            "Metode pembayaran diperbarui.",
            admin_kb.back_admin(f"adm:pm:d:{method_id}", "⬅️ Detail Metode"),
        )
        return True

    if kind == "pm_instructions":
        method_id = int(pending.get("id") or 0)
        value = "" if text.strip() == "-" else text
        await db.execute(
            "UPDATE payment_methods SET instructions = ? WHERE id = ?",
            (value[:1000], method_id),
        )
        await db.audit(uid, "payment_method_instructions", str(method_id))
        await done(
            "Instruksi pembayaran diperbarui.",
            admin_kb.back_admin(f"adm:pm:d:{method_id}", "⬅️ Detail Metode"),
        )
        return True

    # ------------------------------------------------------------- broadcast
    if kind == "broadcast":
        if len(text) < 3:
            await fail("Pesan terlalu pendek.")
            return True
        users = await db.fetchall("SELECT telegram_id FROM users WHERE is_blocked = 0")
        targets = notify.clean_targets([row.get("telegram_id") for row in users])
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        if not targets:
            await _reply(
                update,
                "❌ Belum ada pengguna aktif yang bisa dikirimi broadcast.",
                admin_kb.back_admin(),
            )
            return True
        admin_chat = update.effective_chat.id
        total = len(targets)
        await _reply(
            update,
            "📢 <b>Broadcast dimulai</b>\n\n"
            f"Pesan dikirim ke <b>{total}</b> pengguna aktif dengan jeda "
            "anti-flood. Proses berjalan di latar belakang supaya bot tetap "
            "melayani pengguna lain; progres dan ringkasan dikirim ke chat ini.",
            admin_kb.back_admin(),
        )
        await db.audit(uid, "broadcast_start", f"total={total}")
        last_progress = {"at": 0.0}

        async def _progress(done: int, count: int, ok: int, failed: int) -> None:
            moment = time.monotonic()
            if done < count and moment - last_progress["at"] < BROADCAST_PROGRESS_INTERVAL:
                return
            last_progress["at"] = moment
            await notify.send(
                context.bot,
                admin_chat,
                "⏳ <b>Broadcast berjalan</b>\n\n"
                f"Terkirim: <b>{ok}</b>\n"
                f"Gagal: <b>{failed}</b>\n"
                f"Progres: <b>{done}/{count}</b>",
            )

        async def _run_broadcast() -> None:
            try:
                ok, failed, plain = await notify.broadcast(
                    context.bot, targets, text, on_progress=_progress
                )
            except Exception:  # noqa: BLE001 - laporkan, jangan gagal diam-diam
                logger.exception("Broadcast pesan admin gagal.")
                await notify.send(
                    context.bot,
                    admin_chat,
                    "❌ <b>Broadcast berhenti</b>\n\n"
                    "Terjadi kesalahan saat mengirim pesan. Detailnya tercatat "
                    "di log bot.",
                    admin_kb.back_admin(),
                )
                return
            lines = [
                "📢 <b>Broadcast selesai</b>",
                "",
                f"Total pengguna: <b>{total}</b>",
                f"Terkirim: <b>{ok}</b>",
                f"Gagal: <b>{failed}</b>",
            ]
            if plain:
                lines.append(
                    f"Dikirim sebagai teks biasa: <b>{plain}</b> "
                    "(tag HTML pada pesan tidak valid)."
                )
            await notify.send(
                context.bot, admin_chat, "\n".join(lines), admin_kb.back_admin()
            )
            await db.audit(uid, "broadcast", f"ok={ok} failed={failed} total={total}")

        application = context.application
        if application is not None:
            application.create_task(
                _run_broadcast(), update=update, name=f"broadcast:{uid}"
            )
        else:
            await _run_broadcast()
        return True

    # --------------------------------------------------------------- alasan
    if kind in ("reject_reason", "resend_reason"):
        order_id = int(pending.get("order_id") or 0)
        reason = "" if text.strip() == "-" else text
        if kind == "resend_reason":
            ok, message = await order_service.request_resend(
                context.bot, db, order_id, uid, reason
            )
        else:
            ok, message = await order_service.reject_payment(
                context.bot, db, order_id, uid, reason
            )
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await _reply(
            update,
            ("✅ " if ok else "⚠️ ") + message,
            admin_kb.back_admin(f"adm:order:{order_id}", "⬅️ Detail Pesanan"),
        )
        return True

    if kind == "received_amount":
        order_id = int(pending.get("order_id") or 0)
        value = validators.parse_amount(text)
        if value is None or int(value) <= 0:
            await fail(
                "Nominal tidak valid. Contoh: 30147",
                admin_kb.back_admin(f"adm:order:{order_id}", "⬅️ Detail Pesanan"),
            )
            return True
        ok, message = await order_service.set_received_amount(
            db, order_id, int(value), uid
        )
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await _show_order(
            update,
            context,
            order_id,
            note=("✅ " if ok else "⚠️ ") + message,
            query=False,
        )
        return True

    if kind == "provider_id":
        order_id = int(pending.get("order_id") or 0)
        ok, message = await order_service.attach_provider_order(
            context.bot, db, order_id, text, uid
        )
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await _show_order(
            update,
            context,
            order_id,
            note=("✅ " if ok else "❌ ") + message,
            query=False,
        )
        return True

    if kind == "cancel_reason":
        order_id = int(pending.get("order_id") or 0)
        reason = "" if text.strip() == "-" else text
        ok, message = await order_service.cancel_order(
            context.bot, db, order_id, uid, reason
        )
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await _reply(
            update,
            ("✅ " if ok else "⚠️ ") + message,
            admin_kb.back_admin(f"adm:order:{order_id}", "⬅️ Detail Pesanan"),
        )
        return True

    # -------------------------------------------------------------- settings
    if kind == "anim_media":
        event = str(pending.get("media_event") or "")
        media_kind = str(pending.get("media_kind") or "gif")
        if event not in ANIMATION_LABELS or media_kind not in ("gif", "sticker"):
            await fail("Media animasi tidak dikenal.")
            return True
        key = f"anim_{event}_{media_kind}"
        if text.lower() in ("-", "hapus", "reset"):
            await db.set_setting(key, "")
            await done(
                f"Media {ANIMATION_LABELS[event]} dikosongkan.",
                admin_kb.back_admin("adm:set:anim", "⬅️ Animasi"),
            )
            return True
        valid_file_id = (
            20 <= len(text) <= 500
            and not any(ch.isspace() for ch in text)
            and not text.startswith(("http://", "https://"))
        )
        if not _valid_url(text) and not valid_file_id:
            await fail(
                "Kirim file GIF/sticker, URL https yang valid, atau tanda `-` "
                "untuk mengosongkan.",
                admin_kb.back_admin("adm:set:anim", "⬅️ Animasi"),
            )
            return True
        await db.set_setting(key, text)
        await done(
            f"Media {ANIMATION_LABELS[event]} "
            f"({'GIF' if media_kind == 'gif' else 'Sticker'}) disimpan.",
            admin_kb.back_admin("adm:set:anim", "⬅️ Animasi"),
        )
        return True

    if kind == "menu_banner":
        value = text.strip()
        if value in ("-", "hapus", "reset"):
            await db.set_setting("menu_banner", "")
            await db.audit(uid, "menu_banner_reset")
            await done(
                "Banner menu kembali memakai gambar bawaan proyek.",
                admin_kb.back_admin("adm:set", "⬅️ Pengaturan"),
            )
            return True
        if not _valid_url(value):
            await fail("Kirim foto banner, URL https yang valid, atau tanda `-` untuk reset.")
            return True
        await db.set_setting("menu_banner", value)
        await db.audit(uid, "menu_banner_set", value[:120])
        await done(
            "Banner menu utama disimpan. Kirim /start untuk melihat hasilnya.",
            admin_kb.back_admin("adm:set", "⬅️ Pengaturan"),
        )
        return True

    if kind == "setting":
        key = str(pending.get("key") or "")
        if key not in SETTING_HINTS:
            await fail("Pengaturan tidak dikenal.")
            return True
        elif key in ("unique_code_min", "unique_code_max"):
            value = validators.parse_positive_int(text, 1, 999)
            if value is None:
                await fail("Kode unik harus angka 1 - 999.")
                return True
            await db.set_setting(key, str(value))
        elif key == "payment_expire_minutes":
            value = validators.parse_positive_int(text, 5, 1440)
            if value is None:
                await fail("Batas bayar harus angka 5 - 1440 menit.")
                return True
            await db.set_setting(key, str(value))
        elif key == "bank_account_number":
            digits = "".join(ch for ch in text if ch.isdigit())
            if len(digits) < 5 or len(digits) > 30:
                await fail("Nomor rekening harus 5 - 30 digit angka.")
                return True
            await db.set_setting(key, digits)
        elif key == "bank_name":
            if len(text) < 2 or len(text) > 30:
                await fail("Nama bank harus 2 - 30 karakter.")
                return True
            await db.set_setting(key, text)
        elif key == "bank_account_holder":
            if len(text) < 2 or len(text) > 80:
                await fail("Nama pemilik rekening harus 2 - 80 karakter.")
                return True
            await db.set_setting(key, text)
        elif key == "contact_links":
            if text.strip() == "-":
                await db.set_setting(key, "")
                await done(
                    "Kontak tambahan dikosongkan.",
                    admin_kb.back_admin("adm:set", "⬅️ Pengaturan"),
                )
                return True
            error = helpers.check_contact_links(text)
            if error:
                await fail(error)
                return True
            links = helpers.read_contact_links(text)
            await db.set_setting(
                key, "\n".join(f"{label}|{url}" for label, url in links)
            )
        elif key == "notice_autodelete_seconds":
            if not text.isdigit():
                await fail("Auto hapus harus angka bulat 0 - 600 detik.")
                return True
            value = int(text)
            if value < 0 or value > 600:
                await fail("Auto hapus harus angka 0 - 600 detik (0 = mati).")
                return True
            await db.set_setting(key, str(value))
        elif key == "status_sync_interval":
            value = validators.parse_positive_int(text, 60, 86400)
            if value is None:
                await fail("Interval harus angka 60 - 86400 detik.")
                return True
            await db.set_setting(key, str(value))
            try:
                jobs_service.reschedule_status_sync(context.application, value)
            except Exception:  # noqa: BLE001 - job queue opsional
                logger.warning("Gagal menjadwalkan ulang sinkronisasi.", exc_info=True)
        elif key == "force_join_enabled":
            if text not in ("0", "1"):
                await fail("Kirim 1 untuk aktif atau 0 untuk mati.")
                return True
            await db.set_setting(key, text)
        elif key in (
            "store_channel_id",
            "testimoni_channel_id",
            "store_channel_url",
            "testimoni_channel_url",
        ):
            if text.strip() == "-":
                await db.set_setting(key, "")
                await done(
                    f"Pengaturan <b>{esc(key)}</b> dikosongkan.",
                    admin_kb.back_admin("adm:set", "⬅️ Pengaturan"),
                )
                return True
            if key.endswith("_id"):
                value = forcejoin.parse_chat_id(text)
                if value is None:
                    await fail(
                        "ID channel harus -100… atau @username (4 - 32 karakter)."
                    )
                    return True
            else:
                value = forcejoin.parse_channel_url(text)
                if value is None:
                    await fail("Tautan harus https://t.me/namachannel.")
                    return True
            await db.set_setting(key, value)
        elif key in ("deposit_manual_enabled", "deposit_auto_enabled"):
            if text not in ("0", "1"):
                await fail("Kirim 1 untuk aktif atau 0 untuk mati.")
                return True
            await db.set_setting(key, text)
        elif key in ("deposit_min", "deposit_max"):
            value = validators.parse_positive_int(text, 1000, 100000000)
            if value is None:
                await fail("Nominal harus angka 1.000 - 100.000.000.")
                return True
            low = await db.int_setting("deposit_min", 10000)
            high = await db.int_setting("deposit_max", 10000000)
            if key == "deposit_min" and value > high:
                await fail("Nominal minimum tidak boleh di atas maksimum.")
                return True
            if key == "deposit_max" and value < low:
                await fail("Nominal maksimum tidak boleh di bawah minimum.")
                return True
            await db.set_setting(key, str(value))
        elif key in ("deposit_expire_minutes", "deposit_max_open"):
            try:
                value = int(text)
            except (TypeError, ValueError):
                value = -1
            if key == "deposit_expire_minutes" and not 0 <= value <= 1440:
                await fail("Batas waktu harus angka 0 - 1440 menit.")
                return True
            if key == "deposit_max_open" and not 1 <= value <= 10:
                await fail("Maks deposit terbuka harus angka 1 - 10.")
                return True
            await db.set_setting(key, str(value))
        elif key == "deposit_instructions":
            if text.strip() == "-":
                await db.set_setting(key, "")
                await done(
                    "Instruksi deposit dikosongkan (memakai data rekening).",
                    admin_kb.back_admin("adm:set", "⬅️ Pengaturan"),
                )
                return True
            if len(text) > 1500:
                await fail("Instruksi maksimal 1500 karakter.")
                return True
            await db.set_setting(key, text)
        elif key == "mini_app_url":
            if text.strip() == "-":
                await db.set_setting(key, "")
                await done(
                    "Tombol Mini App dimatikan.",
                    admin_kb.back_admin("adm:set", "⬅️ Pengaturan"),
                )
                return True
            if not text.startswith("https://") or len(text) > 300:
                await fail(
                    "URL Mini App harus diawali https:// dan maksimal 300 karakter."
                )
                return True
            await db.set_setting(key, text)
        else:
            limit = {
                "bot_name": 60,
                "menu_tagline": 80,
                "contact_admin": 120,
                "store_info": 1000,
                "guide_text": 3000,
            }.get(key, 500)
            if len(text) < 1 or len(text) > limit:
                await fail(f"Teks harus 1 - {limit} karakter.")
                return True
            await db.set_setting(key, text)
        await done(
            f"Pengaturan <b>{esc(key)}</b> disimpan.",
            admin_kb.back_admin("adm:set", "⬅️ Pengaturan"),
        )
        return True

    # ------------------------------------------------------------- saldo
    if kind == "user_balance":
        user_id = int(pending.get("user_id") or 0)
        amount = wallet_service.parse_amount(text)
        if amount is None:
            await fail(
                "Nominal tidak valid. Contoh: 50000 untuk menambah, "
                "-10000 untuk mengurangi."
            )
            return True
        target = await db.fetchone("SELECT * FROM users WHERE id = ?", (user_id,))
        if not target:
            await fail("Pengguna tidak ditemukan.")
            return True
        try:
            new_balance = await wallet_service.add(
                db,
                int(target["telegram_id"]),
                amount,
                "Ditambahkan admin" if amount > 0 else "Dikurangi admin",
                uid,
            )
        except ValueError as exc:
            await fail(str(exc))
            return True
        lang = str(target.get("lang") or "id")
        from utils import i18n

        try:
            await notify.notify_user(
                context.bot,
                int(target["telegram_id"]),
                i18n.t(lang, "bal_title")
                + "\n\n"
                + i18n.t(lang, "bal_amount", amount=format_rupiah(new_balance))
                + "\n"
                + wallet_service.format_signed(amount),
            )
        except Exception:  # noqa: BLE001 - saldo tetap tersimpan
            logger.warning("Gagal memberi tahu saldo pengguna.", exc_info=True)
        await done(
            f"Saldo pengguna diperbarui. Saldo baru: {format_rupiah(new_balance)}",
            admin_kb.back_admin(f"adm:user:{user_id}", "⬅️ Detail Pengguna"),
        )
        return True

    # --------------------------------------------------------- cari layanan
    if kind == "svc_search":
        if len(text) < 2:
            await fail("Kata kunci minimal 2 karakter.")
            return True
        context.user_data["admin_svc_query"] = text
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await _show_services(update, context, 0, "search")
        return True

    return False


async def handle_admin_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    pending = context.user_data.get("admin_input") or {}
    kind = pending.get("kind")
    if kind not in ("pm_image", "menu_banner", "anim_media") or not is_admin(
        update.effective_user.id
    ):
        return False
    db = get_db(context)
    if not await _input_allowed(db, int(update.effective_user.id), str(kind or "")):
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await _reply(
            update,
            "❌ Kamu tidak punya hak untuk menyelesaikan aksi ini.",
            admin_kb.back_admin(),
        )
        return True

    message = update.effective_message
    file_id = None
    if message.photo:
        file_id = message.photo[-1].file_id
    elif message.document:
        file_id = message.document.file_id
    elif message.animation:
        file_id = message.animation.file_id
    elif message.sticker:
        file_id = message.sticker.file_id
    elif message.video:
        file_id = message.video.file_id
    if not file_id:
        await _reply(update, "❌ Kirim gambar, GIF, video, atau sticker.")
        return True

    if kind == "anim_media":
        event = str(pending.get("media_event") or "")
        media_kind = str(pending.get("media_kind") or "gif")
        if event not in ANIMATION_LABELS or media_kind not in ("gif", "sticker"):
            await _reply(update, "❌ Media animasi tidak dikenal.")
            return True
        if media_kind == "gif" and not (
            message.animation or message.video or message.document
        ):
            await _reply(
                update,
                "❌ Kirim sebagai GIF/animation (bukan foto biasa). "
                "Di Telegram: lampirkan → File → pilih .gif, atau kirim video pendek.",
                admin_kb.back_admin("adm:set:anim", "⬅️ Animasi"),
            )
            return True
        if media_kind == "sticker" and not (message.sticker or message.document):
            await _reply(
                update,
                "❌ Kirim sticker (boleh animated) atau file .webp/.tgs.",
                admin_kb.back_admin("adm:set:anim", "⬅️ Animasi"),
            )
            return True
        await db.set_setting(f"anim_{event}_{media_kind}", file_id)
        await db.audit(
            update.effective_user.id, "anim_media", f"{event}:{media_kind}"
        )
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await _reply(
            update,
            f"✅ Media {ANIMATION_LABELS[event]} "
            f"({'GIF' if media_kind == 'gif' else 'Sticker'}) berhasil disimpan.",
            admin_kb.back_admin("adm:set:anim", "⬅️ Animasi"),
        )
        return True
    if kind == "menu_banner":
        await db.set_setting("menu_banner", file_id)
        await db.audit(update.effective_user.id, "menu_banner_set", "photo")
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await _reply(
            update,
            "✅ Banner menu utama berhasil disimpan. Kirim /start untuk melihat hasilnya.",
            admin_kb.back_admin("adm:set", "⬅️ Pengaturan"),
        )
        return True
    method_id = int(pending.get("id") or 0)
    await db.execute(
        "UPDATE payment_methods SET image_file_id = ? WHERE id = ?", (file_id, method_id)
    )
    await db.audit(update.effective_user.id, "payment_method_image", str(method_id))
    context.user_data.pop("admin_input", None)
    context.user_data.pop("state", None)
    await _reply(
        update,
        "✅ Gambar QRIS/metode pembayaran berhasil disimpan.",
        admin_kb.back_admin(f"adm:pm:d:{method_id}", "⬅️ Detail Metode"),
    )
    return True
