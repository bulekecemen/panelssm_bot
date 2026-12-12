"""Notifikasi stok produk katalog.

Pengguna menekan tombol 🔔 pada varian yang stoknya habis. Saat stok kembali
tersedia (dicek job berkala), semua pendaftar diberi tahu satu kali.
"""

from __future__ import annotations

import logging
from typing import Any

from services import notify
from utils import i18n
from utils.helpers import utc_iso

logger = logging.getLogger(__name__)

KIND_SKP = "skp"
BATCH = 40


async def subscribe(db, telegram_id: int, kind: str, ref_id: int) -> bool:
    """Daftarkan notifikasi. False = sudah terdaftar sebelumnya."""

    existing = await db.fetchone(
        "SELECT 1 FROM stock_alerts WHERE telegram_id = ? AND kind = ? AND ref_id = ?",
        (int(telegram_id), str(kind), int(ref_id)),
    )
    if existing:
        return False
    await db.execute(
        "INSERT INTO stock_alerts(telegram_id, kind, ref_id, created_at) "
        "VALUES (?, ?, ?, ?)",
        (int(telegram_id), str(kind), int(ref_id), utc_iso()),
    )
    return True


async def count_for(db, telegram_id: int) -> int:
    return int(
        await db.scalar(
            "SELECT COUNT(*) FROM stock_alerts WHERE telegram_id = ? AND kind = ?",
            (int(telegram_id), KIND_SKP),
            default=0,
        )
        or 0
    )


async def _lang(db, telegram_id: int) -> str:
    value = await db.scalar(
        "SELECT lang FROM users WHERE telegram_id = ?", (int(telegram_id),), default="id"
    )
    return i18n.normalize(value)


async def notify_available(db, bot) -> int:
    """Kirim notifikasi untuk varian SKP yang stoknya tersedia lagi."""

    rows = await db.fetchall(
        "SELECT a.telegram_id, a.ref_id, v.name AS variant_name, v.stock, "
        "v.product_id, p.name AS product_name "
        "FROM stock_alerts a "
        "JOIN skp_variants v ON v.id = a.ref_id "
        "JOIN skp_products p ON p.id = v.product_id "
        "WHERE a.kind = ? AND v.stock > 0 AND v.status = 'active' "
        "ORDER BY a.created_at ASC LIMIT ?",
        (KIND_SKP, BATCH),
    )
    sent = 0
    for row in rows:
        lang = await _lang(db, int(row["telegram_id"]))
        detail = f"{row['variant_name']} • stok {int(row['stock'])}"
        text = i18n.t(
            lang,
            "stock_message",
            product=str(row["product_name"] or "-"),
            detail=detail,
        )
        try:
            await notify.notify_user(bot, int(row["telegram_id"]), text)
            sent += 1
        except Exception:  # noqa: BLE001 - satu gagal, lanjut sisanya
            logger.warning("Gagal mengirim notifikasi stok.", exc_info=True)
        await db.execute(
            "DELETE FROM stock_alerts WHERE telegram_id = ? AND kind = ? AND ref_id = ?",
            (int(row["telegram_id"]), KIND_SKP, int(row["ref_id"])),
        )
    if sent:
        logger.info("%s notifikasi stok terkirim.", sent)
    return sent


async def variant_info(db, variant_id: int) -> "dict[str, Any] | None":
    return await db.fetchone(
        "SELECT v.id, v.stock, v.name, v.product_id, p.name AS product_name "
        "FROM skp_variants v JOIN skp_products p ON p.id = v.product_id "
        "WHERE v.id = ?",
        (int(variant_id),),
    )


async def is_subscribed(db, telegram_id: int, variant_id: int) -> bool:
    row = await db.fetchone(
        "SELECT 1 FROM stock_alerts WHERE telegram_id = ? AND kind = ? AND ref_id = ?",
        (int(telegram_id), KIND_SKP, int(variant_id)),
    )
    return row is not None


__all__ = [
    "KIND_SKP",
    "count_for",
    "is_subscribed",
    "notify_available",
    "subscribe",
    "variant_info",
]
