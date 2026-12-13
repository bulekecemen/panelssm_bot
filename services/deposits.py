"""Deposit saldo manual.

Alur manual: pengguna membuat permintaan deposit, mentransfer ke rekening
owner, mengirim bukti, lalu admin menyetujui. Saldo HANYA bertambah saat
admin menyetujui, dan kredit dicatat di ``balance_logs`` dengan referensi
``deposit:<id>`` supaya tidak bisa masuk dua kali.

Saldo tidak pernah diubah dari sisi tampilan. Semua perubahan memakai satu
transaksi database (lihat :func:`approve`).
"""

from __future__ import annotations

import logging
import secrets
from datetime import timedelta
from typing import Any

from utils.helpers import now_utc, parse_dt, utc_iso

logger = logging.getLogger(__name__)

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
STATUS_CANCELED = "canceled"
STATUS_EXPIRED = "expired"

STATUSES = (
    STATUS_PENDING,
    STATUS_APPROVED,
    STATUS_REJECTED,
    STATUS_CANCELED,
    STATUS_EXPIRED,
)

EXPIRED_NOTE = "Kedaluwarsa otomatis"


class OpenLimitError(Exception):
    """Deposit terbuka pengguna sudah mencapai batas."""

    def __init__(self, open_count: int, max_open: int) -> None:
        super().__init__(
            f"Deposit terbuka {open_count} dari batas {max_open}."
        )
        self.open_count = int(open_count)
        self.max_open = int(max_open)

PENDING_STATUSES = {STATUS_PENDING}

MIN_AMOUNT = 1_000
MAX_AMOUNT = 100_000_000


def new_code() -> str:
    """Kode referensi deposit unik yang mudah dibaca admin."""

    stamp = utc_iso().replace("-", "").replace(":", "").replace("T", "")
    return f"DEP{stamp[:14]}{secrets.randbelow(9000) + 1000}"


def clean_amount(value: Any) -> "int | None":
    """Nominal deposit yang sah (bulat, batas wajar)."""

    try:
        amount = int(str(value).strip().replace(".", "").replace(",", ""))
    except (TypeError, ValueError):
        return None
    if amount < MIN_AMOUNT or amount > MAX_AMOUNT:
        return None
    return amount


async def create(
    db,
    telegram_id: int,
    amount: int,
    method: str = "manual",
    max_open: int = 0,
) -> "dict[str, Any]":
    """Buat permintaan deposit baru berstatus pending (saldo belum berubah).

    ``max_open`` > 0 menolak pembuatan deposit baru bila deposit pengguna yang
    masih terbuka sudah mencapai batas. Pemeriksaan dan insert berada dalam
    satu transaksi supaya batas tidak bisa ditembus dua klik cepat.
    """

    now = utc_iso()
    code = new_code()
    kind = str(method or "manual").strip().lower()[:20] or "manual"
    async with db.transaction() as conn:
        if int(max_open or 0) > 0:
            cursor = await conn.execute(
                "SELECT COUNT(*) FROM deposits WHERE telegram_id = ? AND status = ?",
                (int(telegram_id), STATUS_PENDING),
            )
            row = await cursor.fetchone()
            await cursor.close()
            open_count = int((row or [0])[0] or 0)
            if open_count >= int(max_open):
                raise OpenLimitError(open_count, int(max_open))
        cursor = await conn.execute(
            "INSERT INTO deposits(code, telegram_id, amount, method, status, "
            "created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?)",
            (code, int(telegram_id), int(amount), kind, STATUS_PENDING, now, now),
        )
        deposit_id = int(cursor.lastrowid or 0)
        await cursor.close()
        cursor = await conn.execute("SELECT * FROM deposits WHERE id = ?", (deposit_id,))
        row = await cursor.fetchone()
        await cursor.close()
    return dict(row) if row else {"id": deposit_id, "code": code, "amount": amount}


async def get(db, deposit_id: int) -> "dict[str, Any] | None":
    row = await db.fetchone("SELECT * FROM deposits WHERE id = ?", (int(deposit_id),))
    return dict(row) if row else None


