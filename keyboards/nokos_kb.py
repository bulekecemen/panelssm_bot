"""Inline keyboard untuk layanan Nokos (nomor virtual)."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import time

from keyboards.menus import _grid, btn, kb, rotating_style


def countries(
    rows_data: Sequence[Mapping[str, Any]], page: int, pages: int, offset: int
) -> InlineKeyboardMarkup:
    """Grid 3 kolom negara nokos, tombol Lainnya, dan Menu."""

    tick = int(time.time())
    buttons = [
        btn(
            str(row["label"]),
            f"nks:cs:{offset + index}",
            style=rotating_style(index, tick),
        )
        for index, row in enumerate(rows_data)
    ]
    rows: "list[list[InlineKeyboardButton]]" = _grid(buttons, 3)
    if page > 0:
        rows.append([btn("⬅️ Sebelumnya", f"nks:cp:{page - 1}", style="primary")])
    if page < pages - 1:
        rows.append(
            [
                btn(
                    "Lainnya",
                    f"nks:cp:{page + 1}",
                    style=rotating_style(len(buttons), tick),
                )
            ]
        )
    rows.append([btn("🏠 Menu", "m:home", style="primary")])
    return kb(rows)

def auto_card(order_id: int, method_id: int = 0) -> InlineKeyboardMarkup:
    """Kartu pembayaran otomatis nokos: cek dan batalkan pembayaran."""

    return kb(
        [
            [btn("🔄 CEK PEMBAYARAN", f"nks:pk:{order_id}:{method_id}", style="success")],
            [btn("❌ BATALKAN PEMBAYARAN", f"nks:pkc:{order_id}:{method_id}", style="danger")],
            [
                btn("⬅️ Ganti Metode", f"nks:pm:{order_id}", style="primary"),
                btn("🔎 Cek Pesanan", f"nks:od:{order_id}", style="primary"),
            ],
        ]
    )


def products(
    rows_data: Sequence[Mapping[str, Any]], page: int, pages: int
) -> InlineKeyboardMarkup:
    tick = int(time.time())
    rows = _grid(
        [
            btn(
                f"{row['name']}",
                f"nks:ps:{row['index']}",
                style=rotating_style(index, tick),
            )
            for index, row in enumerate(rows_data)
        ],
        3,
    )
    nav: "list[InlineKeyboardButton]" = []
    if page > 0:
        nav.append(btn("⬅️", f"nks:pp:{page - 1}", style="primary"))
    if page < pages - 1:
        nav.append(btn("➡️", f"nks:pp:{page + 1}", style="primary"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            btn("🔍 Cari Produk", "nks:f", style="success"),
            btn("⬅️ Ganti Negara", "nks:home", style="primary"),
        ]
    )
    return kb(rows)


def operators(rows_data: Sequence[Mapping[str, Any]]) -> InlineKeyboardMarkup:
    rows: "list[list[InlineKeyboardButton]]" = []
    for row in rows_data:
        rows.append([btn(f"{row['label']} — {row['price_text']}", f"nks:os:{row['index']}", style="primary")])
    rows.append(
        [
            btn("⬅️ Ganti Layanan", "nks:pp:0", style="primary"),
            btn("🏠 Menu Utama", "m:home", style="primary"),
        ]
    )
    return kb(rows)


def summary() -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("🛒 Buat Pesanan", "nks:mk", style="success")],
            [
                btn("⬅️ Ganti Operator", "nks:o", style="primary"),
                btn("❌ Batal", "nks:home", style="danger"),
            ],
        ]
    )


def payment_options(
    order_id: int, has_automatic: bool, has_manual: bool, saldo: bool = False
) -> InlineKeyboardMarkup:
    """Pilihan pembayaran nokos: saldo, otomatis, lalu manual."""

    rows: "list[list[InlineKeyboardButton]]" = []
    if saldo:
        rows.append(
            [btn("💰 BAYAR DENGAN SALDO", f"nks:paysaldo:{order_id}", style="success")]
        )
    if has_automatic:
        rows.append([btn("💳 PEMBAYARAN OTOMATIS", f"nks:pmo:{order_id}:a", style="success")])
    if has_manual:
        rows.append([btn("🧾 PEMBAYARAN MANUAL", f"nks:pmo:{order_id}:m", style="primary")])
    if not rows:
        rows.append([btn("📞 Hubungi Admin", "m:contact", style="primary")])
    rows.append(
        [
            btn("🔎 Detail", f"nks:od:{order_id}", style="primary"),
            btn("🏠 Menu", "m:home", style="primary"),
        ]
    )
    return kb(rows)


def payment_channels(
    order_id: int, method_id: int, channels: "list[dict[str, str]]"
) -> InlineKeyboardMarkup:
    """Pilih kanal pembayaran gateway untuk pesanan nokos."""

    rows: "list[list[InlineKeyboardButton]]" = []
    for item in channels:
        code = str(item.get("code") or "")[:32]
        name = str(item.get("name") or code)[:40]
        is_qris = "QRIS" in code.upper()
        data = f"nks:pmc:{order_id}:{method_id}:{code}"
        rows.append(
            [
                btn(
                    f"📱 {name}" if is_qris else f"💳 {name}",
                    data,
                    style="success" if is_qris else "primary",
                )
            ]
        )
    rows.append([btn("⬅️ Metode Pembayaran", f"nks:pm:{order_id}", style="primary")])
    return kb(rows)


def payment_group(
    order_id: int, methods: Sequence[Mapping[str, Any]], group: str
) -> InlineKeyboardMarkup:
    """Daftar metode di dalam satu kelompok pembayaran nokos."""

    style = "success" if group == "a" else "primary"
    rows: "list[list[InlineKeyboardButton]]" = [
        [btn(str(row["label"]), f"nks:pm:{order_id}:{row['id']}", style=style)]
        for row in methods
    ]
    rows.append(
        [
            btn("⬅️ Kembali", f"nks:pm:{order_id}", style="primary"),
            btn("🏠 Menu", "m:home", style="primary"),
        ]
    )
    return kb(rows)


def payment_methods(
    order_id: int, methods: Sequence[Mapping[str, Any]]
) -> InlineKeyboardMarkup:
    """Daftar metode pembayaran aktif untuk pesanan nokos.

    Pembayaran otomatis dan pembayaran manual dipisah; tombol pembayaran
    otomatis tampil lebih dulu dengan gaya hijau.
    """

    automatic = [
        row
        for row in methods
        if str(row.get("kind") or "") in ("tokoshopp", "zannpay", "sekalipay")
    ]
    manual = [
        row
        for row in methods
        if str(row.get("kind") or "") not in ("tokoshopp", "zannpay", "sekalipay")
    ]
    automatic.sort(key=lambda row: 0 if str(row.get("kind")) == "zannpay" else 1)
    rows: "list[list[InlineKeyboardButton]]" = [
        [btn(f"⚡ {row['label']}", f"nks:pm:{order_id}:{row['id']}", style="success")]
        for row in automatic
    ]
    rows.extend(
        [btn(f"💳 {row['label']}", f"nks:pm:{order_id}:{row['id']}", style="primary")]
        for row in manual
    )
    if not methods:
        rows.append([btn("📞 Hubungi Admin", "m:contact", style="primary")])
    rows.append(
        [
            btn("🔎 Detail", f"nks:od:{order_id}", style="primary"),
            btn("🏠 Menu", "m:home", style="primary"),
        ]
    )
    return kb(rows)


def payment_card(order_id: int, method_id: int = 0) -> InlineKeyboardMarkup:
    """Tombol kartu pembayaran nokos setelah metode dipilih."""

    return kb(
        [
            [
                btn(
                    "📤 Kirim Bukti Pembayaran",
                    f"nks:payproof:{order_id}:{method_id}",
                    style="success",
                )
            ],
            [btn("✅ Saya sudah bayar", f"nks:paydone:{order_id}", style="success")],
            [btn("📞 Hubungi Admin", "m:contact", style="primary")],
            [btn("❌ Batalkan order", f"nks:paycancel:{order_id}", style="danger")],
            [
                btn("⬅️ Ganti Metode", f"nks:pm:{order_id}", style="primary"),
                btn("🔎 Detail", f"nks:od:{order_id}", style="primary"),
            ],
        ]
    )


def proof_resend(order_id: int) -> InlineKeyboardMarkup:
    """Tombol kirim ulang bukti untuk pesanan nokos."""

    return kb(
        [
            [btn("📤 Kirim Ulang Bukti", f"nks:pm:{order_id}", style="success")],
            [btn("🔎 Detail Pesanan", f"nks:od:{order_id}", style="primary")],
        ]
    )


def order_actions(
    order_id: int, can_refresh: bool, can_finish: bool
) -> InlineKeyboardMarkup:
    rows: "list[list[InlineKeyboardButton]]" = []
    actions: "list[InlineKeyboardButton]" = []
    if can_refresh:
        actions.append(btn("🔄 Cek SMS", f"nks:ck:{order_id}", style="success"))
    if can_finish:
        actions.append(btn("✅ Selesai", f"nks:fin:{order_id}", style="success"))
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
    has_receipt: bool = False,
    has_proof: bool = False,
) -> InlineKeyboardMarkup:
    rows: "list[list[InlineKeyboardButton]]" = []
    actions: "list[InlineKeyboardButton]" = []
    if can_pay:
        actions.append(btn("💳 Info Pembayaran", f"nks:pay:{order_id}", style="primary"))
    if can_refresh:
        actions.append(btn("🔄 Cek SMS", f"nks:ck:{order_id}", style="success"))
    if can_finish:
        actions.append(btn("✅ Selesai", f"nks:fin:{order_id}", style="success"))
    if actions:
        rows.append(actions)
    documents: "list[InlineKeyboardButton]" = []
    if has_proof:
        documents.append(btn("🖼️ Lihat Bukti", f"nks:pf:{order_id}", style="primary"))
    if has_receipt:
        documents.append(btn("🧾 Lihat Struk", f"nks:r:{order_id}", style="primary"))
    if documents:
        rows.append(documents)
    rows.append(
        [
            btn("🧾 Riwayat Nokos", "nks:hist:0", style="primary"),
            btn("🏠 Menu", "m:home", style="primary"),
        ]
    )
    return kb(rows)


def history(
    rows_data: Sequence[Mapping[str, Any]], page: int, pages: int
) -> InlineKeyboardMarkup:
    rows = [
        [btn(f"{row['invoice']} • {row['headline']}", f"nks:od:{row['id']}", style="primary")]
        for row in rows_data
    ]
    nav: "list[InlineKeyboardButton]" = []
    if page > 0:
        nav.append(btn("⬅️", f"nks:hist:{page - 1}", style="primary"))
    if page < pages - 1:
        nav.append(btn("➡️", f"nks:hist:{page + 1}", style="primary"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            btn("📱 Nokos Baru", "nks:home", style="success"),
            btn("🏠 Menu Utama", "m:home", style="primary"),
        ]
    )
    return kb(rows)


def back_home(label: str = "⬅️ Kembali", data: str = "nks:home") -> InlineKeyboardMarkup:
    return kb([[btn(label, data, style="primary"), btn("🏠 Menu", "m:home", style="primary")]])
