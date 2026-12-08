"""Inline keyboard untuk sisi pengguna."""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from utils.helpers import format_price


# Bot API 9.4+: warna tombol hanya boleh salah satu dari tiga gaya ini.
BUTTON_STYLES = {"success", "primary", "danger"}

# Platform yang selalu tampil paling atas di daftar layanan, sesuai urutan ini.
PLATFORM_BUTTONS: "tuple[tuple[str, str, str], ...]" = (
    ("📸 Instagram", "ig", "m:ig"),
    ("🎵 TikTok", "tt", "m:tt"),
    ("✈️ Telegram", "tg", "m:tg"),
    ("💬 WhatsApp", "wa", "m:wa"),
)

PLATFORM_HOME = {slug: data for _label, slug, data in PLATFORM_BUTTONS}


def _clip_button_text(text: str, limit: int = 64) -> str:
    """Potong teks tombol menurut batas Telegram (64 unit UTF-16)."""

    out: list[str] = []
    used = 0
    for char in str(text):
        width = 2 if ord(char) > 0xFFFF else 1
        if used + width > limit:
            break
        out.append(char)
        used += width
    return "".join(out)


def _clip_callback(data: str, limit: int = 64) -> str:
    """Potong callback_data menurut batas 64 BYTE (bukan karakter)."""

    raw = str(data).encode("utf-8")[:limit]
    return raw.decode("utf-8", "ignore")


def btn(text: str, data: str, style: str | None = None) -> InlineKeyboardButton:
    """Tombol callback; ``style`` = success (hijau), primary (biru), danger (merah)."""

    kwargs: dict[str, Any] = {}
    if style in BUTTON_STYLES:
        # PTB 21.6 belum punya parameter ``style``; api_kwargs ikut dikirim apa adanya.
        kwargs["api_kwargs"] = {"style": style}
    return InlineKeyboardButton(
        _clip_button_text(text), callback_data=_clip_callback(data), **kwargs
    )


