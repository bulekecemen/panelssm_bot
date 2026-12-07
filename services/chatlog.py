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

import asyncio
import logging
from typing import Any

from config import ADMIN_IDS
from database import Database
from utils.helpers import utc_iso

logger = logging.getLogger(__name__)

MAX_CONTENT = 400
DIRECTIONS = ("in", "out")

# Batas aman saat menghapus pesan bot di Telegram pada satu proses.
# Telegram hanya mengizinkan bot menghapus pesannya sendiri (< 48 jam).
DELETE_BATCH_SIZE = 100
MAX_DELETE_MESSAGES = 3000
DELETE_BATCH_PAUSE = 0.2
FAILED_BATCH_LABEL = "tidak bisa dihapus (>48 jam / sudah dihapus)"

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


async def delete_older_than(
    db: Database, days: int, before: "str | None" = None
) -> int:
    return await db.execute(
        "DELETE FROM chat_logs WHERE created_at < ?", (before or _cutoff(days),)
    )


async def delete_all(db: Database) -> int:
    return await db.execute("DELETE FROM chat_logs")


def _failure_label(exc: BaseException) -> str:
    """Ringkas alasan kegagalan hapus agar bisa dilaporkan ke admin."""

    name = type(exc).__name__.lower()
    text = str(exc).lower()
    if "flood" in name or "flood" in text or "retry after" in text or "too many" in text:
        return "dibatasi Telegram (flood control)"
    if (
        "forbidden" in name
        or "bot was blocked" in text
        or "not enough rights" in text
        or "chat_write_forbidden" in text
    ):
        return "bot diblokir / tidak punya hak hapus"
    if "chat not found" in text:
        return "chat tidak ditemukan"
    if "not found" in text or "message to delete" in text:
        return FAILED_BATCH_LABEL
    if "timed out" in text or "timeout" in name:
        return "timeout Telegram"
    return "galat Telegram lain"


def _message_id(item: Any) -> "int | None":
    value = getattr(item, "message_id", item)
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _empty_report() -> "dict[str, Any]":
    """Struktur laporan hapus pesan bot yang sama untuk semua aksi."""

    return {
        "users": 0,
        "found": 0,
        "attempted": 0,
        "deleted": 0,
        "failed": 0,
        "skipped": 0,
        "errors": {},
        "failed_users": [],
    }


def _note_failure(
    report: "dict[str, Any]", telegram_id: int, label: str, count: int
) -> None:
    if count <= 0:
        return
    report["failed"] += count
    report["errors"][label] = report["errors"].get(label, 0) + count
    if telegram_id not in report["failed_users"]:
        report["failed_users"].append(telegram_id)


async def _delete_user_messages(
    bot: Any,
    telegram_id: int,
    message_ids: "list[int]",
    report: "dict[str, Any]",
    limit: int,
) -> int:
    """Hapus massal pesan bot satu pengguna; kembalikan sisa anggaran."""

    budget = max(0, int(limit))
    for start in range(0, len(message_ids), DELETE_BATCH_SIZE):
        if budget <= 0:
            break
        size = min(DELETE_BATCH_SIZE, budget)
        batch = message_ids[start : start + size]
        budget -= len(batch)
        report["attempted"] += len(batch)
        try:
            rejected = await bot.delete_messages(
                chat_id=telegram_id, message_ids=batch
            )
        except Exception as exc:  # noqa: BLE001 - laporkan, jangan hentikan
            _note_failure(report, telegram_id, _failure_label(exc), len(batch))
            logger.warning(
                "Gagal hapus %s pesan bot untuk %s: %s",
                len(batch),
                telegram_id,
                exc,
            )
        else:
            rejected_ids = {
                value
                for value in (_message_id(item) for item in (rejected or []))
                if value is not None
            }
            failed = len(rejected_ids)
            report["deleted"] += max(0, len(batch) - failed)
            if failed:
                _note_failure(report, telegram_id, FAILED_BATCH_LABEL, failed)
                logger.warning(
                    "Telegram menolak hapus %s pesan bot untuk %s",
                    failed,
                    telegram_id,
                )
        if budget > 0 and start + size < len(message_ids):
            await asyncio.sleep(DELETE_BATCH_PAUSE)
    return budget


