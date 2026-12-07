"""Persistensi sesi pengguna (state, draft, admin_input, ...) ke database.

Tujuan: ``context.user_data`` python-telegram-bot bersifat in-memory dan hilang
saat bot restart. Modul ini menyimpan snapshot JSON ke tabel ``user_sessions``
supaya state pengguna (mis. proses pembelian yang belum selesai) bertahan.

Penyimpanan dilakukan best-effort: kegagalan DB tidak boleh menghentikan bot.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Mapping

from database import Database
from utils.helpers import utc_iso

logger = logging.getLogger(__name__)


async def load(db: Database, telegram_id: int) -> dict[str, Any]:
    """Ambil sesi pengguna dari DB; {} bila tidak ada/kosong."""
    try:
        row = await db.fetchone(
            "SELECT data FROM user_sessions WHERE telegram_id = ?",
            (int(telegram_id),),
        )
    except Exception:  # noqa: BLE001
        logger.debug("Gagal memuat sesi %s.", telegram_id, exc_info=True)
        return {}
    if not row:
        return {}
    try:
        data = json.loads(str(row.get("data") or "{}"))
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


async def save(db: Database, telegram_id: int, data: Mapping[str, Any]) -> None:
    """Simpan snapshot sesi pengguna (upsert)."""
    try:
        payload = json.dumps(dict(data or {}), default=str, ensure_ascii=False)
    except (TypeError, ValueError):
        payload = "{}"
    try:
        await db.execute(
            "INSERT INTO user_sessions(telegram_id, data, updated_at) VALUES(?, ?, ?) "
            "ON CONFLICT(telegram_id) DO UPDATE SET data = excluded.data, "
            "updated_at = excluded.updated_at",
            (int(telegram_id), payload, utc_iso()),
        )
    except Exception:  # noqa: BLE001
        logger.debug("Gagal menyimpan sesi %s.", telegram_id, exc_info=True)


async def clear(db: Database, telegram_id: int) -> None:
    try:
        await db.execute(
            "DELETE FROM user_sessions WHERE telegram_id = ?", (int(telegram_id),)
        )
    except Exception:  # noqa: BLE001
        logger.debug("Gagal menghapus sesi %s.", telegram_id, exc_info=True)