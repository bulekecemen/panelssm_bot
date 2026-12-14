"""Tombol inline untuk katalog SekaliPay Reseller (pengguna)."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from keyboards.menus import btn, kb, neutral, primary, success, danger
from utils import i18n
from utils.helpers import format_rupiah


def catalog_home(
    groups: Sequence[Mapping[str, Any]],
    total: int = 0,
    lang: str = i18n.DEFAULT_LANG,
    nokos: bool = False,
) -> InlineKeyboardMarkup:
    """Menu utama katalog: SEMUA + kelompok tetap + pintasan."""

    rows: "list[list[InlineKeyboardButton]]" = [
        [btn(f"🔎 SEMUA ({total})"[:64], "skp:g:all:all:0", style="success")]
    ]
    styles = ("primary", "success", "danger")
    for index, row in enumerate(groups):
        rows.append(
            [
                btn(
                    f"{row['label']} ({row['total']})"[:64],
                    f"skp:g:{row['key']}:all:0",
                    style=styles[index % len(styles)],
                )
            ]
        )
    rows.append(
        [
            primary("🔎 Cari Varian", "skp:search"),
            primary(i18n.t(lang, "skp_hist"), "skp:hist"),
        ]
    )
    if nokos:
        rows.append([btn("📱 Nokos / Nomor Virtual", "nks:home", style="success")])
    rows.append(
        [
            success("➕ Isi Saldo", "m:dep"),
            neutral(i18n.t(lang, "menu_home"), "m:home"),
        ]
    )
    return kb(rows)


def catalog(
    rows_data: Sequence[Mapping[str, Any]],
    group: str,
    filter_key: str,
    page: int,
    pages: int,
    chips: Sequence[Mapping[str, Any]] = (),
    lang: str = i18n.DEFAULT_LANG,
) -> InlineKeyboardMarkup:
    """Daftar varian datar dengan chip filter dan navigasi tetap."""

    rows: "list[list[InlineKeyboardButton]]" = []
    styles = ("primary", "success", "danger")
    for index, row in enumerate(rows_data):
        label = (
            f"{row.get('product_name') or ''} — {row.get('name') or ''}"
            f" — {format_rupiah(row.get('sell_price') or 0)}"
        )
        rows.append(
            [
                btn(
                    label[:64],
                    f"skp:v:{row['id']}:{group}:{filter_key}:{page}",
                    style=styles[index % len(styles)],
                )
            ]
        )
    if chips:
        chip_row: "list[InlineKeyboardButton]" = []
        for chip in chips:
            active = chip["key"] == filter_key
            chip_row.append(
                primary(
                    ("✅ " if active else "") + str(chip["label"]),
                    f"skp:f:{group}:{chip['key']}:0",
                )
            )
            if len(chip_row) == 3:
                rows.append(chip_row)
                chip_row = []
        if chip_row:
            rows.append(chip_row)
    nav: "list[InlineKeyboardButton]" = []
    if page > 0:
        nav.append(primary("⬅️", f"skp:g:{group}:{filter_key}:{page - 1}"))
    if page < pages - 1:
        nav.append(primary("➡️", f"skp:g:{group}:{filter_key}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            primary("⬅️ Kembali", "skp:home"),
            primary("🔎 Cari", f"skp:search:{group}"),
        ]
    )
    rows.append([neutral("🏠 Menu Utama", "m:home")])
    return kb(rows)


def home(
    categories: Sequence[Mapping[str, Any]],
    synced: bool = True,
    lang: str = i18n.DEFAULT_LANG,
) -> InlineKeyboardMarkup:
    rows: "list[list[InlineKeyboardButton]]" = []
    for index, row in enumerate(categories):
        label = str(row.get("button_label") or row.get("name") or "Kategori")
        rows.append(
            [
                btn(
                    f"{label} ({row.get('total') or 0})"[:64],
                    f"skp:c:{row['id']}:0",
                    style="primary" if index % 2 else "success",
                )
            ]
        )
    rows.append(
        [
            primary(i18n.t(lang, "skp_search"), "skp:search"),
            primary(i18n.t(lang, "skp_hist"), "skp:hist"),
        ]
    )
    rows.append([neutral(i18n.t(lang, "menu_home"), "m:home")])
    return kb(rows)


def products(
    rows_data: Sequence[Mapping[str, Any]],
    category_id: int,
    page: int,
    pages: int,
    lang: str = i18n.DEFAULT_LANG,
) -> InlineKeyboardMarkup:
    rows: "list[list[InlineKeyboardButton]]" = []
    for row in rows_data:
        price = format_rupiah(row.get("min_price") or 0)
        label = f"{row['name']} — {price}"[:64]
        rows.append([btn(label, f"skp:p:{row['id']}:0", style="primary")])
    nav: "list[InlineKeyboardButton]" = []
    if page > 0:
        nav.append(primary("⬅️", f"skp:c:{category_id}:{page - 1}"))
    if page < pages - 1:
        nav.append(primary("➡️", f"skp:c:{category_id}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            primary(i18n.t(lang, "btn_back"), "skp:home"),
            neutral(i18n.t(lang, "skp_search_short"), "skp:search"),
        ]
    )
    return kb(rows)


def variants(
    rows_data: Sequence[Mapping[str, Any]],
    product_id: int,
    page: int,
    pages: int,
    lang: str = i18n.DEFAULT_LANG,
) -> InlineKeyboardMarkup:
    rows: "list[list[InlineKeyboardButton]]" = []
    for row in rows_data:
        rows.append(
            [
                btn(
                    f"{row['name']} — {format_rupiah(row.get('sell_price') or 0)}"[:64],
                    f"skp:v:{row['id']}",
                    style="primary",
                )
            ]
        )
    nav: "list[InlineKeyboardButton]" = []
    if page > 0:
        nav.append(primary("⬅️", f"skp:p:{product_id}:{page - 1}"))
    if page < pages - 1:
        nav.append(primary("➡️", f"skp:p:{product_id}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([neutral(i18n.t(lang, "btn_back"), "skp:home")])
    return kb(rows)


def variant_detail(
    variant_id: int,
    product_id: int,
    can_check: bool = False,
    out_of_stock: bool = False,
    notify_label: str = "🔔 Beri Tahu Saya",
    lang: str = i18n.DEFAULT_LANG,
    back_data: str = "",
) -> InlineKeyboardMarkup:
    """Tombol varian. Stok habis = tombol notifikasi, bukan tombol pesan."""

    first = (
        primary(notify_label, f"skp:na:{variant_id}")
        if out_of_stock
        else success("🛒 Pesan Sekarang", f"skp:buy:{variant_id}")
    )
    rows: "list[list[InlineKeyboardButton]]" = [[first]]
    if can_check:
        rows.append([primary("🔍 Cek ID", f"skp:chk:{variant_id}")])
    rows.append(
        [
            neutral(
                i18n.t(lang, "btn_back"),
                back_data or f"skp:p:{product_id}:0",
            )
        ]
    )
    return kb(rows)


def form(can_check: bool = False, variant_id: int = 0) -> InlineKeyboardMarkup:
    rows: "list[list[InlineKeyboardButton]]" = []
    if can_check:
        rows.append([primary("🔍 Cek ID", f"skp:chk:{variant_id}")])
    rows.append(
        [
            success("✅ Lanjut", "skp:ok"),
            danger("❌ Batal", "skp:home"),
        ]
    )
    return kb(rows)


def confirm() -> InlineKeyboardMarkup:
    return kb(
        [
            [success("✅ Konfirmasi & Buat Invoice", "skp:mkok")],
            [danger("❌ Batal", "skp:home")],
        ]
    )


def payment(order_id: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [success("✅ Saya Sudah Bayar", f"skp:claim:{order_id}")],
            [primary("🧾 Detail Pesanan", f"skp:od:{order_id}")],
            [danger("❌ Batalkan", f"skp:cancel:{order_id}")],
        ]
    )


def methods(
    order_id: int,
    channels: Sequence[Mapping[str, Any]] = (),
    manual: Sequence[Mapping[str, Any]] = (),
    order_label: str = "",
) -> InlineKeyboardMarkup:
    """Channel top up reseller + transfer manual untuk satu pesanan SKP.

    Channel ``status: off`` tetap tampil dalam keadaan tidak tersedia.
    """

    icons = {"qris": "📱", "va": "🏦", "ewallet": "👛"}
    rows: "list[list[InlineKeyboardButton]]" = []
    for index, row in enumerate(channels):
        name = str(row.get("name") or row.get("service") or "Channel").strip()
        icon = icons.get(str(row.get("type") or "").lower(), "💳")
        if str(row.get("status") or "").lower() != "on":
            rows.append(
                [neutral(f"⚠️ {icon} {name} (tidak tersedia)"[:64], "skp:choff")]
            )
            continue
        label = f"{icon} {name}"
        try:
            fee = int(row.get("fee_flat") or 0)
        except (TypeError, ValueError):
            fee = 0
        if fee > 0:
            label += f" (+{format_rupiah(fee)})"
        rows.append(
            [btn(label[:64], f"skp:ch:{order_id}:{index}", style="success")]
        )
    for method in manual:
        rows.append(
            [
                btn(
                    f"🧾 {method.get('label') or 'Transfer Manual'}"[:64],
                    f"skp:pms:{order_id}:{method['id']}",
                    style="primary",
                )
            ]
        )
    rows.append([neutral("🧾 Detail Pesanan", f"skp:od:{order_id}")])
    return kb(rows)


def gateway(order_id: int) -> InlineKeyboardMarkup:
    """Tombol untuk tagihan QRIS otomatis yang sedang menunggu."""

    return kb(
        [
            [success("🔄 Cek Pembayaran", f"skp:cek:{order_id}")],
            [primary("💳 Ganti Metode", f"skp:pm:{order_id}")],
            [neutral("🧾 Detail Pesanan", f"skp:od:{order_id}")],
        ]
    )


def order_detail(order_id: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [primary("🔄 Cek Status", f"skp:od:{order_id}")],
            [primary("💳 Metode Pembayaran", f"skp:pm:{order_id}")],
            [neutral("🧾 Pesanan Saya", "skp:hist")],
            [neutral("🏠 Menu Utama", "m:home")],
        ]
    )


def history(rows_data: Sequence[Mapping[str, Any]]) -> InlineKeyboardMarkup:
    rows: "list[list[InlineKeyboardButton]]" = []
    for row in rows_data:
        rows.append(
            [
                btn(
                    f"{row['invoice']} — {row['status']}"[:64],
                    f"skp:od:{row['id']}",
                    style="primary",
                )
            ]
        )
    rows.append([neutral("🛍️ Katalog", "skp:home"), neutral("🏠 Menu", "m:home")])
    return kb(rows)


def back(label: str = "⬅️ Kembali", data: str = "skp:home") -> InlineKeyboardMarkup:
    return kb([[neutral(label, data)]])
