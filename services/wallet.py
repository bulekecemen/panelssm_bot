"""Saldo pengguna.

Saldo diubah HANYA oleh admin (menu Kelola Pengguna). Setiap perubahan dicatat
di tabel ``balance_logs`` supaya pengguna dan admin bisa melihat riwayatnya.
"""

from __future__ import annotations

import logging
from typing import Any

from utils.helpers import utc_iso

logger = logging.getLogger(__name__)

MAX_ADD = 100_000_000


def parse_amount(text: str) -> "int | None":
    """Baca nominal ``+50000``, ``-10000``, atau ``50000`` (tanpa titik/koma)."""

    raw = "".join(ch for ch in str(text or "") if ch.isdigit() or ch == "-")
    if not raw or raw.count("-") > 1 or (raw.startswith("-") and len(raw) == 1):
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    if value == 0 or abs(value) > MAX_ADD:
        return None
    return value


async def balance(db, telegram_id: int) -> int:
    value = await db.scalar(
        "SELECT COALESCE(balance, 0) FROM users WHERE telegram_id = ?",
        (int(telegram_id),),
        default=0,
    )
    return int(value or 0)


async def add(
    db,
    telegram_id: int,
    amount: int,
    note: str = "",
    admin_id: "int | None" = None,
) -> int:
    """Tambah (atau kurangi, bila negatif) saldo. Kembalikan saldo baru."""

    tg = int(telegram_id)
    delta = int(amount)
    async with db.transaction() as conn:
        cursor = await conn.execute(
            "SELECT COALESCE(balance, 0) FROM users WHERE telegram_id = ?", (tg,)
        )
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            raise ValueError("Pengguna tidak ditemukan.")
        current = int(row[0] or 0)
        new_value = current + delta
        if new_value < 0:
            raise ValueError("Saldo tidak cukup untuk pengurangan ini.")
        await conn.execute(
            "UPDATE users SET balance = ? WHERE telegram_id = ?", (new_value, tg)
        )
        await conn.execute(
            "INSERT INTO balance_logs(telegram_id, amount, note, admin_id, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (tg, delta, str(note or "")[:200], admin_id, utc_iso()),
        )
    return new_value


async def history(db, telegram_id: int, limit: int = 5) -> "list[dict[str, Any]]":
    rows = await db.fetchall(
        "SELECT amount, note, created_at FROM balance_logs "
        "WHERE telegram_id = ? ORDER BY id DESC LIMIT ?",
        (int(telegram_id), int(limit)),
    )
    return [dict(row) for row in rows]


def format_signed(amount: int) -> str:
    sign = "+" if int(amount) > 0 else "-"
    return f"{sign}{abs(int(amount)):,}".replace(",", ".")


__all__ = ["add", "balance", "format_signed", "history", "parse_amount"]
