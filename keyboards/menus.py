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

import time
from typing import Any, Iterable, Mapping, Sequence

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from utils import i18n
from utils.helpers import format_price, format_rupiah


# Bot API 9.4+: warna tombol hanya boleh salah satu dari tiga gaya ini.
BUTTON_STYLES = {"success", "primary", "danger"}

# Emoji kustom untuk tombol Panduan (bantuan). Telegram menampilkannya sebelum teks.
HELP_ICON_EMOJI_ID = "5314504236132747481"

# Platform yang selalu tampil paling atas di daftar layanan, sesuai urutan ini.
PLATFORM_BUTTONS: "tuple[tuple[str, str, str], ...]" = (
    ("📸 Instagram", "ig", "m:ig"),
    ("🎵 TikTok", "tt", "m:tt"),
    ("✈️ Telegram", "tg", "m:tg"),
    ("💬 WhatsApp", "wa", "m:wa"),
)

PLATFORM_HOME = {slug: data for _label, slug, data in PLATFORM_BUTTONS}

# Grid platform pada layar Menu Layanan (3 tombol per baris, sesuai gambar).
PLATFORM_GRID: "tuple[tuple[str, str], ...]" = (
    ("Instagram", "ig"),
    ("YouTube", "yt"),
    ("TikTok", "tt"),
    ("Facebook", "fb"),
    ("Website Traffic", "web"),
    ("Telegram", "tg"),
    ("Spotify", "sp"),
    ("Twitter / X", "tw"),
    ("Shopee", "shp"),
    ("Kick", "kick"),
    ("Twitch", "twitch"),
    ("WhatsApp", "wa"),
    ("Threads", "th"),
    ("LinkedIn", "li"),
    ("SoundCloud", "sc"),
    ("Snack Video", "snack"),
    ("Reddit", "reddit"),
    ("Pinterest", "pin"),
    ("Snapchat", "snap"),
    ("Likee", "likee"),
    ("Google", "google"),
    ("Discord", "dc"),
    ("CapCut", "capcut"),
)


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


def btn(
    text: str, data: str, style: str | None = None, icon: str | None = None
) -> InlineKeyboardButton:
    """Tombol callback; ``style`` = success (hijau), primary (biru), danger (merah).

    ``icon`` = ID emoji kustom yang tampil sebelum teks tombol.
    """

    extra: dict[str, Any] = {}
    if style in BUTTON_STYLES:
        extra["style"] = style
    if icon:
        extra["icon_custom_emoji_id"] = str(icon)
    kwargs: dict[str, Any] = {}
    if extra:
        # PTB 21.6 belum punya parameter ``style``/``icon_custom_emoji_id``;
        # api_kwargs ikut dikirim apa adanya ke Bot API.
        kwargs["api_kwargs"] = extra
    return InlineKeyboardButton(
        _clip_button_text(text), callback_data=_clip_callback(data), **kwargs
    )


def _paint(button: InlineKeyboardButton, style: str) -> InlineKeyboardButton:
    """Salin tombol dengan warna baru, tanpa mengubah objek aslinya."""

    raw = dict(button.to_dict())
    raw["style"] = style
    return InlineKeyboardButton.de_json(raw, bot=None)


def colorize(
    rows: Iterable[Sequence[InlineKeyboardButton]], tick: "int | None" = None
) -> "list[list[InlineKeyboardButton]]":
    """Beri warna berputar ke SEMUA tombol, berbeda warna tiap detik.

    Warna dihitung dari detik saat keyboard dibuat, jadi membuka layar yang
    sama pada detik berbeda memberi kombinasi warna lain.
    """

    moment = int(time.time()) if tick is None else int(tick)
    painted: "list[list[InlineKeyboardButton]]" = []
    index = 0
    for row in rows:
        line: "list[InlineKeyboardButton]" = []
        for button in row:
            line.append(_paint(button, COLOR_CYCLE[(moment + index) % len(COLOR_CYCLE)]))
            index += 1
        painted.append(line)
    return painted


