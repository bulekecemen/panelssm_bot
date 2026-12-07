"""Inline keyboard untuk panel admin."""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from telegram import InlineKeyboardButton, InlineKeyboardMarkup


def btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text[:60], callback_data=data[:64])


def kb(rows: Iterable[Sequence[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([list(row) for row in rows if row])


def _grid(buttons: Sequence[InlineKeyboardButton], per_row: int = 2) -> list[list[InlineKeyboardButton]]:
    return [list(buttons[i : i + per_row]) for i in range(0, len(buttons), per_row)]


def admin_home() -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("📊 Dashboard", "adm:home"), btn("📈 Statistik", "adm:stats")],
            [btn("🧾 Daftar Pesanan", "adm:orders:all:0")],
            [btn("📱 Pesanan Nokos", "adm:nks:0")],
            [btn("💳 Verifikasi Pembayaran", "adm:pay")],
            [btn("🛍️ Kelola Layanan", "adm:svc:0:all"), btn("📂 Kelola Kategori", "adm:cats:0")],
            [btn("🏷️ Harga & Markup", "adm:price"), btn("🔌 API Provider", "adm:prov")],
            [btn("💳 Metode Pembayaran", "adm:pm"), btn("👥 Kelola Pengguna", "adm:users:0")],
            [btn("📢 Broadcast Pesan", "adm:bcast"), btn("⚙️ Pengaturan Bot", "adm:set")],
            [btn("📑 Laporan Transaksi", "adm:report:30"), btn("💾 Backup Database", "adm:backup")],
            [btn("🏠 Menu Utama", "m:home")],
        ]
    )


def back_admin(data: str = "adm:home", label: str = "⬅️ Panel Admin") -> InlineKeyboardMarkup:
    return kb([[btn(label, data)]])


def confirm_delete(back: str, confirm: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("🗑️ Ya, Hapus", confirm)],
            [btn("⬅️ Batal", back)],
        ]
    )


def stats_menu() -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("📅 Hari Ini", "adm:report:1"), btn("🗓️ 7 Hari", "adm:report:7")],
            [btn("📆 30 Hari", "adm:report:30"), btn("📊 Semua", "adm:report:0")],
            [btn("⬅️ Panel Admin", "adm:home")],
        ]
    )


def orders_filter() -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("Semua", "adm:orders:all:0"), btn("Verifikasi", "adm:orders:verify:0")],
            [btn("Diproses", "adm:orders:active:0"), btn("Selesai", "adm:orders:done:0")],
            [btn("⬅️ Panel Admin", "adm:home")],
        ]
    )


def admin_orders_list(
    rows_data: Sequence[Mapping[str, Any]], filter_key: str, page: int, pages: int
) -> InlineKeyboardMarkup:
    rows = [
        [btn(f"{row['invoice']} • {row['headline']}", f"adm:order:{row['id']}")]
        for row in rows_data
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"adm:orders:{filter_key}:{page - 1}"))
    if page < pages - 1:
        nav.append(btn("➡️", f"adm:orders:{filter_key}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("🔎 Filter", "adm:orders"), btn("⬅️ Panel", "adm:home")])
    return kb(rows)


def order_actions(order: Mapping[str, Any]) -> InlineKeyboardMarkup:
    order_id = order["id"]
    rows: list[list[InlineKeyboardButton]] = []
    if order["payment_status"] == "awaiting_verification":
        rows.append(
            [
                btn("✅ Verifikasi", f"adm:pay:ok:{order_id}"),
                btn("❌ Tolak", f"adm:pay:no:{order_id}"),
            ]
        )
    if order["payment_status"] == "paid" and order["order_status"] in (
        "queued",
        "submission_failed",
    ):
        rows.append([btn("🚀 Kirim ke Provider", f"adm:retry:{order_id}")])
    if order.get("provider_order_id"):
        rows.append([btn("🔄 Sinkron Status", f"adm:sync:{order_id}")])

    status_buttons = [
        btn("Pending", f"adm:os:{order_id}:pending"),
        btn("Processing", f"adm:os:{order_id}:processing"),
        btn("Completed", f"adm:os:{order_id}:completed"),
        btn("Partial", f"adm:os:{order_id}:partial"),
        btn("Canceled", f"adm:os:{order_id}:canceled"),
        btn("Failed", f"adm:os:{order_id}:failed"),
    ]
    rows.extend(_grid(status_buttons, 3))
    rows.append([btn("⛔ Batalkan Pesanan", f"adm:cancel:{order_id}")])
    rows.append([btn("⬅️ Daftar Pesanan", "adm:orders:all:0")])
    return kb(rows)


def payment_review(order_id: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("✅ Verifikasi", f"adm:pay:ok:{order_id}"), btn("❌ Tolak", f"adm:pay:no:{order_id}")],
            [btn("🔍 Detail Pesanan", f"adm:order:{order_id}")],
        ]
    )