def kb(rows: Iterable[Sequence[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([list(row) for row in rows if row])


def _grid(buttons: Sequence[InlineKeyboardButton], per_row: int = 2) -> list[list[InlineKeyboardButton]]:
    return [list(buttons[i : i + per_row]) for i in range(0, len(buttons), per_row)]


def _green(text: str, data: str) -> InlineKeyboardButton:
    return btn(text, data, style="success")


def platform_bar() -> "list[list[InlineKeyboardButton]]":
    """Empat pintasan platform, selalu urut Instagram → TikTok → Telegram → WhatsApp."""

    return _grid([_green(label, data) for label, _slug, data in PLATFORM_BUTTONS], 2)


def main_menu(is_admin_user: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [
            _green("🛒 Menu Layanan", "m:buy"),
            _green("🔎 Cek Pesanan", "m:check"),
        ],
        [_green("📱 Nokos / Nomor Virtual", "nks:home")],
        [
            _green("🧾 Riwayat Transaksi", "m:hist"),
            _green("📖 Panduan Pembelian", "m:guide"),
        ],
        [_green("📞 Hubungi Admin", "m:contact")],
        [btn("🧹 Hapus Riwayat Chat Saya", "m:delchat", style="danger")],
    ]
    if is_admin_user:
        rows.append([_green("⚙️ Panel Admin", "adm:home")])
    return kb(rows)


def back_menu(label: str = "🏠 Menu Utama", data: str = "m:home") -> InlineKeyboardMarkup:
    return kb([[_green(label, data)]])


def categories(
    categories_list: Sequence[Mapping[str, Any]],
    page: int,
    pages: int,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = list(platform_bar())
    buttons = [
        _green(f"📁 {row['name']} ({row['total']})", f"c:{row['id']}:0")
        for row in categories_list
    ]
    rows.extend(_grid(buttons, 2))
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(_green("⬅️ Sebelumnya", f"cat:{page - 1}"))
    if page < pages - 1:
        nav.append(_green("Berikutnya ➡️", f"cat:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            _green("🔍 Cari Layanan", "m:search"),
            _green("🏠 Menu", "m:home"),
        ]
    )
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
            [_green(f"{row['name']} — {price}/1K", f"d:{row['id']}")]
        )
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(_green("⬅️", f"s:{category_id}:{page - 1}"))
    if page < pages - 1:
        nav.append(_green("➡️", f"s:{category_id}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            _green("📂 Kategori", "m:cats"),
            _green("🏠 Menu", "m:home"),
        ]
    )
    return kb(rows)


def service_detail(service_id: int, category_id: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [_green("🛒 Beli Sekarang", f"buy:{service_id}")],
            [
                _green("⬅️ Kembali", f"s:{category_id}:0"),
                _green("📂 Kategori", "m:cats"),
            ],
        ]
    )


def cancel_draft() -> InlineKeyboardMarkup:
    return kb([[btn("🔴 Batalkan", "m:home", style="danger")]])


def delete_chat_confirm() -> InlineKeyboardMarkup:
    """Konfirmasi pengguna menghapus riwayat chat-nya sendiri."""

    return kb(
        [
            [btn("🔴 Ya, Hapus Riwayat Saya", "m:delchat:yes", style="danger")],
            [btn("↩️ Kembali", "m:home", style="primary")],
        ]
    )


def confirm_order(service_id: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [_green("🟢 Konfirmasi Pesanan", f"co:{service_id}")],
            [btn("🔴 Batalkan", "m:home", style="danger")],
        ]
    )


def payment_methods(
    order_id: int, methods: Sequence[Mapping[str, Any]], online: bool = False
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if online:
        rows.append([_green("💳 Pembayaran Transfer", f"pay:{order_id}")])
    rows.extend(
        [
            [_green(f"💳 {row['label']}", f"pm:{order_id}:{row['id']}")]
            for row in methods
        ]
    )
    if not methods:
        rows.append([_green("📞 Hubungi Admin", "m:contact")])
    rows.append(
        [
            _green("🔎 Cek Pesanan", f"od:{order_id}"),
            _green("🏠 Menu", "m:home"),
        ]
    )
    return kb(rows)


def payment_choice(
    order_id: int,
    *,
    qris: bool,
    bank: bool,
    methods: Sequence[Mapping[str, Any]],
) -> InlineKeyboardMarkup:
    """Daftar metode pembayaran yang bisa dipilih pembeli."""

    rows: list[list[InlineKeyboardButton]] = []
    if qris:
        rows.append([_green("📱 QRIS — nominal otomatis", f"pay:qris:{order_id}")])
    if bank:
        rows.append([_green("🏦 Transfer Bank — nominal unik", f"pay:bank:{order_id}")])
    rows.extend(
        [
            [_green(f"💳 {row['label']}", f"pm:{order_id}:{row['id']}")]
            for row in methods
        ]
    )
    if not rows:
        rows.append([_green("📞 Hubungi Admin", "m:contact")])
    rows.append(
        [
            _green("🔎 Cek Pesanan", f"od:{order_id}"),
            _green("🏠 Menu", "m:home"),
        ]
    )
    return kb(rows)


def payment_card(order_id: int, qris: bool = False) -> InlineKeyboardMarkup:
    """Tombol kartu pembayaran: tandai sudah bayar atau batalkan order."""

    done_label = "✅ Saya sudah bayar" if qris else "✅ Saya sudah transfer"
    return kb(
        [
            [_green(done_label, f"paydone:{order_id}")],
            [_green("❌ Batalkan order", f"paycancel:{order_id}")],
            [
                _green("🔎 Cek Pesanan", f"od:{order_id}"),
                _green("🏠 Menu", "m:home"),
            ],
        ]
    )


def order_detail_user(
    order_id: int,
    can_refresh: bool,
    can_pay: bool,
    has_proof: bool = False,
    has_receipt: bool = False,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    actions: list[InlineKeyboardButton] = []
    if can_refresh:
        actions.append(_green("🔄 Cek Status", f"ck:{order_id}"))
    if can_pay:
        actions.append(_green("💳 Info Pembayaran", f"pay:{order_id}"))
    if actions:
        rows.append(actions)
    documents: list[InlineKeyboardButton] = []
    if has_proof:
        documents.append(_green("🖼️ Lihat Bukti Transfer", f"od:{order_id}:p"))
    if has_receipt:
        documents.append(_green("🧾 Lihat Struk", f"od:{order_id}:r"))
    if documents:
        rows.append(documents)
    rows.append(
        [
            _green("🧾 Riwayat", "m:hist"),
            _green("🏠 Menu", "m:home"),
        ]
    )
    return kb(rows)


def orders_list(orders_list: Sequence[Mapping[str, Any]], page: int, pages: int) -> InlineKeyboardMarkup:
    rows = [
        [_green(f"{row['invoice']} • {row['headline']}", f"od:{row['id']}")]
        for row in orders_list
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(_green("⬅️", f"h:{page - 1}"))
    if page < pages - 1:
        nav.append(_green("➡️", f"h:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([_green("🏠 Menu Utama", "m:home")])
    return kb(rows)


def history(orders_list: Sequence[Mapping[str, Any]], page: int, pages: int) -> InlineKeyboardMarkup:
    rows = [
        [_green(f"{row['invoice']} • {row['headline']}", f"od:{row['id']}")]
        for row in orders_list
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(_green("⬅️", f"h:{page - 1}"))
    if page < pages - 1:
        nav.append(_green("➡️", f"h:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([_green("🏠 Menu Utama", "m:home")])
    return kb(rows)


def search_results(results: Sequence[Mapping[str, Any]], page: int, pages: int) -> InlineKeyboardMarkup:
    rows = [
        [_green(f"{row['name']} — {format_price(row['sell_price'])}/1K", f"d:{row['id']}")]
        for row in results
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(_green("⬅️", f"srch:{page - 1}"))
    if page < pages - 1:
        nav.append(_green("➡️", f"srch:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([_green("🔍 Cari Lagi", "m:search"), _green("🏠 Menu", "m:home")])
    return kb(rows)


def platform_menu(
    categories_list: Sequence[Mapping[str, Any]], slug: str, label: str
) -> InlineKeyboardMarkup:
    """Sub-kategori satu platform + akses ke seluruh layanan platform itu."""

    rows = [
        [_green(f"📁 {row['name']} ({row['total']})", f"c:{row['id']}:0")]
        for row in categories_list
    ]
    rows.append([_green(f"🗂️ Semua Layanan {label}", f"pf:{slug}:0")])
    rows.append(
        [
            _green("📂 Kategori", "m:cats"),
            _green("🏠 Menu", "m:home"),
        ]
    )
    return kb(rows)


def platform_services(
    services_list: Sequence[Mapping[str, Any]],
    page: int,
    pages: int,
    slug: str,
    label: str,
) -> InlineKeyboardMarkup:
    rows = [
        [
            _green(
                f"{row['name']} — {format_price(row['sell_price'])}/1K",
                f"d:{row['id']}",
            )
        ]
        for row in services_list
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(_green("⬅️", f"pf:{slug}:{page - 1}"))
    if page < pages - 1:
        nav.append(_green("➡️", f"pf:{slug}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            _green(f"📂 {label}", PLATFORM_HOME.get(slug, "m:cats")),
            _green("🏠 Menu", "m:home"),
        ]
    )
    return kb(rows)


def contact_admin(url: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [InlineKeyboardButton("💬 Chat Admin", url=url)],
            [_green("🏠 Menu Utama", "m:home")],
        ]
    )