async def list_user(db, telegram_id: int, limit: int = 5) -> "list[dict[str, Any]]":
    rows = await db.fetchall(
        "SELECT * FROM deposits WHERE telegram_id = ? ORDER BY id DESC LIMIT ?",
        (int(telegram_id), int(limit)),
    )
    return [dict(row) for row in rows]


async def list_pending(db, limit: int = 10) -> "list[dict[str, Any]]":
    rows = await db.fetchall(
        "SELECT * FROM deposits WHERE status = ? ORDER BY id DESC LIMIT ?",
        (STATUS_PENDING, int(limit)),
    )
    return [dict(row) for row in rows]


async def count_open(db, telegram_id: int) -> int:
    """Jumlah deposit pengguna yang masih menunggu."""

    return int(
        await db.scalar(
            "SELECT COUNT(*) FROM deposits WHERE telegram_id = ? AND status = ?",
            (int(telegram_id), STATUS_PENDING),
            default=0,
        )
    )


def is_overdue(deposit: Any, minutes: int) -> bool:
    """True bila deposit tanpa bukti sudah melewati batas waktu."""

    if int(minutes or 0) <= 0:
        return False
    created = parse_dt((deposit or {}).get("created_at"))
    if created is None:
        return False
    return now_utc() - created >= timedelta(minutes=int(minutes))


async def expire_one(db, deposit_id: int) -> bool:
    """Tandai satu deposit kedaluwarsa bila masih pending dan tanpa bukti."""

    changed = await db.execute(
        "UPDATE deposits SET status = ?, note = ?, updated_at = ? "
        "WHERE id = ? AND status = ? AND (proof_file_id IS NULL OR proof_file_id = '')",
        (STATUS_EXPIRED, EXPIRED_NOTE, utc_iso(), int(deposit_id), STATUS_PENDING),
    )
    return int(changed or 0) == 1


async def expire_stale(db, minutes: int, limit: int = 50) -> "list[dict[str, Any]]":
    """Kedaluwarsakan deposit pending tanpa bukti yang lebih tua dari batas.

    Deposit yang sudah punya bukti TIDAK disentuh karena masih menunggu
    persetujuan admin. Kembalikan baris yang baru saja kedaluwarsa.
    """

    if int(minutes or 0) <= 0:
        return []
    cutoff = utc_iso(now_utc() - timedelta(minutes=int(minutes)))
    rows = await db.fetchall(
        "SELECT * FROM deposits WHERE status = ? "
        "AND (proof_file_id IS NULL OR proof_file_id = '') "
        "AND created_at < ? ORDER BY id ASC LIMIT ?",
        (STATUS_PENDING, cutoff, int(limit)),
    )
    expired: "list[dict[str, Any]]" = []
    for row in rows:
        if await expire_one(db, int(row["id"])):
            item = dict(row)
            item["status"] = STATUS_EXPIRED
            expired.append(item)
    return expired


async def count_pending(db) -> int:
    return int(
        await db.scalar(
            "SELECT COUNT(*) FROM deposits WHERE status = ?",
            (STATUS_PENDING,),
            default=0,
        )
    )


async def set_proof(
    db,
    deposit_id: int,
    telegram_id: int,
    file_id: "str | None",
    proof_type: str = "photo",
) -> bool:
    """Simpan bukti pembayaran. Status TETAP pending, saldo belum bertambah."""

    async with db.transaction() as conn:
        cursor = await conn.execute(
            "UPDATE deposits SET proof_file_id = ?, proof_type = ?, updated_at = ? "
            "WHERE id = ? AND telegram_id = ? AND status = ?",
            (
                file_id,
                proof_type,
                utc_iso(),
                int(deposit_id),
                int(telegram_id),
                STATUS_PENDING,
            ),
        )
        changed = cursor.rowcount
        await cursor.close()
    return int(changed or 0) == 1


async def cancel(db, deposit_id: int, telegram_id: int) -> bool:
    async with db.transaction() as conn:
        cursor = await conn.execute(
            "UPDATE deposits SET status = ?, updated_at = ? "
            "WHERE id = ? AND telegram_id = ? AND status = ?",
            (STATUS_CANCELED, utc_iso(), int(deposit_id), int(telegram_id), STATUS_PENDING),
        )
        changed = cursor.rowcount
        await cursor.close()
    return int(changed or 0) == 1