def kb(rows: Iterable[Sequence[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(colorize([list(row) for row in rows if row]))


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


# Warna tombol berganti tiap detik. Telegram tidak bisa mengubah warna pesan
# yang sudah terkirim, jadi warna dihitung dari detik saat layar dirender:
# setiap detik berikutnya menghasilkan kombinasi warna yang berbeda.
COLOR_CYCLE = ("primary", "success", "danger")


def rotating_style(index: int = 0, tick: "int | None" = None) -> str:
    """Gaya tombol untuk kombinasi warna yang berputar tiap detik."""

    moment = int(time.time()) if tick is None else int(tick)
    return COLOR_CYCLE[(moment + index) % len(COLOR_CYCLE)]


def platform_bar() -> "list[list[InlineKeyboardButton]]":
    """Empat pintasan platform, selalu urut Instagram → TikTok → Telegram → WhatsApp."""

    tick = int(time.time())
    buttons = [
        btn(label, data, style=rotating_style(index, tick))
        for index, (label, _slug, data) in enumerate(PLATFORM_BUTTONS)
    ]
    return _grid(buttons, 2)


def platform_grid(lang: str = i18n.DEFAULT_LANG) -> InlineKeyboardMarkup:
    """Grid 3 kolom semua platform, tombol Lainnya, dan Menu."""

    tick = int(time.time())
    buttons = [
        btn(label, f"m:{slug}", style=rotating_style(index, tick))
        for index, (label, slug) in enumerate(PLATFORM_GRID)
    ]
    rows = _grid(buttons, 3)
    rows.append(
        [
            btn(
                i18n.t(lang, "more"),
                "m:cats",
                style=rotating_style(len(buttons), tick),
            )
        ]
    )
    rows.append([btn(i18n.t(lang, "menu_home"), "m:home", style="primary")])
    return kb(rows)


def main_menu(
    is_admin_user: bool = False,
    lang: str = i18n.DEFAULT_LANG,
    mini_app_url: str = "",
) -> InlineKeyboardMarkup:
    """Menu utama; label mengikuti bahasa pilihan pengguna."""

    label = lambda key: i18n.t(lang, key)  # noqa: E731 - pemendek label
    rows: list[list[InlineKeyboardButton]] = [
        [
            success(label("buy"), "m:buy"),
            primary(label("check"), "m:check"),
        ],
        [
            success(label("catalog"), "skp:home"),
            primary(label("nokos"), "nks:home"),
        ],
        [
            primary(label("fav"), "m:fav"),
            primary(label("hist"), "m:hist"),
        ],
        [btn(label("guide"), "m:guide", style="primary", icon=HELP_ICON_EMOJI_ID)],
        [
            primary(label("balance"), "m:bal"),
            primary(label("lang"), "m:lang"),
        ],
        [
            neutral(label("info"), "m:info"),
            neutral(label("contact"), "m:contact"),
        ],
    ]
    if mini_app_url:
        rows.append(
            [
                InlineKeyboardButton(
                    _clip_button_text(label("mini")),
                    web_app=WebAppInfo(url=str(mini_app_url)),
                )
            ]
        )
    rows.append([danger(label("delchat"), "m:delchat")])
    if is_admin_user:
        rows.append([success(label("admin"), "adm:home")])
    return kb(rows)


def language_menu(
    current: str = i18n.DEFAULT_LANG, lang: str = i18n.DEFAULT_LANG
) -> InlineKeyboardMarkup:
    """Empat pilihan bahasa; bahasa aktif diberi tanda centang."""

    buttons = [
        primary(
            ("✅ " if code == current else "") + label,
            f"m:lang:{code}",
        )
        for code, label in i18n.LANGS.items()
    ]
    rows = _grid(buttons, 2)
    rows.append([neutral(i18n.t(lang, "menu_home"), "m:home")])
    return kb(rows)


def wallet_menu(lang: str = i18n.DEFAULT_LANG) -> InlineKeyboardMarkup:
    """Tombol layar Saldo Saya."""

    return kb(
        [
            [success(i18n.t(lang, "dep_btn"), "m:dep"), primary(i18n.t(lang, "buy"), "m:buy")],
            [neutral(i18n.t(lang, "menu_home"), "m:home")],
        ]
    )


def deposit_menu(
    lang: str = i18n.DEFAULT_LANG,
    presets: Sequence[int] = (),
    open_rows: Sequence[Mapping[str, Any]] = (),
) -> InlineKeyboardMarkup:
    """Pilih nominal deposit; deposit yang masih menunggu bisa dibuka lagi."""

    buttons = [
        success(format_rupiah(amount), f"dep:amt:{int(amount)}") for amount in presets
    ]
    rows = _grid(buttons, 2)
    for row in open_rows or ():
        if str(row.get("status")) == "pending":
            rows.append(
                [
                    primary(
                        f"⏳ {i18n.t(lang, 'dep_open_btn')} · "
                        f"{format_rupiah(row['amount'])}",
                        f"dep:view:{int(row['id'])}",
                    )
                ]
            )
    rows.append([primary(i18n.t(lang, "dep_custom"), "dep:custom")])
    rows.append([neutral(i18n.t(lang, "btn_menu"), "m:home")])
    return kb(rows)


def deposit_methods(
    lang: str,
    amount: int,
    auto_kinds: Sequence[str] = (),
    manual: bool = True,
) -> InlineKeyboardMarkup:
    """Pilih cara deposit untuk satu nominal."""

    rows = [
        [success(f"⚡ {kind.upper()}", f"dep:pay:{int(amount)}:{kind}")]
        for kind in auto_kinds
    ]
    if not auto_kinds:
        # Metode otomatis belum siap: tombol tetap ada sebagai keterangan.
        rows.append([neutral(i18n.t(lang, "dep_auto_off_btn"), "dep:autooff")])
    if manual:
        rows.append([primary(i18n.t(lang, "dep_manual_btn"), f"dep:manual:{int(amount)}")])
    else:
        rows.append([neutral(i18n.t(lang, "dep_manual_off_btn"), "dep:manualoff")])
    rows.append([neutral(i18n.t(lang, "btn_menu"), "m:home")])
    return kb(rows)


def deposit_payment(
    lang: str, deposit_id: int, cancel_label: str = "❌ Batalkan Deposit"
) -> InlineKeyboardMarkup:
    """Tombol untuk tagihan deposit otomatis yang menunggu pembayaran."""

    return kb(
        [
            [success(i18n.t(lang, "dep_auto_check"), f"dep:check:{int(deposit_id)}")],
            [danger(cancel_label, f"dep:cancel:{int(deposit_id)}")],
            [neutral(i18n.t(lang, "menu_home"), "m:home")],
        ]
    )


def deposit_request(
    lang: str, deposit_id: int, cancel_label: str = "❌ Batalkan Deposit"
) -> InlineKeyboardMarkup:
    """Tombol untuk deposit yang menunggu bukti/persetujuan."""

    return kb(
        [
            [success(i18n.t(lang, "dep_proof_btn"), f"dep:proof:{int(deposit_id)}")],
            [danger(cancel_label, f"dep:cancel:{int(deposit_id)}")],
            [neutral(i18n.t(lang, "menu_home"), "m:home")],
        ]
    )


def deposit_admin(
    deposit_id: int, pending: bool = True, auto: bool = False
) -> InlineKeyboardMarkup:
    """Tombol admin untuk menyetujui/menolak deposit dan cek gateway."""

    rows: list[list[InlineKeyboardButton]] = []
    if pending:
        rows.append([success("✅ Setujui", f"adep:ok:{int(deposit_id)}")])
        rows.append([danger("❌ Tolak", f"adep:no:{int(deposit_id)}")])
    if auto:
        rows.append([primary("🔄 Cek Gateway", f"adep:check:{int(deposit_id)}")])
    rows.append([neutral("⬅️ Deposit Masuk", "adep:list")])
    return kb(rows)


def deposit_admin_list(
    deposits_list: Sequence[Mapping[str, Any]],
) -> InlineKeyboardMarkup:
    """Daftar deposit yang menunggu persetujuan admin."""

    buttons = [
        primary(
            f"{row['code']} · {format_rupiah(row['amount'])}",
            f"adep:view:{int(row['id'])}",
        )
        for row in deposits_list
    ]
    rows = _grid(buttons, 2)
    rows.append(
        [neutral("🔄 Muat Ulang", "adep:list"), neutral("🏠 Admin", "adm:home")]
    )
    return kb(rows)


def back_admin_deposit() -> InlineKeyboardMarkup:
    return kb(
        [
            [neutral("⬅️ Deposit Masuk", "adep:list")],
            [neutral("🏠 Admin", "adm:home")],
        ]
    )


def back_menu(label: str = "🏠 Menu Utama", data: str = "m:home") -> InlineKeyboardMarkup:
    return kb([[neutral(label, data)]])


def retry(data: str = "m:home") -> InlineKeyboardMarkup:
    """Tombol untuk mengulang layar yang gagal dimuat."""

    return kb([[success("🔄 Coba Lagi", data)]])


def categories(
    categories_list: Sequence[Mapping[str, Any]],
    page: int,
    pages: int,
    lang: str = i18n.DEFAULT_LANG,
) -> InlineKeyboardMarkup:
    tick = int(time.time())
    buttons = [
        btn(
            f"📁 {row['name']} ({row['total']})",
            f"c:{row['id']}:0",
            style=rotating_style(index, tick),
        )
        for index, row in enumerate(categories_list)
    ]
    rows: list[list[InlineKeyboardButton]] = _grid(buttons, 2)
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(primary(i18n.t(lang, "btn_prev"), f"cat:{page - 1}"))
    if page < pages - 1:
        nav.append(primary(i18n.t(lang, "btn_next"), f"cat:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            primary(i18n.t(lang, "btn_search"), "m:search"),
            neutral(i18n.t(lang, "btn_menu"), "m:home"),
        ]
    )
    return kb(rows)


def services(
    services_list: Sequence[Mapping[str, Any]],
    category_id: int,
    page: int,
    pages: int,
    lang: str = i18n.DEFAULT_LANG,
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
            primary(i18n.t(lang, "btn_cat"), "m:cats"),
            neutral(i18n.t(lang, "btn_menu"), "m:home"),
        ]
    )
    return kb(rows)


def service_detail(
    service_id: int,
    category_id: int,
    page: int = 0,
    is_favorite: bool = False,
    back_cb: "str | None" = None,
    lang: str = i18n.DEFAULT_LANG,
) -> InlineKeyboardMarkup:
    """Tombol detail layanan; ``page`` = halaman kategori terakhir yang dibuka.

    ``back_cb`` mengarahkan tombol **Kembali** ke layar asal (kategori platform
    atau semua layanan platform), jadi daftar yang dibuka tetap satu platform.
    """

    if is_favorite:
        favorite = neutral(i18n.t(lang, "btn_del_fav"), f"fav:t:{service_id}")
    else:
        favorite = primary(i18n.t(lang, "btn_save_fav"), f"fav:t:{service_id}")
    return kb(
        [
            [success(i18n.t(lang, "btn_buy"), f"buy:{service_id}")],
            [favorite],
            [
                primary(
                    i18n.t(lang, "btn_back"),
                    back_cb or f"s:{category_id}:{max(0, int(page))}",
                ),
                neutral(i18n.t(lang, "btn_cat"), "m:cats"),
            ],
        ]
    )


def favorites(
    services_list: Sequence[Mapping[str, Any]], lang: str = i18n.DEFAULT_LANG
) -> InlineKeyboardMarkup:
    """Daftar favorit; satu baris per layanan."""

    rows: list[list[InlineKeyboardButton]] = []
    for row in services_list:
        price = format_price(row["sell_price"])
        label = f"⭐ {row['name']} — {price}/1K"
        rows.append([primary(label[:60], f"d:{row['id']}")])
    rows.append(
        [
            primary(i18n.t(lang, "buy"), "m:buy"),
            neutral(i18n.t(lang, "btn_menu"), "m:home"),
        ]
    )
    return kb(rows)


def cancel_draft() -> InlineKeyboardMarkup:
    return kb([[danger("❌ Tutup", "m:home")]])


def quantity_pad(quantity: int = 0) -> InlineKeyboardMarkup:
    """Tombol kurang/tambah jumlah saat pelanggan mengatur pesanan.

    Angka di tengah hanya penampil; jumlah sebenarnya selalu dihitung ulang
    dari data layanan di server.
    """

    label = f"{int(quantity):,}".replace(",", ".") if quantity else "JUMLAH"
    return kb(
        [
            [
                primary("➖", "m:qty_minus"),
                neutral(label, "m:qty_cur"),
                primary("➕", "m:qty_plus"),
            ],
            [success("✅ Lanjut", "m:qty_ok")],
            [danger("❌ Tutup", "m:home")],
        ]
    )


def info_menu(access_available: bool = False) -> InlineKeyboardMarkup:
    """Tombol menu Info Bot: buka akses, segarkan data, kembali."""

    rows: "list[list[InlineKeyboardButton]]" = []
    if access_available:
        rows.append([success("🔓 DAPATKAN AKSES", "m:access")])
    rows.append([primary("🔄 REFRESH INFORMASI", "m:info:refresh")])
    rows.append([neutral("⬅️ KEMBALI", "m:home")])
    return kb(rows)


def force_join(channels_list: Sequence[Mapping[str, Any]]) -> InlineKeyboardMarkup:
    """Tombol bergabung per channel, cek ulang, dan kembali."""

    rows: "list[list[InlineKeyboardButton]]" = []
    for item in channels_list:
        url = str(item.get("url") or "")
        if not url:
            continue
        label = f"{item.get('emoji') or '📢'} GABUNG {str(item.get('label') or 'CHANNEL').upper()}"
        rows.append([InlineKeyboardButton(_clip_button_text(label), url=url)])
    rows.append([success("🔄 CEK KEANGGOTAAN", "m:access:check")])
    rows.append([neutral("⬅️ KEMBALI", "m:info")])
    return kb(rows)


def delete_chat_confirm() -> InlineKeyboardMarkup:
    """Konfirmasi pengguna menghapus riwayat chat-nya sendiri."""

    return kb(
        [
            [danger("🗑️ Ya, Hapus Riwayat Saya", "m:delchat:yes")],
            [primary("🔄 Kembali", "m:home")],
        ]
    )


def confirm_order(
    service_id: int, lang: str = i18n.DEFAULT_LANG
) -> InlineKeyboardMarkup:
    return kb(
        [
            [success(i18n.t(lang, "btn_confirm"), f"co:{service_id}")],
            [danger(i18n.t(lang, "btn_cancel"), "m:home")],
        ]
    )


def payment_options(
    order_id: int,
    has_automatic: bool,
    has_manual: bool,
    lang: str = i18n.DEFAULT_LANG,
    saldo: int = 0,
) -> InlineKeyboardMarkup:
    """Pilihan pembayaran: saldo, otomatis (QRIS), lalu manual."""

    rows: list[list[InlineKeyboardButton]] = []
    if saldo > 0:
        rows.append(
            [
                success(
                    i18n.t(lang, "pay_saldo_btn", amount=format_price(saldo)),
                    f"paysaldo:{order_id}",
                )
            ]
        )
    if has_automatic:
        rows.append([success(i18n.t(lang, "btn_pay_auto"), f"pmo:{order_id}:a")])
    if has_manual:
        rows.append([primary(i18n.t(lang, "btn_pay_manual"), f"pmo:{order_id}:m")])
    if not rows:
        rows.append([neutral(i18n.t(lang, "contact"), "m:contact")])
    # Tombol Isi Saldo selalu tampil: pengguna bisa menambah saldo kapan saja,
    # juga saat saldo belum cukup atau metode transfer belum tersedia.
    rows.append([primary(i18n.t(lang, "dep_btn"), "m:dep")])
    rows.append(
        [
            primary(i18n.t(lang, "btn_check_order"), f"od:{order_id}"),
            neutral(i18n.t(lang, "btn_menu"), "m:home"),
        ]
    )
    return kb(rows)


def payment_channels(
    order_id: int, method_id: int, channels: "list[dict[str, str]]"
) -> InlineKeyboardMarkup:
    """Pilih kanal pembayaran gateway (QRIS lebih dulu, lalu kanal lain)."""

    rows: "list[list[InlineKeyboardButton]]" = []
    for item in channels:
        code = str(item.get("code") or "")[:32]
        name = str(item.get("name") or code)[:40]
        is_qris = "QRIS" in code.upper()
        data = f"pmc:{order_id}:{method_id}:{code}"
        rows.append(
            [success(f"📱 {name}", data) if is_qris else primary(f"💳 {name}", data)]
        )
    rows.append([primary("⬅️ Metode Pembayaran", f"pm:{order_id}")])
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

    Pembayaran otomatis dan pembayaran manual dipisah: tombol pembayaran
    otomatis tampil lebih dulu dengan gaya hijau, lalu tombol transfer/QRIS
    manual. ``callback_data`` tetap ``pm:<order>:<method>`` agar alur lama
    tidak berubah.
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


def auto_card(order_id: int, method_id: int = 0) -> InlineKeyboardMarkup:
    """Kartu pembayaran otomatis: cek pembayaran dan batalkan pembayaran."""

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


def search_results(
    results: Sequence[Mapping[str, Any]],
    page: int,
    pages: int,
    lang: str = i18n.DEFAULT_LANG,
) -> InlineKeyboardMarkup:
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
    rows.append(
        [
            primary(i18n.t(lang, "btn_search_again"), "m:search"),
            neutral(i18n.t(lang, "btn_menu"), "m:home"),
        ]
    )
    return kb(rows)


def _short_label(name: Any, limit: int = 24) -> str:
    """Rapikan label kategori: spasi di dalam kurung dibuang, teks dipotong."""

    text = " ".join(str(name or "").split())
    text = text.replace("[ ", "[").replace(" ]", "]")
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text or "Layanan"


def _platform_name(name: Any, label: str) -> str:
    """Buang awalan nama platform ("TikTok - ") agar tombol lebih rapi."""

    text = str(name or "").strip() or "Layanan"
    for prefix in (f"{label} - ", f"{label} – ", f"{label}: ", f"{label} "):
        if text.lower().startswith(prefix.lower()):
            short = text[len(prefix) :].strip()
            if short:
                return short
    return text


def platform_menu(
    categories_list: Sequence[Mapping[str, Any]],
    slug: str,
    label: str,
    lang: str = i18n.DEFAULT_LANG,
) -> InlineKeyboardMarkup:
    """Sub-kategori satu platform + akses ke seluruh layanan platform itu."""

    buttons = [
        primary(
            f"📁 {_short_label(_platform_name(row['name'], label))} ({row['total']})",
            f"pc:{slug}:{row['id']}:0",
        )
        for row in categories_list
    ]
    rows = _grid(buttons, 2)
    rows.append(
        [success(i18n.t(lang, "btn_all_services", label=label), f"pf:{slug}:0")]
    )
    rows.append(
        [
            primary(i18n.t(lang, "btn_platform"), "m:buy"),
            neutral(i18n.t(lang, "btn_menu"), "m:home"),
        ]
    )
    return kb(rows)


def platform_category(
    services_list: Sequence[Mapping[str, Any]],
    slug: str,
    label: str,
    category_id: int,
    page: int,
    pages: int,
    lang: str = i18n.DEFAULT_LANG,
) -> InlineKeyboardMarkup:
    """Layanan satu sub-kategori, hanya untuk platform yang sedang dibuka."""

    rows = [
        [
            primary(
                f"{_platform_name(row['name'], label)} — "
                f"{format_price(row['sell_price'])}/1K",
                f"d:{row['id']}",
            )
        ]
        for row in services_list
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(primary("⬅️", f"pc:{slug}:{category_id}:{page - 1}"))
    if page < pages - 1:
        nav.append(primary("➡️", f"pc:{slug}:{category_id}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            primary(f"📁 {label}", PLATFORM_HOME.get(slug, "m:cats")),
            neutral(i18n.t(lang, "btn_menu"), "m:home"),
        ]
    )
    return kb(rows)


def platform_services(
    services_list: Sequence[Mapping[str, Any]],
    page: int,
    pages: int,
    slug: str,
    label: str,
    lang: str = i18n.DEFAULT_LANG,
) -> InlineKeyboardMarkup:
    rows = [
        [
            primary(
                f"{_platform_name(row['name'], label)} — "
                f"{format_price(row['sell_price'])}/1K",
                f"d:{row['id']}",
            )
        ]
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
            neutral(i18n.t(lang, "btn_menu"), "m:home"),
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
