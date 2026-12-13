"""Inline keyboard untuk menu admin.

Tombol memakai ``btn``/``kb`` dari ``keyboards.menus`` supaya batas panjang teks
(64 unit UTF-16) dan callback_data (64 byte) sama dengan keyboard pengguna.
Warna tombol mengikuti konvensi panel: hijau (success) untuk aksi utama seperti
verifikasi dan sinkron, biru (primary) untuk navigasi dan pilihan, merah
(danger) untuk tolak/hapus/nonaktifkan, dan tanpa warna untuk alat bantu
sekunder. Label memakai satu emoji fungsional, tanpa penanda warna tambahan.
``callback_data`` tidak berubah dari versi sebelumnya.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from keyboards.menus import btn, kb


def _grid(buttons: Sequence[InlineKeyboardButton], per_row: int = 2) -> list[list[InlineKeyboardButton]]:
    return [list(buttons[i : i + per_row]) for i in range(0, len(buttons), per_row)]


def admin_home(show_userbot: bool = False, userbot_active: bool = False) -> InlineKeyboardMarkup:
    """Panel admin: aksi utama hijau, navigasi biru, alat bantu tanpa warna.

    ``show_userbot`` hanya untuk owner: menampilkan tombol JADI USERBOT dengan
    status Aktif/Nonaktif.
    """

    userbot_row = []
    if show_userbot:
        if userbot_active:
            userbot_row = [btn("🤖 Userbot: Aktif", "adm:ub", style="success")]
        else:
            userbot_row = [btn("🤖 JADI USERBOT", "adm:ub", style="success")]

    return kb(
        [
            [
                btn("📊 Dashboard", "adm:home", style="primary"),
                btn("📈 Statistik", "adm:stats", style="primary"),
            ],
            [btn("💳 Verifikasi Pembayaran", "adm:pay", style="success")],
            [btn("💳 Deposit Masuk", "adep:list", style="success")],
            [
                btn("🧾 Daftar Pesanan", "adm:orders:all:0", style="primary"),
                btn("📱 Pesanan Nokos", "adm:nks:0", style="primary"),
            ],
            [
                btn("📦 Kelola Layanan", "adm:svc:0:all", style="primary"),
                btn("📂 Kelola Kategori", "adm:cats:0", style="primary"),
            ],
            [
                btn("🏷️ Harga & Markup", "adm:price", style="primary"),
                btn("🔗 API SMM", "adm:prov", style="primary"),
            ],
                        [btn("🏦 Rekening Transfer", "adm:mut", style="primary"),
                btn("👥 Kelola Pengguna", "adm:users:0", style="primary"),
            ],
            [btn("➕ Tambah Saldo User", "adm:addsaldo", style="success")],
            [btn("⚙️ Pengaturan Payment Gateway", "adm:pk", style="primary")],
            [btn("💳 Metode Pembayaran (QRIS/Bank/E-Wallet)", "adm:pm", style="primary")],
            [
                btn("📢 Broadcast Pesan", "adm:bcast", style="primary"),
                btn("⚙️ Pengaturan Bot", "adm:set", style="primary"),
            ],
            [
                btn("📺 Pengaturan Channel Telegram", "adm:ch", style="primary"),
                btn("🧾 Buat Struk Transaksi Lama", "adm:rbf", style="primary"),
            ],
            [
                btn("🧹 Kelola Chat Bot", "adm:chat"),
                btn("📉 Laporan Transaksi", "adm:report:30"),
            ],
            [
                btn("💰 Riwayat Saldo", "adm:balhist", style="primary"),
                btn("🗂️ Log Sistem", "adm:logs", style="primary"),
            ],
            [btn("👥 Hak Admin", "adm:roles", style="primary")],
            [btn("🗄️ Backup Database", "adm:backup")],
            userbot_row,
            [btn("🏠 Menu Utama", "m:home")],
        ]
    )


def back_admin(data: str = "adm:home", label: str = "⬅️ Admin") -> InlineKeyboardMarkup:
    return kb([[btn(label, data, style="primary")]])


def userbot_menu(
    active: bool, notify: bool = True, custom_owner: bool = False
) -> InlineKeyboardMarkup:
    """Layar status userbot owner."""

    rows = []
    if active:
        rows.append([btn("🔄 Cek Koneksi", "adm:ub:check", style="primary")])
        rows.append([btn("🔌 Logout / Putuskan", "adm:ub:logout", style="danger")])
    else:
        rows.append([btn("🤖 JADI USERBOT", "adm:ub:rules", style="success")])
        rows.append([btn("🔄 Cek Koneksi", "adm:ub:check", style="primary")])
    rows.append([btn("🔑 API ID & Hash", "adm:ub:api", style="primary")])
    rows.append([btn("👤 ID Owner", "adm:ub:owner", style="primary")])
    if custom_owner:
        rows.append([btn("♻️ Reset ID Owner", "adm:ub:ownerreset", style="danger")])
    if notify:
        rows.append([btn("🔔 Notifikasi: Aktif", "adm:ub:notify", style="success")])
    else:
        rows.append([btn("🔕 Notifikasi: Mati", "adm:ub:notify", style="danger")])
    rows.append([btn("⬅️ Admin", "adm:home", style="primary")])
    return kb(rows)


def userbot_rules() -> InlineKeyboardMarkup:
    """Halaman syarat & peringatan sebelum login userbot."""

    return kb(
        [
            [btn("✅ Saya Mengerti, Lanjutkan", "adm:ub:go", style="success")],
            [btn("📷 Login QR (Tanpa OTP)", "adm:ub:qr", style="primary")],
            [btn("❌ Batal", "adm:ub", style="danger")],
        ]
    )


def userbot_phone_step() -> InlineKeyboardMarkup:
    """Pilihan cara login: kode OTP atau QR."""

    return kb(
        [
            [btn("📷 Login QR (Tanpa OTP)", "adm:ub:qr", style="success")],
            [btn("❌ Batal", "adm:ub", style="danger")],
        ]
    )


def userbot_qr() -> InlineKeyboardMarkup:
    """Tombol selama login QR berjalan."""

    return kb(
        [
            [btn("🔐 Password 2FA", "adm:ub:qrpass", style="primary")],
            [btn("🔄 QR Baru", "adm:ub:qr", style="success")],
            [btn("⬅️ Userbot", "adm:ub", style="primary")],
        ]
    )


def userbot_logout(sure: bool = False) -> InlineKeyboardMarkup:
    if sure:
        return kb(
            [
                [btn("🔌 Ya, Putuskan Userbot", "adm:ub:logout:yes", style="danger")],
                [btn("⬅️ Batal", "adm:ub", style="primary")],
            ]
        )
    return kb([
        [btn("🔌 Logout / Putuskan", "adm:ub:logout", style="danger")],
        [btn("⬅️ Admin", "adm:home", style="primary")],
    ])


def receipt_backfill(count: int, confirm: bool = True) -> InlineKeyboardMarkup:
    rows = []
    if confirm and count > 0:
        rows.append(
            [btn(f"✅ Buat {min(int(count), 50)} Struk", "adm:rbf:do", style="success")]
        )
    rows.append([btn("⬅️ Admin", "adm:home", style="primary")])
    return kb(rows)


def confirm_owner(confirm: str, reset: bool = False) -> InlineKeyboardMarkup:
    """Konfirmasi sebelum ID owner disimpan."""

    label = "♻️ Ya, Reset ke .env" if reset else "✅ Ya, Simpan Owner"
    return kb(
        [
            [btn(label, confirm, style="success")],
            [btn("❌ Batal", "adm:ub", style="primary")],
        ]
    )


def confirm_delete(back: str, confirm: str) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("🗑️ Ya, Hapus", confirm, style="danger")],
            [btn("⬅️ Batal", back, style="primary")],
        ]
    )


def stats_menu() -> InlineKeyboardMarkup:
    return kb(
        [
            [
                btn("📅 Hari Ini", "adm:report:1", style="primary"),
                btn("📅 7 Hari", "adm:report:7", style="primary"),
            ],
            [
                btn("📅 30 Hari", "adm:report:30", style="primary"),
                btn("🗂️ Semua", "adm:report:0", style="primary"),
            ],
            [btn("⬅️ Admin", "adm:home", style="primary")],
        ]
    )


def orders_filter() -> InlineKeyboardMarkup:
    return kb(
        [
            [
                btn("🗂️ Semua", "adm:orders:all:0", style="primary"),
                btn("⏳ Perlu Verifikasi", "adm:orders:verify:0", style="primary"),
            ],
            [
                btn("🔄 Diproses", "adm:orders:active:0", style="primary"),
                btn("✅ Selesai", "adm:orders:done:0", style="primary"),
            ],
            [btn("⬅️ Admin", "adm:home", style="primary")],
        ]
    )


def admin_orders_list(
    rows_data: Sequence[Mapping[str, Any]], filter_key: str, page: int, pages: int
) -> InlineKeyboardMarkup:
    rows = [
        [
            btn(
                f"{row['invoice']} • {row['headline']}",
                f"adm:order:{row['id']}",
                style="primary",
            )
        ]
        for row in rows_data
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"adm:orders:{filter_key}:{page - 1}", style="primary"))
    if page < pages - 1:
        nav.append(btn("➡️", f"adm:orders:{filter_key}:{page + 1}", style="primary"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            btn("🎛️ Filter", "adm:orders", style="primary"),
            btn("⬅️ Admin", "adm:home", style="primary"),
        ]
    )
    return kb(rows)


def order_actions(
    order: Mapping[str, Any],
    has_proof: bool = False,
    paid_by_balance: bool = False,
) -> InlineKeyboardMarkup:
    order_id = order["id"]
    rows: list[list[InlineKeyboardButton]] = []
    if has_proof:
        rows.append(
            [btn("🖼️ Lihat Bukti Pembayaran", f"adm:proof:{order_id}", style="primary")]
        )
        rows.append(
            [btn("🕘 Riwayat Bukti", f"adm:pay:hist:{order_id}", style="primary")]
        )
    if order["payment_status"] == "awaiting_verification":
        rows.append(
            [
                btn("✅ Verifikasi", f"adm:pay:ok:{order_id}", style="success"),
                btn("❌ Tolak", f"adm:pay:no:{order_id}", style="danger"),
            ]
        )
    if order["payment_status"] == "paid" and order["order_status"] in (
        "queued",
        "submission_failed",
    ):
        if order["order_status"] == "submission_failed":
            rows.append(
                [
                    btn(
                        "✏️ Isi ID Pesanan",
                        f"adm:fillid:{order_id}",
                        style="primary",
                    )
                ]
            )
        rows.append(
            [btn("📤 Kirim Pesanan", f"adm:retry:{order_id}", style="success")]
        )
    if order.get("provider_order_id"):
        rows.append([btn("🔄 Sinkron Status", f"adm:sync:{order_id}", style="primary")])
    if (
        paid_by_balance
        and order["payment_status"] == "paid"
        and order["order_status"] != "completed"
    ):
        rows.append(
            [btn("💸 Kembalikan Saldo", f"adm:refund:{order_id}", style="primary")]
        )

    status_buttons = [
        btn("⏳ Pending", f"adm:os:{order_id}:pending", style="primary"),
        btn("🔄 Processing", f"adm:os:{order_id}:processing", style="primary"),
        btn("✅ Completed", f"adm:os:{order_id}:completed", style="primary"),
        btn("🟠 Partial", f"adm:os:{order_id}:partial", style="primary"),
        btn("⛔ Canceled", f"adm:os:{order_id}:canceled", style="primary"),
        btn("❌ Failed", f"adm:os:{order_id}:failed", style="primary"),
    ]
    rows.extend(_grid(status_buttons, 3))
    rows.append([btn("❌ Batalkan Pesanan", f"adm:cancel:{order_id}", style="danger")])
    rows.append([btn("⬅️ Daftar Pesanan", "adm:orders:all:0", style="primary")])
    return kb(rows)


def payment_review(order_id: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [
                btn("✅ Verifikasi", f"adm:pay:ok:{order_id}", style="success"),
                btn("❌ Tolak", f"adm:pay:no:{order_id}", style="danger"),
            ],
            [btn("🔁 Minta Kirim Ulang", f"adm:pay:rs:{order_id}", style="primary")],
            [
                btn(
                    "💵 Catat Nominal Diterima",
                    f"adm:pay:amt:{order_id}",
                    style="primary",
                )
            ],
            [btn("🖼️ Riwayat Bukti", f"adm:pay:hist:{order_id}", style="primary")],
            [btn("🔎 Detail Pesanan", f"adm:order:{order_id}", style="primary")],
        ]
    )


def pending_payments_list(rows_data: Sequence[Mapping[str, Any]]) -> InlineKeyboardMarkup:
    rows = [
        [
            btn(
                f"{row['invoice']} • {row['total_text']}",
                f"adm:order:{row['id']}",
                style="primary",
            )
        ]
        for row in rows_data
    ]
    # Satu jalan keluar saja, juga saat antrean kosong.
    rows.append([btn("⬅️ Admin", "adm:home", style="primary")])
    return kb(rows)


def services_list(
    rows_data: Sequence[Mapping[str, Any]], page: int, pages: int, mode: str
) -> InlineKeyboardMarkup:
    rows = [
        [
            btn(
                f"{'🟢' if row['is_active'] else '🔴'} {row['name'][:32]}",
                f"adm:svc:d:{row['id']}",
                style="primary",
            )
        ]
        for row in rows_data
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"adm:svc:{page - 1}:{mode}", style="primary"))
    if page < pages - 1:
        nav.append(btn("➡️", f"adm:svc:{page + 1}:{mode}", style="primary"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            btn("🔍 Cari", "adm:svc:search", style="primary"),
            btn("🔄 Sinkron API", "adm:prov", style="primary"),
            btn("⬅️ Admin", "adm:home", style="primary"),
        ]
    )
    return kb(rows)


def service_actions(service: Mapping[str, Any]) -> InlineKeyboardMarkup:
    service_id = service["id"]
    if service["is_active"]:
        toggle = btn("🚫 Nonaktifkan", f"adm:svc:t:{service_id}", style="danger")
    else:
        toggle = btn("✅ Aktifkan", f"adm:svc:t:{service_id}", style="success")
    return kb(
        [
            [toggle],
            [
                btn("📈 Markup Persen", f"adm:svc:mp:{service_id}", style="primary"),
                btn("💵 Markup Nominal", f"adm:svc:mf:{service_id}", style="primary"),
            ],
            [btn("✏️ Harga Manual", f"adm:svc:man:{service_id}", style="primary")],
            [btn("♻️ Reset Markup", f"adm:svc:reset:{service_id}", style="danger")],
            [btn("⬅️ Daftar Layanan", "adm:svc:0:all", style="primary")],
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
                style="primary",
            )
        ]
        for row in rows_data
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"adm:cats:{page - 1}", style="primary"))
    if page < pages - 1:
        nav.append(btn("➡️", f"adm:cats:{page + 1}", style="primary"))
    if nav:
        rows.append(nav)
    rows.append([btn("⬅️ Admin", "adm:home", style="primary")])
    return kb(rows)


def category_actions(category: Mapping[str, Any]) -> InlineKeyboardMarkup:
    category_id = category["id"]
    if category["is_active"]:
        toggle = btn("🚫 Nonaktifkan", f"adm:cats:t:{category_id}", style="danger")
    else:
        toggle = btn("✅ Aktifkan", f"adm:cats:t:{category_id}", style="success")
    return kb(
        [
            [toggle],
            [
                btn("📈 Markup Persen", f"adm:cats:mp:{category_id}", style="primary"),
                btn("💵 Markup Nominal", f"adm:cats:mf:{category_id}", style="primary"),
            ],
            [btn("♻️ Reset Markup", f"adm:cats:reset:{category_id}", style="danger")],
            [btn("⬅️ Daftar Kategori", "adm:cats:0", style="primary")],
        ]
    )


def pricing_menu() -> InlineKeyboardMarkup:
    return kb(
        [
            [
                btn("📈 Markup Global (%)", "adm:price:percent", style="primary"),
                btn("💵 Markup Global (Rp)", "adm:price:fixed", style="primary"),
            ],
            [
                btn("📂 Markup per Kategori", "adm:cats:0", style="primary"),
                btn("📦 Markup per Layanan", "adm:svc:0:all", style="primary"),
            ],
            [btn("⬅️ Admin", "adm:home", style="primary")],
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
                style="primary",
            )
        ]
        for row in rows_data
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"adm:prov:{page - 1}", style="primary"))
    if page < pages - 1:
        nav.append(btn("➡️", f"adm:prov:{page + 1}", style="primary"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            btn("🔑 Tambah API Key", "adm:prov:pick:key", style="primary"),
            btn("🗝️ Tambah Secret Key", "adm:prov:pick:secret", style="primary"),
        ]
    )
    rows.append(
        [
            btn("➕ Tambah API SMM", "adm:prov:add", style="success"),
            btn("⬅️ Admin", "adm:home", style="primary"),
        ]
    )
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
                style="primary",
            )
        ]
        for row in rows_data
    ]
    if not rows:
        rows.append([btn("➕ Tambah API SMM", "adm:prov:add", style="success")])
    rows.append([btn("⬅️ Daftar API SMM", "adm:prov", style="primary")])
    return kb(rows)


def provider_actions(provider: Mapping[str, Any]) -> InlineKeyboardMarkup:
    provider_id = provider["id"]
    if provider["is_active"]:
        toggle = btn("🚫 Nonaktifkan", f"adm:prov:t:{provider_id}", style="danger")
    else:
        toggle = btn("✅ Aktifkan", f"adm:prov:t:{provider_id}", style="success")
    return kb(
        [
            [
                btn("🧪 Tes Koneksi", f"adm:prov:test:{provider_id}", style="primary"),
                btn("🔄 Sinkron Layanan", f"adm:prov:sync:{provider_id}", style="success"),
            ],
            [btn("💰 Cek Saldo", f"adm:prov:bal:{provider_id}", style="primary")],
            [btn("🔗 Ubah URL", f"adm:prov:url:{provider_id}", style="primary")],
            [
                btn(
                    "Tambah/Perbarui API Key",
                    f"adm:prov:key:{provider_id}",
                    style="primary",
                )
            ],
            [
                btn(
                    "Tambah/Perbarui Secret Key",
                    f"adm:prov:secret:{provider_id}",
                    style="primary",
                )
            ],
            [btn("⚙️ Ubah Adapter/Config", f"adm:prov:cfg:{provider_id}", style="primary")],
            [
                btn("⭐ Jadikan Default", f"adm:prov:def:{provider_id}", style="success"),
                toggle,
            ],
            [btn("⬅️ Daftar API SMM", "adm:prov", style="primary")],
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
                style="primary",
            )
        ]
        for row in rows_data
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"adm:pm:{page - 1}", style="primary"))
    if page < pages - 1:
        nav.append(btn("➡️", f"adm:pm:{page + 1}", style="primary"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            btn("➕ Tambah Metode", "adm:pm:add", style="primary"),
            btn("📱 Tambah QRIS", "adm:pm:qris", style="success"),
        ]
    )
    rows.append([btn("💠 ZANNPAY", "adm:znp", style="success")])
    rows.append([btn("🛍️ TOKOSHOPP", "adm:tks", style="primary")])
    rows.append([btn("💳 SEKALIPAY", "adm:skp", style="primary")])
    rows.append([btn("⬅️ Admin", "adm:home", style="primary")])
    return kb(rows)


def payment_method_actions(method: Mapping[str, Any]) -> InlineKeyboardMarkup:
    method_id = method["id"]
    if method["is_active"]:
        toggle = btn("🚫 Nonaktifkan", f"adm:pm:t:{method_id}", style="danger")
    else:
        toggle = btn("✅ Aktifkan", f"adm:pm:t:{method_id}", style="success")
    rows: "list[list[InlineKeyboardButton]]" = [
        [toggle],
        [
            btn(
                "Ubah Label & Detail",
                f"adm:pm:e:{method_id}",
                style="primary",
            )
        ],
        [btn("📝 Ubah Instruksi", f"adm:pm:instr:{method_id}", style="primary")],
    ]
    # QRIS otomatis membuat gambar QR sendiri; unggahan manual tidak berlaku.
    if str(method.get("kind") or "") not in ("tokoshopp", "zannpay", "sekalipay"):
        rows.append(
            [btn("🖼️ Ganti Gambar QRIS", f"adm:pm:img:{method_id}", style="primary")]
        )
    rows.append([btn("🗑️ Hapus Metode", f"adm:pm:del:{method_id}", style="danger")])
    rows.append([btn("⬅️ Daftar Metode", "adm:pm:0", style="primary")])
    return kb(rows)


def gateway_menu() -> InlineKeyboardMarkup:
    """Menu Payment Gateway: ZANNPAY di urutan paling atas."""

    return kb(
        [
            [btn("💠 ZANNPAY", "adm:znp", style="success")],
            [btn("🛍️ TOKOSHOPP", "adm:tks", style="primary")],
            [btn("💳 SEKALIPAY", "adm:skp", style="success")],
            [btn("🛒 SEKALIPAY RESELLER", "adm:skpc", style="success")],
            [btn("⬅️ Pengaturan", "adm:set", style="primary")],
        ]
    )


def tokoshopp_menu(configured: bool = False) -> InlineKeyboardMarkup:
    """Pengaturan gateway TOKOSHOPP (API key & tes koneksi)."""

    rows: "list[list[InlineKeyboardButton]]" = [
        [btn("🔑 Simpan / Perbarui API Key", "adm:tks:key", style="primary")],
        [btn("🧪 Tes Koneksi API", "adm:tks:test", style="success")],
    ]
    if configured:
        rows.append(
            [btn("➕ Aktifkan Metode QRIS", "adm:tks:add", style="success")]
        )
    if not configured:
        rows.insert(
            0, [btn("📖 Cara Mendapatkan API Key", "adm:tks:cara", style="primary")]
        )
    rows.append([btn("⬅️ Payment Gateway", "adm:pk", style="primary")])
    return kb(rows)


def zannpay_menu(configured: bool = False) -> InlineKeyboardMarkup:
    """Pengaturan gateway ZANNPAY (merchant, secret key, PIN, tes)."""

    rows: "list[list[InlineKeyboardButton]]" = [
        [btn("🏷️ Simpan Merchant ID", "adm:znp:merchant", style="primary")],
        [btn("🔑 Simpan / Perbarui Secret Key", "adm:znp:secret", style="primary")],
        [btn("🔢 Simpan PIN (opsional)", "adm:znp:pin", style="primary")],
        [btn("🧪 Tes Koneksi API", "adm:znp:test", style="success")],
    ]
    if configured:
        rows.append(
            [btn("➕ Aktifkan Metode QRIS", "adm:znp:add", style="success")]
        )
    if not configured:
        rows.insert(
            0, [btn("📖 Cara Mendapatkan Kredensial", "adm:znp:cara", style="primary")]
        )
    rows.append([btn("⬅️ Payment Gateway", "adm:pk", style="primary")])
    return kb(rows)


def sekalipay_menu(configured: bool = False) -> InlineKeyboardMarkup:
    """Pengaturan gateway SekaliPay (API key, secret, tes, aktifkan)."""

    rows: "list[list[InlineKeyboardButton]]" = [
        [btn("🔑 Simpan / Perbarui API Key", "adm:skp:key", style="primary")],
        [btn("🔒 Simpan / Perbarui Secret Key", "adm:skp:secret", style="primary")],
        [btn("🔐 Webhook Secret (opsional)", "adm:skp:whsec", style="primary")],
        [btn("💳 Kode Metode (QRIS)", "adm:skp:code", style="primary")],
        [btn("🧪 Tes Koneksi API", "adm:skp:test", style="success")],
        [btn("🔗 Atur Callback & Return URL", "adm:skp:url", style="primary")],
    ]
    if configured:
        rows.append(
            [btn("➕ Aktifkan Metode Pembayaran", "adm:skp:add", style="success")]
        )
    if not configured:
        rows.insert(
            0, [btn("📖 Cara Mendapatkan Kredensial", "adm:skp:cara", style="primary")]
        )
    rows.append([btn("⬅️ Payment Gateway", "adm:pk", style="primary")])
    return kb(rows)


def users_list(
    rows_data: Sequence[Mapping[str, Any]], page: int, pages: int
) -> InlineKeyboardMarkup:
    rows = [
        [
            btn(
                f"{'🚫' if row['is_blocked'] else '👤'} {row['name'][:34]}",
                f"adm:user:{row['id']}",
                style="primary",
            )
        ]
        for row in rows_data
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"adm:users:{page - 1}", style="primary"))
    if page < pages - 1:
        nav.append(btn("➡️", f"adm:users:{page + 1}", style="primary"))
    if nav:
        rows.append(nav)
    rows.append([btn("⬅️ Admin", "adm:home", style="primary")])
    return kb(rows)


def user_actions(user: Mapping[str, Any]) -> InlineKeyboardMarkup:
    user_id = user["id"]
    if user["is_blocked"]:
        toggle = btn("✅ Buka Blokir", f"adm:user:b:{user_id}", style="success")
    else:
        toggle = btn("🚫 Blokir Pengguna", f"adm:user:b:{user_id}", style="danger")
    return kb(
        [
            [btn("💰 Tambah / Kurangi Saldo", f"adm:bal:{user_id}", style="success")],
            [toggle],
            [btn("⬅️ Daftar Pengguna", "adm:users:0", style="primary")],
        ]
    )


def roles_list(rows_data: Sequence[Mapping[str, Any]]) -> InlineKeyboardMarkup:
    """Daftar admin untuk pengaturan hak akses."""

    rows = [
        [
            btn(
                f"👤 {row['name'][:30]} — {row['summary']}",
                f"adm:roles:{row['telegram_id']}",
                style="primary",
            )
        ]
        for row in rows_data
    ]
    rows.append([btn("⬅️ Admin", "adm:home", style="primary")])
    return kb(rows)


def role_actions(
    telegram_id: int, items: Sequence["tuple[str, str, bool]"]
) -> InlineKeyboardMarkup:
    """Tombol aktif/mati untuk setiap bagian menu admin."""

    rows = [
        [
            btn(
                f"{'✅' if enabled else '⬜'} {label}",
                f"adm:roles:{telegram_id}:{key}",
                style="success" if enabled else "danger",
            )
        ]
        for key, label, enabled in items
    ]
    rows.append([btn("⬅️ Daftar Admin", "adm:roles", style="primary")])
    return kb(rows)


def balance_history_list(
    page: int, pages: int, view: str = "list"
) -> InlineKeyboardMarkup:
    """Navigasi riwayat saldo: daftar mutasi dan rekap per admin."""

    rows: list[list[InlineKeyboardButton]] = []
    if view == "rekap":
        rows.append(
            [btn("📋 Daftar Mutasi", "adm:balhist:0:list", style="primary")]
        )
    else:
        rows.append(
            [btn("📊 Rekap per Admin", "adm:balhist:0:rekap", style="primary")]
        )
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(btn("⬅️", f"adm:balhist:{page - 1}:list", style="primary"))
        if page < pages - 1:
            nav.append(btn("➡️", f"adm:balhist:{page + 1}:list", style="primary"))
        if nav:
            rows.append(nav)
    rows.append([btn("⬅️ Admin", "adm:home", style="primary")])
    return kb(rows)


def system_logs_list(page: int, pages: int) -> InlineKeyboardMarkup:
    """Navigasi Log Sistem."""

    rows: list[list[InlineKeyboardButton]] = []
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"adm:logs:{page - 1}", style="primary"))
    if page < pages - 1:
        nav.append(btn("➡️", f"adm:logs:{page + 1}", style="primary"))
    if nav:
        rows.append(nav)
    rows.append([btn("⬅️ Admin", "adm:home", style="primary")])
    return kb(rows)


def settings_menu() -> InlineKeyboardMarkup:
    return kb(
        [
            [
                btn("🏪 Nama Toko", "adm:set:k:bot_name", style="primary"),
                btn("✨ Tagline Menu", "adm:set:k:menu_tagline", style="primary"),
            ],
            [btn("ℹ️ Info Toko", "adm:set:k:store_info", style="primary")],
            [
                btn("🖼️ Banner Menu", "adm:set:banner", style="primary"),
                btn("♻️ Reset Banner", "adm:set:banner_reset", style="danger"),
            ],
            [btn("📞 Kontak Admin", "adm:set:k:contact_admin", style="primary")],
            [
                btn(
                    "🔗 Kontak Tambahan (WA/IG)",
                    "adm:set:k:contact_links",
                    style="primary",
                )
            ],
            [btn("📖 Panduan Pembelian", "adm:set:k:guide_text", style="primary")],
            [
                btn(
                    "🔒 Wajib Join (1/0)",
                    "adm:set:k:force_join_enabled",
                    style="primary",
                ),
                btn(
                    "📢 Channel Store",
                    "adm:set:k:store_channel_id",
                    style="primary",
                ),
            ],
            [
                btn(
                    "⭐ Channel Testimoni",
                    "adm:set:k:testimoni_channel_id",
                    style="primary",
                )
            ],
            [
                btn(
                    "🔗 URL Store",
                    "adm:set:k:store_channel_url",
                    style="primary",
                ),
                btn(
                    "🔗 URL Testimoni",
                    "adm:set:k:testimoni_channel_url",
                    style="primary",
                ),
            ],
            [btn("⚙️ Nokos", "adm:nks:set", style="primary")],
            [btn("⚙️ Pengaturan Payment Gateway", "adm:pk", style="primary")],
            [btn("💠 Pengaturan ZANNPAY", "adm:znp", style="primary")],
            [btn("🛍️ Pengaturan TOKOSHOPP", "adm:tks", style="primary")],
            [btn("💳 Pengaturan SEKALIPAY", "adm:skp", style="primary")],
            [btn("🏦 Rekening Transfer", "adm:mut", style="primary")],
            [
                btn(
                    "Batas Bayar (menit)",
                    "adm:set:k:payment_expire_minutes",
                    style="primary",
                ),
                btn(
                    "Interval Status",
                    "adm:set:k:status_sync_interval",
                    style="primary",
                ),
            ],
            [
                btn(
                    "⏱️ Auto Hapus Pesan",
                    "adm:set:k:notice_autodelete_seconds",
                    style="primary",
                )
            ],
            [
                btn(
                    "🌐 URL Mini App",
                    "adm:set:k:mini_app_url",
                    style="primary",
                )
            ],
            [
                btn(
                    "💳 Deposit Manual (aktif/mati)",
                    "adm:set:k:deposit_manual_enabled",
                    style="primary",
                )
            ],
            [
                btn(
                    "⚡ Deposit Otomatis (aktif/mati)",
                    "adm:set:k:deposit_auto_enabled",
                    style="primary",
                )
            ],
            [
                btn(
                    "💳 Nominal Min Deposit",
                    "adm:set:k:deposit_min",
                    style="primary",
                ),
                btn(
                    "💳 Nominal Max Deposit",
                    "adm:set:k:deposit_max",
                    style="primary",
                ),
            ],
            [
                btn(
                    "⏱️ Batas Waktu Deposit",
                    "adm:set:k:deposit_expire_minutes",
                    style="primary",
                ),
                btn(
                    "🔢 Maks Deposit Terbuka",
                    "adm:set:k:deposit_max_open",
                    style="primary",
                ),
            ],
            [
                btn(
                    "💳 Instruksi Deposit Manual",
                    "adm:set:k:deposit_instructions",
                    style="primary",
                )
            ],
            [btn("🎬 Animasi (GIF & Sticker)", "adm:set:anim", style="primary")],
            [btn("⬅️ Admin", "adm:home", style="primary")],
        ]
    )


ANIMATION_ROW_LABELS = (
    ("welcome", "Sambutan /start"),
    ("loading", "Menyiapkan menu"),
    ("catalog", "Membuka katalog"),
    ("processing", "Pesanan diproses"),
    ("verifying", "Memeriksa pembayaran"),
    ("success", "Transaksi berhasil"),
    ("failed", "Transaksi gagal"),
    ("celebration", "Confetti perayaan"),
)
ANIMATION_STICKER_EVENTS = {
    "welcome",
    "loading",
    "processing",
    "success",
    "failed",
    "celebration",
}


def animations_menu(settings: "Mapping[str, Any] | None" = None) -> InlineKeyboardMarkup:
    """Atur media GIF/sticker per event; status tampil di tombolnya."""

    data = settings or {}
    enabled = str(data.get("animations_enabled", "1")) != "0"
    rows: "list[list[InlineKeyboardButton]]" = [
        [
            btn(
                "🚫 Matikan Animasi" if enabled else "✅ Aktifkan Animasi",
                "adm:set:anim:toggle",
                style="danger" if enabled else "success",
            )
        ],
        [btn("▶️ Tes Media Sambutan", "adm:set:anim:test")],
    ]
    for event, label in ANIMATION_ROW_LABELS:
        gif_ready = bool(str(data.get(f"anim_{event}_gif") or "").strip())
        row = [
            btn(
                f"{'✅' if gif_ready else '🎞️'} {label} GIF",
                f"adm:set:anim:{event}:gif",
                style="success" if gif_ready else "primary",
            )
        ]
        if event in ANIMATION_STICKER_EVENTS:
            sticker_ready = bool(
                str(data.get(f"anim_{event}_sticker") or "").strip()
            )
            row.append(
                btn(
                    f"{'✅' if sticker_ready else '🎟️'} Sticker",
                    f"adm:set:anim:{event}:sticker",
                    style="success" if sticker_ready else "primary",
                )
            )
        rows.append(row)
    rows.append([btn("⬅️ Pengaturan", "adm:set", style="primary")])
    return kb(rows)


def bank_menu() -> InlineKeyboardMarkup:
    """Rekening tujuan transfer (diubah dari panel)."""

    return kb(
        [
            [
                btn("🏦 Nama Bank", "adm:set:k:bank_name", style="primary"),
                btn("🔢 No. Rekening", "adm:set:k:bank_account_number", style="primary"),
            ],
            [btn("👤 Nama Pemilik Rekening", "adm:set:k:bank_account_holder", style="primary")],
            [
                btn("🔻 Kode Unik Min", "adm:set:k:unique_code_min", style="primary"),
                btn("🔺 Kode Unik Max", "adm:set:k:unique_code_max", style="primary"),
            ],
            [btn("💳 Metode Pembayaran (QRIS dll)", "adm:pm", style="success")],
            [btn("⚙️ Pengaturan Bot", "adm:set", style="primary")],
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
        [
            btn(
                f"{row['invoice']} • {row['headline']}",
                f"adm:nks:d:{row['id']}",
                style="primary",
            )
        ]
        for row in rows_data
    ]
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(btn("⬅️", f"adm:nks:{page - 1}", style="primary"))
    if page < pages - 1:
        nav.append(btn("➡️", f"adm:nks:{page + 1}", style="primary"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            btn("⚙️ Pengaturan Nokos", "adm:nks:set", style="primary"),
            btn("⬅️ Admin", "adm:home", style="primary"),
        ]
    )
    return kb(rows)


def nokos_actions(order: Mapping[str, Any]) -> InlineKeyboardMarkup:
    order_id = order["id"]
    rows: list[list[InlineKeyboardButton]] = []
    if order["payment_status"] == "awaiting_verification":
        rows.append(
            [
                btn("✅ Verifikasi", f"adm:nks:ok:{order_id}", style="success"),
                btn("❌ Tolak", f"adm:nks:no:{order_id}", style="danger"),
            ]
        )
    if order.get("proof_file_id"):
        rows.append(
            [btn("🕘 Riwayat Bukti", f"adm:nks:hist:{order_id}", style="primary")]
        )
    if order["payment_status"] == "paid" and order["order_status"] in (
        "queued",
        "submission_failed",
    ):
        if order["order_status"] == "submission_failed":
            rows.append(
                [btn("✏️ Isi ID Pesanan", f"adm:nks:fillid:{order_id}", style="primary")]
            )
        rows.append(
            [btn("📱 Beli Nomor", f"adm:nks:retry:{order_id}", style="success")]
        )
    if order.get("provider_order_id"):
        rows.append([btn("🔄 Cek SMS", f"adm:nks:sync:{order_id}", style="primary")])
        if order["order_status"] not in NOKOS_FINAL_STATUSES:
            rows.append(
                [btn("✅ Selesaikan", f"adm:nks:fin:{order_id}", style="success")]
            )
    if order["order_status"] not in NOKOS_FINAL_STATUSES:
        rows.append(
            [btn("❌ Batalkan Pesanan", f"adm:nks:cnl:{order_id}", style="danger")]
        )
    rows.append([btn("⬅️ Daftar Nokos", "adm:nks:0", style="primary")])
    return kb(rows)


def nokos_payment_review(order_id: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [
                btn("✅ Verifikasi", f"adm:nks:ok:{order_id}", style="success"),
                btn("❌ Tolak", f"adm:nks:no:{order_id}", style="danger"),
            ],
            [btn("🔁 Minta Kirim Ulang", f"adm:nks:rs:{order_id}", style="primary")],
            [btn("🖼️ Riwayat Bukti", f"adm:nks:hist:{order_id}", style="primary")],
            [btn("🔎 Detail Pesanan", f"adm:nks:d:{order_id}", style="primary")],
        ]
    )


def nokos_settings(enabled: bool) -> InlineKeyboardMarkup:
    if enabled:
        toggle = btn("🚫 Nonaktifkan Layanan", "adm:nks:set:toggle", style="danger")
    else:
        toggle = btn("✅ Aktifkan Layanan", "adm:nks:set:toggle", style="success")
    return kb(
        [
            [
                btn(
                    "Tambah/Perbarui API Key",
                    "adm:nks:set:k:nokos_api_key",
                    style="primary",
                )
            ],
            [
                btn("💱 Ubah Kurs", "adm:nks:set:k:nokos_kurs", style="primary"),
                btn("📈 Ubah Markup", "adm:nks:set:k:nokos_markup", style="primary"),
            ],
            [toggle],
            [btn("🧪 Tes Koneksi", "adm:nks:set:test", style="success")],
            [
                btn("⬅️ Pesanan Nokos", "adm:nks:0", style="primary"),
                btn("⬅️ Admin", "adm:home", style="primary"),
            ],
        ]
    )
