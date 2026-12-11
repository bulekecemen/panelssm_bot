"""Inline keyboard untuk sisi pengguna.

Gaya tampilan mengikuti panel tombol berwarna Telegram (Bot API 9.4+); semua
tombol berbentuk pil dengan warna yang sama di seluruh layar:

* ``success`` (hijau) — aksi positif: beli, konfirmasi, setuju, kirim bukti.
* ``primary`` (biru)  — navigasi & pilihan: buka layar, pilih item, kembali.
* ``danger``  (merah) — tindakan merusak: batalkan, tutup, hapus, tolak.
* tanpa warna         — info sekunder: hubungi admin, menu utama, dokumen.

Tata letak baris: aksi utama berdiri sendiri, navigasi 2–3 tombol per baris,
dan tombol keluar (Tutup/Batal) selalu di baris paling bawah. Label memakai satu
emoji fungsional di depan, tanpa penanda warna tambahan.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from utils.helpers import format_price, format_rupiah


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


def primary(text: str, data: str) -> InlineKeyboardButton:
    """Tombol biru: navigasi dan pilihan."""

    return btn(text, data, style="primary")


def success(text: str, data: str) -> InlineKeyboardButton:
    """Tombol hijau: aksi positif yang diharapkan pengguna."""

    return btn(text, data, style="success")


def danger(text: str, data: str) -> InlineKeyboardButton:
    """Tombol merah: batal, tutup, hapus, atau tolak."""

    return btn(text, data, style="danger")


def neutral(text: str, data: str) -> InlineKeyboardButton:
    """Tombol tanpa warna: info sekunder dan jalan keluar ke menu."""

    return btn(text, data)


def platform_bar() -> "list[list[InlineKeyboardButton]]":
    """Empat pintasan platform, selalu urut Instagram → TikTok → Telegram → WhatsApp."""

    return _grid([primary(label, data) for label, _slug, data in PLATFORM_BUTTONS], 2)


def main_menu(is_admin_user: bool = False) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            success("🛒 Menu Layanan", "m:buy"),
            primary("🔎 Cek Pesanan", "m:check"),
        ],
        [
            success("⚡ Pulsa & PLN", "ppb:home"),
            primary("📱 Nokos", "nks:home"),
        ],
        [
            primary("🧾 Riwayat", "m:hist"),
            primary("📖 Panduan", "m:guide"),
        ],
        [
            neutral("📞 Hubungi Admin", "m:contact"),
            danger("🧹 Hapus Riwayat Chat", "m:delchat"),
        ],
    ]
    if is_admin_user:
        rows.append([success("⚙️ Admin", "adm:home")])
    return kb(rows)


def back_menu(label: str = "🏠 Menu Utama", data: str = "m:home") -> InlineKeyboardMarkup:
    return kb([[neutral(label, data)]])


def categories(
    categories_list: Sequence[Mapping[str, Any]],
    page: int,
    pages: int,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = list(platform_bar())
    buttons = [
        primary(f"📁 {row['name']} ({row['total']})", f"c:{row['id']}:0")
        for row in categories_list
    ]
    rows.extend(_grid(buttons, 2))
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(primary("⬅️ Sebelumnya", f"cat:{page - 1}"))
    if page < pages - 1:
        nav.append(primary("Berikutnya ➡️", f"cat:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            primary("🔍 Cari Layanan", "m:search"),
            neutral("🏠 Menu", "m:home"),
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
        rows.append([primary(f"{row['name']} — {price}/1K", f"d:{row['id']}")])
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(primary("⬅️", f"s:{category_id}:{page - 1}"))
    if page < pages - 1:
        nav.append(primary("➡️", f"s:{category_id}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            primary("📂 Kategori", "m:cats"),
            neutral("🏠 Menu", "m:home"),
        ]
    )
    return kb(rows)


def service_detail(service_id: int, category_id: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [success("🛒 Beli Sekarang", f"buy:{service_id}")],
            [
                primary("⬅️ Kembali", f"s:{category_id}:0"),
                neutral("📂 Kategori", "m:cats"),
            ],
        ]
    )


def cancel_draft() -> InlineKeyboardMarkup:
    return kb([[danger("❌ Tutup", "m:home")]])


def quantity_pad() -> InlineKeyboardMarkup:
    """Tombol kurang/tambah jumlah saat pelanggan mengatur pesanan."""

    return kb(
        [
            [primary("➖", "m:qty_minus"), primary("➕", "m:qty_plus")],
            [success("✅ Lanjut", "m:qty_ok")],
            [danger("❌ Tutup", "m:home")],
        ]
    )


def delete_chat_confirm() -> InlineKeyboardMarkup:
    """Konfirmasi pengguna menghapus riwayat chat-nya sendiri."""

    return kb(
        [
            [danger("🗑️ Ya, Hapus Riwayat Saya", "m:delchat:yes")],
            [primary("🔄 Kembali", "m:home")],
        ]
    )


def confirm_order(service_id: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [success("✅ Konfirmasi Pesanan", f"co:{service_id}")],
            [danger("❌ Batalkan", "m:home")],
        ]
    )


def payment_options(
    order_id: int, has_automatic: bool, has_manual: bool
) -> InlineKeyboardMarkup:
    """Dua pilihan pembayaran: otomatis (QRIS) lebih dulu, manual di bawahnya."""

    rows: list[list[InlineKeyboardButton]] = []
    if has_automatic:
        rows.append([success("💳 PEMBAYARAN OTOMATIS", f"pmo:{order_id}:a")])
    if has_manual:
        rows.append([primary("🧾 PEMBAYARAN MANUAL", f"pmo:{order_id}:m")])
    if not rows:
        rows.append([neutral("📞 Hubungi Admin", "m:contact")])
    rows.append(
        [
            primary("🔎 Cek Pesanan", f"od:{order_id}"),
            neutral("🏠 Menu", "m:home"),
        ]
    )
    return kb(rows)


def payment_group(
    order_id: int, methods: Sequence[Mapping[str, Any]], group: str
) -> InlineKeyboardMarkup:
    """Daftar metode di dalam satu kelompok (otomatis / manual)."""

    style = success if group == "a" else primary
    rows: list[list[InlineKeyboardButton]] = [
        [style(str(row["label"]), f"pm:{order_id}:{row['id']}")] for row in methods
    ]
    rows.append(
        [
            primary("⬅️ Kembali", f"pm:{order_id}"),
            neutral("🏠 Menu", "m:home"),
        ]
    )
    return kb(rows)


def payment_methods(
    order_id: int, methods: Sequence[Mapping[str, Any]]
) -> InlineKeyboardMarkup:
    """Daftar metode pembayaran aktif yang dapat dipilih pembeli.

    Pembayaran otomatis (Atlantic) dan pembayaran manual dipisah: tombol QRIS
    otomatis tampil lebih dulu dengan gaya hijau, lalu tombol transfer/QRIS
    manual. ``callback_data`` tetap ``pm:<order>:<method>`` agar alur lama
    tidak berubah.
    """

    automatic = [
        row
        for row in methods
        if str(row.get("kind") or "") in ("atlantic", "tokoshopp", "zannpay")
    ]
    manual = [
        row
        for row in methods
        if str(row.get("kind") or "") not in ("atlantic", "tokoshopp", "zannpay")
    ]
    rows: list[list[InlineKeyboardButton]] = [
        [success(f"⚡ {row['label']}", f"pm:{order_id}:{row['id']}")]
        for row in automatic
    ]
    rows.extend(
        [primary(f"💳 {row['label']}", f"pm:{order_id}:{row['id']}")]
        for row in manual
    )
    if not methods:
        rows.append([neutral("📞 Hubungi Admin", "m:contact")])
    rows.append(
        [
            primary("🔎 Cek Pesanan", f"od:{order_id}"),
            neutral("🏠 Menu", "m:home"),
        ]
    )
    return kb(rows)


def payment_card(order_id: int, method_id: int = 0) -> InlineKeyboardMarkup:
    """Tombol kartu pembayaran setelah metode dipilih."""

    rows: list[list[InlineKeyboardButton]] = [
        [success("📤 Kirim Bukti Pembayaran", f"payproof:{order_id}:{method_id}")],
        [primary("✅ Saya sudah bayar", f"paydone:{order_id}")],
        [neutral("📞 Hubungi Admin", "m:contact")],
        [danger("❌ Batalkan Order", f"paycancel:{order_id}")],
        [
            primary("⬅️ Ganti Metode", f"pm:{order_id}"),
            neutral("🔎 Cek Pesanan", f"od:{order_id}"),
        ],
    ]
    return kb(rows)


def atlantic_card(order_id: int, method_id: int = 0) -> InlineKeyboardMarkup:
    """Kartu QRIS otomatis: cek pembayaran dan batalkan pembayaran."""

    return kb(
        [
            [success("🔄 CEK PEMBAYARAN", f"pk:{order_id}:{method_id}")],
            [danger("❌ BATALKAN PEMBAYARAN", f"pkc:{order_id}:{method_id}")],
            [
                primary("⬅️ Ganti Metode", f"pm:{order_id}"),
                neutral("🔎 Cek Pesanan", f"od:{order_id}"),
            ],
        ]
    )


def atlantic_methods(
    order_id: int, methods: Sequence[Mapping[str, Any]]
) -> InlineKeyboardMarkup:
    """Pilih metode deposit Atlantic: QRIS, bank, e-wallet, atau VA."""

    rows: list[list[InlineKeyboardButton]] = []
    for row in methods:
        name = str(row.get("name") or row.get("metode") or "Metode").strip()
        minimum = int(row.get("min_amount") or 0)
        maximum = int(row.get("max_amount") or 0)
        detail = ""
        if minimum:
            detail = f" • min {format_rupiah(minimum)}"
        if maximum:
            detail += f" • maks {format_rupiah(maximum)}"
        rows.append(
            [
                primary(
                    f"{name}{detail}",
                    f"atlm:smm:{order_id}:{row['id']}",
                )
            ]
        )
    rows.append([primary("⬅️ Metode Pembayaran", f"pm:{order_id}")])
    return kb(rows)


def proof_resend(order_id: int) -> InlineKeyboardMarkup:
    """Tombol untuk pelanggan yang diminta mengirim ulang bukti."""

    return kb(
        [
            [success("📤 Kirim Ulang Bukti", f"pm:{order_id}")],
            [primary("🔎 Detail Pesanan", f"od:{order_id}")],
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
    if can_pay:
        actions.append(success("💳 Info Pembayaran", f"pay:{order_id}"))
    if can_refresh:
        actions.append(primary("🔄 Cek Status", f"ck:{order_id}"))
    if actions:
        rows.append(actions)
    documents: list[InlineKeyboardButton] = []
    if has_proof:
        documents.append(neutral("🖼️ Lihat Bukti", f"od:{order_id}:p"))
    if has_receipt:
        documents.append(neutral("🧾 Lihat Struk", f"od:{order_id}:r"))
    if documents:
        rows.append(documents)
    rows.append(
        [
            primary("🧾 Riwayat", "m:hist"),
            neutral("🏠 Menu", "m:home"),
        ]
    )
    return kb(rows)


def orders_list(orders_list: Sequence[Mapping[str, Any]], page: int, pages: int) -> InlineKeyboardMarkup:
    rows = [
        [primary(f"{row['invoice']} • {row['headline']}", f"od:{row['id']}")]
        for row in orders_list
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(primary("⬅️", f"h:{page - 1}"))
    if page < pages - 1:
        nav.append(primary("➡️", f"h:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([neutral("🏠 Menu Utama", "m:home")])
    return kb(rows)


def history(orders_list: Sequence[Mapping[str, Any]], page: int, pages: int) -> InlineKeyboardMarkup:
    rows = [
        [primary(f"{row['invoice']} • {row['headline']}", f"od:{row['id']}")]
        for row in orders_list
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(primary("⬅️", f"h:{page - 1}"))
    if page < pages - 1:
        nav.append(primary("➡️", f"h:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([neutral("🏠 Menu Utama", "m:home")])
    return kb(rows)


def search_results(results: Sequence[Mapping[str, Any]], page: int, pages: int) -> InlineKeyboardMarkup:
    rows = [
        [primary(f"{row['name']} — {format_price(row['sell_price'])}/1K", f"d:{row['id']}")]
        for row in results
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(primary("⬅️", f"srch:{page - 1}"))
    if page < pages - 1:
        nav.append(primary("➡️", f"srch:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([primary("🔍 Cari Lagi", "m:search"), neutral("🏠 Menu", "m:home")])
    return kb(rows)


def platform_menu(
    categories_list: Sequence[Mapping[str, Any]], slug: str, label: str
) -> InlineKeyboardMarkup:
    """Sub-kategori satu platform + akses ke seluruh layanan platform itu."""

    rows = [
        [primary(f"📁 {row['name']} ({row['total']})", f"c:{row['id']}:0")]
        for row in categories_list
    ]
    rows.append([success(f"🗂️ Semua Layanan {label}", f"pf:{slug}:0")])
    rows.append(
        [
            primary("📂 Kategori", "m:cats"),
            neutral("🏠 Menu", "m:home"),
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
        [primary(f"{row['name']} — {format_price(row['sell_price'])}/1K", f"d:{row['id']}")]
        for row in services_list
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(primary("⬅️", f"pf:{slug}:{page - 1}"))
    if page < pages - 1:
        nav.append(primary("➡️", f"pf:{slug}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            primary(f"📂 {label}", PLATFORM_HOME.get(slug, "m:cats")),
            neutral("🏠 Menu", "m:home"),
        ]
    )
    return kb(rows)


def contact_admin(
    url: "str | None", links: Sequence[tuple[str, str]] = ()
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if url:
        rows.append([InlineKeyboardButton("💬 Chat Admin", url=url)])
    for label, link in links:
        rows.append([InlineKeyboardButton(_clip_button_text(f"🔗 {label}"), url=link)])
    rows.append([neutral("🏠 Menu Utama", "m:home")])
    return kb(rows)
