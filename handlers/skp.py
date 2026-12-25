"""Katalog SekaliPay Reseller untuk pembeli (prefix callback ``skp:``)."""

from __future__ import annotations

import json
import logging
import math
from typing import Any, Mapping

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from keyboards import skp_kb
from services import animations, nokos as nokos_service, notify, skp, skp_checkout, stock_alerts
from utils import helpers, i18n
from utils.helpers import esc, format_rupiah

logger = logging.getLogger(__name__)

PER_PAGE = 8


def _db(context: ContextTypes.DEFAULT_TYPE):
    return context.application.bot_data["db"]


def _draft(context: ContextTypes.DEFAULT_TYPE) -> "dict[str, Any]":
    draft = context.user_data.get("skp_draft")
    if not isinstance(draft, dict):
        draft = {}
        context.user_data["skp_draft"] = draft
    return draft


def _field_rows(draft: Mapping[str, Any]) -> str:
    fields = draft.get("fields") or []
    values = draft.get("values") or {}
    lines = []
    for field in fields:
        value = str(values.get(field["key"], "") or "-")
        lines.append(f"{esc(field['label'])}: <code>{esc(value)}</code>")
    return "\n".join(lines)


async def _reset(context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.pop("skp_draft", None)
    if context.user_data.get("state") in ("skp_form", "skp_search"):
        context.user_data.pop("state", None)


async def _ask_field(update_or_query, context: ContextTypes.DEFAULT_TYPE) -> None:
    draft = _draft(context)
    fields = draft.get("fields") or []
    step = int(draft.get("step") or 0)
    values = draft.get("values") or {}
    while step < len(fields) and str(values.get(fields[step]["key"], "")).strip():
        step += 1
    draft["step"] = step
    if step >= len(fields):
        await _show_summary(update_or_query, context)
        return
    field = fields[step]
    context.user_data["state"] = "skp_form"
    text = (
        f"📝 <b>{esc(draft.get('product_name'))} — {esc(draft.get('variant_name'))}</b>\n\n"
        f"Masukkan <b>{esc(field['label'])}</b>."
    )
    if field.get("hint"):
        text += f"\n{esc(field['hint'])}"
    text += "\n\nKetik /cancel untuk membatalkan."
    can_check = bool(skp.validation_info(draft.get("validation")).get("available"))
    kb = skp_kb.form(can_check, int(draft.get("variant_id") or 0))
    if hasattr(update_or_query, "message"):
        await helpers.render(update_or_query, text, kb)
    else:
        await update_or_query.reply_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)


async def _show_summary(update_or_query, context: ContextTypes.DEFAULT_TYPE) -> None:
    draft = _draft(context)
    context.user_data["state"] = "skp_form"
    text = (
        "🧾 <b>KONFIRMASI PESANAN</b>\n\n"
        f"Produk: {esc(draft.get('product_name'))}\n"
        f"Layanan: {esc(draft.get('variant_name'))}\n\n"
        f"{_field_rows(draft)}\n\n"
        f"Harga: <b>{format_rupiah(draft.get('sell_price'))}</b>\n\n"
        "Pastikan data sudah benar sebelum melanjutkan."
    )
    kb = skp_kb.confirm()
    if hasattr(update_or_query, "message"):
        await helpers.render(update_or_query, text, kb)
    else:
        await update_or_query.reply_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)


async def _lang(query, context: ContextTypes.DEFAULT_TYPE) -> str:
    return i18n.normalize(
        await _db(context).scalar(
            "SELECT lang FROM users WHERE telegram_id = ?",
            (int(query.from_user.id),),
            default="id",
        )
    )