def pending_payments_list(rows_data: Sequence[Mapping[str, Any]]) -> InlineKeyboardMarkup:
    rows = [
        [btn(f"{row['invoice']} • {row['total_text']}", f"adm:order:{row['id']}")]
        for row in rows_data
    ]
    if not rows:
        rows.append([btn("✅ Tidak ada antrean", "adm:home")])
    rows.append([btn("⬅️ Panel Admin", "adm:home")])
    return kb(rows)


def services_list(
    rows_data: Sequence[Mapping[str, Any]], page: int, pages: int, mode: str
) -> InlineKeyboardMarkup:
    rows = [
        [
            btn(
                f"{'🟢' if row['is_active'] else '🔴'} {row['name'][:32]}",
                f"adm:svc:d:{row['id']}",
            )
        ]
        for row in rows_data
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"adm:svc:{page - 1}:{mode}"))
    if page < pages - 1:
        nav.append(btn("➡️", f"adm:svc:{page + 1}:{mode}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            btn("🔍 Cari", "adm:svc:search"),
            btn("🔄 Sinkron API", "adm:prov"),
            btn("⬅️ Panel", "adm:home"),
        ]
    )
    return kb(rows)


def service_actions(service: Mapping[str, Any]) -> InlineKeyboardMarkup:
    service_id = service["id"]
    toggle = "🔴 Nonaktifkan" if service["is_active"] else "🟢 Aktifkan"
    return kb(
        [
            [btn(toggle, f"adm:svc:t:{service_id}")],
            [
                btn("％ Markup Persen", f"adm:svc:mp:{service_id}"),
                btn("＋ Markup Nominal", f"adm:svc:mf:{service_id}"),
            ],
            [btn("✏️ Harga Manual", f"adm:svc:man:{service_id}")],
            [btn("♻️ Reset Markup", f"adm:svc:reset:{service_id}")],
            [btn("⬅️ Daftar Layanan", "adm:svc:0:all")],
        ]
    )


def categories_list(
    rows_data: Sequence[Mapping[str, Any]], page: int, pages: int
) -> InlineKeyboardMarkup:
    rows = [
        [
            btn(
                f"{'🟢' if row['is_active'] else '🔴'} {row['name'][:40]}",
                f"adm:cats:d:{row['id']}",
            )
        ]
        for row in rows_data
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"adm:cats:{page - 1}"))
    if page < pages - 1:
        nav.append(btn("➡️", f"adm:cats:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("⬅️ Panel Admin", "adm:home")])
    return kb(rows)


def category_actions(category: Mapping[str, Any]) -> InlineKeyboardMarkup:
    category_id = category["id"]
    toggle = "🔴 Nonaktifkan" if category["is_active"] else "🟢 Aktifkan"
    return kb(
        [
            [btn(toggle, f"adm:cats:t:{category_id}")],
            [
                btn("％ Markup Persen", f"adm:cats:mp:{category_id}"),
                btn("＋ Markup Nominal", f"adm:cats:mf:{category_id}"),
            ],
            [btn("♻️ Reset Markup", f"adm:cats:reset:{category_id}")],
            [btn("⬅️ Daftar Kategori", "adm:cats:0")],
        ]
    )


def pricing_menu() -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("％ Markup Global (%)", "adm:price:percent"), btn("＋ Markup Global (Rp)", "adm:price:fixed")],
            [btn("📂 Markup per Kategori", "adm:cats:0"), btn("🛍️ Markup per Layanan", "adm:svc:0:all")],
            [btn("⬅️ Panel Admin", "adm:home")],
        ]
    )


def providers_list(
    rows_data: Sequence[Mapping[str, Any]], page: int, pages: int
) -> InlineKeyboardMarkup:
    rows = [
        [
            btn(
                f"{'🟢' if row['is_active'] else '🔴'} {row['name'][:38]}",
                f"adm:prov:d:{row['id']}",
            )
        ]
        for row in rows_data
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"adm:prov:{page - 1}"))
    if page < pages - 1:
        nav.append(btn("➡️", f"adm:prov:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            btn("🔑 Tambah API Key", "adm:prov:pick:key"),
            btn("🗝️ Tambah Secret Key", "adm:prov:pick:secret"),
        ]
    )
    rows.append([btn("➕ Tambah Provider", "adm:prov:add"), btn("⬅️ Panel", "adm:home")])
    return kb(rows)


