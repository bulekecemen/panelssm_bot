"""Pembayaran QRIS otomatis lewat gateway TOKOSHOPP.

Alur:

1. Pembeli memilih metode ber-``kind = 'tokoshopp'``. Bot membuat QRIS lewat
   ``POST /api/payment/create`` dan menyimpan barisnya di ``tokoshopp_orders``.
2. Job ``tokoshopp_sync`` memeriksa ``POST /api/payment/status`` tiap 20 detik.
3. Saat status menjadi ``paid``, pesanan diverifikasi otomatis seperti
   pembayaran yang disetujui admin.

Klien TOKOSHOPP bersifat sinkron, jadi semua panggilan HTTP dijalankan di
thread terpisah lewat ``asyncio.to_thread`` agar event loop bot tidak macet.
API key tidak pernah dicetak ke log atau pesan Telegram.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from pathlib import Path
from typing import Any, Mapping

from config import RECEIPT_DIR
from database import Database
from services import tokoshopp_pay as settings_service
from tokoshopp import TokoshoppClient, TokoshoppError
from tokoshopp.qris import qris_png_bytes
from utils.helpers import esc, fmt_deadline, format_rupiah, now_utc, parse_dt, utc_iso

logger = logging.getLogger(__name__)

LABEL = "Pembayaran Otomatis (TOKOSHOPP)"
MIN_AMOUNT = 1_000
# QRIS TOKOSHOPP berlaku 5 menit; dipakai bila API tidak mengirim batas waktu.
DEFAULT_TTL_SECONDS = 300
# Status pesanan yang masih boleh dilunasi otomatis.
PAYABLE_STATUSES = ("pending_payment", "rejected", "resend_requested")
CLOSED_STATUSES = ("expired", "cancelled", "canceled", "cancel", "failed")
STATUS_LABELS = {
    "pending": "Menunggu pembayaran",
    "paid": "Lunas",
    "expired": "Kedaluwarsa",
    "cancelled": "Dibatalkan",
    "canceled": "Dibatalkan",
    "failed": "Gagal",
}


def is_ready(settings: Mapping[str, Any]) -> bool:
    """True bila API key TOKOSHOPP sudah diisi admin."""

    return settings_service.is_configured(settings)


def status_label(status: Any) -> str:
    """Label status yang aman ditampilkan ke pembeli."""

    key = str(status or "pending").lower()
    return STATUS_LABELS.get(key, "Menunggu pembayaran")


def _client(settings: Mapping[str, Any]) -> TokoshoppClient:
    return TokoshoppClient(
        settings_service.api_key(settings),
        base_url=settings_service.base_url(settings),
        timeout=30.0,
    )


async def _run(
    settings: Mapping[str, Any], method: str, *args: Any, **kwargs: Any
) -> Any:
    """Jalankan satu panggilan klien TOKOSHOPP di thread terpisah."""

    def call() -> Any:
        with _client(settings) as client:
            return getattr(client, method)(*args, **kwargs)

    return await asyncio.to_thread(call)


# --------------------------------------------------------------- QRIS image
def _qr_file(invoice: object, raw: str) -> "Path | None":
    """Simpan ``qr_image`` apa adanya sebagai PNG; jangan diubah."""

    try:
        data = qris_png_bytes(raw)
    except ValueError as exc:
        logger.warning("Gambar QRIS TOKOSHOPP %s rusak: %s", invoice, exc)
        return None
    folder = Path(RECEIPT_DIR) / "qris"
    folder.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch for ch in str(invoice) if ch.isalnum() or ch in "-_")
    path = folder / f"tks-{safe or 'qris'}.png"
    path.write_bytes(data)
    return path


def qr_image(invoice: object, transaction: object) -> "Path | None":
    """Path PNG dari baris transaksi (kolom ``qr_image``) atau data base64."""

    raw = transaction.get("qr_image") if isinstance(transaction, Mapping) else transaction
    text = str(raw or "").strip()
    if not text:
        return None
    return _qr_file(invoice, text)


# ------------------------------------------------------------------- order
_LOCKS: "dict[tuple[str, int], asyncio.Lock]" = {}


def _order_lock(order_kind: str, order_id: int) -> asyncio.Lock:
    key = (str(order_kind), int(order_id))
    lock = _LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _LOCKS[key] = lock
    return lock


def _order_table(order_kind: str) -> str:
    return "nokos_orders" if order_kind == "nokos" else "orders"


def _sanitize_order_id(value: str) -> str:
    """TOKOSHOPP hanya menerima A-Z a-z 0-9 . _ - (maks 64 karakter)."""

    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")
    text = "".join(ch if ch in allowed else "-" for ch in str(value or ""))
    return text.strip("-")[:64] or f"INV-{int(time.time())}"


async def _gateway_order_id(db: Database, invoice: object) -> str:
    """``order_id`` gateway yang belum pernah dipakai transaksi lain."""

    base = _sanitize_order_id(f"{invoice}-{int(time.time())}")
    candidate = base
    suffix = 1
    while (
        await db.fetchone(
            "SELECT 1 AS ada FROM tokoshopp_orders WHERE gateway_order_id = ? LIMIT 1",
            (candidate,),
        )
        is not None
    ):
        suffix += 1
        tail = f"-{suffix}"
        candidate = base[: 64 - len(tail)] + tail
    return candidate


def deadline_passed(
    order: Mapping[str, Any],
    transaction: "Mapping[str, Any] | None" = None,
) -> bool:
    """True bila batas waktu pesanan (atau QRIS) sudah lewat."""

    deadline = parse_dt(order.get("payment_deadline"))
    if transaction is not None:
        stamp = parse_dt(transaction.get("expires_at"))
        if stamp is not None and (deadline is None or stamp < deadline):
            deadline = stamp
    return deadline is not None and deadline <= now_utc()


async def _close_stale(db: Database, settings: Mapping[str, Any], row: Mapping[str, Any]) -> None:
    """Tutup transaksi lama agar tidak ada dua QRIS aktif (best effort)."""

    transaction_id = str(row.get("transaction_id") or "").strip()
    if transaction_id:
        try:
            await _run(settings, "cancel_payment", transaction_id=transaction_id)
        except TokoshoppError as exc:
            logger.info("TOKOSHOPP tidak menutup QRIS lama %s: %s", transaction_id, exc)
        except Exception:  # noqa: BLE001 - penutupan lama tidak boleh menghalangi
            logger.info("Gagal menutup QRIS lama %s.", transaction_id, exc_info=True)
    await db.execute(
        "UPDATE tokoshopp_orders SET status = 'expired', gateway_status = 'expired', "
        "updated_at = ? WHERE id = ? AND status = 'pending'",
        (utc_iso(), int(row["id"])),
    )


async def ensure_transaction(
    db: Database,
    order_kind: str,
    order: Mapping[str, Any],
    settings: Mapping[str, Any],
    method: Mapping[str, Any],
) -> "dict[str, Any]":
    """Ambil QRIS aktif untuk pesanan; buat baru bila belum ada/lewat waktu."""

    lock = _order_lock(order_kind, int(order.get("id") or 0))
    async with lock:
        return await _ensure_transaction(db, order_kind, order, settings, method)


async def _ensure_transaction(
    db: Database,
    order_kind: str,
    order: Mapping[str, Any],
    settings: Mapping[str, Any],
    method: Mapping[str, Any],
) -> "dict[str, Any]":
    if not is_ready(settings):
        raise TokoshoppError(
            "API key TOKOSHOPP belum diisi admin. Pilih metode lain atau hubungi admin."
        )
    order_id = int(order["id"])
    deadline = parse_dt(order.get("payment_deadline"))
    if deadline is not None and deadline <= now_utc():
        raise TokoshoppError(
            "Batas waktu pembayaran sudah lewat. Silakan buat pesanan baru."
        )
    amount = int(order.get("total_price") or 0)
    if amount <= 0:
        raise TokoshoppError("Total pesanan tidak valid.")
    if amount < MIN_AMOUNT:
        raise TokoshoppError(
            f"Nominal minimum QRIS TOKOSHOPP adalah {format_rupiah(MIN_AMOUNT)}."
        )

    existing = await db.fetchone(
        "SELECT * FROM tokoshopp_orders WHERE order_kind = ? AND order_id = ? "
        "AND status = 'pending'",
        (order_kind, order_id),
    )
    if existing is not None and not deadline_passed(order, existing):
        return dict(existing)
    if existing is not None:
        await _close_stale(db, settings, existing)

    gateway_order_id = await _gateway_order_id(db, order.get("invoice"))
    try:
        transaction = await _run(settings, "create_payment", gateway_order_id, amount)
    except TokoshoppError as exc:
        logger.warning("TOKOSHOPP gagal membuat QRIS %s: %s", order.get("invoice"), exc)
        raise TokoshoppError(f"Pembayaran otomatis gagal dibuat: {exc}") from exc

    transaction_id = str(getattr(transaction, "transaction_id", "") or "").strip()
    if not transaction_id:
        raise TokoshoppError("TOKOSHOPP tidak mengembalikan ID transaksi.")
    if not str(getattr(transaction, "qr_image", "") or "").strip():
        # Tanpa gambar QR, transaksi tidak bisa dibayar. Tutup agar tidak
        # menahan slot QRIS pending di akun merchant.
        try:
            await _run(settings, "cancel_payment", transaction_id=transaction_id)
        except Exception:  # noqa: BLE001
            logger.info("Gagal membatalkan QRIS tanpa gambar %s.", transaction_id)
        raise TokoshoppError("TOKOSHOPP tidak mengirim gambar QRIS. Coba lagi.")

    now = utc_iso()
    parsed_expiry = parse_dt(getattr(transaction, "expires_at", ""))
    if parsed_expiry is None:
        parsed_expiry = now_utc() + timedelta(seconds=DEFAULT_TTL_SECONDS)
    if deadline is not None and deadline < parsed_expiry:
        parsed_expiry = deadline
    expires_at = utc_iso(parsed_expiry)

    pay_amount = int(
        getattr(transaction, "total", 0)
        or getattr(transaction, "nominal", 0)
        or amount
    )
    await db.execute(
        """
        INSERT INTO tokoshopp_orders(
            order_kind, order_id, transaction_id, gateway_order_id, base_amount,
            pay_amount, qr_image, status, gateway_status, method_id, method_label,
            expires_at, created_at, updated_at
        ) VALUES(?, ?, ?, ?, ?, ?, ?, 'pending', 'pending', ?, ?, ?, ?, ?)
        ON CONFLICT(order_kind, order_id) DO UPDATE SET
            transaction_id  = excluded.transaction_id,
            gateway_order_id = excluded.gateway_order_id,
            base_amount     = excluded.base_amount,
            pay_amount      = excluded.pay_amount,
            qr_image        = excluded.qr_image,
            status          = 'pending',
            gateway_status  = 'pending',
            method_id       = excluded.method_id,
            method_label    = excluded.method_label,
            expires_at      = excluded.expires_at,
            paid_at         = NULL,
            created_at      = excluded.created_at,
            updated_at      = excluded.updated_at
        """,
        (
            order_kind,
            order_id,
            transaction_id,
            gateway_order_id,
            amount,
            pay_amount,
            str(getattr(transaction, "qr_image", "") or "").strip(),
            int(method.get("id") or 0) or None,
            str(method.get("label") or LABEL)[:120],
            expires_at,
            now,
            now,
        ),
    )
    row = await db.fetchone(
        "SELECT * FROM tokoshopp_orders WHERE order_kind = ? AND order_id = ?",
        (order_kind, order_id),
    )
    if row is None:  # pragma: no cover - proteksi tambahan
        raise TokoshoppError("Transaksi QRIS gagal disimpan.")
    return dict(row)


# --------------------------------------------------------------- settlement
async def settle_paid(
    bot,
    db: Database,
    row: Mapping[str, Any],
    status: "Mapping[str, Any] | None" = None,
) -> bool:
    """Tandai transaksi lunas lalu verifikasi pesanannya otomatis."""

    from services import nokos as nokos_service
    from services import notify, orders as order_service

    now = utc_iso()
    order_kind = str(row.get("order_kind") or "smm")
    order_id = int(row.get("order_id") or 0)
    table = _order_table(order_kind)
    pay_amount = int((status or {}).get("amount") or row.get("pay_amount") or 0)
    method_label = str(row.get("method_label") or LABEL)
    method_id = int(row.get("method_id") or 0) or None

    late_order: "dict[str, Any] | None" = None
    order: "dict[str, Any] | None" = None
    async with db.transaction() as conn:
        cursor = await conn.execute(
            "UPDATE tokoshopp_orders SET status = 'paid', gateway_status = 'paid', "
            "pay_amount = ?, paid_at = ?, updated_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (pay_amount, now, now, int(row["id"])),
        )
        claimed = cursor.rowcount == 1
        await cursor.close()
        if not claimed:
            return False

        cursor = await conn.execute(f"SELECT * FROM {table} WHERE id = ?", (order_id,))
        found = await cursor.fetchone()
        await cursor.close()
        if found is None:
            return False
        order = dict(found)

        if order["payment_status"] == "paid":
            return False
        if order["payment_status"] in ("expired", "canceled"):
            logger.warning(
                "Pembayaran TOKOSHOPP masuk setelah pesanan %s ditutup.",
                order["invoice"],
            )
            await conn.execute(
                "INSERT INTO audit_log(actor_id, action, detail, created_at) "
                "VALUES(?, ?, ?, ?)",
                (
                    0,
                    "tokoshopp_paid_late",
                    f"{order['invoice']} amount={pay_amount} "
                    f"status={order['payment_status']}",
                    now,
                ),
            )
            late_order = order
        elif order["payment_status"] != "awaiting_verification":
            cursor = await conn.execute(
                f"UPDATE {table} SET payment_status = 'awaiting_verification', "
                "order_status = 'waiting_verification', admin_note = NULL, "
                "updated_at = ? WHERE id = ? AND payment_status IN "
                "('pending_payment', 'rejected', 'resend_requested')",
                (now, order_id),
            )
            changed = cursor.rowcount == 1
            await cursor.close()
            if not changed:
                return False

            payments_table = "nokos_payments" if order_kind == "nokos" else "payments"
            cursor = await conn.execute(
                f"SELECT COUNT(*) FROM {payments_table} WHERE order_id = ?",
                (order_id,),
            )
            count_row = await cursor.fetchone()
            await cursor.close()
            attempt = int(count_row[0] if count_row else 0) + 1
            await conn.execute(
                f"INSERT INTO {payments_table}(order_id, method_id, method_label, "
                "amount, proof_type, attempt, status, submitted_at) "
                "VALUES(?, ?, ?, ?, 'qris', ?, 'waiting', ?)",
                (
                    order_id,
                    method_id,
                    method_label[:120],
                    pay_amount,
                    attempt,
                    now,
                ),
            )

        await conn.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) "
            "VALUES(?, ?, ?, ?)",
            (
                0,
                "tokoshopp_paid",
                f"{order['invoice']} amount={pay_amount} "
                f"trx={row.get('transaction_id')}",
                now,
            ),
        )

    if late_order is not None:
        await notify.notify_admins(
            bot,
            "⚠️ <b>Pembayaran QRIS TOKOSHOPP masuk setelah invoice ditutup</b>\n\n"
            f"Invoice: <code>{esc(late_order['invoice'])}</code>\n"
            f"Nominal: <b>{format_rupiah(pay_amount)}</b>\n"
            f"Status pesanan: {esc(late_order['payment_status'])}\n\n"
            "Periksa dashboard TOKOSHOPP dan tindak lanjuti manual "
            "(refund atau buat pesanan baru).",
        )
        return False

    if order_kind == "nokos":
        ok, message = await nokos_service.approve_payment(bot, db, order_id, 0)
    else:
        ok, message = await order_service.approve_payment(bot, db, order_id, 0)

    await notify.notify_admins(
        bot,
        "⚡ <b>QRIS TOKOSHOPP Lunas</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Nominal: <b>{format_rupiah(pay_amount)}</b>\n"
        f"ID Transaksi: <code>{esc(row.get('transaction_id'))}</code>\n"
        f"Status verifikasi: {'✅ diteruskan' if ok else '⚠️ perlu dicek'}"
        + ("" if ok else f"\nAlasan: {esc(message)}"),
    )
    return ok


async def _sync_row(
    bot,
    db: Database,
    settings: Mapping[str, Any],
    row: Mapping[str, Any],
    data: Mapping[str, Any],
) -> "bool | None":
    """Terapkan satu status gateway. ``True`` bila baru dilunasi."""

    current = str(data.get("status") or "pending").lower()
    if current == "paid":
        if await settle_paid(bot, db, row, data):
            return True
        return None
    if current in CLOSED_STATUSES:
        await db.execute(
            "UPDATE tokoshopp_orders SET status = ?, gateway_status = ?, "
            "updated_at = ? WHERE id = ? AND status = 'pending'",
            (current, current, utc_iso(), int(row["id"])),
        )
        return None
    if current == "pending":
        expires = parse_dt(row.get("expires_at"))
        if expires is not None and expires < now_utc():
            await db.execute(
                "UPDATE tokoshopp_orders SET status = 'expired', "
                "gateway_status = 'pending', updated_at = ? "
                "WHERE id = ? AND status = 'pending'",
                (utc_iso(), int(row["id"])),
            )
    return None


def _status_dict(status: Any) -> dict[str, Any]:
    return {
        "status": str(getattr(status, "status", "") or "").lower(),
        "amount": int(getattr(status, "amount", 0) or getattr(status, "nominal", 0) or 0),
        "paid_at": str(getattr(status, "paid_at", "") or ""),
    }


async def check_and_settle(
    bot,
    db: Database,
    settings: Mapping[str, Any],
    order_kind: str,
    order_id: int,
) -> "tuple[bool, str, dict[str, Any] | None]":
    """Periksa status satu transaksi sekarang (tombol pembeli)."""

    row = await db.fetchone(
        "SELECT * FROM tokoshopp_orders WHERE order_kind = ? AND order_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (order_kind, int(order_id)),
    )
    if row is None:
        return False, "Transaksi QRIS belum dibuat. Buka kembali info pembayaran.", None
    if str(row["status"]) == "paid":
        return False, "Pembayaran QRIS ini sudah lunas.", dict(row)
    if not is_ready(settings):
        return False, "QRIS TOKOSHOPP belum diaktifkan admin.", dict(row)
    try:
        status = await _run(settings, "get_payment_status", str(row["transaction_id"]))
    except TokoshoppError as exc:
        return False, f"Gagal memeriksa pembayaran: {exc}", dict(row)

    data = _status_dict(status)
    current = data["status"]
    if current == "paid":
        settled = await settle_paid(bot, db, row, data)
        return (
            True,
            "Pembayaran diterima. Pesanan sedang diproses."
            if settled
            else "Pembayaran sudah tercatat sebelumnya.",
            dict(row),
        )
    if current in CLOSED_STATUSES:
        await _sync_row(bot, db, settings, row, data)
        return False, f"Transaksi QRIS {status_label(current).lower()}. Silakan buat ulang.", dict(row)
    awaiting = await _sync_row(bot, db, settings, row, data)
    if awaiting:
        return True, "Pembayaran diterima. Pesanan sedang diproses.", dict(row)
    return False, "Pembayaran belum terdeteksi. Tunggu sebentar lalu cek lagi.", dict(row)


async def cancel_transaction(
    bot,
    db: Database,
    settings: Mapping[str, Any],
    order_kind: str,
    order_id: int,
) -> "tuple[bool, str]":
    """Batalkan QRIS yang masih aktif supaya tidak ada dua QR berjalan."""

    lock = _order_lock(order_kind, int(order_id))
    async with lock:
        row = await db.fetchone(
            "SELECT * FROM tokoshopp_orders WHERE order_kind = ? AND order_id = ? "
            "ORDER BY id DESC LIMIT 1",
            (order_kind, int(order_id)),
        )
        if row is None:
            return False, "Transaksi QRIS belum dibuat."
        status = str(row.get("status") or "pending").lower()
        if status == "paid":
            return False, "Pembayaran QRIS ini sudah lunas."
        if status in CLOSED_STATUSES:
            return (
                False,
                f"Transaksi QRIS sudah {status_label(status).lower()}. "
                "Buat QRIS baru bila ingin membayar.",
            )

        if is_ready(settings):
            try:
                current = await _run(
                    settings, "get_payment_status", str(row["transaction_id"])
                )
                if str(getattr(current, "status", "")).lower() == "paid":
                    await settle_paid(bot, db, row, _status_dict(current))
                    return (
                        False,
                        "Pembayaran QRIS ternyata sudah diterima. Pesanan "
                        "diproses, QRIS tidak dibatalkan.",
                    )
            except TokoshoppError as exc:
                logger.info("Cek status sebelum batal gagal: %s", exc)
            try:
                await _run(
                    settings, "cancel_payment", transaction_id=str(row["transaction_id"])
                )
            except TokoshoppError as exc:
                logger.info("TOKOSHOPP menolak pembatalan %s: %s", row["transaction_id"], exc)

        changed = await db.execute(
            "UPDATE tokoshopp_orders SET status = 'cancelled', "
            "gateway_status = COALESCE(gateway_status, 'pending'), updated_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (utc_iso(), int(row["id"])),
        )
        if not changed:
            return False, "Transaksi QRIS sudah tidak aktif."
        return True, "Pembayaran QRIS dibatalkan. Gambar QRIS lama tidak berlaku lagi."


async def poll_pending(bot, db: Database, limit: int = 5) -> int:
    """Periksa transaksi QRIS yang masih menunggu pembayaran."""

    settings = await db.get_settings()
    if not is_ready(settings):
        return 0
    rows = await db.fetchall(
        "SELECT * FROM tokoshopp_orders WHERE status = 'pending' "
        "ORDER BY id ASC LIMIT ?",
        (limit,),
    )
    settled = 0
    for row in rows:
        try:
            status = await _run(
                settings, "get_payment_status", str(row["transaction_id"])
            )
        except TokoshoppError as exc:
            logger.info(
                "Cek status TOKOSHOPP %s gagal: %s", row["transaction_id"], exc
            )
            continue
        data = _status_dict(status)
        # Pembayaran yang masuk tepat sebelum batas waktu tetap dilunasi.
        if await _sync_row(bot, db, settings, row, data):
            settled += 1
    return settled


def payment_text(
    order: Mapping[str, Any], transaction: Mapping[str, Any], store: str
) -> str:
    """Teks instruksi pembayaran QRIS TOKOSHOPP."""

    amount = int(transaction.get("pay_amount") or order.get("total_price") or 0)
    deadline = fmt_deadline(
        transaction.get("expires_at"), order.get("payment_deadline")
    )
    lines = [
        f"⚡ <b>{esc(transaction.get('method_label') or LABEL)}</b>",
        "",
        f"🏪 Toko: <b>{esc(store)}</b>",
        f"Invoice: <code>{esc(order['invoice'])}</code>",
        f"Layanan: {esc(order.get('service_name') or '-')}",
        f"Nominal: <b>{format_rupiah(amount)}</b>",
        f"Status: <b>{esc(status_label(transaction.get('status')))}</b>",
        f"Batas Waktu: {deadline}",
        "",
        "<b>Cara bayar</b>",
        "1. Buka aplikasi bank atau e-wallet, pilih Scan QRIS.",
        "2. Scan gambar QR di atas. Nominal sudah terisi otomatis, jangan diubah.",
        "3. Setelah membayar, tekan tombol 🔄 CEK PEMBAYARAN.",
        "Pembayaran dicek sistem tiap 20 detik; pesanan diproses tanpa menunggu admin.",
        "",
        f"Kode Transaksi: <code>{esc(transaction.get('transaction_id'))}</code>",
    ]
    return "\n".join(lines)


# Nama kelas error dipakai handler agar dispatch gateway bisa seragam.
GatewayError = TokoshoppError

__all__ = [
    "GatewayError",
    "LABEL",
    "MIN_AMOUNT",
    "cancel_transaction",
    "check_and_settle",
    "deadline_passed",
    "ensure_transaction",
    "is_ready",
    "payment_text",
    "poll_pending",
    "qr_image",
    "settle_paid",
    "status_label",
]
