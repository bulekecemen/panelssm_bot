"""Menu Info Bot: baris data dari database.

Setiap baris tampil satu per satu ("Label: nilai"), bukan tabel berkolom.
Telegram di sebagian HP memakai font proporsional, jadi spasi untuk
menyejajarkan kolom tidak pernah rapi. Semua nilai berasal dari database;
tidak ada angka contoh yang ditanam di kode.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Mapping

from services import forcejoin

logger = logging.getLogger(__name__)

# Cache tag owner: satu panggilan Telegram per 5 menit, bukan tiap refresh.
_OWNER_CACHE: "dict[int, tuple[float, str]]" = {}
_OWNER_CACHE_SECONDS = 300


async def owner_tag(bot: Any, db: Any, owner_id: int) -> str:
    """Tag pemilik bot: ``@username`` dari Telegram ID pemilik.

    Username diambil dari akun Telegram pemilik (bukan pengaturan statis dan
    bukan pengguna lain). Bila pemilik tidak punya username, dipakai nama
    akun. Bila Telegram gagal dihubungi, dipakai data pengguna di database.
    """

    owner_id = int(owner_id or 0)
    if not owner_id:
        return "belum diatur"

    now = time.monotonic()
    cached = _OWNER_CACHE.get(owner_id)
    if cached and now - cached[0] < _OWNER_CACHE_SECONDS:
        return cached[1]

    username = ""
    name = ""
    bot_api = getattr(bot, "get_chat", None)
    if bot_api is not None:
        try:
            chat = await bot_api(owner_id)
            username = str(getattr(chat, "username", "") or "").strip()
            name = str(
                getattr(chat, "full_name", "")
                or getattr(chat, "first_name", "")
                or ""
            ).strip()
        except Exception:  # noqa: BLE001 - jatuh ke data database
            logger.debug("Tag owner gagal diambil dari Telegram.", exc_info=True)

    if not username and not name:
        try:
            row = await db.fetchone(
                "SELECT username, full_name FROM users WHERE telegram_id = ?",
                (owner_id,),
            )
        except Exception:  # noqa: BLE001 - tampilkan ID sebagai pilihan akhir
            logger.debug("Tag owner gagal dibaca dari database.", exc_info=True)
            row = None
        username = str((row or {}).get("username") or "").strip()
        name = str((row or {}).get("full_name") or "").strip()

    value = f"@{username}" if username else (name or f"ID {owner_id}")
    _OWNER_CACHE[owner_id] = (now, value)
    return value


def member_tag(tg_user: Any) -> str:
    """Tag pengguna yang sedang membuka bot: ``@username`` atau nama depan."""

    username = str(getattr(tg_user, "username", "") or "").strip()
    if username:
        return f"@{username}"
    name = str(
        getattr(tg_user, "first_name", "")
        or getattr(tg_user, "full_name", "")
        or ""
    ).strip()
    return name or "-"


async def snapshot(
    db: Any,
    user: Mapping[str, Any],
    settings: Mapping[str, Any],
    access_label: str,
    version: str,
    commit: str = "",
    online: bool = True,
    owner: str = "-",
    member: str = "-",
) -> "list[tuple[str, str]]":
    """Baris info bot dari database. Angka kosong tampil sebagai ``0``/``-``."""

    telegram_id = int(user.get("telegram_id") or 0)
    row = await db.fetchone(
        "SELECT "
        "(SELECT COUNT(*) FROM users) AS total_users, "
        "(SELECT COUNT(*) FROM orders) + "
        "(SELECT COUNT(*) FROM nokos_orders) AS total_orders, "
        "(SELECT COUNT(*) FROM orders WHERE payment_status = 'paid') + "
        "(SELECT COUNT(*) FROM nokos_orders WHERE payment_status = 'paid') "
        "AS paid_orders, "
        "(SELECT COALESCE(SUM(total_price), 0) FROM orders "
        " WHERE payment_status = 'paid') + "
        "(SELECT COALESCE(SUM(total_price), 0) FROM nokos_orders "
        " WHERE payment_status = 'paid') AS revenue, "
        "(SELECT COUNT(*) FROM favorites WHERE telegram_id = ?) AS favorites, "
        "(SELECT COUNT(*) FROM orders WHERE user_telegram_id = ?) + "
        "(SELECT COUNT(*) FROM nokos_orders WHERE user_telegram_id = ?) "
        "AS my_orders, "
        "(SELECT COALESCE(SUM(total_price), 0) FROM orders "
        " WHERE user_telegram_id = ? AND payment_status = 'paid') + "
        "(SELECT COALESCE(SUM(total_price), 0) FROM nokos_orders "
        " WHERE user_telegram_id = ? AND payment_status = 'paid') AS my_revenue",
        (telegram_id, telegram_id, telegram_id, telegram_id, telegram_id),
    )
    total_users = int((row or {}).get("total_users") or 0)
    total_orders = int((row or {}).get("total_orders") or 0)
    paid_orders = int((row or {}).get("paid_orders") or 0)
    revenue = int((row or {}).get("revenue") or 0)
    my_orders = int((row or {}).get("my_orders") or 0)
    my_revenue = int((row or {}).get("my_revenue") or 0)

    channel_ref = next(
        (
            str(item.get("chat_id") or "")
            for item in forcejoin.channels(settings)
            if item.get("key") == "store"
        ),
        "",
    )

    from utils.helpers import format_rupiah  # impor lokal: hindari siklus

    return [
        ("Owner Tag", owner or "-"),
        ("Member Username", member or "-"),
        ("Versi", version or "-"),
        ("Commit", commit or "tidak diketahui"),
        ("Status bot", "Online" if online else "Offline"),
        ("Pesanan saya", f"{my_orders:,}".replace(",", ".")),
        ("Transaksi saya", format_rupiah(my_revenue)),  # hanya yang lunas
        ("Total pengguna", f"{total_users:,}".replace(",", ".")),
        ("Total pesanan", f"{total_orders:,}".replace(",", ".")),
        ("Pesanan lunas", f"{paid_orders:,}".replace(",", ".")),
        ("Total transaksi", format_rupiah(revenue)),  # pesanan SMM + nokos lunas
        ("Channel toko", channel_ref or "Belum diatur"),
        ("Status akses", access_label or "-"),
    ]
