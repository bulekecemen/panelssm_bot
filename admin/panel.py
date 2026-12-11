"""Panel admin Telegram (hanya Telegram ID di ADMIN_IDS)."""

from __future__ import annotations

import json
import logging
import math
import time
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import BACKUP_DIR, is_admin
from database import Database
from keyboards import admin_kb
from services import (
    catalog,
    history as history_service,
    jobs as jobs_service,
    mutations as mutations_service,
    notify,
    orders as order_service,
    atlantic as atlantic_service,
    atlantic_webhook as atlantic_webhook_service,
    ppob as ppob_service,
    pricing,
    receipts,
    tokoshopp_pay as tokoshopp_service,
    zannpay_pay as zannpay_service,
)
from services.smm_api import ProviderError, get_adapter, mask_key
from utils import helpers, secretbox, validators
from utils.helpers import (
    LOCAL_TZ,
    esc,
    fmt_dt,
    now_utc,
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
}

KIND_LABELS = {
    "bank": "🏦 Bank",
    "qris": "📱 QRIS",
    "atlantic": "⚡ QRIS Otomatis (Atlantic)",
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


# QRIS otomatis: gambar & nominal dibuat dari API Atlantic untuk setiap invoice.
ATLANTIC_DEFAULT_LABEL = "QRIS Otomatis (Atlantic)"
ATLANTIC_DEFAULT_DETAILS = (
    "QRIS dinamis dari Atlantic. Gambar QR dan nominal bayar dibuat otomatis "
    "untuk setiap invoice; pembayaran terverifikasi tanpa menunggu admin."
)
ATLANTIC_DEFAULT_INSTRUCTIONS = (
    "1. Buka aplikasi bank/e-wallet, pilih menu Scan QRIS.\n"
    "2. Scan gambar QRIS di atas. Nominal sudah terisi otomatis, jangan diubah.\n"
    "3. Setelah membayar, tunggu beberapa detik lalu tekan tombol "
    "Cek Status Pembayaran.\n"
    "Pembayaran diverifikasi otomatis oleh sistem."
)


async def create_atlantic_method(db) -> "tuple[int, bool]":
    """Pastikan ada satu metode QRIS otomatis; kembalikan ``(id, baru)``."""

    existing = await db.fetchone(
        "SELECT id FROM payment_methods WHERE kind = 'atlantic' "
        "ORDER BY sort_order, id LIMIT 1"
    )
    if existing:
        return int(existing["id"]), False
    order = int(await db.scalar("SELECT COUNT(*) FROM payment_methods", default=0))
    await db.execute(
        "INSERT INTO payment_methods(kind, label, details, instructions, is_active, "
        "sort_order, created_at) VALUES('atlantic', ?, ?, ?, 1, ?, ?)",
        (
            ATLANTIC_DEFAULT_LABEL,
            ATLANTIC_DEFAULT_DETAILS,
            ATLANTIC_DEFAULT_INSTRUCTIONS,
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
    "atlantic_ppob",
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

    kb = admin_kb.admin_home()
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
            admin_kb.order_actions(order, has_proof),
        )
    else:
        await _reply(
            update, "\n".join(lines), admin_kb.order_actions(order, has_proof)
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


async def _add_atlantic_method(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Tombol ⚡ Tambah QRIS Otomatis: aktifkan metode berbasis Atlantic."""

    db = get_db(context)
    method_id, created = await create_atlantic_method(db)
    settings = await db.get_settings()
    configured = atlantic_service.is_ready(settings)
    if created:
        await db.audit(
            update.effective_user.id, "payment_method_added", f"atlantic:{method_id}"
        )
    lines = [
        "⚡ <b>QRIS Otomatis (Atlantic)</b>",
        "",
        (
            "Metode berhasil ditambahkan dan langsung aktif."
            if created
            else "Metode QRIS otomatis sudah terdaftar."
        ),
    ]
    if configured:
        lines.extend(
            [
                "",
                "API key sudah tersimpan. Pembeli akan mendapat QRIS dinamis "
                "beserta nominal persis untuk setiap invoice.",
            ]
        )
    else:
        lines.extend(
            [
                "",
                "⚠️ <b>Gateway otomatis belum siap.</b> Tekan tombol ⚙️ "
                "Pengaturan Payment Gateway, isi API key dari dashboard "
                "Atlantic, dan pastikan gateway aktif.",
                "Pastikan juga QRIS statis sudah aktif di akun merchant Atlantic Pedia.",
            ]
        )
    await helpers.render(
        update.callback_query,
        "\n".join(lines),
        admin_kb.back_admin(f"adm:pm:d:{method_id}", "⬅️ Detail Metode"),
    )


def _gateway_indicator(settings: "dict[str, Any]") -> str:
    """Teks status koneksi gateway yang disimpan setelah tes terakhir."""

    if not atlantic_service.is_configured(settings):
        return "❌ Belum dikonfigurasi"
    if not atlantic_service.gateway_enabled(settings):
        return "🔴 Nonaktif"
    status = str(settings.get("atlantic_gateway_status") or "").strip()
    if status == "connected":
        return "🟢 Terhubung"
    if status == "error":
        return "🟠 Gagal terhubung — tes ulang"
    return "⚪ Siap (belum dites)"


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
                "QRIS Otomatis (TOKOSHOPP)",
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
        "QRIS Otomatis (TOKOSHOPP)</b> saat membayar pesanan.",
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
        message = "Metode QRIS ZANNPAY diaktifkan kembali."
    else:
        await db.execute(
            "INSERT INTO payment_methods(kind, label, details, instructions, "
            "is_active, sort_order, created_at) VALUES('zannpay', ?, ?, ?, 1, 0, ?)",
            (
                "QRIS Otomatis (ZANNPAY)",
                "QRIS dinamis dari gateway ZANNPAY",
                "Scan QRIS yang dikirim bot. Nominal terisi otomatis.",
                utc_iso(),
            ),
        )
        message = "Metode QRIS ZANNPAY ditambahkan ke daftar pembayaran."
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
        "QRIS Otomatis (ZANNPAY)</b> saat membayar pesanan.",
        admin_kb.back_admin("adm:znp", "⬅️ ZANNPAY"),
    )


async def _show_atlantic(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Pengaturan Payment Gateway Atlantic (API key, status, on/off)."""

    db = get_db(context)
    settings = await db.get_settings()
    key = atlantic_service.api_key(settings)
    enabled = atlantic_service.gateway_enabled(settings)
    masked = secretbox.mask(key)
    updated = settings.get("atlantic_api_key_updated_at") or ""
    checked = settings.get("atlantic_gateway_checked_at") or ""
    methods = int(
        await db.scalar(
            "SELECT COUNT(*) FROM payment_methods WHERE kind = 'atlantic'", default=0
        )
    )
    deposit_methods = int(
        await db.scalar("SELECT COUNT(*) FROM atlantic_methods", default=0)
    )
    username = str(settings.get("atlantic_username") or "").strip()
    text = (
        "⚙️ <b>Pengaturan Payment Gateway</b>\n\n"
        "Gateway otomatis: <b>Atlantic Pedia</b>\n"
        f"🔑 API Key: <b>{esc(masked)}</b>\n"
        f"👤 Username Atlantic: <b>{esc(username or 'belum terbaca')}</b>\n"
        f"🔌 Status gateway: <b>{'Aktif 🟢' if enabled else 'Nonaktif 🔴'}</b>\n"
        f"📡 Indikator koneksi: <b>{_gateway_indicator(settings)}</b>\n"
        f"🕒 API key diperbarui: {esc(fmt_dt(updated) if updated else '-')}\n"
        f"🧪 Tes terakhir: {esc(fmt_dt(checked) if checked else '-')}\n"
        f"🌐 Base URL: <code>{esc(atlantic_service.base_url(settings))}</code>\n"
        f"🕒 Zona waktu timestamp: <b>{esc(atlantic_service.gateway_timezone_name(settings))}</b>\n"
        f"🏦 Metode deposit tersimpan: <b>{deposit_methods}</b>\n"
        f"📱 Metode aktif: <b>{methods}</b>\n\n"
        "Bot membuat order LIVE lewat API Atlantic, menampilkan QRIS dinamis "
        "di chat, lalu memeriksa status pembayaran setiap 30 detik. Tidak perlu "
        "webhook atau domain publik.\n\n"
        "API key disimpan terenkripsi di database dan hanya ditampilkan sebagian. "
        "Ambil key dari dashboard Atlantic Pedia (Pengaturan → API Key)."
    )
    await helpers.render(
        update.callback_query, text, admin_kb.atlantic_menu(bool(key), enabled)
    )


async def _test_atlantic(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Uji API key & langganan Atlantic tanpa membuat transaksi."""

    db = get_db(context)
    settings = await db.get_settings()
    back = admin_kb.back_admin("adm:pk", "⬅️ Payment Gateway")
    now = utc_iso()
    try:
        data = await atlantic_service.get_profile(settings)
    except atlantic_service.AtlanticError as exc:
        await db.set_setting("atlantic_gateway_status", "error")
        await db.set_setting("atlantic_gateway_checked_at", now)
        hint = ""
        code = str(exc.code)
        if code == "cloudflare_block":
            hint = (
                "\n\nIni bukan masalah API key. Server bot diblokir proteksi "
                "Cloudflare Atlantic, jadi permintaan tidak sampai ke API. "
                "Jalankan bot di server atau jaringan lain, atau minta Atlantic "
                "mengizinkan IP server ini."
            )
        elif atlantic_service.is_ip_not_allowed(exc.message):
            # Atlantic memakai whitelist IP; IP server bot belum terdaftar.
            ip = atlantic_service.denied_ip(exc.message)
            hint = (
                "\n\n<b>IP server belum diizinkan Atlantic.</b>\n"
                f"IP yang dipakai bot: <code>{esc(ip or '-')}</code>\n"
                "Tambahkan IP itu ke daftar IP yang diizinkan di dashboard "
                "Atlantic, lalu tes lagi. Ini bukan masalah API key.\n"
                "Bila IP itu mengandung titik dua (<code>:</code>), itu IPv6. "
                "Banyak gateway hanya menerima IPv4, jadi minta hosting memakai "
                "IPv4 atau minta Atlantic mengizinkan IPv6 tersebut."
            )
        elif code in ("http_401", "http_403") or "credential" in str(
            exc.message
        ).lower():
            # Bantu admin mencocokkan key yang tersimpan dengan dashboard.
            hint = (
                "\n\nKey tersimpan: <code>{}</code>\n"
                "Atlantic menolak key ini. Periksa: key diambil dari menu "
                "Pengaturan → API Key di atlantich2h.com, key belum dicabut "
                "atau dibuat ulang, langganan H2H aktif, dan IP server "
                "diizinkan bila whitelist IP dipakai."
            ).format(esc(secretbox.mask(atlantic_service.api_key(settings))))
        await helpers.render(
            update.callback_query,
            "❌ <b>Koneksi Atlantic gagal</b>\n\n"
            f"Kode: <code>{esc(exc.code)}</code>\n"
            f"Pesan: {esc(exc.message)}{hint}",
            back,
        )
        return
    await db.set_setting("atlantic_gateway_status", "connected")
    await db.set_setting("atlantic_gateway_checked_at", now)
    username = str(data.get("username") or "").strip()
    if username:
        # Username dipakai untuk memvalidasi signature webhook (md5(username)).
        await db.set_setting("atlantic_username", username)
    text = (
        "✅ <b>Koneksi Atlantic Berhasil</b>\n\n"
        f"Nama: <b>{esc(data.get('name') or '-')}</b>\n"
        f"Username: <b>{esc(data.get('username') or '-')}</b>\n"
        f"Email: {esc(data.get('email') or '-')}\n"
        f"Telepon: {esc(data.get('phone') or '-')}\n"
        f"Saldo: <b>{esc(data.get('balance') or '-')}</b>\n"
        f"Status: <b>{esc(data.get('status') or '-')}</b>"
    )
    await helpers.render(update.callback_query, text, back)


ATLANTIC_TX_CONDITIONS = {
    "all": ("1 = 1", ()),
    "paid": ("status IN ('paid','success')", ()),
    "pending": ("status = 'pending'", ()),
    "failed": ("status IN ('failed','cancelled','canceled','cancel')", ()),
    "expired": ("status = 'expired'", ()),
}

ATLANTIC_TX_LABELS = {
    "all": "Semua",
    "paid": "Berhasil",
    "pending": "Pending",
    "failed": "Gagal",
    "expired": "Kedaluwarsa",
}


async def _show_atlantic_methods(
    update: Update, context: ContextTypes.DEFAULT_TYPE, note: str = ""
) -> None:
    """Daftar metode deposit Atlantic dari cache + tombol sinkron."""

    db = get_db(context)
    settings = await db.get_settings()
    rows = await db.fetchall(
        "SELECT * FROM atlantic_methods ORDER BY type, name, id"
    )
    synced = str(settings.get("atlantic_methods_synced_at") or "")
    lines = ["🏦 <b>Metode Deposit Atlantic</b>", ""]
    if not rows:
        lines.append(
            "Belum ada data metode. Tekan <b>🔄 Sinkron Metode</b> untuk "
            "mengambil daftar terbaru dari Atlantic."
        )
    else:
        lines.append(f"Tersimpan: <b>{len(rows)}</b> metode")
        for row in rows:
            allowed = atlantic_service.method_type_enabled(settings, row["type"])
            active = bool(row["is_active"]) and allowed
            kind = atlantic_service.METHOD_TYPE_LABELS.get(
                str(row["type"]), str(row["type"])
            )
            fee = int(row["fee"] or 0)
            percent = str(row["fee_percent"] or "0")
            lines.append(
                f"{'🟢' if active else '🔴'} <b>{esc(row['name'])}</b> — {esc(kind)}\n"
                f"   Kode: <code>{esc(row['metode'])}</code>\n"
                f"   Min {format_rupiah(row['min_amount'])} • "
                f"Maks {format_rupiah(row['max_amount'])} • "
                f"Biaya {format_rupiah(fee)} + {esc(percent)}%"
            )
    lines.append("")
    lines.append(
        f"🕒 Sinkron terakhir: {esc(fmt_dt(synced) if synced else '-')}\n"
        "Metode nonaktif dari Atlantic tidak ditampilkan ke pembeli."
    )
    if note:
        lines.insert(0, esc(note) + "\n")
    await helpers.render(
        update.callback_query,
        "\n".join(lines),
        admin_kb.atlantic_methods_menu(settings),
    )


WEBHOOK_KIND_LABELS = {
    "all": "Semua",
    "prabayar": "Prabayar",
    "pascabayar": "Pascabayar",
    "deposit": "Deposit",
    "transfer": "Transfer",
}
WEBHOOK_STATUS_LABELS = {
    0: "⏳ Menunggu",
    1: "✅ Berhasil",
    2: "♻️ Duplikat",
    3: "⚠️ Tidak cocok",
    4: "❌ Gagal",
}
WEBHOOK_DATE_LABELS = {
    0: "Semua tanggal",
    1: "24 jam terakhir",
    7: "7 hari terakhir",
    30: "30 hari terakhir",
}
WEBHOOK_QUERY_MAX = 64


def webhook_like_pattern(value: str) -> str:
    """Pola LIKE aman: karakter khusus dicari apa adanya, bukan wildcard."""

    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def webhook_filter_where(
    kind: str = "all", query: str = "", days: int = 0
) -> "tuple[str, tuple[Any, ...]]":
    """Klausa WHERE untuk filter jenis, ID/reff_id, dan tanggal webhook."""

    clauses: "list[str]" = []
    params: "list[Any]" = []
    if kind != "all":
        clauses.append("kind = ?")
        params.append(kind)
    if query:
        pattern = webhook_like_pattern(query)
        clauses.append(
            "(atlantic_id LIKE ? ESCAPE '\\' OR reff_id LIKE ? ESCAPE '\\')"
        )
        params.extend((pattern, pattern))
    if days > 0:
        cutoff = utc_iso(now_utc() - timedelta(days=int(days)))
        clauses.append("created_at >= ?")
        params.append(cutoff)
    return " AND ".join(clauses) or "1 = 1", tuple(params)


def webhook_filter_state(context: ContextTypes.DEFAULT_TYPE) -> "tuple[str, int]":
    """Kata kunci dan jumlah hari filter yang tersimpan di sesi admin."""

    raw = context.user_data.get("webhook_filter") or {}
    query = str(raw.get("q") or "").strip()[:WEBHOOK_QUERY_MAX]
    try:
        days = int(raw.get("days") or 0)
    except (TypeError, ValueError):
        days = 0
    if days not in WEBHOOK_DATE_LABELS:
        days = 0
    return query, days


async def _show_atlantic_webhooks(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    kind: str = "all",
    page: int = 0,
) -> None:
    """Atlantic Webhook Management: ringkasan, daftar, detail, proses ulang."""

    db = get_db(context)
    kind = kind if kind in WEBHOOK_KIND_LABELS else "all"
    query, days = webhook_filter_state(context)
    counts: "dict[tuple[str, int], int]" = {}
    for row in await db.fetchall(
        "SELECT kind, processed, COUNT(*) AS c FROM atlantic_webhooks "
        "GROUP BY kind, processed"
    ):
        counts[(str(row["kind"]), int(row["processed"]))] = int(row["c"])
    total = int(await db.scalar("SELECT COUNT(*) FROM atlantic_webhooks", default=0))
    bad_signature = int(
        await db.scalar(
            "SELECT COUNT(*) FROM atlantic_webhooks WHERE signature_ok = 0",
            default=0,
        )
    )
    where, params = webhook_filter_where(kind, query, days)
    filtered = int(
        await db.scalar(
            f"SELECT COUNT(*) FROM atlantic_webhooks WHERE {where}",
            tuple(params),
            default=0,
        )
    )
    pages = max(1, math.ceil(filtered / PER_PAGE)) if filtered else 1
    page = max(0, min(page, pages - 1))
    rows = await db.fetchall(
        f"SELECT * FROM atlantic_webhooks WHERE {where} "
        "ORDER BY id DESC LIMIT ? OFFSET ?",
        tuple(params) + (PER_PAGE, page * PER_PAGE),
    )
    lines = [
        "🔔 <b>Atlantic Webhook Management</b>",
        "",
        f"Total diterima: <b>{total}</b> • Signature salah: <b>{bad_signature}</b>",
    ]
    for key, label in WEBHOOK_KIND_LABELS.items():
        if key == "all":
            continue
        done = counts.get((key, 1), 0)
        failed = counts.get((key, 4), 0)
        duplicate = counts.get((key, 2), 0)
        lines.append(
            f"• {label}: {sum(v for (k, _), v in counts.items() if k == key)} diterima "
            f"({done} berhasil, {failed} gagal, {duplicate} duplikat)"
        )
    lines.append("")
    lines.append(f"Filter: <b>{WEBHOOK_KIND_LABELS[kind]}</b> — {filtered} log")
    if query:
        lines.append(f"Pencarian: <code>{esc(query)}</code> (ID Atlantic / Reff ID)")
    lines.append(f"Tanggal: <b>{WEBHOOK_DATE_LABELS[days]}</b>")
    if not rows:
        lines.append("Belum ada webhook pada filter ini.")
    for row in rows:
        lines.append(
            f"#{row['id']} • {esc(WEBHOOK_KIND_LABELS.get(str(row['kind']), row['kind']))}"
            f" • {esc(row['event'] or '-')}\n"
            f"   Status: {esc(row['status'] or '-')} • "
            f"{WEBHOOK_STATUS_LABELS.get(int(row['processed']), '-')}\n"
            f"   ID: <code>{esc(helpers.clip(row['atlantic_id'] or '-', 32))}</code> "
            f"Reff: <code>{esc(helpers.clip(row['reff_id'] or '-', 32))}</code>\n"
            f"   {esc(fmt_dt(row['created_at']))}"
        )
    text = "\n".join(lines)
    markup = admin_kb.atlantic_webhook_list(
        kind, page, pages, [int(r["id"]) for r in rows], query, days
    )
    if update.callback_query:
        await helpers.render(update.callback_query, text, markup)
    else:
        await _reply(update, text, markup)


async def _show_atlantic_webhook_detail(
    update: Update, context: ContextTypes.DEFAULT_TYPE, log_id: int
) -> None:
    db = get_db(context)
    row = await db.fetchone(
        "SELECT * FROM atlantic_webhooks WHERE id = ?", (int(log_id),)
    )
    if row is None:
        await helpers.render(
            update.callback_query,
            "Log webhook tidak ditemukan.",
            admin_kb.back_admin("adm:pk:wh:all:0", "⬅️ Webhook"),
        )
        return
    payload = str(row["payload"] or "")
    try:
        payload = json.dumps(json.loads(payload), indent=2, ensure_ascii=False)
    except ValueError:
        pass
    text = (
        f"🔔 <b>Detail Webhook #{row['id']}</b>\n\n"
        f"Jenis: {esc(WEBHOOK_KIND_LABELS.get(str(row['kind']), row['kind']))}\n"
        f"Event: <code>{esc(row['event'] or '-')}</code>\n"
        f"Status: <code>{esc(row['status'] or '-')}</code>\n"
        f"ID Atlantic: <code>{esc(row['atlantic_id'] or '-')}</code>\n"
        f"Reff ID: <code>{esc(row['reff_id'] or '-')}</code>\n"
        f"Signature valid: {'✅' if row['signature_ok'] else '❌'}\n"
        f"Pemrosesan: {WEBHOOK_STATUS_LABELS.get(int(row['processed']), '-')}\n"
        f"Diterima: {esc(fmt_dt(row['created_at']))}\n"
        f"Diproses: {esc(fmt_dt(row['processed_at']))}\n"
    )
    if row["error"]:
        text += f"Pesan: {esc(helpers.clip(row['error'], 300))}\n"
    text += f"\n<pre>{esc(helpers.clip(payload, 2000))}</pre>"
    await helpers.render(
        update.callback_query,
        text,
        admin_kb.atlantic_webhook_detail(int(row["id"]), bool(row["signature_ok"]), int(row["processed"])),
    )


async def _show_atlantic_transactions(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    filter_key: str = "all",
    page: int = 0,
) -> None:
    """Riwayat transaksi QRIS Atlantic dengan filter status."""

    db = get_db(context)
    condition, params = ATLANTIC_TX_CONDITIONS.get(
        filter_key, ATLANTIC_TX_CONDITIONS["all"]
    )
    total = int(
        await db.scalar(
            f"SELECT COUNT(*) FROM atlantic_orders WHERE {condition}",
            tuple(params),
            default=0,
        )
    )
    pages = max(1, math.ceil(total / PER_PAGE)) if total else 1
    page = max(0, min(page, pages - 1))
    rows = await db.fetchall(
        f"SELECT * FROM atlantic_orders WHERE {condition} "
        "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
        tuple(params) + (PER_PAGE, page * PER_PAGE),
    )
    label = ATLANTIC_TX_LABELS.get(filter_key, filter_key)
    if not rows:
        text = (
            f"📜 <b>Riwayat Transaksi Atlantic — {label}</b>\n\n"
            "Tidak ada transaksi pada filter ini."
        )
    else:
        lines = [
            f"📜 <b>Riwayat Transaksi Atlantic — {label}</b>",
            f"Total: {total} transaksi",
            "",
        ]
        for index, row in enumerate(rows, start=1):
            kind = str(row.get("order_kind") or "smm")
            table = "nokos_orders" if kind == "nokos" else "orders"
            service_col = "product_text" if kind == "nokos" else "service_name"
            detail = await db.fetchone(
                f"SELECT x.invoice, x.{service_col} AS service_name, "
                "u.full_name AS buyer_name, u.username AS buyer_username "
                f"FROM {table} x LEFT JOIN users u ON u.id = x.user_id "
                "WHERE x.id = ?",
                (row.get("order_id"),),
            )
            detail = detail or {}
            buyer = str(detail.get("buyer_name") or "-")[:40]
            username = str(detail.get("buyer_username") or "").strip()
            if username:
                buyer += f" (@{username})"
            amount = int(row.get("pay_amount") or row.get("base_amount") or 0)
            remote = str(row.get("gateway_status") or row.get("status") or "-")
            lines.append(
                f"{index}. <code>{esc(detail.get('invoice') or row.get('reference') or '-')}</code> "
                f"— {esc(atlantic_service.status_label(row.get('status')))}\n"
                f"   ID Atlantic: <code>{esc(row.get('atlantic_id'))}</code>\n"
                f"   Pembeli: {esc(buyer)}\n"
                f"   Layanan: {esc(helpers.clip(detail.get('service_name') or '-', 60))}\n"
                f"   Total: <b>{format_rupiah(amount)}</b>\n"
                f"   Metode: {esc(row.get('method_label') or '-')}\n"
                f"   Tanggal: {esc(fmt_dt(row.get('created_at')))} ({kind.upper()})\n"
                f"   Respons gateway: <code>{esc(remote)}</code>"
            )
        text = "\n".join(lines)
    await helpers.render(
        update.callback_query, text, admin_kb.atlantic_tx_list(filter_key, page, pages)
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
            "dapat membayar: tekan <b>⚡ Tambah QRIS Otomatis</b> untuk QRIS "
            "dinamis Atlantic, <b>📱 Tambah QRIS</b> untuk QRIS statis, atau "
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
    automatic = [row for row in rows if row["kind"] == "atlantic"]
    manual = [row for row in rows if row["kind"] != "atlantic"]
    if automatic:
        lines.append("⚡ <b>Otomatis (Atlantic)</b>")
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
    if method["kind"] == "atlantic":
        settings = await db.get_settings()
        if atlantic_service.is_ready(settings):
            text += (
                "\n\n⚡ Gambar QR & nominal dibuat otomatis dari API Atlantic "
                "untuk setiap invoice. Pembayaran diverifikasi otomatis."
            )
        else:
            text += (
                "\n\n⚠️ <b>Gateway otomatis belum siap.</b> Pembeli belum bisa "
                "mendapat QR otomatis. Buka ⚙️ Pengaturan Payment Gateway "
                "untuk mengisi API key atau mengaktifkannya."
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
        f"Terdaftar: {fmt_dt(user['created_at'])}\n"
        f"Terakhir Aktif: {fmt_dt(user['last_seen'])}\n"
        f"Status: <b>{'Diblokir 🚫' if user['is_blocked'] else 'Aktif ✅'}</b>"
    )
    await helpers.render(update.callback_query, text, admin_kb.user_actions(user))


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
        f"{' detik' if helpers.auto_delete_seconds(settings) else ''}</b>\n\n"
        f"📝 Info Toko:\n<pre>{esc(helpers.clip(settings.get('store_info'), 400))}</pre>\n\n"
        f"📖 Panduan:\n<pre>{esc(helpers.clip(settings.get('guide_text'), 500))}</pre>"
    )
    await helpers.render(update.callback_query, text, admin_kb.settings_menu())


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
async def cb_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not is_admin(update.effective_user.id if update.effective_user else None):
        await helpers.safe_answer(query, "Akses ditolak. Menu ini hanya untuk admin.", True)
        return
    await helpers.safe_answer(query)
    context.user_data.pop("admin_input", None)
    context.user_data.pop("state", None)

    parts = query.data.split(":")
    section = parts[1] if len(parts) > 1 else "home"
    args = parts[2:]
    try:
        await _route(update, context, section, args)
    except Exception:  # noqa: BLE001 - satu aksi gagal tidak mematikan bot
        logger.exception("Aksi admin gagal: %s", query.data)
        await helpers.render(
            query,
            "❌ Terjadi kesalahan saat memproses aksi. Detail tercatat di log.",
            admin_kb.back_admin(),
        )


async def _route(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    section: str,
    args: "list[str]",
) -> None:
    db = get_db(context)
    uid = int(update.effective_user.id)

    if section == "nks":
        from admin import nokos_panel

        await nokos_panel.route(update, context, args)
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

    if section == "user" and args and args[0].isdigit():
        await _show_user(update, context, int(args[0]))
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
            "Broadcast diproses di latar belakang, jadi kamu tetap bisa memakai "
            "menu admin sambil menunggu.",
            admin_kb.back_admin(),
        )
        return

    if section == "mut":
        await _show_bank_panel(update, context)
        return

    if section == "pktx":
        filter_key = args[0] if args else "all"
        page = int(args[1]) if len(args) > 1 and args[1].isdigit() else 0
        await _show_atlantic_transactions(update, context, filter_key, page)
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

    if section == "pk":
        action = args[0] if args else "home"
        if action == "m":
            await _show_atlantic_methods(update, context)
            return
        if action == "wh":
            wh_kind = args[1] if len(args) > 1 else "all"
            wh_page = int(args[2]) if len(args) > 2 and args[2].isdigit() else 0
            await _show_atlantic_webhooks(update, context, wh_kind, wh_page)
            return
        if action == "whq":
            context.user_data["admin_input"] = {"kind": "webhook_search"}
            context.user_data["state"] = "admin_input"
            await helpers.render(
                update.callback_query,
                "🔍 <b>Cari Webhook Atlantic</b>\n\n"
                "Kirim ID transaksi Atlantic atau Reff ID (invoice) yang dicari.\n"
                "Kirim <b>-</b> untuk menghapus kata kunci.",
                admin_kb.back_admin("adm:pk:wh:all:0", "⬅️ Webhook"),
            )
            return
        if action == "whf":
            days = int(args[1]) if len(args) > 1 and args[1].isdigit() else 0
            if days not in WEBHOOK_DATE_LABELS:
                days = 0
            filters = dict(context.user_data.get("webhook_filter") or {})
            filters["days"] = days
            context.user_data["webhook_filter"] = filters
            await _show_atlantic_webhooks(update, context, "all", 0)
            return
        if action == "whx":
            context.user_data.pop("webhook_filter", None)
            await _show_atlantic_webhooks(update, context, "all", 0)
            return
        if action == "whd" and len(args) > 1 and args[1].isdigit():
            await _show_atlantic_webhook_detail(update, context, int(args[1]))
            return
        if action == "whr" and len(args) > 1 and args[1].isdigit():
            log_id = int(args[1])
            processed, message = await atlantic_webhook_service.retry(
                db, context.bot, log_id
            )
            await db.audit(uid, "atlantic_webhook_retry", f"{log_id} {message}"[:400])
            await helpers.safe_answer(
                update.callback_query,
                message,
                processed != atlantic_webhook_service.PROCESSED_OK,
            )
            await _show_atlantic_webhook_detail(update, context, log_id)
            return
        if action == "msync":
            settings = await db.get_settings()
            try:
                count = await atlantic_service.refresh_methods(db, settings)
            except atlantic_service.AtlanticError as exc:
                await _show_atlantic_methods(
                    update, context, note=f"Sinkron gagal: {exc.message}"
                )
                return
            await db.audit(uid, "atlantic_methods_sync", f"count={count}")
            await _show_atlantic_methods(
                update, context, note=f"✅ {count} metode disimpan dari Atlantic."
            )
            return
        if action == "t" and len(args) >= 2 and args[1] in ("qris", "bank", "ewallet", "va"):
            settings = await db.get_settings()
            key = f"atlantic_type_{args[1]}"
            raw = str(settings.get(key, "1")).strip().lower()
            value = "0" if raw not in ("0", "false", "off", "no") else "1"
            await db.set_setting(key, value)
            await db.audit(uid, "atlantic_type_toggle", f"{args[1]}={value}")
            await _show_atlantic_methods(update, context)
            return
        if action in ("on", "off"):
            enabled = 1 if action == "on" else 0
            await db.set_setting("atlantic_enabled", "1" if enabled else "0")
            await db.audit(uid, "atlantic_gateway_toggle", f"enabled={enabled}")
            await _show_atlantic(update, context)
            return
        if action == "key":
            context.user_data["admin_input"] = {"kind": "atlantic_key"}
            context.user_data["state"] = "admin_input"
            await helpers.render(
                update.callback_query,
                "🔑 <b>API Key Atlantic</b>\n\n"
                "Kirim API key dari dashboard Atlantic "
                "(Pengaturan → API Key). Salin apa adanya, tanpa spasi.\n\n"
                "Pesan berisi key akan dihapus otomatis setelah disimpan.",
                admin_kb.back_admin("adm:pk", "⬅️ Payment Gateway"),
            )
            return
        if action == "tz":
            settings = await db.get_settings()
            context.user_data["admin_input"] = {"kind": "atlantic_tz"}
            context.user_data["state"] = "admin_input"
            await helpers.render(
                update.callback_query,
                "🕒 <b>Zona Waktu Timestamp Atlantic</b>\n\n"
                f"Sekarang: <b>{esc(atlantic_service.gateway_timezone_name(settings))}</b>\n\n"
                "Atlantic mengirim <code>created_at</code> dan "
                "<code>expired_at</code> tanpa zona waktu. Bot membacanya "
                "sebagai zona ini, supaya batas waktu QRIS tidak tampil 7 jam "
                "lebih lambat.\n\n"
                "Kirim nama zona IANA, mis. <code>Asia/Jakarta</code> (WIB), "
                "<code>Asia/Makassar</code> (WITA), atau "
                "<code>Asia/Jayapura</code> (WIT).\n"
                "Ketik <code>-</code> untuk kembali ke WIB.",
                admin_kb.back_admin("adm:pk", "⬅️ Payment Gateway"),
            )
            return
        if action == "ppob":
            settings = await db.get_settings()
            try:
                stats = await ppob_service.sync_catalog(db, settings)
            except (atlantic_service.AtlanticError, ProviderError) as exc:
                await helpers.render(
                    update.callback_query,
                    "❌ <b>Sinkron produk PPOB gagal</b>\n\n"
                    + esc(getattr(exc, "message", str(exc))),
                    admin_kb.back_admin("adm:pk", "⬅️ Payment Gateway"),
                )
                return
            await db.audit(
                uid,
                "atlantic_ppob_sync",
                f"total={stats.get('total')} baru={stats.get('created')} "
                f"nonaktif={stats.get('deactivated')}",
            )
            await helpers.render(
                update.callback_query,
                "🛒 <b>Produk PPOB Disimpan</b>\n\n"
                f"Total produk: <b>{int(stats.get('total') or 0)}</b>\n"
                f"Baru: {int(stats.get('created') or 0)}\n"
                f"Diperbarui: {int(stats.get('updated') or 0)}\n"
                f"Dinonaktifkan: {int(stats.get('deactivated') or 0)}\n\n"
                "Produk tampil di menu pelanggan <b>⚡ Pulsa & PLN</b>.",
                admin_kb.back_admin("adm:pk", "⬅️ Payment Gateway"),
            )
            return
        if action == "url":
            context.user_data["admin_input"] = {"kind": "atlantic_url"}
            context.user_data["state"] = "admin_input"
            await helpers.render(
                update.callback_query,
                "🌐 <b>Base URL Atlantic</b>\n\n"
                "Kirim base URL API. Bawaan: "
                "<code>https://atlantich2h.com</code>\n"
                "Ketik <code>-</code> untuk kembali ke bawaan.",
                admin_kb.back_admin("adm:pk", "⬅️ Payment Gateway"),
            )
            return
        if action == "test":
            await _test_atlantic(update, context)
            return
        if action == "cara":
            await helpers.render(
                update.callback_query,
                "📖 <b>Cara Mendapatkan API Key Atlantic</b>\n\n"
                "1. Buka <a href=\"https://atlantich2h.com\">atlantich2h.com</a> "
                "dan masuk ke akun merchant Atlantic Pedia.\n"
                "2. Buat/pilih Project untuk bot ini.\n"
                "3. Aktifkan langganan, lalu buka Pengaturan → API Key.\n"
                "4. Salin key (boleh berupa deretan huruf dan angka) dan kirim "
                "ke bot ini lewat tombol 🔑 Isi / Ganti API Key.\n"
                "5. Pastikan QRIS statis sudah terpasang dan status pembayaran "
                "otomatis siap di akun merchant.\n\n"
                "Jangan pernah menempelkan API key ke chat selain lewat menu ini.",
                admin_kb.back_admin("adm:pk", "⬅️ Payment Gateway"),
            )
            return
        await _show_atlantic(update, context)
        return

    if section == "set":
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
    if args[0] == "pkadd":
        await _add_atlantic_method(update, context)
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
        await _reply(update, "❌ Dibatalkan.", admin_kb.back_admin())
        return True

    async def done(message: str, kb=None) -> None:
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await _reply(update, f"✅ {message}", kb or admin_kb.back_admin())
        await db.audit(uid, kind or "admin_input", message[:200])

    async def fail(message: str, kb=None) -> None:
        await _reply(update, f"❌ {message}", kb or admin_kb.back_admin())

    # Input khusus layanan nokos (API key, kurs, markup, alasan).
    from admin import nokos_panel

    if await nokos_panel.handle_text(update, context):
        return True

    # Input pengaturan channel & kelola chat.
    from admin import channel_panel

    if await channel_panel.handle_text(update, context):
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

    # ------------------------------------------------------------- Atlantic
    if kind == "webhook_search":
        filters = dict(context.user_data.get("webhook_filter") or {})
        if text == "-":
            filters.pop("q", None)
        else:
            filters["q"] = text[:WEBHOOK_QUERY_MAX]
        context.user_data["webhook_filter"] = filters
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await _show_atlantic_webhooks(update, context, "all", 0)
        return True

    if kind == "atlantic_key":
        # Atlantic memakai token panjang huruf/angka tanpa awalan khusus.
        # Spasi dan baris baru dari hasil salin dibuang, bukan ditolak.
        key = atlantic_service.clean_api_key(text)
        if not atlantic_service.is_valid_api_key(key):
            await fail(
                "API key tidak valid. Salin API key dari dashboard Atlantic "
                "(Pengaturan → API Key) lalu kirim ulang.",
                admin_kb.back_admin("adm:pk", "⬅️ Payment Gateway"),
            )
            return True
        # Key baru menimpa key lama; disimpan terenkripsi, tidak pernah di log.
        await db.set_setting("atlantic_api_key", secretbox.seal(key))
        await db.set_setting("atlantic_api_key_updated_at", utc_iso())
        await db.set_setting("atlantic_gateway_status", "")
        await db.audit(uid, "atlantic_api_key", "diperbarui")
        await _finish_secret_input(
            update,
            context,
            "API key Atlantic",
            admin_kb.back_admin("adm:pk", "⬅️ Payment Gateway"),
        )
        return True

    if kind == "atlantic_url":
        if text == "-":
            await db.set_setting("atlantic_base_url", "https://atlantich2h.com")
            await done(
                "Base URL Atlantic kembali ke bawaan.",
                admin_kb.back_admin("adm:pk", "⬅️ Payment Gateway"),
            )
            return True
        if not _valid_url(text):
            await fail(
                "URL tidak valid. Contoh: <code>https://atlantich2h.com</code>",
                admin_kb.back_admin("adm:pk", "⬅️ Payment Gateway"),
            )
            return True
        await db.set_setting("atlantic_base_url", text.rstrip("/"))
        await done(
            "Base URL Atlantic disimpan.",
            admin_kb.back_admin("adm:pk", "⬅️ Payment Gateway"),
        )
        return True

    if kind == "atlantic_tz":
        name = text.strip()
        if name == "-":
            await db.set_setting(
                "atlantic_timezone", atlantic_service.DEFAULT_GATEWAY_TIMEZONE
            )
            await db.audit(uid, "atlantic_timezone", "reset WIB")
            await done(
                "Zona waktu gateway kembali ke "
                f"{atlantic_service.DEFAULT_GATEWAY_TIMEZONE}.",
                admin_kb.back_admin("adm:pk", "⬅️ Payment Gateway"),
            )
            return True
        if not atlantic_service.is_valid_timezone(name):
            await fail(
                "Nama zona waktu tidak dikenal. Contoh: "
                "<code>Asia/Jakarta</code> atau <code>Asia/Makassar</code>.",
                admin_kb.back_admin("adm:pk", "⬅️ Payment Gateway"),
            )
            return True
        await db.set_setting("atlantic_timezone", name)
        await db.audit(uid, "atlantic_timezone", name[:80])
        await done(
            f"Zona waktu gateway disimpan: {esc(name)}",
            admin_kb.back_admin("adm:pk", "⬅️ Payment Gateway"),
        )
        return True

    # ------------------------------------------------------------- markup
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
    if kind not in ("pm_image", "menu_banner") or not is_admin(update.effective_user.id):
        return False
    message = update.effective_message
    file_id = None
    if message.photo:
        file_id = message.photo[-1].file_id
    elif message.document:
        file_id = message.document.file_id
    if not file_id:
        await _reply(update, "❌ Kirim gambar sebagai foto atau file gambar.")
        return True

    db = get_db(context)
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