def _group_messages(rows: "list[Any]") -> "dict[int, list[int]]":
    """Kelompokkan baris ``chat_logs`` per pengguna tanpa ID ganda."""

    grouped: "dict[int, list[int]]" = {}
    for row in rows:
        try:
            telegram_id = int(row["telegram_id"])
            message_id = int(row["message_id"])
        except (KeyError, TypeError, ValueError):
            continue
        bucket = grouped.setdefault(telegram_id, [])
        if message_id not in bucket:
            bucket.append(message_id)
    return grouped


async def _delete_grouped(
    bot: Any,
    grouped: "dict[int, list[int]]",
    report: "dict[str, Any]",
    limit: int,
) -> None:
    """Hapus massal per pengguna dengan satu anggaran pesan bersama."""

    report["users"] = len(grouped)
    report["found"] = sum(len(ids) for ids in grouped.values())
    budget = max(0, int(limit))
    for telegram_id, message_ids in grouped.items():
        if budget <= 0:
            break
        budget = await _delete_user_messages(
            bot, telegram_id, message_ids, report, budget
        )
    report["skipped"] = max(0, report["found"] - report["attempted"])


def cutoff_iso(days: int) -> str:
    """Batas waktu ISO untuk pembersihan berbasis umur (dipakai panel)."""

    return _cutoff(days)


async def delete_bot_messages_for_user(
    bot: Any,
    db: Database,
    telegram_id: int,
    limit: int = MAX_DELETE_MESSAGES,
) -> "dict[str, Any]":
    """Hapus pesan bot satu pengguna lewat ``delete_messages`` massal.

    Dipakai tombol **Hapus Chat Pengguna**. Hanya membaca ``chat_logs`` milik
    pengguna tersebut; pesanan, pembayaran, bukti, dan struk tidak disentuh.
    Kegagalan Telegram dikembalikan sebagai laporan beralasan, bukan dianggap
    berhasil.
    """

    target = int(telegram_id)
    report = _empty_report()
    message_ids = list(
        dict.fromkeys(await bot_message_ids(db, target, limit=max(1, int(limit))))
    )
    report["users"] = 1 if message_ids else 0
    report["found"] = len(message_ids)
    if message_ids:
        await _delete_user_messages(bot, target, message_ids, report, limit)
    report["skipped"] = max(0, report["found"] - report["attempted"])
    return report


async def delete_bot_messages(
    bot: Any, db: Database, limit: int = MAX_DELETE_MESSAGES
) -> "dict[str, Any]":
    """Coba hapus semua pesan bot yang tercatat lewat Bot API, per pengguna.

    Hanya membaca ``chat_logs`` dan memanggil ``delete_messages``; tabel
    ``orders``, ``payments``, ``nokos_orders``, dan ``receipts`` tidak disentuh.
    Pesan yang ditolak Telegram (lebih dari 48 jam, bot diblokir, chat hilang)
    dihitung sebagai gagal beserta alasannya, bukan dianggap berhasil.
    """

    report = _empty_report()
    rows = await db.fetchall(
        "SELECT telegram_id, message_id FROM chat_logs "
        "WHERE direction = 'out' AND message_id IS NOT NULL "
        "ORDER BY id DESC"
    )
    await _delete_grouped(bot, _group_messages(rows), report, limit)
    return report


async def delete_bot_messages_older_than(
    bot: Any,
    db: Database,
    days: int,
    limit: int = MAX_DELETE_MESSAGES,
    before: "str | None" = None,
) -> "dict[str, Any]":
    """Hapus pesan bot yang lebih lama dari ``days`` hari, per pengguna.

    Dipakai **Bersihkan Riwayat Chat** (7/30/90 hari). Hanya membaca
    ``chat_logs`` dengan ``created_at < before`` (default: ``days`` hari lalu);
    pesanan, pembayaran, bukti, dan struk tidak disentuh. Kegagalan Telegram
    dilaporkan beserta alasannya, bukan dianggap berhasil.
    """

    report = _empty_report()
    rows = await db.fetchall(
        "SELECT telegram_id, message_id FROM chat_logs "
        "WHERE direction = 'out' AND message_id IS NOT NULL "
        "AND created_at < ? ORDER BY id DESC",
        (before or _cutoff(days),),
    )
    await _delete_grouped(bot, _group_messages(rows), report, limit)
    return report


async def prune(db: Database, days: int = 30) -> int:
    """Pembersihan otomatis berkala; dipakai ``services.jobs``."""

    try:
        return await delete_older_than(db, days)
    except Exception:  # noqa: BLE001
        logger.exception("Gagal membersihkan riwayat chat lama.")
        return 0
