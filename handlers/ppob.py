"""Menu pelanggan untuk produk PPOB prabayar Atlantic (pulsa, PLN, voucher).

Produk diambil dari katalog hasil sinkron admin. Pembelian memakai invoice,
pembayaran, dan verifikasi yang sama dengan layanan SMM; pengiriman ke
Atlantic berjalan otomatis setelah pembayaran lunas.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Mapping

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from database import Database
from keyboards import menus
from services import notify, orders as order_service, ppob as ppob_service, pricing
from utils import helpers
from utils.helpers import esc, format_rupiah

logger = logging.getLogger(__name__)

PER_PAGE = 8
TARGET_PATTERN = re.compile(r"[A-Za-z0-9._-]{3,40}")


def get_db(context: ContextTypes.DEFAULT_TYPE) -> Database:
    return context.application.bot_data["db"]


async def _render(update: Update, text: str, markup) -> None:
    if update.callback_query:
        await helpers.render(update.callback_query, text, markup)
    else:
        await update.effective_message.reply_text(
            text, reply_markup=markup, parse_mode=ParseMode.HTML
        )


def _price(service: Mapping[str, Any], settings: Mapping[str, Any]) -> int:
    cost = pricing.provider_cost(service["provider_rate"], 1)
    return pricing.ppob_total(cost, service, settings)


async def ppob_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/ppob — daftar kategori produk prabayar."""

    await show_categories(update, context)


