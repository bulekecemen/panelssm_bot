"""Handler sisi pelanggan untuk layanan Nokos (nomor virtual)."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Mapping

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import ADMIN_IDS
from handlers.user import get_db, schedule_countdown, upsert_user
from keyboards import admin_kb, menus, nokos_kb
from services import (
    animations,
    channel,
    forcejoin,
    mutations,
    nokos as nokos_service,
    notify,
    sekalipay_flow as sekalipay_service,
    tokoshopp_flow as tokoshopp_service,
    zannpay_flow as zannpay_service,
    receipts,
    wallet as wallet_service,
)
from services.nokos_api import NokosError
from utils import helpers
from utils.flags import flag_for
from utils.helpers import (
    esc,
    fmt_dt,
    format_rupiah,
    now_utc,
    paginate,
    parse_dt,
    to_decimal,
)

logger = logging.getLogger(__name__)

# Gateway QRIS otomatis: jenis metode → modul alurnya.
AUTO_FLOWS = {
    "sekalipay": sekalipay_service,
    "tokoshopp": tokoshopp_service,
    "zannpay": zannpay_service,
}

COUNTRIES_PER_PAGE = 9
PRODUCTS_PER_PAGE = 8
HISTORY_PER_PAGE = 6

# Negara yang ditampilkan lebih dulu.
POPULAR_COUNTRIES = [
    "indonesia",
    "england",
    "usa",
    "malaysia",
    "singapore",
    "philippines",
    "vietnam",
    "thailand",
    "india",
    "russia",
    "germany",
    "france",
    "netherlands",
    "canada",
    "australia",
    "brazil",
    "turkey",
    "japan",
    "hongkong",
    "southafrica",
]

# Produk yang paling sering dicari.
POPULAR_PRODUCTS = [
    "whatsapp",
    "telegram",
    "google",
    "instagram",
    "facebook",
    "tiktok",
    "openai",
    "discord",
    "twitter",
    "amazon",
    "shopee",
    "tokopedia",
    "gojek",
    "grab",
    "dana",
    "ovo",
    "line",
    "netflix",
    "spotify",
    "microsoft",
    "yahoo",
    "tinder",
    "bumble",
    "paypal",
    "binance",
    "alipay",
    "wechat",
    "signal",
    "viber",
    "uber",
    "linkedin",
    "reddit",
    "snapchat",
    "twitch",
    "steam",
    "apple",
    "samsung",
    "xiaomi",
    "shein",
    "temu",
    "lazada",
]

_COUNTRY_CACHE: "dict[str, Any]" = {"expires": None, "items": []}


def _flow(context: ContextTypes.DEFAULT_TYPE) -> "dict[str, Any]":
    data = context.user_data.get("nokos")
    if not isinstance(data, dict):
        data = {}
        context.user_data["nokos"] = data
    return data


def _is_blocked(user: Mapping[str, Any]) -> bool:
    return bool(user.get("is_blocked"))


async def _render(update: Update, text: str, kb, photo=None) -> Any:
    if update.callback_query:
        return await helpers.render(update.callback_query, text, kb, photo=photo)
    await update.effective_message.reply_text(
        text,
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def _force_join_blocks(
    update: Update, context: ContextTypes.DEFAULT_TYPE, settings: Mapping[str, Any]
) -> bool:
    """True bila pengguna wajib bergabung tetapi belum/tidak lagi bergabung.

    Pemeriksaan memakai Telegram Bot API setiap kali, jadi pengguna yang keluar
    dari channel harus membuka akses lagi sebelum memakai Nokos.
    """

    state = await forcejoin.check(
        context.bot, settings, int(update.effective_user.id)
    )
    if state.get("joined"):
        return False
    channels = forcejoin.channels(settings)
    missing = {str(item.get("key") or "") for item in state.get("missing") or []}
    lines = [
        "🔒 <b>AKSES BELUM TERBUKA</b>",
        "",
        "Untuk memakai Nokos, bergabung dulu ke channel berikut:",
        "",
    ]
    for index, item in enumerate(channels, 1):
        mark = (
            "✅"
            if str(item.get("key") or "") not in missing
            else str(item.get("emoji") or "📢")
        )
        lines.append(f"{index}. {mark} {esc(item.get('label') or 'Channel')}")
    lines.extend(["", "Setelah bergabung, tekan tombol <b>CEK KEANGGOTAAN</b>."])
    if update.callback_query:
        await helpers.safe_answer(
            update.callback_query, "Ikuti channel wajib dulu untuk membuka akses.", True
        )
    await _render(update, "\n".join(lines), menus.force_join(channels))
    return True


# ------------------------------------------------------------------ katalog
async def _load_countries(settings: Mapping[str, Any]) -> "list[dict[str, Any]]":
    now = now_utc()
    expires = _COUNTRY_CACHE.get("expires")
    if expires and expires > now and _COUNTRY_CACHE.get("items"):
        return list(_COUNTRY_CACHE["items"])

    raw = await nokos_service.get_client(settings).countries()
    items: "list[dict[str, Any]]" = []
    fallback: "list[dict[str, Any]]" = []
    for key, info in raw.items():
        if not isinstance(info, dict):
            continue
        name = str(info.get("text_en") or key).strip() or str(key)
        # Bendera mengikuti ISO 3166-1 alpha-2; kode tak dikenal → 🌐.
        entry = {
            "key": str(key),
            "name": name,
            "label": f"{flag_for(str(key), name)} {name}",
        }
        fallback.append(entry)
        has_activation = any(
            isinstance(value, dict) and "activation" in value
            for value in info.values()
        )
        if has_activation:
            items.append(entry)
    if not items:
        items = fallback
    items.sort(
        key=lambda item: (
            0 if item["key"] in POPULAR_COUNTRIES else 1,
            item.get("name", item["label"]).lower(),
        )
    )
    _COUNTRY_CACHE["items"] = items
    _COUNTRY_CACHE["expires"] = now + timedelta(minutes=10)
    return list(items)


async def _show_home(
    update: Update, context: ContextTypes.DEFAULT_TYPE, settings: Mapping[str, Any], page: int = 0
) -> None:
    await helpers.typing(update)
    data = _flow(context)
    try:
        countries = await _load_countries(settings)
    except NokosError as exc:
        await _render(
            update,
            "📱 <b>Nokos</b>\n\n"
            f"⚠️ Gagal memuat daftar negara.\n<code>{esc(exc)}</code>",
            nokos_kb.back_home("🏠 Menu Utama", "m:home"),
        )
        return

    data["countries"] = countries
    page_rows, safe_page, pages, total = paginate(
        countries, page, COUNTRIES_PER_PAGE
    )
    text = (
        "📱 <b>Nokos — Nomor Virtual</b>\n\n"
        "Nomor virtual untuk menerima kode SMS verifikasi "
        "(WhatsApp, Telegram, Google, Shopee, dan lainnya).\n\n"
        "• Harga otomatis mengikuti kurs & markup toko.\n"
        "• Nomor aktif ±5–15 menit setelah dibeli.\n"
        "• Pembayaran manual; nomor dibeli setelah admin memverifikasi bukti transfer.\n\n"
        f"Pilih negara ({total} tersedia):"
    )
    await _render(
        update,
        text,
        nokos_kb.countries(
            page_rows, safe_page, pages, safe_page * COUNTRIES_PER_PAGE
        ),
    )


async def _show_products(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    settings: Mapping[str, Any],
    page: int = 0,
    heading: str = "",
) -> None:
    await helpers.typing(update)
    data = _flow(context)
    country = data.get("country") or {}
    products = data.get("products") or {}
    view = data.get("product_view") or []
    if not country or not view:
        await _show_home(update, context, settings)
        return

    page_rows, safe_page, pages, total = paginate(view, page, PRODUCTS_PER_PAGE)
    offset = safe_page * PRODUCTS_PER_PAGE
    rows: "list[dict[str, Any]]" = []
    for index, name in enumerate(page_rows):
        info = products.get(name) or {}
        sell, _ = nokos_service.price_idr(info.get("price"), settings)
        rows.append(
            {
                "name": str(name),
                "price_text": format_rupiah(sell),
                "index": offset + index,
            }
        )

    text = (
        f"{heading or '📱'} <b>{esc(country.get('label') or '')}</b>\n\n"
        "Pilih layanan yang ingin dibeli. Harga sudah termasuk layanan toko.\n"
        f"Menampilkan {len(rows)} dari {total} layanan."
    )
    await _render(update, text, nokos_kb.products(rows, safe_page, pages))


async def _select_country(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    settings: Mapping[str, Any],
    index: int,
) -> None:
    data = _flow(context)
    countries = data.get("countries") or []
    if not (0 <= index < len(countries)):
        await _show_home(update, context, settings)
        return
    country = countries[index]
    client = nokos_service.get_client(settings)
    try:
        raw = await client.products(str(country["key"]), "any")
    except NokosError as exc:
        await _render(
            update,
            f"⚠️ Gagal memuat layanan untuk <b>{esc(country['label'])}</b>.\n"
            f"<code>{esc(exc)}</code>",
            nokos_kb.back_home(),
        )
        return

    products: "dict[str, dict[str, Any]]" = {}
    for name, info in raw.items():
        if not isinstance(info, dict):
            continue
        if str(info.get("Category") or "").lower() != "activation":
            continue
        try:
            quantity = int(info.get("Qty") or 0)
        except (TypeError, ValueError):
            quantity = 0
        if quantity <= 0:
            continue
        products[str(name)] = {
            "price": info.get("Price"),
            "quantity": quantity,
        }

    data.update(
        {
            "country": country,
            "products": products,
            "product_view": [],
            "product": None,
            "operators": [],
            "draft": None,
        }
    )
    if not products:
        await _render(
            update,
            f"📱 <b>{esc(country['label'])}</b>\n\n"
            "😔 Belum ada nomor yang tersedia untuk negara ini.\n"
            "Coba negara lain beberapa saat lagi.",
            nokos_kb.back_home("⬅️ Ganti Negara"),
        )
        return

    view = [name for name in POPULAR_PRODUCTS if name in products][:24]
    if not view:
        view = sorted(products)[:24]
    data["product_view"] = view
    context.user_data["state"] = None
    await _show_products(update, context, settings, 0)


async def _show_operators(
    update: Update, context: ContextTypes.DEFAULT_TYPE, settings: Mapping[str, Any]
) -> None:
    data = _flow(context)
    country = data.get("country") or {}
    product = data.get("product") or {}
    operators = data.get("operators") or []
    if not country or not product or not operators:
        await _show_home(update, context, settings)
        return

    rows: "list[dict[str, Any]]" = []
    for index, item in enumerate(operators):
        sell, _ = nokos_service.price_idr(item.get("cost"), settings)
        label = "Otomatis (any)" if item["operator"] == "any" else item["operator"]
        rows.append(
            {
                "label": label,
                "price_text": format_rupiah(sell),
                "index": index,
            }
        )
    text = (
        f"📱 <b>{esc(product.get('key') or '')}</b> — {esc(country.get('label') or '')}\n\n"
        "Pilih operator penerbit nomor.\n"
        "Pilihan <b>Otomatis (any)</b> memakai operator termurah yang tersedia.\n\n"
        f"Stok tersedia: <b>{int(operators[0].get('count') or 0)}</b> nomor"
    )
    await _render(update, text, nokos_kb.operators(rows))


async def _select_product(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    settings: Mapping[str, Any],
    index: int,
) -> None:
    data = _flow(context)
    view = data.get("product_view") or []
    country = data.get("country") or {}
    products = data.get("products") or {}
    if not (0 <= index < len(view)) or not country:
        await _show_home(update, context, settings)
        return

    name = view[index]
    info = products.get(name) or {}
    client = nokos_service.get_client(settings)
    try:
        raw = await client.prices(country=str(country["key"]), product=str(name))
    except NokosError as exc:
        await _render(
            update,
            f"⚠️ Gagal memuat harga <b>{esc(name)}</b>.\n<code>{esc(exc)}</code>",
            nokos_kb.back_home("⬅️ Ganti Layanan", "nks:pp:0"),
        )
        return

    country_node = raw.get(str(country["key"]))
    product_node = country_node.get(str(name)) if isinstance(country_node, dict) else None
    operators: "list[dict[str, Any]]" = []
    if isinstance(product_node, dict):
        for operator, detail in product_node.items():
            if not isinstance(detail, dict):
                continue
            try:
                count = int(detail.get("count") or 0)
            except (TypeError, ValueError):
                count = 0
            if count <= 0:
                continue
            operators.append(
                {
                    "operator": str(operator),
                    "cost": detail.get("cost"),
                    "count": count,
                    "rate": detail.get("rate"),
                }
            )
    operators.sort(key=lambda item: to_decimal(item.get("cost")))

    if not operators:
        await _render(
            update,
            f"📱 <b>{esc(name)}</b> — {esc(country.get('label') or '')}\n\n"
            "😔 Nomor untuk layanan ini sedang kosong.\n"
            "Coba layanan atau negara lain.",
            nokos_kb.back_home("⬅️ Ganti Layanan", "nks:pp:0"),
        )
        return

    if not any(item["operator"] == "any" for item in operators):
        best = operators[0]
        rate_values = [
            to_decimal(item["rate"]) for item in operators if item.get("rate") is not None
        ]
        operators.insert(
            0,
            {
                "operator": "any",
                "cost": best["cost"],
                "count": sum(int(item["count"]) for item in operators),
                "rate": max(rate_values) if rate_values else None,
            },
        )

    data["product"] = {"key": str(name), "price": info.get("price")}
    data["operators"] = operators
    await _show_operators(update, context, settings)


async def _select_operator(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    settings: Mapping[str, Any],
    index: int,
) -> None:
    data = _flow(context)
    operators = data.get("operators") or []
    country = data.get("country") or {}
    product = data.get("product") or {}
    if not (0 <= index < len(operators)) or not country or not product:
        await _show_home(update, context, settings)
        return

    chosen = operators[index]
    sell, cost = nokos_service.price_idr(chosen.get("cost"), settings)
    data["draft"] = {
        "country": str(country["key"]),
        "country_text": str(country["label"]),
        "product": str(product["key"]),
        "product_text": str(product["key"]),
        "operator": str(chosen["operator"]),
        "cost": chosen.get("cost"),
        "price": sell,
        "cost_idr": cost,
        "count": int(chosen.get("count") or 0),
    }
    text = (
        "🧾 <b>Konfirmasi Pembelian Nokos</b>\n\n"
        f"Layanan: <b>{esc(product['key'])}</b>\n"
        f"Negara: {esc(country['label'])}\n"
        f"Operator: {esc(chosen['operator'])}\n"
        f"Harga: <b>{format_rupiah(sell)}</b>\n"
        f"Stok: {int(chosen.get('count') or 0)} nomor\n\n"
        "Nomor virtual hanya untuk <b>1x verifikasi SMS</b>. "
        "Pastikan layanan tujuan memang mengirim SMS ke nomor virtual "
        "(beberapa layanan memblokir nomor virtual).\n\n"
        "Tekan <b>Buat Pesanan</b> untuk membuat invoice."
    )
    await _render(update, text, nokos_kb.summary())


# ---------------------------------------------------------------- pembelian
async def _create_order(
    update: Update, context: ContextTypes.DEFAULT_TYPE, settings: Mapping[str, Any]
) -> None:
    db = get_db(context)
    data = _flow(context)
    draft = data.get("draft") or {}
    if not draft:
        await _show_home(update, context, settings)
        return
    # Draft diklaim lebih dulu agar dua ketukan "Buat Pesanan" yang berjalan
    # bersamaan tidak membuat dua invoice nokos.
    data["draft"] = None
    user = await upsert_user(db, update.effective_user)
    if _is_blocked(user):
        await _render(
            update,
            "🚫 Akun kamu diblokir. Hubungi admin untuk informasi lebih lanjut.",
            nokos_kb.back_home("🏠 Menu Utama", "m:home"),
        )
        return

    order_settings = dict(settings)
    await helpers.stage(update.callback_query, "⏳ Membuat pesanan nokos…")
    try:
        order = await nokos_service.create_order(
            db,
            user,
            country=str(draft["country"]),
            country_text=str(draft["country_text"]),
            operator=str(draft["operator"]),
            product=str(draft["product"]),
            product_text=str(draft["product_text"]),
            cost_usd=draft.get("cost"),
            settings=order_settings,
        )
    except Exception:  # noqa: BLE001 - jangan sampai bot berhenti
        logger.exception("Gagal membuat pesanan nokos user %s", user["telegram_id"])
        # Kembalikan draft supaya pengguna bisa mencoba lagi.
        data["draft"] = draft
        await _render(
            update,
            "❌ Gagal membuat pesanan. Silakan coba lagi.",
            nokos_kb.back_home(),
        )
        return

    data["draft"] = None

    # Konfeti kecil setelah pesanan nokos benar-benar tersimpan.
    try:
        context.application.create_task(
            animations.order_celebration(
                context.bot,
                db,
                int(update.effective_user.id),
                settings,
                kind="nokos",
                order_id=int(order["id"]),
                invoice=str(order["invoice"]),
            ),
            update=update,
            name=f"anim-created:nokos:{order['id']}",
        )
    except Exception:  # noqa: BLE001 - animasi tidak boleh menggagalkan order
        logger.debug("Gagal menjadwalkan animasi pesanan nokos.", exc_info=True)

    # Metode pembayaran dipilih lebih dulu; foto bukti diminta setelahnya.
    await _show_payment_card(update, context, order)
    await notify.notify_admins(
        context.bot,
        "🆕 <b>Pesanan Nokos Baru</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Pelanggan: {esc(user.get('full_name') or '-')} "
        f"(<code>{user['telegram_id']}</code>)\n"
        f"Layanan: {esc(order['product_text'])} — {esc(order['country_text'])}\n"
        f"Operator: {esc(order['operator'])}\n"
        f"Total: <b>{format_rupiah(order['total_price'])}</b>\n"
        "Status: Menunggu Pembayaran",
    )


PAYABLE_STATUSES = ("pending_payment", "rejected", "resend_requested")


def _deadline_passed(order: Mapping[str, Any]) -> bool:
    """True bila batas waktu pembayaran pesanan sudah lewat."""

    deadline = parse_dt(order.get("payment_deadline"))
    return deadline is not None and deadline <= now_utc()


def _pay_amount(order: Mapping[str, Any]) -> int:
    return int(order.get("pay_amount") or order.get("total_price") or 0)


async def _active_methods(db) -> "list[dict[str, Any]]":
    return await db.fetchall(
        "SELECT * FROM payment_methods WHERE is_active = 1 ORDER BY sort_order, id"
    )


def _is_automatic(method: Mapping[str, Any]) -> bool:
    """True untuk gateway otomatis: TOKOSHOPP atau ZANNPAY."""

    return str(method.get("kind") or "") in AUTO_FLOWS


async def _method_kind(db, method_id: int) -> str:
    """Jenis metode pembayaran dari ID tombol, atau ``""``."""

    if not method_id:
        return ""
    row = await db.fetchone(
        "SELECT kind FROM payment_methods WHERE id = ?", (int(method_id),)
    )
    return str(row["kind"] or "") if row else ""


async def _show_payment_card(
    update: Update, context: ContextTypes.DEFAULT_TYPE, order: Mapping[str, Any]
) -> None:
    """Daftar metode pembayaran aktif untuk invoice nokos."""

    db = get_db(context)
    methods = await _active_methods(db)
    code = int(order.get("unique_code") or 0)
    lines = [
        "💳 <b>Pilih Metode Pembayaran</b>",
        "",
        f"Invoice: <code>{esc(order['invoice'])}</code>",
        f"Produk: {esc(order.get('product_text') or '-')} — "
        f"{esc(order.get('country_text') or '-')}",
        f"Total Belanja: {format_rupiah(order.get('total_price'))}",
    ]
    if code:
        lines.append(f"Kode Unik: <b>+{code}</b>")
        lines.append(f"Nominal Bayar: <b>{format_rupiah(_pay_amount(order))}</b>")
    lines.append(f"Batas Bayar: {fmt_dt(order.get('payment_deadline'))}")
    countdown = helpers.countdown_text(order.get("payment_deadline"))
    if countdown:
        lines.append(countdown)
    lines.append("")
    automatic = [row for row in methods if _is_automatic(row)]
    automatic.sort(key=lambda row: 0 if str(row.get("kind")) == "zannpay" else 1)
    manual = [row for row in methods if not _is_automatic(row)]
    if automatic:
        lines.append("💳 <b>Pembayaran Otomatis</b>")
        lines.append("QRIS dinamis. Gambar QR dikirim di chat ini dan pembayaran dicek sistem.")
    if manual:
        if automatic:
            lines.append("")
        lines.append("🧾 <b>Pembayaran Manual</b>")
        lines.append("Transfer bank atau QRIS. Admin memeriksa bukti pembayaran.")
    if automatic or manual:
        lines.append("")
        lines.append("Pilih salah satu tombol di bawah.")
        if manual:
            lines.append("Setelah membayar manual, kirim foto bukti pembayaran ke bot ini.")
    else:
        lines.append(
            "Belum ada metode pembayaran aktif. Tekan <b>📞 Hubungi Admin</b>."
        )
    text = "\n".join(lines)
    balance = await wallet_service.balance(db, int(update.effective_user.id))
    can_saldo = bool(manual) and balance >= _pay_amount(order)
    if can_saldo:
        lines.insert(
            len(lines) - 1,
            f"💰 Saldo kamu: {format_rupiah(balance)}. Bisa dipakai untuk membayar.",
        )
        text = "\n".join(lines)
    kb = nokos_kb.payment_options(
        int(order["id"]), bool(automatic), bool(manual), can_saldo
    )
    message = await _render(update, text, kb)
    schedule_countdown(
        context,
        message,
        "nokos_orders",
        int(order["id"]),
        order.get("payment_deadline"),
        text,
        kb,
    )


async def _show_payment_group(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order_id: int,
    group: str,
) -> None:
    """Buka kelompok Pembayaran Otomatis atau Pembayaran Manual (nokos)."""

    query = update.callback_query
    db = get_db(context)
    order = await db.fetchone(
        "SELECT * FROM nokos_orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    if not order:
        await helpers.safe_answer(query, "Pesanan nokos tidak ditemukan.", True)
        return
    if order["payment_status"] not in PAYABLE_STATUSES:
        await helpers.safe_answer(
            query,
            "Status pembayaran: "
            f"{nokos_service.payment_label(order['payment_status'])}.",
            True,
        )
        await _show_order_detail(update, context, order_id)
        return

    methods = await _active_methods(db)
    automatic = [row for row in methods if _is_automatic(row)]
    automatic.sort(key=lambda row: 0 if str(row.get("kind")) == "zannpay" else 1)
    manual = [row for row in methods if not _is_automatic(row)]
    selected = automatic if group == "a" else manual
    if not selected:
        await helpers.safe_answer(
            query,
            "Pembayaran otomatis belum tersedia. Pilih Pembayaran Manual atau "
            "hubungi admin."
            if group == "a"
            else "Pembayaran manual belum tersedia. Pilih Pembayaran Otomatis "
            "atau hubungi admin.",
            True,
        )
        return
    if len(selected) == 1:
        await _show_payment_card_method(update, context, order, selected[0])
        return

    title = (
        "💳 <b>Pembayaran Otomatis</b>"
        if group == "a"
        else "🧾 <b>Pembayaran Manual</b>"
    )
    note = (
        "Pilih metode pembayaran otomatis yang ingin dipakai."
        if group == "a"
        else "Pilih metode transfer, lalu kirim foto bukti pembayaran."
    )
    text = (
        f"{title}\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Nominal Bayar: <b>{format_rupiah(_pay_amount(order))}</b>\n"
        f"Batas Bayar: {fmt_dt(order.get('payment_deadline'))}\n\n"
        f"{note}"
    )
    await _render(
        update, text, nokos_kb.payment_group(order_id, selected, group)
    )


async def _show_payment_card_method(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order: Mapping[str, Any],
    method: Mapping[str, Any],
    payment_code: str = "",
) -> None:
    """Kartu detail satu metode pembayaran nokos."""

    flow = AUTO_FLOWS.get(str(method.get("kind") or ""))
    if flow is not None:
        await _show_qris_auto_card(
            update, context, order, method, flow, payment_code
        )
        return

    code = int(order.get("unique_code") or 0)
    is_qris = str(method.get("kind") or "") == "qris"
    amount_label = "Nominal Bayar" if is_qris else "Nominal Transfer"
    details = str(method.get("details") or "-").strip()
    instructions = str(method.get("instructions") or "").strip()
    if not instructions:
        instructions = (
            "Scan gambar QRIS di atas, masukkan nominal bayar persis seperti yang "
            "tertera, lalu kirim foto bukti pembayaran."
            if is_qris
            else "Transfer persis sesuai nominal di atas, termasuk kode unik. "
            "Setelah membayar, tekan tombol Kirim Bukti Pembayaran."
        )
    text = (
        f"💳 <b>{esc(method.get('label') or 'Pembayaran')}</b>\n\n"
        "<blockquote>" + esc(details) + "</blockquote>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Total Belanja: {format_rupiah(order.get('total_price'))}\n"
    )
    if code:
        text += (
            f"Kode Unik: <b>+{code}</b>\n"
            f"{amount_label}: <b>{format_rupiah(_pay_amount(order))}</b>\n"
        )
    text += (
        f"Batas Bayar: {fmt_dt(order.get('payment_deadline'))}\n\n"
        f"{esc(instructions)}"
    )
    if is_qris and not method.get("image_file_id"):
        text += (
            "\n\n⚠️ Gambar QRIS belum diunggah admin. Tekan "
            "<b>📞 Hubungi Admin</b> untuk meminta gambar QRIS."
        )
    countdown = helpers.countdown_text(order.get("payment_deadline"))
    if countdown:
        text += f"\n\n{countdown}"
    kb = nokos_kb.payment_card(int(order["id"]), int(method.get("id") or 0))
    message = await _render(
        update,
        text,
        kb,
        photo=method.get("image_file_id") or None,
    )
    schedule_countdown(
        context,
        message,
        "nokos_orders",
        int(order["id"]),
        order.get("payment_deadline"),
        text,
        kb,
    )


async def _show_qris_auto_card(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order: Mapping[str, Any],
    method: Mapping[str, Any],
    flow,
    payment_code: str = "",
) -> None:
    """Pembayaran otomatis (TOKOSHOPP / ZANNPAY) untuk pesanan nokos."""

    if _deadline_passed(order):
        await _render(
            update,
            "⏰ <b>Waktu pembayaran sudah lewat</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Batas waktu: {fmt_dt(order.get('payment_deadline'))}\n\n"
            "Pembayaran ini tidak bisa dilanjutkan. Silakan pesan nomor baru.",
            menus.kb(
                [
                    [menus.success("🛒 Pesan Nokos Lagi", "nks:home")],
                    [menus.neutral("🔎 Cek Pesanan", f"nks:od:{order['id']}")],
                ]
            ),
        )
        return

    db = get_db(context)
    settings = await db.get_settings()
    back = nokos_kb.back_home("⬅️ Metode Pembayaran", f"nks:pm:{order['id']}")
    if not flow.is_ready(settings):
        await _render(
            update,
            "⚡ <b>Pembayaran Otomatis belum aktif</b>\n\n"
            f"Admin belum mengisi pengaturan {esc(flow.LABEL)}. Pilih metode "
            "lain atau hubungi admin.",
            back,
        )
        return

    if bool(getattr(flow, "CHANNEL_PICKER", False)) and not payment_code:
        active = await flow.active_transaction(db, "nokos", int(order["id"]))
        if active is None:
            options = await flow.channels(settings)
            if len(options) > 1:
                await _render(
                    update,
                    "⚡ <b>Pilih Metode Pembayaran</b>\n\n"
                    f"Invoice: <code>{esc(order['invoice'])}</code>\n"
                    f"Nominal: <b>{format_rupiah(_pay_amount(order))}</b>\n\n"
                    "Pilih QRIS atau kanal lain (virtual account, e-wallet, "
                    "dan seterusnya).",
                    nokos_kb.payment_channels(
                        int(order["id"]), int(method.get("id") or 0), options
                    ),
                )
                return
            if options:
                payment_code = options[0]["code"]

    try:
        if payment_code and getattr(flow, "CHANNEL_PICKER", False):
            transaction = await flow.ensure_transaction(
                db, "nokos", order, settings, method, payment_code=payment_code
            )
        else:
            transaction = await flow.ensure_transaction(
                db, "nokos", order, settings, method
            )
    except flow.GatewayError as exc:
        logger.warning(
            "%s gagal membuat order nokos %s: %s", flow.LABEL, order["invoice"], exc
        )
        await _render(
            update,
            "❌ <b>Pembayaran otomatis gagal dibuat</b>\n\n"
            f"{esc(str(exc))}\n\n"
            "Coba lagi beberapa saat atau pilih metode pembayaran lain.",
            back,
        )
        return

    store = str(settings.get("bot_name") or "PENELSSMSTORE").strip() or "PENELSSMSTORE"
    text = flow.payment_text(order, transaction, store)
    product = (
        f"{order.get('product_text') or '-'} — {order.get('country_text') or '-'}"
    )
    text = text.replace(
        f"Layanan: {esc(order.get('service_name') or '-')}",
        f"Produk: {esc(product)}",
        1,
    )
    image = flow.qr_image(order["invoice"], transaction)
    if image is None and not str(transaction.get("checkout_url") or "").strip():
        text += (
            "\n\n⚠️ Gambar QR tidak tersedia. Tekan "
            "<b>🔄 CEK PEMBAYARAN</b> lalu hubungi admin bila tetap kosong."
        )
    countdown = helpers.countdown_text(order.get("payment_deadline"))
    if countdown:
        text += f"\n\n{countdown}"
    kb = nokos_kb.auto_card(int(order["id"]), int(method.get("id") or 0))
    message = await _render(update, text, kb, photo=image)
    schedule_countdown(
        context,
        message,
        "nokos_orders",
        int(order["id"]),
        order.get("payment_deadline"),
        text,
        kb,
    )


async def _check_auto_payment(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order_id: int,
    method_id: int = 0,
) -> None:
    """Cek status pembayaran otomatis untuk pesanan nokos."""

    await helpers.typing(update)

    query = update.callback_query
    db = get_db(context)
    order = await db.fetchone(
        "SELECT * FROM nokos_orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    if not order:
        await helpers.safe_answer(query, "Pesanan nokos tidak ditemukan.", True)
        return
    if order["payment_status"] not in PAYABLE_STATUSES + ("awaiting_verification",):
        await helpers.safe_answer(
            query,
            "Status pembayaran: "
            f"{nokos_service.payment_label(order['payment_status'])}.",
            True,
        )
        return

    settings = await db.get_settings()
    flow = AUTO_FLOWS.get(await _method_kind(db, method_id))
    if flow is None:
        await helpers.safe_answer(query, "Metode pembayaran otomatis tidak aktif.", True)
        return
    await animations.verifying(context.bot, int(update.effective_user.id), settings)
    ok, message, transaction = await flow.check_and_settle(
        context.bot, db, settings, "nokos", order_id
    )
    await helpers.safe_answer(query, message, show_alert=True)
    status = str((transaction or {}).get("status") or "").lower()
    if ok:
        await _show_order_detail(update, context, order_id)
        return
    if transaction is None or status in ("expired", "cancelled", "canceled"):
        fresh = await db.fetchone(
            "SELECT * FROM nokos_orders WHERE id = ? AND user_telegram_id = ?",
            (order_id, int(update.effective_user.id)),
        )
        if fresh is not None and fresh["payment_status"] in PAYABLE_STATUSES:
            await _show_payment_card(update, context, fresh)
            return
    await _show_order_detail(update, context, order_id)


async def _cancel_auto_payment(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order_id: int,
    method_id: int = 0,
) -> None:
    """Batalkan pembayaran otomatis nokos lalu hapus tampilan lama."""

    query = update.callback_query
    db = get_db(context)
    order = await db.fetchone(
        "SELECT * FROM nokos_orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    if not order:
        await helpers.safe_answer(query, "Pesanan nokos tidak ditemukan.", True)
        return

    settings = await db.get_settings()
    flow = AUTO_FLOWS.get(await _method_kind(db, method_id))
    if flow is None:
        await helpers.safe_answer(query, "Metode pembayaran otomatis tidak aktif.", True)
        return
    ok, message = await flow.cancel_transaction(
        context.bot, db, settings, "nokos", order_id
    )
    await helpers.safe_answer(query, message, show_alert=not ok)
    if not ok:
        await _show_order_detail(update, context, order_id)
        return

    fresh = await db.fetchone(
        "SELECT * FROM nokos_orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    if fresh is not None:
        await _show_payment_card(update, context, fresh)
    await helpers.temp(
        update,
        context,
        "❌ Pembayaran dibatalkan. Gambar QRIS/link lama sudah tidak berlaku.\n"
        "Tekan <b>💳 PEMBAYARAN OTOMATIS</b> untuk membuat pembayaran baru.",
    )


async def _mark_transfer_claimed(
    update: Update, context: ContextTypes.DEFAULT_TYPE, order_id: int
) -> None:
    """Tombol "Saya sudah transfer" untuk nokos (bukan bukti lunas)."""

    query = update.callback_query
    db = get_db(context)
    order = await db.fetchone(
        "SELECT * FROM nokos_orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    if not order:
        await helpers.safe_answer(query, "Pesanan nokos tidak ditemukan.", True)
        return
    if order["payment_status"] == "awaiting_verification":
        await helpers.safe_answer(
            query,
            "Pembayaran sudah ditandai dan menunggu verifikasi admin.",
            True,
        )
        return
    if order["payment_status"] not in PAYABLE_STATUSES:
        await helpers.safe_answer(
            query,
            "Status pembayaran: "
            f"{nokos_service.payment_label(order['payment_status'])}.",
            True,
        )
        return

    settings = await db.get_settings()
    ok, note, updated = await nokos_service.attach_proof(
        db,
        order_id,
        {"label": mutations.bank_label(settings)},
        None,
        int(update.effective_chat.id),
        None,
        "none",
    )
    if not ok or updated is None:
        await helpers.safe_answer(query, note, True)
        return
    await helpers.safe_answer(query, "Ditandai. Menunggu verifikasi admin.", True)
    await notify.notify_admins(
        context.bot,
        "💸 <b>Pembeli Menandai Sudah Bayar (Nokos)</b>\n\n"
        f"Invoice: <code>{esc(updated['invoice'])}</code>\n"
        f"Nominal: <b>{format_rupiah(updated.get('pay_amount') or updated['total_price'])}</b>\n"
        "Pelanggan belum mengirim foto bukti.\n\n"
        "Periksa bukti pembayaran, lalu pilih Verifikasi, Tolak, atau Minta "
        "Kirim Ulang bukti.",
        kb=admin_kb.nokos_payment_review(int(updated["id"])),
    )
    await _show_order_detail(update, context, order_id)


async def _cancel_order_user(
    update: Update, context: ContextTypes.DEFAULT_TYPE, order_id: int
) -> None:
    query = update.callback_query
    db = get_db(context)
    ok, message = await nokos_service.cancel_by_user(
        context.bot, db, order_id, int(update.effective_user.id)
    )
    await helpers.safe_answer(query, message, show_alert=not ok)
    await _show_order_detail(update, context, order_id)


# ------------------------------------------------------------------ riwayat
def _detail_text(order: Mapping[str, Any], proof_count: int = 0) -> str:
    status_lines = [
        f"Invoice: <code>{esc(order['invoice'])}</code>",
        f"Layanan: {esc(order['product_text'])} — {esc(order['country_text'])}",
        f"Status: <b>{nokos_service.order_label(order['order_status'])}</b>",
    ]
    if order.get("phone"):
        status_lines.append(f"Nomor: <code>{esc(order['phone'])}</code>")
    lines = [
        "📱 <b>Detail Pesanan Nokos</b>",
        "",
        "<blockquote>" + "\n".join(status_lines) + "</blockquote>",
        "",
        f"Operator: {esc(order['operator'])}",
        f"Total Pembayaran: <b>{format_rupiah(order['total_price'])}</b>",
        f"Status Pembayaran: <b>{nokos_service.payment_label(order['payment_status'])}</b>",
        f"Tanggal Transaksi: {fmt_dt(order['created_at'])}",
    ]
    if order.get("payment_deadline") and order["payment_status"] == "pending_payment":
        lines.append(f"Batas Bayar: {fmt_dt(order['payment_deadline'])}")
    if order.get("expires_at"):
        lines.append(f"Nomor Aktif Sampai: {fmt_dt(order['expires_at'])}")
    if order.get("sms_code"):
        lines.append(f"Kode SMS: <b>{esc(order['sms_code'])}</b>")
    if order.get("sms_text"):
        lines.append(f"Pesan: {helpers.clip_html(order['sms_text'], 300)}")
    if order.get("provider_order_id"):
        lines.append(f"ID Pesanan: <code>{esc(order['provider_order_id'])}</code>")
    if order.get("admin_note"):
        lines.append(f"Catatan Admin: {helpers.clip_html(order['admin_note'], 200)}")
    if proof_count:
        lines.append(f"🖼️ Bukti pembayaran: {int(proof_count)} pengiriman")
    if order["payment_status"] in ("rejected", "resend_requested"):
        lines.append("📤 Kirim ulang bukti memakai invoice yang sama.")
    return "\n".join(lines)


async def _show_order_detail(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order_id: int,
    note: str = "",
) -> None:
    db = get_db(context)
    order = await db.fetchone(
        "SELECT * FROM nokos_orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    if not order:
        await _render(
            update,
            "Pesanan nokos tidak ditemukan.",
            nokos_kb.back_home("🏠 Menu Utama", "m:home"),
        )
        return
    can_refresh = bool(order.get("provider_order_id")) and not nokos_service.is_final_status(
        order["order_status"]
    )
    can_finish = can_refresh
    can_pay = order["payment_status"] in PAYABLE_STATUSES
    has_receipt = int(
        await db.scalar(
            "SELECT COUNT(*) FROM receipts WHERE order_kind = 'nokos' AND order_id = ?",
            (int(order["id"]),),
            default=0,
        )
    ) > 0
    proof_count = int(
        await db.scalar(
            "SELECT COUNT(*) FROM nokos_payments WHERE order_id = ?",
            (int(order["id"]),),
            default=0,
        )
    )
    has_proof = proof_count > 0 or bool(order.get("proof_file_id"))
    text = _detail_text(order, proof_count)
    if note:
        text = f"{esc(note)}\n\n{text}"
    await _render(
        update,
        text,
        nokos_kb.order_detail(
            int(order["id"]),
            can_refresh,
            can_finish,
            can_pay,
            has_receipt,
            has_proof,
        ),
    )


async def _show_receipt(
    update: Update, context: ContextTypes.DEFAULT_TYPE, order_id: int
) -> None:
    """Kirim ulang struk nokos yang sudah dibuat."""

    db = get_db(context)
    if not await nokos_service.nokos_order_belongs_to(
        db, order_id, int(update.effective_user.id)
    ):
        await helpers.safe_answer(
            update.callback_query, "Pesanan nokos tidak ditemukan.", True
        )
        return
    query = update.callback_query
    await helpers.stage(
        query, "🧾 Menyiapkan struk…\n\nMohon tunggu, struk sedang dibuat."
    )
    ok, message = await receipts.resend_to_user(
        context.bot, db, "nokos", order_id, int(update.effective_user.id)
    )
    await helpers.safe_answer(query, message, show_alert=not ok)
    await helpers.typing(update)
    await _show_order_detail(update, context, order_id)


async def _show_proof(
    update: Update, context: ContextTypes.DEFAULT_TYPE, order_id: int
) -> None:
    """Tampilkan kembali foto bukti pembayaran nokos milik pelanggan."""

    db = get_db(context)
    query = update.callback_query
    order = await db.fetchone(
        "SELECT * FROM nokos_orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    rows = await db.fetchall(
        "SELECT * FROM nokos_payments WHERE order_id = ? ORDER BY id ASC", (order_id,)
    )
    with_file = [row for row in rows if row.get("proof_file_id")]
    if not with_file:
        if order and order.get("proof_file_id"):
            with_file = [order]
        else:
            await helpers.safe_answer(
                query, "Bukti pembayaran tidak ditemukan.", True
            )
            return
    latest = with_file[-1]
    lines = [
        "🖼️ <b>Bukti Pembayaran Nokos</b>",
        "",
        f"Invoice: <code>{esc(order['invoice'])}</code>",
        "",
        f"<b>Riwayat bukti ({len(rows) or 1} pengiriman)</b>",
    ]
    for row in rows or [order]:
        mark = {
            "waiting": "🟡 menunggu verifikasi",
            "verified": "✅ disetujui",
            "rejected": "❌ ditolak",
            "resend_requested": "🔁 minta kirim ulang",
        }.get(str(row.get("status") or ""), str(row.get("status") or "-"))
        lines.append(
            f"Bukti ke-{int(row.get('attempt') or 1)}: "
            f"{fmt_dt(row.get('submitted_at') or order.get('updated_at'))} — {mark}"
        )
    caption = "\n".join(lines)
    try:
        await context.bot.send_photo(
            chat_id=int(update.effective_user.id),
            photo=str(latest["proof_file_id"]),
            caption=helpers.clip_html_text(caption, helpers.MAX_CAPTION),
            parse_mode=ParseMode.HTML,
        )
        await helpers.safe_answer(query, "Bukti pembayaran ditampilkan.")
    except Exception:  # noqa: BLE001 - file lama bisa tidak tersedia
        logger.exception("Gagal menampilkan bukti nokos %s", order_id)
        await helpers.safe_answer(
            query, "Bukti pembayaran tidak dapat ditampilkan.", True
        )


async def _show_history(
    update: Update, context: ContextTypes.DEFAULT_TYPE, page: int = 0
) -> None:
    db = get_db(context)
    rows = await db.fetchall(
        "SELECT * FROM nokos_orders WHERE user_telegram_id = ? "
        "ORDER BY created_at DESC",
        (int(update.effective_user.id),),
    )
    if not rows:
        await _render(
            update,
            "🧾 <b>Riwayat Nokos</b>\n\n"
            "Belum ada pesanan nokos. Mulai dari menu Nokos.",
            nokos_kb.back_home("📱 Nokos Baru"),
        )
        return

    page_rows, safe_page, pages, total = paginate(rows, page, HISTORY_PER_PAGE)
    spent = sum(
        int(row["total_price"]) for row in rows if row["payment_status"] == "paid"
    )
    lines = [
        "🧾 <b>Riwayat Nokos</b>",
        "",
        f"Total pesanan: <b>{total}</b>",
        f"Total pembayaran terverifikasi: <b>{format_rupiah(spent)}</b>",
        "",
        "Pilih invoice untuk melihat detail.",
    ]
    data = [
        {
            "id": row["id"],
            "invoice": row["invoice"],
            "headline": (
                f"{format_rupiah(row['total_price'])} • "
                f"{nokos_service.order_label(row['order_status'])[:18]}"
            ),
        }
        for row in page_rows
    ]
    await _render(
        update, "\n".join(lines), nokos_kb.history(data, safe_page, pages)
    )


# ----------------------------------------------------------------- callbacks
async def cb_nokos(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await helpers.safe_answer(query)
    db = get_db(context)
    user = await upsert_user(db, update.effective_user)
    settings = await db.get_settings()

    parts = query.data.split(":")
    action = parts[1] if len(parts) > 1 else "home"
    page = parts[2] if len(parts) > 2 and parts[2].isdigit() else ""
    # Animasi loading hanya saat pindah layar. Tombol halaman tidak memutar
    # animasi supaya tombol kecil tetap terasa cepat.
    same_screen = action == "cp" or (
        action in ("pp", "hist") and page and int(page) > 0
    )
    if not same_screen:
        try:
            await animations.loading(
                context.bot, int(update.effective_user.id), settings
            )
        except Exception:  # noqa: BLE001 - animasi tidak boleh memblokir menu
            logger.debug("Animasi loading nokos gagal.", exc_info=True)

    if _is_blocked(user):
        await _render(
            update,
            "🚫 Akun kamu diblokir. Hubungi admin untuk informasi lebih lanjut.",
            nokos_kb.back_home("🏠 Menu Utama", "m:home"),
        )
        return
    if await _force_join_blocks(update, context, settings):
        return
    if not nokos_service.is_enabled(settings):
        await _render(
            update,
            "📱 <b>Nokos</b>\n\nLayanan nomor virtual sedang dinonaktifkan admin.",
            nokos_kb.back_home("🏠 Menu Utama", "m:home"),
        )
        return
    if not nokos_service.is_configured(settings):
        await _render(
            update,
            "📱 <b>Nokos</b>\n\n"
            "Layanan belum siap: admin belum mengatur API key.",
            nokos_kb.back_home("🏠 Menu Utama", "m:home"),
        )
        return

    if action == "home":
        context.user_data.pop("nokos", None)
        context.user_data["state"] = None
        await _show_home(update, context, settings, 0)
        return

    if action == "cp":
        page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        await _show_home(update, context, settings, page)
        return

    if action == "cs" and len(parts) > 2 and parts[2].isdigit():
        await _select_country(update, context, settings, int(parts[2]))
        return

    if action == "pp":
        page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        await _show_products(update, context, settings, page)
        return

    if action == "ps" and len(parts) > 2 and parts[2].isdigit():
        await _select_product(update, context, settings, int(parts[2]))
        return

    if action == "f":
        context.user_data["state"] = "nokos_search"
        await _render(
            update,
            "🔍 <b>Cari Produk Nokos</b>\n\n"
            "Kirim nama layanan yang ingin dicari.\n"
            "Contoh: <code>whatsapp</code>, <code>telegram</code>, <code>shopee</code>",
            nokos_kb.back_home("⬅️ Batal", "nks:home"),
        )
        return

    if action == "o":
        await _show_operators(update, context, settings)
        return

    if action == "os" and len(parts) > 2 and parts[2].isdigit():
        await _select_operator(update, context, settings, int(parts[2]))
        return

    if action == "mk":
        await helpers.safe_answer(query, "Membuat invoice…")
        await _create_order(update, context, settings)
        return

    if action in ("payqris", "paybank") and len(parts) > 2 and parts[2].isdigit():
        await _show_nokos_card(update, context, int(parts[2]), action)
        return

    if action == "pay" and len(parts) > 2 and parts[2].isdigit():
        await _show_nokos_pay(update, context, int(parts[2]))
        return

    if action == "paysaldo" and len(parts) > 2 and parts[2].isdigit():
        await _pay_with_balance(update, context, int(parts[2]))
        return

    if action == "paydone" and len(parts) > 2 and parts[2].isdigit():
        await _mark_transfer_claimed(update, context, int(parts[2]))
        return

    if action == "paycancel" and len(parts) > 2 and parts[2].isdigit():
        await _cancel_order_user(update, context, int(parts[2]))
        return

    if action == "pk" and len(parts) > 2 and parts[2].isdigit():
        method = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
        await _check_auto_payment(update, context, int(parts[2]), method)
        return

    if action == "pkc" and len(parts) > 2 and parts[2].isdigit():
        method = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
        await _cancel_auto_payment(update, context, int(parts[2]), method)
        return

    if action == "pmc" and len(parts) > 3 and parts[2].isdigit() and parts[3].isdigit():
        await _show_nokos_pay(
            update, context, int(parts[2]), int(parts[3]), parts[4][:32]
            if len(parts) > 4
            else ""
        )
        return

    if action == "pmo" and len(parts) > 2 and parts[2].isdigit():
        group = "m" if len(parts) > 3 and parts[3] == "m" else "a"
        await _show_payment_group(update, context, int(parts[2]), group)
        return

    if action == "pm" and len(parts) > 2 and parts[2].isdigit():
        method = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
        await _show_nokos_pay(update, context, int(parts[2]), method)
        return

    if action == "payproof" and len(parts) > 2 and parts[2].isdigit():
        method = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
        await _ask_proof(update, context, int(parts[2]), method)
        return

    if action == "od" and len(parts) > 2 and parts[2].isdigit():
        await _show_order_detail(update, context, int(parts[2]))
        return

    if action == "r" and len(parts) > 2 and parts[2].isdigit():
        await _show_receipt(update, context, int(parts[2]))
        return

    if action == "pf" and len(parts) > 2 and parts[2].isdigit():
        await _show_proof(update, context, int(parts[2]))
        return

    if action in ("ck", "fin") and len(parts) > 2 and parts[2].isdigit():
        order_id = int(parts[2])
        if not await nokos_service.nokos_order_belongs_to(
            db, order_id, int(update.effective_user.id)
        ):
            await helpers.safe_answer(
                query, "Pesanan nokos tidak ditemukan.", True
            )
            return
        if action == "ck":
            ok, message = await nokos_service.refresh_order(
                context.bot, db, order_id
            )
        else:
            ok, message = await nokos_service.finish_order(
                context.bot, db, order_id
            )
        await helpers.safe_answer(query, message, show_alert=not ok)
        await _show_order_detail(update, context, order_id)
        return

    if action == "hist":
        page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        await _show_history(update, context, page)
        return

    await _show_home(update, context, settings, 0)


async def _pay_with_balance(
    update: Update, context: ContextTypes.DEFAULT_TYPE, order_id: int
) -> None:
    """Bayar invoice nokos memakai saldo pengguna."""

    query = update.callback_query
    db = get_db(context)
    await helpers.safe_answer(query, "Memproses pembayaran saldo…")
    ok, message = await nokos_service.pay_with_balance(
        context.bot, db, order_id, int(update.effective_user.id)
    )
    if not ok:
        await helpers.safe_answer(query, message, True)
        return
    await helpers.safe_answer(query, message)
    await _show_order_detail(update, context, order_id)


async def _show_nokos_card(
    update: Update, context: ContextTypes.DEFAULT_TYPE, order_id: int, mode: str = ""
) -> None:
    """Tampilkan metode pembayaran untuk satu order nokos."""

    await _show_nokos_pay(update, context, order_id)


async def _show_nokos_pay(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order_id: int,
    method_id: int = 0,
    payment_code: str = "",
) -> None:
    db = get_db(context)
    order = await db.fetchone(
        "SELECT * FROM nokos_orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    if not order:
        await _render(
            update,
            "Pesanan nokos tidak ditemukan.",
            nokos_kb.back_home("🏠 Menu Utama", "m:home"),
        )
        return
    if order["payment_status"] not in PAYABLE_STATUSES:
        extra = ""
        if order.get("admin_note"):
            extra = f"\n\nCatatan Admin: {helpers.clip_html(order['admin_note'], 200)}"
        await _render(
            update,
            "Status pembayaran: "
            f"<b>{nokos_service.payment_label(order['payment_status'])}</b>.{extra}",
            nokos_kb.back_home("⬅️ Detail", f"nks:od:{order_id}"),
        )
        return
    if method_id:
        method = await db.fetchone(
            "SELECT * FROM payment_methods WHERE id = ?", (method_id,)
        )
        if not method or not int(method["is_active"]):
            await _render(
                update,
                "Metode pembayaran ini sudah tidak tersedia. Silakan pilih metode lain.",
                nokos_kb.payment_methods(
                    int(order["id"]), await _active_methods(db)
                ),
            )
            return
        await _show_payment_card_method(
            update, context, order, method, payment_code
        )
        return
    await _show_payment_card(update, context, order)


async def _ask_proof(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order_id: int,
    method_id: int = 0,
) -> None:
    """Mulai mode unggah bukti pembayaran nokos."""

    query = update.callback_query
    db = get_db(context)
    order = await db.fetchone(
        "SELECT * FROM nokos_orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    if not order:
        await helpers.safe_answer(query, "Pesanan nokos tidak ditemukan.", True)
        return
    if order["payment_status"] not in PAYABLE_STATUSES:
        await helpers.safe_answer(
            query,
            "Status pembayaran: "
            f"{nokos_service.payment_label(order['payment_status'])}.",
            True,
        )
        return
    context.user_data["nokos_proof_order_id"] = int(order["id"])
    context.user_data.pop("nokos_method_id", None)
    if method_id:
        context.user_data["nokos_method_id"] = int(method_id)
    context.user_data["state"] = "nokos_await_proof"
    await helpers.safe_answer(query, "Silakan kirim foto bukti transfer.")
    await _render(
        update,
        "📤 <b>Kirim Bukti Pembayaran Nokos</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Nominal: <b>{format_rupiah(_pay_amount(order))}</b>\n\n"
        "Kirim <b>FOTO</b> atau gambar bukti transfer ke chat ini.\n"
        "Nomor virtual dibeli hanya setelah admin menyetujui pembayaran.",
        nokos_kb.back_home("⬅️ Info Pembayaran", f"nks:pm:{order_id}"),
    )


async def handle_search_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    db = get_db(context)
    settings = await db.get_settings()
    data = _flow(context)
    products = data.get("products") or {}
    query_text = (update.effective_message.text or "").strip().lower()
    if len(query_text) < 2:
        await update.effective_message.reply_text(
            "Kata kunci minimal 2 karakter. Coba lagi:",
            reply_markup=nokos_kb.back_home("⬅️ Batal", "nks:home"),
        )
        return

    matches = sorted(name for name in products if query_text in name.lower())[:60]
    if not matches:
        await _render(
            update,
            "🔍 <b>Hasil Pencarian</b>\n\n"
            f"Tidak ada produk yang cocok dengan <b>{esc(query_text)}</b> di "
            f"{esc((data.get('country') or {}).get('label') or 'negara ini')}.\n"
            "Coba kata kunci lain (contoh: whatsapp, telegram, google).",
            nokos_kb.back_home("⬅️ Ganti Negara", "nks:home"),
        )
        return

    context.user_data["state"] = None
    data["product_view"] = matches
    await _show_products(
        update, context, settings, 0, heading="🔍 Hasil pencarian —"
    )


# -------------------------------------------------------------- bukti bayar
async def handle_proof_photo(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> bool:
    """Tangani foto bukti untuk invoice nokos. True bila sudah diproses."""

    order_id = context.user_data.get("nokos_proof_order_id")
    if not order_id:
        return False

    db = get_db(context)
    message = update.effective_message
    user = await upsert_user(db, update.effective_user)
    if _is_blocked(user):
        return True

    order = await db.fetchone(
        "SELECT * FROM nokos_orders WHERE id = ? AND user_telegram_id = ?",
        (int(order_id), int(user["telegram_id"])),
    )
    if order is None:
        context.user_data.pop("nokos_proof_order_id", None)
        await message.reply_text(
            "Invoice nokos tidak ditemukan. Silakan buat pesanan baru.",
            reply_markup=nokos_kb.back_home("📱 Nokos Baru"),
        )
        return True

    method = None
    method_id = context.user_data.get("nokos_method_id")
    if method_id:
        method = await db.fetchone(
            "SELECT * FROM payment_methods WHERE id = ?", (int(method_id),)
        )
    if method is None:
        method = await db.fetchone(
            "SELECT * FROM payment_methods WHERE is_active = 1 "
            "ORDER BY sort_order, id LIMIT 1"
        )

    if message.document and int(message.document.file_size or 0) > 10 * 1024 * 1024:
        await message.reply_text(
            "❌ Ukuran file bukti maksimal 10 MB. Kirim ulang sebagai foto biasa.",
            reply_markup=nokos_kb.back_home(),
        )
        return True
    if message.photo:
        file_id = message.photo[-1].file_id
        proof_type = "photo"
    elif message.document:
        file_id = message.document.file_id
        proof_type = "document"
    else:
        file_id = None
        proof_type = "none"

    ok, note, updated = await nokos_service.attach_proof(
        db,
        int(order["id"]),
        method,
        file_id,
        message.chat_id,
        message.message_id,
        proof_type,
    )
    if not ok or updated is None:
        await message.reply_text(
            f"❌ {note}",
            reply_markup=nokos_kb.back_home("🏠 Menu Utama", "m:home"),
        )
        return True

    attempt = int(
        await db.scalar(
            "SELECT COUNT(*) FROM nokos_payments WHERE order_id = ?",
            (int(updated["id"]),),
            default=0,
        )
    )
    summary = (
        "💳 <b>Bukti Pembayaran Nokos Baru</b>\n\n"
        f"Invoice: <code>{esc(updated['invoice'])}</code>\n"
        f"Pelanggan: {esc(user.get('full_name') or '-')} "
        f"(<code>{user['telegram_id']}</code>)\n"
        f"Layanan: {esc(updated['product_text'])} — {esc(updated['country_text'])}\n"
        f"Total: <b>{format_rupiah(updated['total_price'])}</b>\n"
        f"Metode: {esc(method['label']) if method else 'Transfer Manual'}\n"
        f"Bukti ke: <b>{attempt}</b>\n"
        f"Waktu: {fmt_dt(updated['updated_at'])}\n\n"
        "Periksa bukti pembayaran, lalu pilih Verifikasi, Tolak, atau Minta "
        "Kirim Ulang bukti."
    )
    for admin_id in ADMIN_IDS:
        try:
            await context.bot.forward_message(
                chat_id=admin_id,
                from_chat_id=message.chat_id,
                message_id=message.message_id,
            )
            await context.bot.send_message(
                chat_id=admin_id,
                text=summary,
                reply_markup=admin_kb.nokos_payment_review(int(updated["id"])),
                parse_mode=ParseMode.HTML,
            )
        except Exception:  # noqa: BLE001 - satu admin gagal tidak menghentikan
            logger.warning("Gagal meneruskan bukti nokos ke admin %s", admin_id)

    await channel.notify(
        context.bot,
        db,
        "payments",
        "💳 <b>Bukti Pembayaran Nokos Masuk</b>\n\n"
        f"Invoice: <code>{esc(updated['invoice'])}</code>\n"
        f"Total: <b>{format_rupiah(updated['total_price'])}</b>\n"
        "Status: Menunggu verifikasi admin\n"
        "Foto bukti hanya dikirim ke admin (tidak dipublikasikan di channel).",
        event_key=f"chan:nks-proof:{updated['invoice']}",
    )

    context.user_data.pop("nokos_proof_order_id", None)
    context.user_data.pop("nokos_method_id", None)
    context.user_data["state"] = None
    confirmation = (
        "📨 <b>Bukti pembayaran diterima</b>\n\n"
        f"Invoice: <code>{esc(updated['invoice'])}</code>\n"
        f"Total: {format_rupiah(updated['total_price'])}\n"
        f"Bukti ke: {attempt}\n"
        "Status: Menunggu Verifikasi Admin\n\n"
        "Nomor virtual dibeli otomatis setelah admin memverifikasi pembayaran."
    )
    keyboard = nokos_kb.back_home("🏠 Menu Utama", "m:home")
    echoed = False
    if file_id:
        try:
            await message.reply_photo(
                photo=file_id,
                caption=helpers.clip_html_text(confirmation, helpers.MAX_CAPTION),
                reply_markup=keyboard,
                parse_mode=ParseMode.HTML,
            )
            echoed = True
        except Exception:  # noqa: BLE001 - fallback ke teks
            logger.info("Bukti pembayaran nokos tidak bisa ditampilkan ulang.")
    if not echoed:
        await message.reply_text(
            confirmation, reply_markup=keyboard, parse_mode=ParseMode.HTML
        )
    return True


async def nokos_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Perintah /nokos — buka katalog nomor virtual."""

    db = get_db(context)
    user = await upsert_user(db, update.effective_user)
    settings = await db.get_settings()
    if _is_blocked(user):
        await update.effective_message.reply_text(
            "🚫 Akun kamu diblokir. Hubungi admin untuk informasi lebih lanjut."
        )
        return
    if await _force_join_blocks(update, context, settings):
        return
    if not nokos_service.is_enabled(settings):
        await _render(
            update,
            "📱 <b>Nokos</b>\n\nLayanan nomor virtual sedang dinonaktifkan admin.",
            nokos_kb.back_home("🏠 Menu Utama", "m:home"),
        )
        return
    if not nokos_service.is_configured(settings):
        await _render(
            update,
            "📱 <b>Nokos</b>\n\n"
            "Layanan belum siap: admin belum mengatur API key.",
            nokos_kb.back_home("🏠 Menu Utama", "m:home"),
        )
        return
    context.user_data["state"] = None
    await _show_home(update, context, settings, 0)
