"""Hak akses admin per bagian menu.

Owner (``USERBOT_OWNER_ID``) selalu punya semua hak. Admin lain memakai baris
``admin_roles``; tanpa baris, semua hak dianggap aktif supaya perilaku admin
lama tidak berubah. Owner dapat mematikan satu bagian untuk satu admin dari
menu Admin → Hak Admin.
"""

from __future__ import annotations

from typing import Any, Mapping

from config import USERBOT_OWNER_ID, is_admin, is_owner
from utils.helpers import utc_iso

# Kunci hak → label menu.
PERMS: "dict[str, str]" = {
    "orders": "Pesanan & pembayaran",
    "balance": "Saldo & deposit",
    "services": "Layanan, kategori, API SMM",
    "payments": "Payment gateway & metode",
    "users": "Kelola pengguna",
    "settings": "Pengaturan bot & channel",
    "broadcast": "Broadcast pesan",
    "logs": "Log sistem & riwayat saldo",
}
ALL_PERMS = frozenset(PERMS)


def _parse(raw: Any) -> "set[str]":
    text = str(raw or "").strip()
    if not text:
        return set(ALL_PERMS)
    return {part for part in text.split(",") if part in ALL_PERMS}


async def get_perms(db, telegram_id: int) -> "set[str]":
    "Hak yang aktif untuk satu admin."

    row = await db.fetchone(
        "SELECT perms FROM admin_roles WHERE telegram_id = ?", (int(telegram_id),)
    )
    if row is None:
        return set(ALL_PERMS)
    return _parse(row.get("perms"))


async def has(db, telegram_id: "int | None", perm: str) -> bool:
    "True bila admin boleh membuka bagian ``perm``."

    if telegram_id is None:
        return False
    if is_owner(telegram_id):
        return True
    if not is_admin(telegram_id):
        return False
    if perm not in ALL_PERMS:
        return False
    return perm in await get_perms(db, int(telegram_id))


async def has_all(db, telegram_id: "int | None") -> bool:
    """True bila admin boleh memakai semua bagian menu."""

    if telegram_id is None:
        return False
    if is_owner(telegram_id):
        return True
    if not is_admin(telegram_id):
        return False
    return ALL_PERMS <= await get_perms(db, int(telegram_id))


async def set_perm(
    db, actor_id: int, telegram_id: int, perm: str, enabled: bool
) -> "tuple[bool, str]":
    "Ubah satu hak admin. Hanya owner yang boleh memanggil ini."

    if not is_owner(actor_id):
        return False, "Hanya owner yang dapat mengubah hak admin."
    if perm not in ALL_PERMS:
        return False, "Bagian menu tidak dikenal."
    if int(telegram_id) == int(USERBOT_OWNER_ID or 0):
        return False, "Hak owner tidak dapat diubah."
    if not is_admin(telegram_id):
        return False, "Telegram ID itu bukan admin di ADMIN_IDS."
    current = await get_perms(db, int(telegram_id))
    if enabled:
        current.add(perm)
    else:
        current.discard(perm)
    now = utc_iso()
    ordered = ",".join(sorted(current))
    await db.execute(
        "INSERT INTO admin_roles(telegram_id, perms, created_at, updated_at) "
        "VALUES(?, ?, ?, ?) ON CONFLICT(telegram_id) DO UPDATE SET "
        "perms = excluded.perms, updated_at = excluded.updated_at",
        (int(telegram_id), ordered, now, now),
    )
    await db.audit(
        int(actor_id),
        "admin_perm",
        f"admin={int(telegram_id)} perm={perm} enabled={int(enabled)}",
    )
    return True, "Hak admin diperbarui."


def summary(perms: "set[str] | Mapping[str, Any]") -> str:
    "Ringkasan singkat untuk daftar admin."

    active = set(perms)
    if active >= ALL_PERMS:
        return "Semua hak"
    if not active:
        return "Tanpa hak menu"
    return f"{len(active)}/{len(ALL_PERMS)} hak"


__all__ = [
    "ALL_PERMS",
    "PERMS",
    "get_perms",
    "has",
    "has_all",
    "set_perm",
    "summary",
]
