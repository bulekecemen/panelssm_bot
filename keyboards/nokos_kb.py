"""Inline keyboard untuk layanan Nokos (nomor virtual)."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from keyboards.menus import btn, kb


def countries(
    rows_data: Sequence[Mapping[str, Any]], page: int, pages: int, offset: int
) -> InlineKeyboardMarkup:
    rows = [
        [btn(f"🌍 {row['label']}", f"nks:cs:{offset + index}", style="success")]
        for index, row in enumerate(rows_data)
    ]
    nav: "list[InlineKeyboardButton]" = []
    if page > 0:
        nav.append(btn("⬅️", f"nks:cp:{page - 1}", style="success"))
    if page < pages - 1:
        nav.append(btn("➡️", f"nks:cp:{page + 1}", style="success"))
    if nav:
        rows.append(nav)
    rows.append([btn("🏠 Menu Utama", "m:home", style="success")])
    return kb(rows)


def products(
    rows_data: Sequence[Mapping[str, Any]], page: int, pages: int
) -> InlineKeyboardMarkup:
    rows = [
        [btn(f"{row['name']} — {row['price_text']}", f"nks:ps:{row['index']}", style="success")]
        for row in rows_data
    ]
    nav: "list[InlineKeyboardButton]" = []
    if page > 0:
        nav.append(btn("⬅️", f"nks:pp:{page - 1}", style="success"))
    if page < pages - 1:
        nav.append(btn("➡️", f"nks:pp:{page + 1}", style="success"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            btn("🔍 Cari Produk", "nks:f", style="success"),
            btn("⬅️ Ganti Negara", "nks:home", style="success"),
        ]
    )
    return kb(rows)


def operators(rows_data: Sequence[Mapping[str, Any]]) -> InlineKeyboardMarkup:
    rows: "list[list[InlineKeyboardButton]]" = []
    for row in rows_data:
        rows.append([btn(f"{row['label']} — {row['price_text']}", f"nks:os:{row['index']}", style="success")])
    rows.append(
        [
            btn("⬅️ Ganti Layanan", "nks:pp:0", style="success"),
            btn("🏠 Menu Utama", "m:home", style="success"),
        ]
    )
    return kb(rows)


def summary() -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("🟢 Buat Pesanan", "nks:mk", style="success")],
            [
                btn("⬅️ Ganti Operator", "nks:o", style="success"),
                btn("🔴 Batal", "nks:home", style="danger"),
            ],
        ]
    )


def payment_card(order_id: int, qris: bool = False) -> InlineKeyboardMarkup:
    """Tombol kartu pembayaran untuk pesanan nokos."""

    done_label = "✅ Saya sudah bayar" if qris else "✅ Saya sudah transfer"
    return kb(
        [
            [btn(done_label, f"nks:paydone:{order_id}", style="success")],
            [btn("❌ Batalkan order", f"nks:paycancel:{order_id}", style="danger")],
            [
                btn("🔎 Detail", f"nks:od:{order_id}", style="primary"),
                btn("🏠 Menu", "m:home", style="primary"),
            ],
        ]
    )


def payment_choice(
    order_id: int,
    *,
    qris: bool,
    bank: bool,
    methods: Sequence[Mapping[str, Any]],
) -> InlineKeyboardMarkup:
    """Daftar metode pembayaran nokos yang bisa dipilih pembeli."""

    rows: "list[list[InlineKeyboardButton]]" = []
    if qris:
        rows.append(
            [btn("📱 QRIS — nominal otomatis", f"nks:payqris:{order_id}", style="success")]
        )
    if bank:
        rows.append(
            [
                btn(
                    "🏦 Transfer Bank — nominal unik",
                    f"nks:paybank:{order_id}",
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
                    style="success",
                )
            ]
            for row in methods
        ]
    )
    if not rows:
        rows.append([btn("📞 Hubungi Admin", "m:contact", style="danger")])
    rows.append(
        [
            btn("🔎 Detail Pesanan", f"nks:od:{order_id}", style="success"),
            btn("🏠 Menu", "m:home", style="success"),
        ]
    )
    return kb(rows)


def payment_methods(
    order_id: int, methods: Sequence[Mapping[str, Any]], online: bool = False
) -> InlineKeyboardMarkup:
    rows: "list[list[InlineKeyboardButton]]" = []
    if online:
        rows.append(
            [
                btn(
                    "💳 Pembayaran Transfer",
                    f"nks:pay:{order_id}",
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
                    style="success",
                )
            ]
            for row in methods
        ]
    )
    if not methods:
        rows.append([btn("📞 Hubungi Admin", "m:contact", style="danger")])
    rows.append(
        [
            btn("🔎 Detail Pesanan", f"nks:od:{order_id}", style="success"),
            btn("🏠 Menu", "m:home", style="success"),
        ]
    )
    return kb(rows)


def order_actions(
    order_id: int, can_refresh: bool, can_finish: bool
) -> InlineKeyboardMarkup:
    rows: "list[list[InlineKeyboardButton]]" = []
    actions: "list[InlineKeyboardButton]" = []
    if can_refresh:
        actions.append(btn("🔄 Cek SMS", f"nks:ck:{order_id}", style="success"))
    if can_finish:
        actions.append(btn("🟢 Selesai", f"nks:fin:{order_id}", style="success"))
    if actions:
        rows.append(actions)
    rows.append(
        [
            btn("🧾 Riwayat Nokos", "nks:hist:0", style="success"),
            btn("🏠 Menu", "m:home", style="success"),
        ]
    )
    return kb(rows)


def order_detail(
    order_id: int,
    can_refresh: bool,
    can_finish: bool,
    can_pay: bool,
    has_receipt: bool = False,
    has_proof: bool = False,
) -> InlineKeyboardMarkup:
    rows: "list[list[InlineKeyboardButton]]" = []
    actions: "list[InlineKeyboardButton]" = []
    if can_pay:
        actions.append(btn("💳 Info Pembayaran", f"nks:pay:{order_id}", style="success"))
    if can_refresh:
        actions.append(btn("🔄 Cek SMS", f"nks:ck:{order_id}", style="success"))
    if can_finish:
        actions.append(btn("✅ Selesai", f"nks:fin:{order_id}", style="success"))
    if actions:
        rows.append(actions)
    documents: "list[InlineKeyboardButton]" = []
    if has_proof:
        documents.append(btn("🖼️ Lihat Bukti", f"nks:pf:{order_id}", style="success"))
    if has_receipt:
        documents.append(btn("🧾 Lihat Struk", f"nks:r:{order_id}", style="success"))
    if documents:
        rows.append(documents)
    rows.append(
        [
            btn("🧾 Riwayat Nokos", "nks:hist:0", style="success"),
            btn("🏠 Menu", "m:home", style="success"),
        ]
    )
    return kb(rows)


def history(
    rows_data: Sequence[Mapping[str, Any]], page: int, pages: int
) -> InlineKeyboardMarkup:
    rows = [
        [btn(f"{row['invoice']} • {row['headline']}", f"nks:od:{row['id']}", style="success")]
        for row in rows_data
    ]
    nav: "list[InlineKeyboardButton]" = []
    if page > 0:
        nav.append(btn("⬅️", f"nks:hist:{page - 1}", style="success"))
    if page < pages - 1:
        nav.append(btn("➡️", f"nks:hist:{page + 1}", style="success"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            btn("📱 Nokos Baru", "nks:home", style="success"),
            btn("🏠 Menu Utama", "m:home", style="success"),
        ]
    )
    return kb(rows)


def back_home(label: str = "⬅️ Kembali", data: str = "nks:home") -> InlineKeyboardMarkup:
    return kb([[btn(label, data, style="success"), btn("🏠 Menu", "m:home", style="success")]])
