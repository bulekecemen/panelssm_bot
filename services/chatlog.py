"""Riwayat percakapan bot yang disimpan di database.

Telegram Bot API tidak mengizinkan bot menghapus seluruh riwayat chat pribadi
pengguna. Yang bisa dikelola bot adalah:

- pesan yang dikirim bot sendiri (dihapus lewat ``bot.delete_message`` selama
  masih dalam batas waktu & hak akses Telegram), dan
- riwayat percakapan yang bot simpan sendiri di tabel ``chat_logs``.

Modul ini hanya menangani poin kedua. Data pesanan, pembayaran, dan bukti
transfer ada di tabel lain sehingga pembersihan riwayat chat tidak pernah
menyentuhnya.
"""

from __future__ import annotations

import logging
from typing import Any

from config import ADMIN_IDS
from database import Database
from utils.helpers import utc_iso

logger = logging.getLogger(__name__)

MAX_CONTENT = 400
DIRECTIONS = ("in", "out")

# Database dipakai untuk mencatat pesan keluar dari `services.notify` yang
# tidak menerima objek Database. Diisi sekali dari `main.post_init`.
_BOUND_DB: "Database | None" = None


def bind(db: Database) -> None:
    """Hubungkan database agar pesan keluar bisa ikut dicatat."""

    global _BOUND_DB
    _BOUND_DB = db


def _clip(text: Any) -> str:
    value = " ".join(str(text or "").split())
    if len(value) <= MAX_CONTENT:
        return value
    return value[: MAX_CONTENT - 1].rstrip() + "…"


async def record(
    db: Database,
    telegram_id: "int | None",
    direction: str,
    kind: str,
    content: Any = "",
    message_id: "int | None" = None,
) -> None:
    """Catat satu baris riwayat. Pesan admin tidak disimpan (bisa berisi kunci)."""

    if not telegram_id or direction not in DIRECTIONS:
        return
    try:
        if int(telegram_id) in ADMIN_IDS:
            return
    except (TypeError, ValueError):
        return
    try:
        await db.execute(
            "INSERT INTO chat_logs(telegram_id, direction, kind, content, "
            "message_id, created_at) VALUES(?, ?, ?, ?, ?, ?)",
            (
                int(telegram_id),
                direction,
                str(kind)[:20],
                _clip(content),
                int(message_id) if message_id else None,
                utc_iso(),
            ),
        )
    except Exception:  # noqa: BLE001 - pencatatan tidak boleh menghentikan bot
        logger.exception("Gagal menyimpan riwayat chat %s", telegram_id)


async def record_out(
    chat_id: "int | str | None",
    kind: str,
    content: Any,
    message_id: "int | None" = None,
) -> None:
    """Catat pesan keluar memakai database yang sudah di-bind."""

    if _BOUND_DB is None or chat_id is None:
        return
    try:
        numeric = int(chat_id)
    except (TypeError, ValueError):
        return  # channel/username bukan chat pribadi pengguna
    await record(_BOUND_DB, numeric, "out", kind, content, message_id)


# ------------------------------------------------------------------ statistik
async def stats(db: Database) -> "dict[str, Any]":
    row = await db.fetchone(
        "SELECT COUNT(*) AS total, "
        "COUNT(DISTINCT telegram_id) AS users, "
        "SUM(CASE WHEN direction = 'in' THEN 1 ELSE 0 END) AS incoming, "
        "SUM(CASE WHEN direction = 'out' THEN 1 ELSE 0 END) AS outgoing, "
        "MIN(created_at) AS oldest, MAX(created_at) AS newest "
        "FROM chat_logs"
    )
    data = dict(row or {})
    return {
        "total": int(data.get("total") or 0),
        "users": int(data.get("users") or 0),
        "incoming": int(data.get("incoming") or 0),
        "outgoing": int(data.get("outgoing") or 0),
        "oldest": data.get("oldest"),
        "newest": data.get("newest"),
    }


async def bot_message_ids(
    db: Database, telegram_id: int, limit: int = 100
) -> "list[int]":
    """ID pesan bot yang tercatat, untuk dicoba hapus lewat Bot API."""

    rows = await db.fetchall(
        "SELECT message_id FROM chat_logs WHERE telegram_id = ? "
        "AND direction = 'out' AND message_id IS NOT NULL "
        "ORDER BY id DESC LIMIT ?",
        (int(telegram_id), int(limit)),
    )
    return [int(row["message_id"]) for row in rows if row.get("message_id")]


async def count_for_user(db: Database, telegram_id: int) -> int:
    return int(
        await db.scalar(
            "SELECT COUNT(*) FROM chat_logs WHERE telegram_id = ?",
            (int(telegram_id),),
            default=0,
        )
    )


# ----------------------------------------------------------------- pembersihan
async def delete_for_user(db: Database, telegram_id: int) -> int:
    return await db.execute(
        "DELETE FROM chat_logs WHERE telegram_id = ?", (int(telegram_id),)
    )


def _cutoff(days: int) -> str:
    from datetime import timedelta

    from utils.helpers import now_utc

    return utc_iso(now_utc() - timedelta(days=max(1, int(days))))


async def count_older_than(db: Database, days: int) -> int:
    return int(
        await db.scalar(
            "SELECT COUNT(*) FROM chat_logs WHERE created_at < ?",
            (_cutoff(days),),
            default=0,
        )
    )


async def delete_older_than(db: Database, days: int) -> int:
    return await db.execute(
        "DELETE FROM chat_logs WHERE created_at < ?", (_cutoff(days),)
    )


async def delete_all(db: Database) -> int:
    return await db.execute("DELETE FROM chat_logs")


async def prune(db: Database, days: int = 30) -> int:
    """Pembersihan otomatis berkala; dipakai ``services.jobs``."""

    try:
        return await delete_older_than(db, days)
    except Exception:  # noqa: BLE001
        logger.exception("Gagal membersihkan riwayat chat lama.")
        return 0