async def approve(db, deposit_id: int, admin_id: "int | None" = None) -> "dict[str, Any] | None":
    """Setujui deposit dan tambah saldo TEPAT satu kali.

    Kembalikan data deposit dengan saldo baru, atau ``None`` bila deposit sudah
    pernah diproses. Penjagaan status dan kredit saldo berada dalam satu
    transaksi database.
    """

    async with db.transaction() as conn:
        cursor = await conn.execute(
            "SELECT * FROM deposits WHERE id = ?", (int(deposit_id),)
        )
        row = await cursor.fetchone()
        await cursor.close()
        if row is None or str(row["status"]) != STATUS_PENDING:
            return None

        amount = int(row["amount"] or 0)
        telegram_id = int(row["telegram_id"])
        cursor = await conn.execute(
            "SELECT COALESCE(balance, 0) FROM users WHERE telegram_id = ?",
            (telegram_id,),
        )
        user_row = await cursor.fetchone()
        await cursor.close()
        if user_row is None:
            return None

        now = utc_iso()
        new_balance = int(user_row[0] or 0) + amount
        await conn.execute(
            "UPDATE users SET balance = ? WHERE telegram_id = ?",
            (new_balance, telegram_id),
        )
        await conn.execute(
            "INSERT INTO balance_logs(telegram_id, amount, note, admin_id, created_at, ref, kind) "
            "VALUES(?, ?, ?, ?, ?, ?, 'deposit')",
            (
                telegram_id,
                amount,
                f"Deposit {row['code']} disetujui",
                admin_id,
                now,
                f"deposit:{int(deposit_id)}",
            ),
        )
        cursor = await conn.execute(
            "UPDATE deposits SET status = ?, admin_id = ?, reviewed_at = ?, updated_at = ? "
            "WHERE id = ? AND status = ?",
            (STATUS_APPROVED, admin_id, now, now, int(deposit_id), STATUS_PENDING),
        )
        changed = cursor.rowcount
        await cursor.close()
        if int(changed or 0) != 1:
            raise RuntimeError("Deposit sudah diproses admin lain.")

    result = dict(row)
    result.update(
        {"status": STATUS_APPROVED, "admin_id": admin_id, "balance": new_balance}
    )
    return result


async def reject(
    db, deposit_id: int, admin_id: "int | None" = None, reason: str = ""
) -> "dict[str, Any] | None":
    """Tolak deposit. Saldo tidak berubah."""

    async with db.transaction() as conn:
        cursor = await conn.execute(
            "SELECT * FROM deposits WHERE id = ?", (int(deposit_id),)
        )
        row = await cursor.fetchone()
        await cursor.close()
        if row is None or str(row["status"]) != STATUS_PENDING:
            return None
        now = utc_iso()
        cursor = await conn.execute(
            "UPDATE deposits SET status = ?, admin_id = ?, note = ?, reviewed_at = ?, "
            "updated_at = ? WHERE id = ? AND status = ?",
            (
                STATUS_REJECTED,
                admin_id,
                str(reason or "")[:200],
                now,
                now,
                int(deposit_id),
                STATUS_PENDING,
            ),
        )
        changed = cursor.rowcount
        await cursor.close()
        if int(changed or 0) != 1:
            raise RuntimeError("Deposit sudah diproses admin lain.")

    result = dict(row)
    result.update({"status": STATUS_REJECTED, "admin_id": admin_id, "note": reason})
    return result


__all__ = [
    "MAX_AMOUNT",
    "MIN_AMOUNT",
    "STATUSES",
    "STATUS_APPROVED",
    "STATUS_CANCELED",
    "STATUS_EXPIRED",
    "STATUS_PENDING",
    "STATUS_REJECTED",
    "EXPIRED_NOTE",
    "OpenLimitError",
    "approve",
    "cancel",
    "clean_amount",
    "count_open",
    "count_pending",
    "create",
    "expire_one",
    "expire_stale",
    "get",
    "is_overdue",
    "list_pending",
    "list_user",
    "new_code",
    "reject",
    "set_proof",
]
