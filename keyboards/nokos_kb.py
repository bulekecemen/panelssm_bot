"""Inline keyboard untuk layanan Nokos (nomor virtual)."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from keyboards.menus import btn, kb


def countries(
    rows_data: Sequence[Mapping[str, Any]], page: int, pages: int, offset: int
) -> InlineKeyboardMarkup:
    rows = [
        [btn(f"🌍 {row['label']}", f"nks:cs:{offset + index}")]
        for index, row in enumerate(rows_data)
    ]
    nav: "list[InlineKeyboardButton]" = []
    if page > 0:
        nav.append(btn("⬅️", f"nks:cp:{page - 1}"))
    if page < pages - 1:
        nav.append(btn("➡️", f"nks:cp:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("🏠 Menu Utama", "m:home")])
    return kb(rows)


def products(
    rows_data: Sequence[Mapping[str, Any]], page: int, pages: int
) -> InlineKeyboardMarkup:
    rows = [
        [btn(f"{row['name']} — {row['price_text']}", f"nks:ps:{row['index']}")]
        for row in rows_data
    ]
    nav: "list[InlineKeyboardButton]" = []
    if page > 0:
        nav.append(btn("⬅️", f"nks:pp:{page - 1}"))
    if page < pages - 1:
        nav.append(btn("➡️", f"nks:pp:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            btn("🔍 Cari Produk", "nks:f"),
            btn("⬅️ Ganti Negara", "nks:home"),
        ]
    )
    return kb(rows)


def operators(rows_data: Sequence[Mapping[str, Any]]) -> InlineKeyboardMarkup:
    rows: "list[list[InlineKeyboardButton]]" = []
    for row in rows_data:
        rows.append([btn(f"{row['label']} — {row['price_text']}", f"nks:os:{row['index']}")])
    rows.append(
        [
            btn("⬅️ Ganti Layanan", "nks:pp:0"),
            btn("🏠 Menu Utama", "m:home"),
        ]
    )
    return kb(rows)


def summary() -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("🟢 Buat Pesanan", "nks:mk", style="success")],
            [
                btn("⬅️ Ganti Operator", "nks:o", style="primary"),
                btn("🔴 Batal", "nks:home", style="danger"),
            ],
        ]
    )


def payment_methods(
    order_id: int, methods: Sequence[Mapping[str, Any]], online: bool = False
) -> InlineKeyboardMarkup:
    rows: "list[list[InlineKeyboardButton]]" = []
    if online:
        rows.append(
            [
                btn(
                    "⚡ Bayar Online (QRIS/VA/E-Wallet)",
                    f"nks:dpay:{order_id}",
                    style="success",
                )
            ]
        )
    rows.extend(
        [
            [
                btn(
                    f"💳 {row['label']}",
                    f"nks:pm:{order_id}:{row['id']}",
                    style="primary",
                )
            ]
            for row in methods
        ]
    )
    if not methods:
        rows.append([btn("📞 Hubungi Admin", "m:contact", style="danger")])
    rows.append(
        [
            btn("🔎 Detail Pesanan", f"nks:od:{order_id}", style="primary"),
            btn("🏠 Menu", "m:home", style="primary"),
        ]
    )
    return kb(rows)


def order_actions(
    order_id: int, can_refresh: bool, can_finish: bool
) -> InlineKeyboardMarkup:
    rows: "list[list[InlineKeyboardButton]]" = []
    actions: "list[InlineKeyboardButton]" = []
    if can_refresh:
        actions.append(btn("🔄 Cek SMS", f"nks:ck:{order_id}", style="primary"))
    if can_finish:
        actions.append(btn("🟢 Selesai", f"nks:fin:{order_id}", style="success"))
    if actions:
        rows.append(actions)
    rows.append(
        [
            btn("🧾 Riwayat Nokos", "nks:hist:0", style="primary"),
            btn("🏠 Menu", "m:home", style="primary"),
        ]
    )
    return kb(rows)


def order_detail(
    order_id: int,
    can_refresh: bool,
    can_finish: bool,
    can_pay: bool,
) -> InlineKeyboardMarkup:
    rows: "list[list[InlineKeyboardButton]]" = []
    actions: "list[InlineKeyboardButton]" = []
    if can_pay:
        actions.append(btn("💳 Info Pembayaran", f"nks:pay:{order_id}"))
    if can_refresh:
        actions.append(btn("🔄 Cek SMS", f"nks:ck:{order_id}"))
    if can_finish:
        actions.append(btn("✅ Selesai", f"nks:fin:{order_id}"))
    if actions:
        rows.append(actions)
    rows.append(
        [
            btn("🧾 Riwayat Nokos", "nks:hist:0"),
            btn("🏠 Menu", "m:home"),
        ]
    )
    return kb(rows)


def history(
    rows_data: Sequence[Mapping[str, Any]], page: int, pages: int
) -> InlineKeyboardMarkup:
    rows = [
        [btn(f"{row['invoice']} • {row['headline']}", f"nks:od:{row['id']}")]
        for row in rows_data
    ]
    nav: "list[InlineKeyboardButton]" = []
    if page > 0:
        nav.append(btn("⬅️", f"nks:hist:{page - 1}"))
    if page < pages - 1:
        nav.append(btn("➡️", f"nks:hist:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            btn("📱 Nokos Baru", "nks:home"),
            btn("🏠 Menu Utama", "m:home"),
        ]
    )
    return kb(rows)


def back_home(label: str = "⬅️ Kembali", data: str = "nks:home") -> InlineKeyboardMarkup:
    return kb([[btn(label, data), btn("🏠 Menu", "m:home")]])