async def _show_home(query, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = _db(context)
    lang = await _lang(query, context)
    if not await skp.is_configured(db):
        await helpers.render(
            query,
            i18n.t(lang, "skp_home_title")
            + "\n\n"
            + i18n.t(lang, "skp_inactive"),
            skp_kb.back(i18n.t(lang, "menu_home"), "m:home"),
        )
        return
    groups = await skp.catalog_groups(db)
    if not groups:
        await helpers.render(
            query,
            i18n.t(lang, "skp_home_title") + "\n\n" + i18n.t(lang, "skp_empty"),
            skp_kb.back(i18n.t(lang, "menu_home"), "m:home"),
        )
        return
    total = await skp.catalog_total(db)
    settings = await db.get_settings()
    # Kelompok Nokos hanya terisi bila API SekaliPay mengirim produk nokos.
    # Bila tidak, tampilkan pintasan ke layanan Nokos milik bot.
    has_nokos_group = any(str(row.get("key")) == "nokos" for row in groups)
    show_nokos = not has_nokos_group and nokos_service.is_enabled(settings)
    await helpers.render(
        query,
        "🛍️ <b>Katalog Produk SekaliPay</b>\n"
        "Silakan pilih kategori produk:",
        skp_kb.catalog_home(groups, total, lang, nokos=show_nokos),
    )


async def _show_catalog(
    query,
    context: ContextTypes.DEFAULT_TYPE,
    group: str = "all",
    filter_key: str = "all",
    page: int = 0,
) -> None:
    """Daftar varian datar satu kelompok dengan chip filter."""

    db = _db(context)
    lang = await _lang(query, context)
    key = "" if str(group or "") in ("", "all") else str(group)
    active_filter = "" if str(filter_key or "") in ("", "all") else str(filter_key)
    rows_data, total = await skp.group_variants(
        db,
        group=key,
        filter_key=active_filter,
        page=max(0, page),
        per_page=PER_PAGE,
    )
    info = skp.group_info(key) if key else {
        "label": "🔎 SEMUA",
        "emoji": "🔎",
    }
    if not info:
        info = {"label": "📦 LAINNYA", "emoji": "📦"}
    title = f"{info['emoji']} <b>{esc(info['label'])} — Pilih nominal/layanan</b>"
    lines = [title, f"<b>{total}</b> varian"]
    chip_label = skp.filter_label(key, active_filter) if active_filter else ""
    if chip_label:
        lines.append(f"Filter: {esc(chip_label)}")
    pages = max(1, math.ceil(total / PER_PAGE))
    lines.append(f"Halaman {max(0, page) + 1} / {pages}")
    if not rows_data:
        lines.append("")
        lines.append("Tidak ada varian pada filter ini.")
    chips = await skp.available_filters(db, key) if key else []
    settings = await db.get_settings()
    rows_ready = [
        {**row, "sell_price": skp.sell_price(row.get("price"), row, settings)}
        for row in rows_data
    ]
    await helpers.render(
        query,
        "\n".join(lines),
        skp_kb.catalog(
            rows_ready,
            key or "all",
            active_filter or "all",
            max(0, page),
            pages,
            chips,
            lang,
        ),
    )


async def _show_category(query, context: ContextTypes.DEFAULT_TYPE, category_id: int, page: int) -> None:
    db = _db(context)
    category = await skp.category(db, int(category_id))
    if not category:
        await _show_home(query, context)
        return
    lang = await _lang(query, context)
    rows_data, total = await skp.sale_products(
        db, category_key=str(category["api_id"]), page=max(0, page), per_page=PER_PAGE
    )
    pages = max(1, math.ceil(total / PER_PAGE))
    text = (
        f"{category.get('emoji') or '📦'} <b>{esc(str(category['name']).upper())}</b>\n\n"
        + i18n.t(lang, "skp_pick_product", total=total)
    )
    await helpers.render(
        query,
        text,
        skp_kb.products(rows_data, int(category_id), max(0, page), pages, lang),
    )


async def _show_product(query, context: ContextTypes.DEFAULT_TYPE, product_id: int, page: int) -> None:
    db = _db(context)
    row = await skp.product(db, int(product_id))
    if not row:
        await _show_home(query, context)
        return
    lang = await _lang(query, context)
    variants = await skp.sale_variants(db, int(product_id))
    settings = await db.get_settings()
    data: "list[dict[str, Any]]" = []
    for item in variants:
        data.append(
            {
                **item,
                "sell_price": skp.sell_price(item.get("price"), row, settings),
            }
        )
    pages = max(1, math.ceil(len(data) / 10))
    start = max(0, page) * 10
    text = (
        f"🛒 <b>{esc(row['name'])}</b>\n"
        f"{i18n.t(lang, 'lbl_category')}: {esc(row.get('category_name') or '-')}\n\n"
        + i18n.t(lang, "skp_pick_variant")
    )
    await helpers.render(
        query,
        text,
        skp_kb.variants(
            data[start : start + 10], int(product_id), max(0, page), pages, lang
        ),
    )


async def _show_variant(
    query,
    context: ContextTypes.DEFAULT_TYPE,
    variant_id: int,
    group: str = "",
    filter_key: str = "",
    page: int = 0,
) -> None:
    db = _db(context)
    row = await skp.variant(db, int(variant_id))
    if not row:
        await _show_home(query, context)
        return
    settings = await db.get_settings()
    lang = await _lang(query, context)
    price = skp.sell_price(row.get("price"), row, settings)
    compare = skp.compare_price(row)
    fields = skp.normalize_fields(row.get("required_fields"))
    stock = int(row.get("stock") or -1)
    lines = [
        f"💎 <b>{esc(row.get('product_name'))}</b>",
        f"{i18n.t(lang, 'lbl_name')}: {esc(row.get('name'))}",
        f"{i18n.t(lang, 'lbl_price')}: <b>{format_rupiah(price)}</b>",
    ]
    if compare > price:
        lines.append(f"Harga normal: <s>{format_rupiah(compare)}</s>")
    lines.append(f"Status: {skp.stock_text(stock)}")
    badge = skp.process_badge(row.get("order_process"))
    if badge:
        lines.append(badge)
    lines.extend(
        [
            f"{i18n.t(lang, 'lbl_category')}: {esc(row.get('category_name') or '-')}",
            f"{i18n.t(lang, 'lbl_process')}: {esc((row.get('order_process') or 'otomatis').upper())}",
        ]
    )
    if stock >= 0:
        lines.append(f"{i18n.t(lang, 'lbl_stock')}: {stock}")
    lines.append("")
    if stock == 0:
        lines.append(i18n.t(lang, "stock_out"))
        lines.append("")
    lines.append(i18n.t(lang, "lbl_fields"))
    for field in fields:
        lines.append(f"• {esc(field['label'])}")
    if skp.validation_available(row):
        lines.append("\n" + i18n.t(lang, "skp_check_note"))
    back_data = (
        f"skp:g:{group}:{filter_key or 'all'}:{int(page)}"
        if group
        else f"skp:p:{row['product_id']}:0"
    )
    await helpers.render(
        query,
        "\n".join(lines),
        skp_kb.variant_detail(
            int(variant_id),
            int(row["product_id"]),
            skp.validation_available(row),
            out_of_stock=stock == 0,
            notify_label=i18n.t(lang, "stock_btn"),
            lang=lang,
            back_data=back_data,
        ),
    )


async def _start_form(query, context: ContextTypes.DEFAULT_TYPE, variant_id: int) -> None:
    db = _db(context)
    row = await skp.variant(db, int(variant_id))
    if not row:
        await _show_home(query, context)
        return
    if int(row.get("stock") or -1) == 0:
        await helpers.render(
            query,
            "❌ Stok produk ini sedang habis. Pilih varian lain.",
            skp_kb.back("⬅️ Kembali", f"skp:p:{row['product_id']}:0"),
        )
        return
    settings = await db.get_settings()
    context.user_data["skp_draft"] = {
        "variant_id": int(variant_id),
        "product_id": int(row["product_id"]),
        "product_name": str(row.get("product_name") or ""),
        "variant_name": str(row.get("name") or ""),
        "fields": skp.normalize_fields(row.get("required_fields")),
        "values": {},
        "step": 0,
        "sell_price": skp.sell_price(row.get("price"), row, settings),
        "validation": row.get("validation"),
    }
    await _ask_field(query, context)


async def _check_id(
    query, context: ContextTypes.DEFAULT_TYPE, variant_id: int = 0
) -> None:
    draft = _draft(context)
    if not draft.get("variant_id") and variant_id:
        db = _db(context)
        row = await skp.variant(db, int(variant_id))
        if not row:
            return
        settings = await db.get_settings()
        context.user_data["skp_draft"] = {
            "variant_id": int(variant_id),
            "product_id": int(row["product_id"]),
            "product_name": str(row.get("product_name") or ""),
            "variant_name": str(row.get("name") or ""),
            "fields": skp.normalize_fields(row.get("required_fields")),
            "values": {},
            "step": 0,
            "sell_price": skp.sell_price(row.get("price"), row, settings),
            "validation": row.get("validation"),
        }
        await helpers.safe_answer(
            query, "Isi data tujuan dulu, lalu tekan Cek ID.", True
        )
        await _ask_field(query, context)
        return
    values = draft.get("values") or {}
    fields = draft.get("fields") or []
    target = ""
    zone = ""
    for field in fields:
        kind = skp.field_kind(field["key"])
        value = str(values.get(field["key"], "") or "")
        if kind == "zone":
            zone = value
        elif kind == "target" and not target:
            target = value
    if not target:
        await helpers.safe_answer(query, "Isi data tujuan dulu.", True)
        return
    db = _db(context)
    variant = await skp.variant(db, int(draft.get("variant_id") or 0))
    if not variant:
        return
    await helpers.safe_answer(query, "Memeriksa ID…")
    ok, message = await skp.validate_account(db, variant.get("api_id"), target, zone)
    await helpers.render(
        query,
        ("✅ <b>Cek ID Berhasil</b>\n\n" if ok else "⚠️ <b>Cek ID</b>\n\n") + message,
        skp_kb.form(True, int(draft.get("variant_id") or 0)),
    )


async def _create_order(query, context: ContextTypes.DEFAULT_TYPE) -> None:
    draft = _draft(context)
    if not draft:
        await _show_home(query, context)
        return
    for field in draft.get("fields") or []:
        if not str((draft.get("values") or {}).get(field["key"], "")).strip():
            draft["step"] = 0
            await helpers.safe_answer(query, "Lengkapi data pesanan dulu.", True)
            await _ask_field(query, context)
            return
    await helpers.safe_answer(query, "Membuat invoice…")
    db = _db(context)
    row = await skp.variant(db, int(draft.get("variant_id") or 0))
    if not row:
        await _show_home(query, context)
        return
    order = await skp.create_order(
        db,
        int(query.from_user.id),
        row,
        draft.get("values") or {},
    )
    await _reset(context)
    await _show_methods(query, context, order)
    await notify.notify_admins(
        context.bot,
        "🛍️ <b>Pesanan SKP baru</b>\n"
        f"Invoice: <code>{order['invoice']}</code>\n"
        f"Produk: {esc(order['product_name'])} — {esc(order['variant_name'])}\n"
        f"Total: {format_rupiah(order['sell_price'])}\n"
        "Pembeli memilih channel top up; pesanan otomatis dikirim setelah "
        "pembayaran masuk ke saldo reseller.",
    )


async def _manual_methods(db) -> "list[dict[str, Any]]":
    """Metode transfer manual saja. Gateway merchant lama tidak ditampilkan."""

    methods = await db.fetchall(
        "SELECT * FROM payment_methods WHERE is_active = 1 ORDER BY sort_order, id"
    )
    return [
        {**method, "automatic": False}
        for method in methods
        if str(method.get("kind") or "").lower() not in skp_checkout.LEGACY_KINDS
    ]


async def _show_methods(query, context: ContextTypes.DEFAULT_TYPE, order: Mapping[str, Any]) -> None:
    """Tampilkan channel top up reseller dan transfer manual satu pesanan."""

    db = _db(context)
    error = ""
    try:
        # Selalu ambil daftar channel terbaru agar channel yang baru aktif
        # (mis. QRIS) langsung muncul tanpa menunggu cache kedaluwarsa.
        channels = await skp_checkout.channels(db, force=True)
    except Exception as exc:  # noqa: BLE001 - tampilkan pesan aman
        channels = []
        error = skp.error_message(exc)
    manual = await _manual_methods(db)
    topup = await db.fetchone(
        "SELECT * FROM skp_topups WHERE order_id = ? "
        "AND status IN ('pending', 'awaiting_payment') ORDER BY id DESC LIMIT 1",
        (int(order["id"]),),
    )
    lines = [
        "💳 <b>Pilih Metode Pembayaran</b>",
        "",
        f"Invoice: <code>{esc(order['invoice'])}</code>",
        f"Produk: {esc(order.get('product_name'))} — {esc(order.get('variant_name'))}",
        f"Total: <b>{format_rupiah(order.get('sell_price'))}</b>",
        "",
        "📱 Pembayaran otomatis: pilih channel di bawah. Pesanan langsung "
        "dikirim setelah pembayaran masuk.",
    ]
    if topup:
        lines += [
            "",
            f"⏳ Tagihan aktif: <b>{format_rupiah(topup.get('amount'))}</b> "
            f"lewat {esc(topup.get('code'))}.",
        ]
    if error:
        lines += ["", "⚠️ Channel otomatis gagal dimuat: " + esc(error)]
    if manual:
        lines += ["", "🧾 Transfer manual: admin memverifikasi bukti transfer."]
    if not channels and not manual:
        lines += ["", "Belum ada channel pembayaran. Hubungi admin."]
    context.user_data["skp_channels"] = [
        str(row.get("service") or "") for row in channels
    ]
    await helpers.render(
        query, "\n".join(lines), skp_kb.methods(int(order["id"]), channels, manual)
    )


async def _channel_services(db, context: ContextTypes.DEFAULT_TYPE) -> "list[str]":
    services = context.user_data.get("skp_channels") or []
    if not services:
        channels = await skp_checkout.channels(db)
        services = [str(row.get("service") or "") for row in channels]
        context.user_data["skp_channels"] = services
    return list(services)


async def _choose_channel(
    query, context: ContextTypes.DEFAULT_TYPE, order_id: int, index: int
) -> None:
    """Buat invoice top up untuk channel pilihan pembeli."""

    db = _db(context)
    order = await skp.get_order(db, int(order_id))
    if not order or int(order["user_telegram_id"]) != int(query.from_user.id):
        await helpers.safe_answer(query, "Pesanan tidak ditemukan.", True)
        return
    if order["status"] != "waiting_payment":
        await helpers.safe_answer(query, "Pesanan ini sudah tidak menunggu pembayaran.", True)
        return
    try:
        services = await _channel_services(db, context)
    except Exception as exc:  # noqa: BLE001
        await helpers.safe_answer(query, skp.error_message(exc), True)
        return
    if index >= len(services) or not services[index]:
        await helpers.safe_answer(query, "Channel tidak tersedia. Muat ulang metode.", True)
        return
    await helpers.safe_answer(query, "Membuat tagihan…")
    try:
        row = await skp_checkout.start(db, order, services[index])
    except Exception as exc:  # noqa: BLE001 - semua error jadi pesan aman
        await helpers.render(
            query,
            "❌ " + esc(skp.error_message(exc)),
            skp_kb.back("💳 Ganti Metode", f"skp:pm:{int(order_id)}"),
        )
        return
    photo = str(row.get("qr_link") or "").strip() or None
    await helpers.render(
        query,
        skp_checkout.text(order, row),
        skp_kb.gateway(int(order_id)),
        photo=photo,
    )


async def _choose_manual(
    query, context: ContextTypes.DEFAULT_TYPE, order_id: int, method_id: int
) -> None:
    db = _db(context)
    order = await skp.get_order(db, int(order_id))
    if not order or int(order["user_telegram_id"]) != int(query.from_user.id):
        await helpers.safe_answer(query, "Pesanan tidak ditemukan.", True)
        return
    if order["status"] != "waiting_payment":
        await helpers.safe_answer(query, "Pesanan ini sudah tidak menunggu pembayaran.", True)
        return
    method = await db.fetchone(
        "SELECT * FROM payment_methods WHERE id = ? AND is_active = 1", (int(method_id),)
    )
    if not method:
        await helpers.safe_answer(query, "Metode tidak tersedia.", True)
        return
    settings = await db.get_settings()
    await helpers.render(
        query, skp.payment_text(order, settings), skp_kb.payment(int(order_id))
    )


async def _check_payment(query, context: ContextTypes.DEFAULT_TYPE, order_id: int) -> None:
    db = _db(context)
    order = await skp.get_order(db, int(order_id))
    if not order or int(order["user_telegram_id"]) != int(query.from_user.id):
        await helpers.safe_answer(query, "Pesanan tidak ditemukan.", True)
        return
    await helpers.safe_answer(query, "Memeriksa pembayaran…")
    try:
        status, message = await skp_checkout.check(db, context.bot, int(order_id))
    except Exception as exc:  # noqa: BLE001
        status, message = "error", skp.error_message(exc)
    fresh = await skp.get_order(db, int(order_id)) or order
    ok = status == "paid"
    icon = "✅" if ok else ("⏳" if status == "pending" else "❌")
    topup = await db.fetchone(
        "SELECT * FROM skp_topups WHERE order_id = ? "
        "AND status IN ('pending', 'awaiting_payment') ORDER BY id DESC LIMIT 1",
        (int(order_id),),
    )
    if ok or fresh["status"] != "waiting_payment" or not topup:
        await helpers.render(
            query,
            f"{icon} " + esc(message),
            skp_kb.order_detail(int(order_id))
            if ok or fresh["status"] != "waiting_payment"
            else skp_kb.gateway(int(order_id)),
        )
        return
    photo = str(topup.get("qr_link") or "").strip() or None
    await helpers.render(
        query,
        "⏳ " + esc(message) + "\n\n" + skp_checkout.text(order, topup),
        skp_kb.gateway(int(order_id)),
        photo=photo,
    )


async def _show_order(query, context: ContextTypes.DEFAULT_TYPE, order_id: int) -> None:
    db = _db(context)
    order = await skp.get_order(db, int(order_id))
    if not order or int(order["user_telegram_id"]) != int(query.from_user.id):
        await helpers.safe_answer(query, "Pesanan tidak ditemukan.", True)
        return
    labels = {
        "waiting_payment": "⏳ Menunggu pembayaran",
        "waiting_verification": "🔎 Menunggu verifikasi admin",
        "paid": "✅ Pembayaran diterima",
        "submitting": "📤 Mengirim ke provider",
        "processing": "⏳ Sedang diproses provider",
        "completed": "✅ Berhasil",
        "partial": "⚠️ Selesai sebagian",
        "submit_failed": "⚠️ Gagal dikirim, menunggu admin",
        "failed": "❌ Gagal",
        "canceled": "🚫 Dibatalkan",
    }
    target = json.loads(order.get("target") or "{}")
    lines = [
        "🧾 <b>DETAIL PESANAN</b>",
        "",
        f"Invoice: <code>{esc(order['invoice'])}</code>",
        f"Produk: {esc(order['product_name'])}",
        f"Varian: {esc(order['variant_name'])}",
    ]
    for key, value in (target or {}).items():
        lines.append(f"{esc(key)}: <code>{esc(value)}</code>")
    lines.extend(
        [
            f"Total: <b>{format_rupiah(order['sell_price'])}</b>",
            f"Status: {labels.get(order['status'], esc(order['status']))}",
        ]
    )
    if order.get("result_text"):
        lines.extend(["", esc(order["result_text"])])
    await helpers.render(
        query,
        "\n".join(lines),
        skp_kb.order_detail(int(order_id))
        if order["status"] != "waiting_payment"
        else skp_kb.gateway(int(order_id)),
    )


async def _show_history(query, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = _db(context)
    rows = await skp.user_orders(db, int(query.from_user.id))
    if not rows:
        await helpers.render(
            query,
            "🧾 <b>Pesanan Saya</b>\n\nBelum ada pesanan katalog.",
            skp_kb.back("🛍️ Katalog", "skp:home"),
        )
        return
    await helpers.render(
        query, "🧾 <b>Pesanan Saya</b>\n\nPilih pesanan:", skp_kb.history(rows)
    )


async def cb_skp(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None:
        return
    parts = str(query.data or "").split(":")
    action = parts[1] if len(parts) > 1 else "home"
    args = parts[2:]
    page = args[1] if len(args) > 1 and args[1].isdigit() else ""
    # Animasi loading hanya saat pindah layar. Tombol halaman dan tombol kecil
    # (Cek ID) tidak memutar animasi supaya terasa cepat.
    same_screen = action in ("chk", "na") or (
        action in ("c", "p") and page and int(page) > 0
    )
    if not same_screen:
        try:
            settings = await _db(context).get_settings()
            await animations.loading(
                context.bot, int(update.effective_user.id), settings
            )
        except Exception:  # noqa: BLE001 - animasi tidak boleh memblokir menu
            logger.debug("Animasi loading Shopee gagal.", exc_info=True)
    try:
        if action == "home":
            await helpers.safe_answer(query)
            await _reset(context)
            await _show_home(query, context)
            return
        if action == "c" and args and args[0].isdigit():
            await helpers.safe_answer(query)
            page = int(args[1]) if len(args) > 1 and args[1].isdigit() else 0
            await _show_category(query, context, int(args[0]), page)
            return
        if action == "p" and args and args[0].isdigit():
            await helpers.safe_answer(query)
            page = int(args[1]) if len(args) > 1 and args[1].isdigit() else 0
            await _show_product(query, context, int(args[0]), page)
            return
        if action in ("g", "f") and args and args[0]:
            await helpers.safe_answer(query)
            group = args[0]
            filter_key = args[1] if len(args) > 1 and args[1] else "all"
            page = int(args[2]) if len(args) > 2 and args[2].isdigit() else 0
            await _show_catalog(query, context, group, filter_key, page)
            return
        if action == "v" and args and args[0].isdigit():
            await helpers.safe_answer(query)
            group = args[1] if len(args) > 1 and args[1] else ""
            filter_key = args[2] if len(args) > 2 and args[2] else ""
            page = int(args[3]) if len(args) > 3 and args[3].isdigit() else 0
            await _show_variant(query, context, int(args[0]), group, filter_key, page)
            return
        if action == "na" and args and args[0].isdigit():
            db = _db(context)
            variant_id = int(args[0])
            added = await stock_alerts.subscribe(
                db, int(update.effective_user.id), stock_alerts.KIND_SKP, variant_id
            )
            info = await stock_alerts.variant_info(db, variant_id)
            lang = i18n.normalize(
                await db.scalar(
                    "SELECT lang FROM users WHERE telegram_id = ?",
                    (int(update.effective_user.id),),
                    default="id",
                )
            )
            message = i18n.t(lang, "stock_ok" if added else "stock_already")
            await helpers.safe_answer(query, message)
            if info:
                await helpers.render(
                    query,
                    ("🔔 <b>" + esc(str(info.get("product_name") or "")) + "</b>\n"
                     + esc(str(info.get("name") or "")) + "\n\n" + message),
                    skp_kb.back("⬅️ Kembali", f"skp:p:{info['product_id']}:0"),
                )
            return
        if action == "buy" and args and args[0].isdigit():
            await helpers.safe_answer(query)
            await _start_form(query, context, int(args[0]))
            return
        if action == "chk":
            await _check_id(
                query, context, int(args[0]) if args and args[0].isdigit() else 0
            )
            return
        if action == "ok":
            await helpers.safe_answer(query)
            draft = _draft(context)
            values = draft.get("values") or {}
            if any(
                not str(values.get(field["key"], "")).strip()
                for field in (draft.get("fields") or [])
            ):
                await _ask_field(query, context)
            else:
                await _show_summary(query, context)
            return
        if action == "mkok":
            await _create_order(query, context)
            return
        if action == "pm" and args and args[0].isdigit():
            await helpers.safe_answer(query)
            order = await skp.get_order(_db(context), int(args[0]))
            if order and int(order["user_telegram_id"]) == int(query.from_user.id):
                await _show_methods(query, context, order)
            return
        if action == "ch" and len(args) >= 2 and args[0].isdigit() and args[1].isdigit():
            await _choose_channel(query, context, int(args[0]), int(args[1]))
            return
        if action == "choff":
            await helpers.safe_answer(
                query, "Channel ini sedang tidak tersedia. Pilih channel lain.", True
            )
            return
        if action == "pms" and len(args) >= 2 and args[0].isdigit() and args[1].isdigit():
            await _choose_manual(query, context, int(args[0]), int(args[1]))
            return
        if action == "cek" and args and args[0].isdigit():
            await _check_payment(query, context, int(args[0]))
            return
        if action == "claim" and args and args[0].isdigit():
            await helpers.safe_answer(query)
            ok, message = await skp.mark_claimed(_db(context), context.bot, int(args[0]))
            await helpers.render(
                query,
                ("✅ " if ok else "⚠️ ") + esc(message),
                skp_kb.order_detail(int(args[0])),
            )
            return
        if action == "cancel" and args and args[0].isdigit():
            await helpers.safe_answer(query)
            order = await skp.get_order(_db(context), int(args[0]))
            if order and int(order["user_telegram_id"]) == int(query.from_user.id):
                message = await skp.cancel_order(_db(context), int(args[0]))
                await helpers.render(
                    query, "ℹ️ " + esc(message), skp_kb.back("🛍️ Katalog", "skp:home")
                )
            return
        if action == "od" and args and args[0].isdigit():
            await helpers.safe_answer(query)
            await _show_order(query, context, int(args[0]))
            return
        if action == "hist":
            await helpers.safe_answer(query)
            await _show_history(query, context)
            return
        if action == "search":
            await helpers.safe_answer(query)
            context.user_data["state"] = "skp_search"
            context.user_data["skp_search_group"] = args[0] if args else "all"
            await helpers.render(
                query,
                "🔎 <b>Cari Varian Produk</b>\n\n"
                "Ketik nama produk atau layanan.\n"
                "Ketik /cancel untuk membatalkan.",
                skp_kb.back("⬅️ Kembali", "skp:home"),
            )
            return
    except Exception:  # noqa: BLE001 - satu aksi gagal tidak mematikan bot
        logger.exception("Aksi katalog SKP gagal: %s", query.data)
        await helpers.render(
            query,
            "❌ Terjadi kesalahan. Coba lagi.",
            skp_kb.back("🛍️ Katalog", "skp:home"),
        )
        return
    await helpers.safe_answer(query)
    await _show_home(query, context)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Tangani input form/cari katalog. Kembalikan True bila diproses."""

    state = context.user_data.get("state")
    if state not in ("skp_form", "skp_search"):
        return False
    message = update.effective_message
    text = (message.text or "").strip() if message else ""
    if not text:
        return True
    if text.lower() in ("/cancel", "batal", "cancel"):
        await _reset(context)
        await message.reply_text(
            "❌ Dibatalkan.",
            reply_markup=skp_kb.back("🛍️ Katalog", "skp:home"),
            parse_mode=ParseMode.HTML,
        )
        return True

    if state == "skp_search":
        context.user_data.pop("state", None)
        db = _db(context)
        group = str(context.user_data.pop("skp_search_group", "all") or "all")
        key = "" if group in ("", "all") else group
        rows, total = await skp.group_variants(
            db, group=key, search=text, page=0, per_page=PER_PAGE
        )
        if not rows:
            await message.reply_text(
                f"🔎 Tidak ada varian yang cocok dengan <b>{esc(text)}</b>.",
                reply_markup=skp_kb.back("🛍️ Katalog", "skp:home"),
                parse_mode=ParseMode.HTML,
            )
            return True
        settings = await db.get_settings()
        ready = [
            {**row, "sell_price": skp.sell_price(row.get("price"), row, settings)}
            for row in rows
        ]
        await message.reply_text(
            f"🔎 <b>Hasil pencarian</b> — {total} varian",
            reply_markup=skp_kb.catalog(ready, key or "all", "all", 0, 1),
            parse_mode=ParseMode.HTML,
        )
        return True

    draft = _draft(context)
    fields = draft.get("fields") or []
    step = int(draft.get("step") or 0)
    if step >= len(fields):
        await _show_summary(message, context)
        return True
    field = fields[step]
    if len(text) > 200:
        await message.reply_text("❌ Data terlalu panjang (maksimal 200 karakter).")
        return True
    values = draft.setdefault("values", {})
    values[field["key"]] = text
    draft["step"] = step + 1
    await _ask_field(message, context)
    return True