async def show_categories(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = get_db(context)
    rows = await ppob_service.list_categories(db)
    if not rows:
        await _render(
            update,
            "⚡ <b>Pulsa & PLN</b>\n\n"
            "Belum ada produk PPOB yang aktif.\n"
            "Minta admin menekan <b>🛒 Sinkron Produk PPOB</b> di menu Atlantic.",
            menus.back_menu(),
        )
        return
    buttons = [
        menus.primary(f"📁 {row['name']} ({int(row['total'])})", f"ppb:c:{row['id']}:0")
        for row in rows
    ]
    markup = menus.kb(
        [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
        + [[menus.neutral("🏠 Menu Utama", "m:home")]]
    )
    await _render(
        update,
        "⚡ <b>Pulsa & PLN</b>\n\n"
        "Pilih kategori produk. Harga sudah termasuk biaya admin toko.\n"
        "Pembayaran bisa memakai QRIS otomatis atau transfer bank.",
        markup,
    )


async def show_products(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    category_id: int,
    page: int = 0,
) -> None:
    db = get_db(context)
    settings = await db.get_settings()
    name = await ppob_service.category_name(db, category_id)
    rows = await ppob_service.products_in_category(db, category_id)
    if not rows:
        await _render(
            update,
            "Produk di kategori ini belum tersedia.",
            menus.back_menu("⬅️ Kategori", "ppb:home"),
        )
        return

    total_pages = max(1, (len(rows) + PER_PAGE - 1) // PER_PAGE)
    page = max(0, min(int(page), total_pages - 1))
    items = rows[page * PER_PAGE : (page + 1) * PER_PAGE]
    buttons = [
        menus.primary(
            f"{row['name']} • {format_rupiah(_price(row, settings))}",
            f"ppb:s:{row['id']}",
        )
        for row in items
    ]
    nav = []
    if page > 0:
        nav.append(menus.primary("⬅️ Sebelumnya", f"ppb:c:{category_id}:{page - 1}"))
    if page < total_pages - 1:
        nav.append(menus.primary("Berikutnya ➡️", f"ppb:c:{category_id}:{page + 1}"))
    grid = [buttons[i : i + 1] for i in range(len(buttons))]
    if nav:
        grid.append(nav)
    grid.append(
        [
            menus.primary("⬅️ Kategori", "ppb:home"),
            menus.neutral("🏠 Menu", "m:home"),
        ]
    )
    hint = f"\n\nHalaman {page + 1}/{total_pages}" if total_pages > 1 else ""
    await _render(
        update,
        f"⚡ <b>{esc(name or 'Produk')}</b>\n\n"
        "Pilih produk untuk melihat harga dan mulai pembelian."
        + hint,
        menus.kb(grid),
    )


async def pick_product(
    update: Update, context: ContextTypes.DEFAULT_TYPE, service_id: int
) -> None:
    db = get_db(context)
    settings = await db.get_settings()
    service = await ppob_service.get_product(db, service_id)
    if service is None:
        await helpers.safe_answer(update.callback_query, "Produk tidak tersedia.", True)
        return
    context.user_data["ppob"] = {"service_id": int(service_id)}
    context.user_data["state"] = "ppob_target"
    note = str(service.get("description") or "").strip()
    await _render(
        update,
        "🧾 <b>Pembelian Produk</b>\n\n"
        f"Produk: <b>{esc(service['name'])}</b>\n"
        f"Kode: <code>{esc(service['provider_service_id'])}</code>\n"
        f"Harga: <b>{format_rupiah(_price(service, settings))}</b>\n"
        + (f"\nCatatan: {esc(note)}\n" if note else "\n")
        + "\nKirim nomor / ID tujuan (contoh: <code>08123456789</code>).",
        menus.kb([[menus.danger("❌ Batal", "m:home")]]),
    )


async def handle_target_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Buat pesanan PPOB setelah pengguna mengirim nomor tujuan."""

    from handlers import user as user_handlers

    message = update.effective_message
    db = get_db(context)
    draft = context.user_data.get("ppob") or {}
    service_id = int(draft.get("service_id") or 0)
    target = str(message.text or "").strip()
    if not TARGET_PATTERN.fullmatch(target):
        await message.reply_text(
            "⚠️ Nomor/ID tujuan tidak valid. Gunakan 3–40 karakter: huruf, "
            "angka, titik, garis bawah, atau tanda hubung.\n\n"
            "Contoh: <code>08123456789</code>",
            reply_markup=menus.kb([[menus.danger("❌ Batal", "m:home")]]),
            parse_mode=ParseMode.HTML,
        )
        return

    service = await ppob_service.get_product(db, service_id)
    context.user_data.pop("ppob", None)
    context.user_data.pop("state", None)
    if service is None:
        await message.reply_text(
            "Produk ini sudah tidak tersedia. Silakan pilih produk lain.",
            reply_markup=menus.back_menu("⚡ Pulsa & PLN", "ppb:home"),
        )
        return

    user = await user_handlers.upsert_user(db, update.effective_user)
    if user_handlers._is_blocked(user):
        await message.reply_text("🚫 Akun kamu diblokir. Hubungi admin.")
        return

    settings = await db.get_settings()
    try:
        order = await order_service.create_order(
            db, user, service, 1, target, dict(settings)
        )
    except Exception:  # noqa: BLE001 - jangan sampai bot berhenti
        logger.exception("Gagal membuat pesanan PPOB untuk %s", user["telegram_id"])
        context.user_data["ppob"] = draft
        context.user_data["state"] = "ppob_target"
        await message.reply_text(
            "Gagal membuat pesanan. Silakan kirim nomor tujuan sekali lagi."
        )
        return

    await user_handlers._show_payment_card(update, context, order)
    await notify.notify_admins(
        context.bot,
        "🆕 <b>Pesanan PPOB Baru</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Pelanggan: {esc(user.get('full_name') or '-')} "
        f"(<code>{user['telegram_id']}</code>)\n"
        f"Produk: {esc(order['service_name'])}\n"
        f"Tujuan: {esc(order['target'])}\n"
        f"Total: <b>{format_rupiah(order['total_price'])}</b>\n"
        "Status: Menunggu Pembayaran",
    )


async def cb_ppob(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await helpers.safe_answer(query)
    parts = query.data.split(":")
    action = parts[1] if len(parts) > 1 else "home"
    if action == "home":
        await show_categories(update, context)
        return
    if action == "c" and len(parts) >= 4:
        try:
            category_id = int(parts[2])
            page = int(parts[3])
        except ValueError:
            await show_categories(update, context)
            return
        await show_products(update, context, category_id, page)
        return
    if action == "s" and len(parts) >= 3:
        try:
            service_id = int(parts[2])
        except ValueError:
            await show_categories(update, context)
            return
        await pick_product(update, context, service_id)
        return
    await show_categories(update, context)