def provider_key_picker(
    rows_data: Sequence[Mapping[str, Any]], kind: str
) -> InlineKeyboardMarkup:
    """Pilih provider sebelum mengirim API/Secret Key lewat tombol."""

    rows = [
        [
            btn(
                f"{'🟢' if row['is_active'] else '🔴'} {row['name'][:36]}",
                f"adm:prov:{kind}:{row['id']}",
            )
        ]
        for row in rows_data
    ]
    if not rows:
        rows.append([btn("➕ Tambah Provider", "adm:prov:add")])
    rows.append([btn("⬅️ Daftar Provider", "adm:prov")])
    return kb(rows)


def provider_actions(provider: Mapping[str, Any]) -> InlineKeyboardMarkup:
    provider_id = provider["id"]
    toggle = "🔴 Nonaktifkan" if provider["is_active"] else "🟢 Aktifkan"
    return kb(
        [
            [
                btn("🧪 Tes Koneksi", f"adm:prov:test:{provider_id}"),
                btn("🔄 Sinkron Layanan", f"adm:prov:sync:{provider_id}"),
            ],
            [btn("💰 Cek Saldo", f"adm:prov:bal:{provider_id}")],
            [btn("✏️ Ubah URL", f"adm:prov:url:{provider_id}")],
            [btn("🔑 Tambah/Perbarui API Key", f"adm:prov:key:{provider_id}")],
            [btn("🗝️ Tambah/Perbarui Secret Key", f"adm:prov:secret:{provider_id}")],
            [btn("🧩 Ubah Adapter/Config", f"adm:prov:cfg:{provider_id}")],
            [btn("⭐ Jadikan Default", f"adm:prov:def:{provider_id}"), btn(toggle, f"adm:prov:t:{provider_id}")],
            [btn("⬅️ Daftar Provider", "adm:prov")],
        ]
    )


def payment_methods_list(
    rows_data: Sequence[Mapping[str, Any]], page: int, pages: int
) -> InlineKeyboardMarkup:
    rows = [
        [
            btn(
                f"{'🟢' if row['is_active'] else '🔴'} {row['label'][:38]}",
                f"adm:pm:d:{row['id']}",
            )
        ]
        for row in rows_data
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"adm:pm:{page - 1}"))
    if page < pages - 1:
        nav.append(btn("➡️", f"adm:pm:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("➕ Tambah Metode", "adm:pm:add"), btn("⬅️ Panel", "adm:home")])
    return kb(rows)


def payment_method_actions(method: Mapping[str, Any]) -> InlineKeyboardMarkup:
    method_id = method["id"]
    toggle = "🔴 Nonaktifkan" if method["is_active"] else "🟢 Aktifkan"
    return kb(
        [
            [btn(toggle, f"adm:pm:t:{method_id}")],
            [btn("✏️ Ubah Label & Detail", f"adm:pm:e:{method_id}")],
            [btn("🖼️ Ganti Gambar QRIS", f"adm:pm:img:{method_id}")],
            [btn("🗑️ Hapus Metode", f"adm:pm:del:{method_id}")],
            [btn("⬅️ Daftar Metode", "adm:pm:0")],
        ]
    )


def users_list(
    rows_data: Sequence[Mapping[str, Any]], page: int, pages: int
) -> InlineKeyboardMarkup:
    rows = [
        [
            btn(
                f"{'🚫' if row['is_blocked'] else '👤'} {row['name'][:34]}",
                f"adm:user:{row['id']}",
            )
        ]
        for row in rows_data
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"adm:users:{page - 1}"))
    if page < pages - 1:
        nav.append(btn("➡️", f"adm:users:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("⬅️ Panel Admin", "adm:home")])
    return kb(rows)


def user_actions(user: Mapping[str, Any]) -> InlineKeyboardMarkup:
    user_id = user["id"]
    toggle = "✅ Buka Blokir" if user["is_blocked"] else "🚫 Blokir Pengguna"
    return kb(
        [
            [btn(toggle, f"adm:user:b:{user_id}")],
            [btn("⬅️ Daftar Pengguna", "adm:users:0")],
        ]
    )


def settings_menu() -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("🏷️ Nama Toko", "adm:set:k:bot_name"), btn("⭐ Tagline Menu", "adm:set:k:menu_tagline")],
            [btn("📝 Info Toko", "adm:set:k:store_info")],
            [btn("🖼️ Banner Menu", "adm:set:banner"), btn("♻️ Reset Banner", "adm:set:banner_reset")],
            [btn("📞 Kontak Admin", "adm:set:k:contact_admin")],
            [btn("📖 Panduan Pembelian", "adm:set:k:guide_text")],
            [btn("📱 Nokos (5SIM)", "adm:nks:set")],
            [btn("⚡ DOKU Aktif/Nonaktif", "adm:set:k:doku_enabled")],
            [btn("🆔 Client ID DOKU", "adm:set:k:doku_client_id")],
            [btn("🗝️ Secret Key DOKU", "adm:set:k:doku_secret_key")],
            [btn("🧪 Mode DOKU (Sandbox/Produksi)", "adm:set:k:doku_production")],
            [btn("✅ Tes Kredensial DOKU", "adm:set:dokutest")],
            [btn("🗑️ Hapus Kredensial DOKU", "adm:set:dokureset")],
            [
                btn("⏰ Batas Bayar", "adm:set:k:payment_timeout_minutes"),
                btn("🔄 Interval Status", "adm:set:k:status_sync_interval"),
            ],
            [btn("⬅️ Panel Admin", "adm:home")],
        ]
    )


