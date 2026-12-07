"""Inline keyboard untuk sisi pengguna."""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from utils.helpers import format_price


# Bot API 9.4+: warna tombol hanya boleh salah satu dari tiga gaya ini.
BUTTON_STYLES = {"success", "primary", "danger"}


def btn(text: str, data: str, style: str | None = None) -> InlineKeyboardButton:
    """Tombol callback; ``style`` = success (hijau), primary (biru), danger (merah)."""

    kwargs: dict[str, Any] = {}
    if style in BUTTON_STYLES:
        # PTB 21.6 belum punya parameter ``style``; api_kwargs ikut dikirim apa adanya.
        kwargs["api_kwargs"] = {"style": style}
    return InlineKeyboardButton(text[:60], callback_data=data[:64], **kwargs)


def kb(rows: Iterable[Sequence[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([list(row) for row in rows if row])


def _grid(buttons: Sequence[InlineKeyboardButton], per_row: int = 2) -> list[list[InlineKeyboardButton]]:
    return [list(buttons[i : i + per_row]) for i in range(0, len(buttons), per_row)]


def main_menu(is_admin_user: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [
            btn("🛒 Menu Layanan", "m:buy", style="success"),
            btn("🔎 Cek Pesanan", "m:check", style="success"),
        ],
        [btn("📱 Nokos / Nomor Virtual", "nks:home", style="success")],
        [
            btn("🧾 Riwayat Transaksi", "m:hist", style="primary"),
            btn("📖 Panduan Pembelian", "m:guide", style="primary"),
        ],
        [btn("📞 Hubungi Admin", "m:contact", style="danger")],
    ]
    if is_admin_user:
        rows.append([btn("🛠️ Panel Admin", "adm:home", style="primary")])
    return kb(rows)


def back_menu(label: str = "🏠 Menu Utama", data: str = "m:home") -> InlineKeyboardMarkup:
    return kb([[btn(label, data)]])


def categories(categories_list: Sequence[Mapping[str, Any]], page: int, pages: int) -> InlineKeyboardMarkup:
    buttons = [
        btn(f"📁 {row['name']} ({row['total']})", f"c:{row['id']}:0")
        for row in categories_list
    ]
    rows = _grid(buttons, 2)
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️ Sebelumnya", f"cat:{page - 1}"))
    if page < pages - 1:
        nav.append(btn("Berikutnya ➡️", f"cat:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("🔍 Cari Layanan", "m:search"), btn("🏠 Menu", "m:home")])
    return kb(rows)


def services(
    services_list: Sequence[Mapping[str, Any]],
    category_id: int,
    page: int,
    pages: int,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for row in services_list:
        price = format_price(row["sell_price"])
        rows.append(
            [btn(f"{row['name']} — {price}/1K", f"d:{row['id']}")]
        )
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"s:{category_id}:{page - 1}"))
    if page < pages - 1:
        nav.append(btn("➡️", f"s:{category_id}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("📂 Kategori", "m:cats"), btn("🏠 Menu", "m:home")])
    return kb(rows)


def service_detail(service_id: int, category_id: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("🛒 Beli Sekarang", f"buy:{service_id}")],
            [btn("⬅️ Kembali", f"s:{category_id}:0"), btn("📂 Kategori", "m:cats")],
        ]
    )


def cancel_draft() -> InlineKeyboardMarkup:
    return kb([[btn("❌ Batalkan", "m:home")]])


def confirm_order(service_id: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("✅ Konfirmasi Pesanan", f"co:{service_id}")],
            [btn("❌ Batalkan", "m:home")],
        ]
    )


def payment_methods(
    order_id: int, methods: Sequence[Mapping[str, Any]], online: bool = False
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if online:
        rows.append(
            [
                btn(
                    "⚡ Bayar Online (QRIS/VA/E-Wallet)",
                    f"dpay:{order_id}",
                    style="success",
                )
            ]
        )
    rows.extend(
        [[btn(f"💳 {row['label']}", f"pm:{order_id}:{row['id']}")] for row in methods]
    )
    if not methods:
        rows.append([btn("📞 Hubungi Admin", "m:contact")])
    rows.append([btn("🔎 Cek Pesanan", f"od:{order_id}"), btn("🏠 Menu", "m:home")])
    return kb(rows)


def order_detail_user(order_id: int, can_refresh: bool, can_pay: bool) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    actions: list[InlineKeyboardButton] = []
    if can_refresh:
        actions.append(btn("🔄 Cek Status", f"ck:{order_id}"))
    if can_pay:
        actions.append(btn("💳 Info Pembayaran", f"pay:{order_id}"))
    if actions:
        rows.append(actions)
    rows.append([btn("🧾 Riwayat", "m:hist"), btn("🏠 Menu", "m:home")])
    return kb(rows)


def orders_list(orders_list: Sequence[Mapping[str, Any]], page: int, pages: int) -> InlineKeyboardMarkup:
    rows = [
        [btn(f"{row['invoice']} • {row['headline']}", f"od:{row['id']}")]
        for row in orders_list
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"h:{page - 1}"))
    if page < pages - 1:
        nav.append(btn("➡️", f"h:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("🏠 Menu Utama", "m:home")])
    return kb(rows)


def history(orders_list: Sequence[Mapping[str, Any]], page: int, pages: int) -> InlineKeyboardMarkup:
    rows = [
        [btn(f"{row['invoice']} • {row['headline']}", f"od:{row['id']}")]
        for row in orders_list
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"h:{page - 1}"))
    if page < pages - 1:
        nav.append(btn("➡️", f"h:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("🏠 Menu Utama", "m:home")])
    return kb(rows)


def search_results(results: Sequence[Mapping[str, Any]], page: int, pages: int) -> InlineKeyboardMarkup:
    rows = [
        [btn(f"{row['name']} — {format_price(row['sell_price'])}/1K", f"d:{row['id']}")]
        for row in results
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"srch:{page - 1}"))
    if page < pages - 1:
        nav.append(btn("➡️", f"srch:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("🔍 Cari Lagi", "m:search"), btn("🏠 Menu", "m:home")])
    return kb(rows)


def contact_admin(url: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [InlineKeyboardButton("💬 Chat Admin", url=url)],
            [btn("🏠 Menu Utama", "m:home")],
        ]
    )
