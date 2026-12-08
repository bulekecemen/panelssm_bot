"""Inline keyboard: pengaturan channel Telegram & kelola riwayat chat."""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from keyboards.menus import btn, kb


def _toggle(active: bool, label: str, data: str) -> InlineKeyboardButton:
    """Tombol sakelar: hijau ✅ saat aktif, merah 🚫 saat nonaktif."""

    icon = "✅" if active else "🚫"
    return btn(f"{icon} {label}", data, style="success" if active else "danger")


def channel_menu(
    has_channel: bool,
    receipts: bool,
    orders: bool,
    payments: bool,
) -> InlineKeyboardMarkup:
    rows: "list[list[InlineKeyboardButton]]" = [
        [
            btn(
                "➕ Tambah/Ubah Channel" if not has_channel else "✏️ Ubah Channel",
                "adm:ch:set",
                style="success",
            )
        ]
    ]
    if has_channel:
        rows.append([btn("🗑️ Hapus Channel", "adm:ch:del", style="danger")])
    rows.extend(
        [
            [_toggle(receipts, "Kirim Struk ke Channel", "adm:ch:t:rcpt")],
            [_toggle(orders, "Notifikasi Pesanan", "adm:ch:t:orders")],
            [_toggle(payments, "Notifikasi Pembayaran", "adm:ch:t:pay")],
            [btn("✏️ Format Caption Channel", "adm:ch:cap", style="primary")],
            [
                btn("🧪 Tes Koneksi", "adm:ch:test", style="success"),
                btn("🔐 Cek Izin Bot", "adm:ch:perm", style="primary"),
            ],
            [btn("↩️ Kembali", "adm:home", style="primary")],
        ]
    )
    return kb(rows)


def input_cancel(data: str = "adm:ch", label: str = "❌ Batalkan") -> InlineKeyboardMarkup:
    return kb([[btn(label, data, style="danger")]])


def channel_delete_confirm() -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("🗑️ Ya, Hapus Channel", "adm:ch:del_yes", style="danger")],
            [btn("↩️ Kembali", "adm:ch", style="primary")],
        ]
    )


def chat_menu(total: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("🗑️ Hapus Chat Pengguna", "adm:chat:user", style="danger")],
            [btn("🧹 Bersihkan Riwayat Chat", "adm:chat:clean", style="success")],
            [btn("🗑️ Hapus Semua Riwayat Chat", "adm:chat:all", style="danger")],
            [
                btn("↩️ Kembali", "adm:home", style="primary"),
                btn("❌ Batalkan", "adm:chat", style="danger"),
            ],
        ]
    )


def chat_clean_days() -> InlineKeyboardMarkup:
    return kb(
        [
            [
                btn("🧹 Lebih dari 7 hari", "adm:chat:clean_yes:7", style="success"),
                btn("🧹 Lebih dari 30 hari", "adm:chat:clean_yes:30", style="success"),
            ],
            [btn("🧹 Lebih dari 90 hari", "adm:chat:clean_yes:90", style="success")],
            [btn("↩️ Kembali", "adm:chat", style="primary")],
        ]
    )


def chat_clean_confirm(days: int) -> InlineKeyboardMarkup:
    return kb(
        [
            [
                btn(
                    "🧹 Ya, Bersihkan Sekarang",
                    f"adm:chat:clean_do:{days}",
                    style="success",
                )
            ],
            [btn("↩️ Kembali", "adm:chat:clean", style="primary")],
        ]
    )


def chat_user_confirm(user_id: int, label: str = "ya") -> InlineKeyboardMarkup:
    return kb(
        [
            [
                btn(
                    "Ya, Hapus Chat Pengguna",
                    f"adm:chat:user_yes:{user_id}",
                    style="danger",
                )
            ],
            [btn("↩️ Kembali", "adm:chat", style="primary")],
        ]
    )


def chat_all_confirm() -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("🗑️ Ya, Hapus SEMUA Riwayat", "adm:chat:all_yes", style="danger")],
            [btn("↩️ Kembali", "adm:chat", style="primary")],
        ]
    )