def doku_reset_confirm() -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("🗑️ Ya, hapus Client ID & Secret Key", "adm:set:dokureset_yes")],
            [btn("⬅️ Batal", "adm:set")],
        ]
    )


def doku_credentials_empty() -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("🆔 Isi Client ID DOKU", "adm:set:k:doku_client_id")],
            [btn("🗝️ Isi Secret Key DOKU", "adm:set:k:doku_secret_key")],
            [btn("⬅️ Pengaturan", "adm:set")],
        ]
    )


# ------------------------------------------------------------------- nokos
NOKOS_FINAL_STATUSES = {
    "completed",
    "canceled",
    "expired",
    "failed",
    "payment_expired",
}


def nokos_menu(
    rows_data: Sequence[Mapping[str, Any]], page: int, pages: int
) -> InlineKeyboardMarkup:
    rows = [
        [btn(f"{row['invoice']} • {row['headline']}", f"adm:nks:d:{row['id']}")]
        for row in rows_data
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"adm:nks:{page - 1}"))
    if page < pages - 1:
        nav.append(btn("➡️", f"adm:nks:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            btn("⚙️ Pengaturan 5SIM", "adm:nks:set"),
            btn("⬅️ Panel Admin", "adm:home"),
        ]
    )
    return kb(rows)


def nokos_actions(order: Mapping[str, Any]) -> InlineKeyboardMarkup:
    order_id = order["id"]
    rows: list[list[InlineKeyboardButton]] = []
    if order["payment_status"] == "awaiting_verification":
        rows.append(
            [
                btn("✅ Verifikasi", f"adm:nks:ok:{order_id}"),
                btn("❌ Tolak", f"adm:nks:no:{order_id}"),
            ]
        )
    if order["payment_status"] == "paid" and order["order_status"] in (
        "queued",
        "submission_failed",
    ):
        rows.append([btn("🚀 Beli Nomor", f"adm:nks:retry:{order_id}")])
    if order.get("provider_order_id"):
        rows.append([btn("🔄 Cek SMS", f"adm:nks:sync:{order_id}")])
        if order["order_status"] not in NOKOS_FINAL_STATUSES:
            rows.append([btn("✅ Selesaikan", f"adm:nks:fin:{order_id}")])
    if order["order_status"] not in NOKOS_FINAL_STATUSES:
        rows.append([btn("⛔ Batalkan Pesanan", f"adm:nks:cnl:{order_id}")])
    rows.append([btn("⬅️ Daftar Nokos", "adm:nks:0")])
    return kb(rows)


def nokos_payment_review(order_id: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [
                btn("✅ Verifikasi", f"adm:nks:ok:{order_id}"),
                btn("❌ Tolak", f"adm:nks:no:{order_id}"),
            ],
            [btn("🔍 Detail Pesanan", f"adm:nks:d:{order_id}")],
        ]
    )


def nokos_settings(enabled: bool) -> InlineKeyboardMarkup:
    toggle = "⏻ Nonaktifkan Layanan" if enabled else "⏻ Aktifkan Layanan"
    return kb(
        [
            [btn("🔑 Tambah/Perbarui API Key 5SIM", "adm:nks:set:k:nokos_api_key")],
            [
                btn("💱 Ubah Kurs", "adm:nks:set:k:nokos_kurs"),
                btn("％ Ubah Markup", "adm:nks:set:k:nokos_markup"),
            ],
            [btn(toggle, "adm:nks:set:toggle")],
            [btn("🧪 Tes Koneksi 5SIM", "adm:nks:set:test")],
            [
                btn("⬅️ Pesanan Nokos", "adm:nks:0"),
                btn("⬅️ Panel Admin", "adm:home"),
            ],
        ]
    )
