"""Lapisan database PyroUbot (SQLite, lewat ``aiosqlite``).

Menggantikan penyimpanan MongoDB dari kode asli. Fungsi-fungsi di
``PyroUbot.core.database.*`` tetap memakai nama dan tanda tangan yang sama,
jadi semua modul PyroUbot tidak perlu diubah.
"""

import asyncio
from pathlib import Path

import aiosqlite

from PyroUbot.config import DB_PATH

_conn = None
_lock = asyncio.Lock()

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS ubot ("
    "user_id INTEGER PRIMARY KEY, api_id INTEGER, api_hash TEXT, "
    "session_string TEXT)",
    "CREATE TABLE IF NOT EXISTS prefix ("
    "user_id INTEGER PRIMARY KEY, prefixes TEXT)",
    "CREATE TABLE IF NOT EXISTS vars ("
    "user_id INTEGER NOT NULL, query TEXT NOT NULL, name TEXT NOT NULL, "
    "value TEXT, PRIMARY KEY (user_id, query, name))",
    "CREATE TABLE IF NOT EXISTS expired ("
    "user_id INTEGER PRIMARY KEY, expire_date TEXT)",
    "CREATE TABLE IF NOT EXISTS antigcast ("
    "client_id INTEGER PRIMARY KEY, user_ids TEXT)",
)


async def get_conn():
    """Buka koneksi SQLite sekali dan siapkan tabel."""

    global _conn
    if _conn is not None:
        return _conn
    async with _lock:
        if _conn is None:
            path = Path(DB_PATH).expanduser()
            path.parent.mkdir(parents=True, exist_ok=True)
            conn = await aiosqlite.connect(str(path))
            conn.row_factory = aiosqlite.Row
            await conn.execute("PRAGMA journal_mode=WAL")
            await conn.execute("PRAGMA synchronous=NORMAL")
            await conn.execute("PRAGMA busy_timeout=5000")
            for statement in SCHEMA:
                await conn.execute(statement)
            await conn.commit()
            _conn = conn
    return _conn


async def close_db() -> None:
    """Tutup koneksi SQLite (dipakai saat bot berhenti dan di uji)."""

    global _conn
    if _conn is not None:
        conn = _conn
        _conn = None
        await conn.close()


async def execute(sql: str, params=()) -> None:
    conn = await get_conn()
    async with _lock:
        cursor = await conn.execute(sql, params)
        try:
            await conn.commit()
        finally:
            await cursor.close()


async def fetchone(sql: str, params=()):
    conn = await get_conn()
    async with _lock:
        cursor = await conn.execute(sql, params)
        try:
            return await cursor.fetchone()
        finally:
            await cursor.close()


async def fetchall(sql: str, params=()):
    conn = await get_conn()
    async with _lock:
        cursor = await conn.execute(sql, params)
        try:
            return await cursor.fetchall()
        finally:
            await cursor.close()


from PyroUbot.core.database.expired import *  # noqa: E402,F401,F403
from PyroUbot.core.database.userbot import *  # noqa: E402,F401,F403
from PyroUbot.core.database.pref import *  # noqa: E402,F401,F403
from PyroUbot.core.database.variabel import *  # noqa: E402,F401,F403
from PyroUbot.core.database.antigcast import *  # noqa: E402,F401,F403
