"""Riwayat perubahan status pesanan (SMM & nokos).

Setiap transisi status penting dicatat di tabel ``order_status_history`` agar
panel admin dapat menelusuri siapa yang mengubah status dan kapan. Pencatatan
dilakukan di dalam transaksi yang sama dengan perubahan statusnya sehingga
riwayat tidak pernah berbeda dengan data pesanan.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping

import aiosqlite

from database import Database
from utils.helpers import utc_iso

logger = logging.getLogger(__name__)


async def record(
    conn: aiosqlite.Connection,
    kind: str,
    order: Mapping[str, Any],
    new_payment: str,
    new_order: str,
    actor_id: "int | None" = None,
    note: str = "",
) -> None:
    """Simpan satu baris riwayat status di dalam transaksi aktif."""

    try:
        await conn.execute(
            """
            INSERT INTO order_status_history(
                order_kind, order_id, invoice, old_payment, new_payment,
                old_order, new_order, actor_id, note, created_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(kind),
                int(order["id"]),
                str(order.get("invoice") or ""),
                str(order.get("payment_status") or ""),
                str(new_payment or ""),
                str(order.get("order_status") or ""),
                str(new_order or ""),
                actor_id,
                str(note or "")[:400],
                utc_iso(),
            ),
        )
    except Exception:  # noqa: BLE001 - riwayat tidak boleh membatalkan transaksi
        logger.exception("Gagal mencatat riwayat status %s #%s", kind, order.get("id"))


async def recent(
    db: Database, kind: str, order_id: int, limit: int = 8
) -> "list[dict[str, Any]]":
    """Riwayat status terbaru untuk satu pesanan (terlama lebih dulu)."""

    rows = await db.fetchall(
        "SELECT * FROM order_status_history WHERE order_kind = ? AND order_id = ? "
        "ORDER BY id DESC LIMIT ?",
        (str(kind), int(order_id), int(limit)),
    )
    return list(reversed(rows))


async def proofs(db: Database, kind: str, order_id: int) -> "list[dict[str, Any]]":
    """Seluruh bukti pembayaran yang pernah dikirim untuk satu pesanan."""

    table = "nokos_payments" if str(kind) == "nokos" else "payments"
    return await db.fetchall(
        f"SELECT * FROM {table} WHERE order_id = ? ORDER BY id ASC",
        (int(order_id),),
    )
