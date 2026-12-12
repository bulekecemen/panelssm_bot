"""Pembayaran otomatis lewat gateway SekaliPay.

Alur:

1. Pembeli memilih metode ber-``kind = 'sekalipay'``. Bot membuat tagihan
   lewat ``POST /api/v1/gateway/payment`` dan menyimpan barisnya di
   ``sekalipay_orders``.
2. Job ``sekalipay_sync`` memeriksa status tiap 20 detik.
3. Webhook ``POST /webhook/pay/sekalipay`` juga bisa melunasi lebih cepat.
4. Saat status menjadi ``paid``, pesanan diverifikasi otomatis seperti
   pembayaran yang disetujui admin.

Klien SekaliPay bersifat sinkron, jadi semua panggilan HTTP dijalankan di
thread terpisah lewat ``asyncio.to_thread`` agar event loop bot tidak macet.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any, Mapping

from config import SEKALIPAY_CUSTOMER_EMAIL, SEKALIPAY_CUSTOMER_PHONE
from database import Database
from services import sekalipay_pay as settings_service
from sekalipay import SekalipayClient, SekalipayError
from utils.helpers import esc, fmt_deadline, format_rupiah, now_utc, parse_dt, utc_iso

logger = logging.getLogger(__name__)

LABEL = "Pembayaran Otomatis (SEKALIPAY)"
MIN_AMOUNT = 100
# Tagihan SekaliPay berlaku 30 menit; dipakai bila API tidak mengirim batas.
DEFAULT_TTL_SECONDS = 1800
PAYABLE_STATUSES = ("pending_payment", "rejected", "resend_requested")
CLOSED_STATUSES = ("expired", "canceled", "cancelled", "failed")
STATUS_LABELS = {
    "pending": "Menunggu pembayaran",
    "paid": "Lunas",
    "completed": "Lunas",
    "expired": "Kedaluwarsa",
    "canceled": "Dibatalkan",
    "cancelled": "Dibatalkan",
    "failed": "Gagal",
}
# GatewayError dipakai handler agar dispatch gateway seragam.
GatewayError = SekalipayError


def is_ready(settings: Mapping[str, Any]) -> bool:
    """True bila API key dan secret key SekaliPay sudah diisi admin."""

    return settings_service.is_configured(settings)


def status_label(status: Any) -> str:
    """Label status yang aman ditampilkan ke pembeli."""

    key = str(status or "pending").lower()
    return STATUS_LABELS.get(key, "Menunggu pembayaran")


def _client(settings: Mapping[str, Any]) -> SekalipayClient:
    return SekalipayClient(
        settings_service.api_key(settings),
        settings_service.secret_key(settings),
        base_url=settings_service.base_url(settings),
        timeout=30.0,
    )


async def _run(settings: Mapping[str, Any], method: str, *args: Any) -> Any:
    """Jalankan satu panggilan klien SekaliPay di thread terpisah."""

    def call() -> Any:
        with _client(settings) as client:
            return getattr(client, method)(*args)

    return await asyncio.to_thread(call)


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


def _sanitize_ref(value: str) -> str:
    """SekaliPay menerima huruf, angka, titik, garis bawah, dan strip."""

    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")
    text = "".join(ch if ch in allowed else "-" for ch in str(value or ""))
    return text.strip("-_.")[:160] or f"INV-{int(time.time())}"


async def _gateway_ref(db: Database, invoice: object) -> str:
    """``merchant_ref_id`` unik per percobaan pembayaran."""

    base = _sanitize_ref(f"{invoice}-{int(time.time())}")
    candidate = base
    suffix = 1
    while (
        await db.fetchone(
            "SELECT 1 AS ada FROM sekalipay_orders WHERE gateway_ref = ? LIMIT 1",
            (candidate,),
        )
        is not None
    ):
        suffix += 1
        tail = f"-{suffix}"
        candidate = base[: 160 - len(tail)] + tail
    return candidate


def deadline_passed(
    order: Mapping[str, Any],
    transaction: "Mapping[str, Any] | None" = None,
) -> bool:
    """True bila batas waktu pesanan (atau tagihan) sudah lewat."""

    deadline = parse_dt(order.get("payment_deadline"))
    if transaction is not None:
        stamp = parse_dt(transaction.get("expires_at"))
        if stamp is not None and (deadline is None or stamp < deadline):
            deadline = stamp
    return deadline is not None and deadline <= now_utc()


async def active_transaction(
    db: Database, order_kind: str, order_id: int
) -> "dict[str, Any] | None":
    """Transaksi terakhir yang masih menunggu pembayaran."""

    row = await db.fetchone(
        "SELECT * FROM sekalipay_orders WHERE order_kind = ? AND order_id = ? "
        "AND status = 'pending' ORDER BY id DESC LIMIT 1",
        (order_kind, int(order_id)),
    )
    return dict(row) if row is not None else None


async def _customer(db: Database, order: Mapping[str, Any]) -> "tuple[str, str, str]":
    """Nama, email, dan telepon pembeli untuk syarat API SekaliPay."""

    name = ""
    telegram_id = int(order.get("user_telegram_id") or 0)
    if telegram_id:
        row = await db.fetchone(
            "SELECT full_name FROM users WHERE telegram_id = ?", (telegram_id,)
        )
        if row is not None:
            name = str(row["full_name"] or "").strip()
    return (
        (name or f"Pelanggan {telegram_id}")[:100],
        SEKALIPAY_CUSTOMER_EMAIL,
        SEKALIPAY_CUSTOMER_PHONE,
    )


async def ensure_transaction(
    db: Database,
    order_kind: str,
    order: Mapping[str, Any],
    settings: Mapping[str, Any],
    method: Mapping[str, Any],
    payment_code: str = "",
) -> "dict[str, Any]":
    """Ambil tagihan aktif untuk pesanan; buat baru bila belum ada/lewat."""

    lock = _order_lock(order_kind, int(order.get("id") or 0))
    async with lock:
        return await _ensure_transaction(
            db, order_kind, order, settings, method, payment_code
        )


async def _ensure_transaction(
    db: Database,
    order_kind: str,
    order: Mapping[str, Any],
    settings: Mapping[str, Any],
    method: Mapping[str, Any],
    payment_code: str = "",
) -> "dict[str, Any]":
    if not is_ready(settings):
        raise SekalipayError(
            "API key SekaliPay belum diisi admin. Pilih metode lain atau hubungi admin."
        )
    order_id = int(order["id"])
    deadline = parse_dt(order.get("payment_deadline"))
    if deadline is not None and deadline <= now_utc():
        raise SekalipayError(
            "Batas waktu pembayaran sudah lewat. Silakan buat pesanan baru."
        )
    amount = int(order.get("total_price") or 0)
    if amount <= 0:
        raise SekalipayError("Total pesanan tidak valid.")
    if amount < MIN_AMOUNT:
        raise SekalipayError(
            f"Nominal minimum SekaliPay adalah {format_rupiah(MIN_AMOUNT)}."
        )

    existing = await db.fetchone(
        "SELECT * FROM sekalipay_orders WHERE order_kind = ? AND order_id = ? "
        "AND status = 'pending'",
        (order_kind, order_id),
    )
    if existing is not None and not deadline_passed(order, existing):
        return dict(existing)

    reference = await _gateway_ref(db, order.get("invoice"))
    name, email, phone = await _customer(db, order)
    code = str(payment_code or "").strip() or settings_service.payment_code(settings)
    try:
        data = await _run(
            settings,
            "create_payment",
            reference,
            amount,
            code,
            name,
            email,
            phone,
            settings_service.callback_url(settings),
            settings_service.return_url(settings),
            f"Invoice {order.get('invoice')}",
        )
    except SekalipayError as exc:
        message = str(exc)
        if exc.code == "RETURN_URL_REQUIRED":
            message = (
                "URL kembali belum diatur. Isi SEKALIPAY_RETURN_URL di panel "
                "atau Return URL di dashboard SekaliPay."
            )
        elif exc.code == "PAYMENT_METHOD_NOT_AVAILABLE":
            message = (
                f"Kode metode '{code}' tidak tersedia di akun SekaliPay. "
                "Ubah kode metode di menu SekaliPay."
            )
        logger.warning("SekaliPay gagal membuat tagihan %s: %s", order.get("invoice"), exc)
        raise SekalipayError(f"Pembayaran otomatis gagal dibuat: {message}") from exc

    now = utc_iso()
    expires = parse_dt(data.get("expired_at"))
    if expires is None:
        expires = now_utc() + timedelta(seconds=DEFAULT_TTL_SECONDS)
    if deadline is not None and deadline < expires:
        expires = deadline
    total = int(data.get("total") or amount)
    await db.execute(
        """
        INSERT INTO sekalipay_orders(
            order_kind, order_id, gateway_ref, invoice, base_amount, total_amount,
            payment_link, qr_url, checkout_url, payment_code, payment_name,
            status, gateway_status, method_id, method_label, expires_at,
            created_at, updated_at
        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 'pending', ?, ?, ?, ?, ?)
        ON CONFLICT(order_kind, order_id) DO UPDATE SET
            gateway_ref    = excluded.gateway_ref,
            invoice        = excluded.invoice,
            base_amount    = excluded.base_amount,
            total_amount   = excluded.total_amount,
            payment_link   = excluded.payment_link,
            qr_url         = excluded.qr_url,
            checkout_url   = excluded.checkout_url,
            payment_code   = excluded.payment_code,
            payment_name   = excluded.payment_name,
            status         = 'pending',
            gateway_status = 'pending',
            method_id      = excluded.method_id,
            method_label   = excluded.method_label,
            expires_at     = excluded.expires_at,
            paid_at        = NULL,
            created_at     = excluded.created_at,
            updated_at     = excluded.updated_at
        """,
        (
            order_kind,
            order_id,
            reference,
            str(data.get("invoice") or ""),
            amount,
            total,
            str(data.get("payment_link") or ""),
            str(data.get("qr_link") or ""),
            str(data.get("payment_link") or ""),
            str(data.get("payment_code") or code),
            str(data.get("payment_name") or status_label("pending")),
            int(method.get("id") or 0) or None,
            str(method.get("label") or LABEL)[:120],
            utc_iso(expires),
            now,
            now,
        ),
    )
    row = await db.fetchone(
        "SELECT * FROM sekalipay_orders WHERE order_kind = ? AND order_id = ?",
        (order_kind, order_id),
    )
    if row is None:  # pragma: no cover - proteksi tambahan
        raise SekalipayError("Tagihan SekaliPay gagal disimpan.")
    return dict(row)


# --------------------------------------------------------------- settlement
async def settle_paid(
    bot,
    db: Database,
    row: Mapping[str, Any],
    status: "Mapping[str, Any] | None" = None,
) -> bool:
    """Tandai tagihan lunas lalu verifikasi pesanannya otomatis."""

    from services import nokos as nokos_service
    from services import notify, orders as order_service

    data = status or {}
    now = utc_iso()
    order_kind = str(row.get("order_kind") or "smm")
    order_id = int(row.get("order_id") or 0)
    table = _order_table(order_kind)
    base = int(row.get("base_amount") or 0)
    billed = int(data.get("amount") or base)
    total = int(data.get("total") or row.get("total_amount") or base)
    method_label = str(row.get("method_label") or LABEL)
    method_id = int(row.get("method_id") or 0) or None

    if base and billed != base:
        logger.warning(
            "Nominal SekaliPay %s tidak sama dengan tagihan %s (%s).",
            billed,
            base,
            row.get("gateway_ref"),
        )
        await notify.notify_admins(
            bot,
            "⚠️ <b>Nominal SekaliPay tidak sama</b>\n\n"
            f"Invoice: <code>{esc(row.get('invoice') or row.get('gateway_ref'))}</code>\n"
            f"Ditagih: <b>{format_rupiah(base)}</b>\n"
            f"Diterima: <b>{format_rupiah(billed)}</b>\n\n"
            "Pesanan tidak dilunasi otomatis. Periksa dashboard SekaliPay.",
        )
        return False

    late_order: "dict[str, Any] | None" = None
    order: "dict[str, Any] | None" = None
    async with db.transaction() as conn:
        cursor = await conn.execute(
            "UPDATE sekalipay_orders SET status = 'paid', gateway_status = 'paid', "
            "total_amount = ?, paid_at = ?, updated_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (total, now, now, int(row["id"])),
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
                "Pembayaran SekaliPay masuk setelah pesanan %s ditutup.",
                order["invoice"],
            )
            await conn.execute(
                "INSERT INTO audit_log(actor_id, action, detail, created_at) "
                "VALUES(?, ?, ?, ?)",
                (
                    0,
                    "sekalipay_paid_late",
                    f"{order['invoice']} amount={billed} "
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
                    billed or base,
                    attempt,
                    now,
                ),
            )

        await conn.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) "
            "VALUES(?, ?, ?, ?)",
            (
                0,
                "sekalipay_paid",
                f"{order['invoice']} amount={billed} ref={row.get('gateway_ref')}",
                now,
            ),
        )

    if late_order is not None:
        await notify.notify_admins(
            bot,
            "⚠️ <b>Pembayaran SekaliPay masuk setelah invoice ditutup</b>\n\n"
            f"Invoice: <code>{esc(late_order['invoice'])}</code>\n"
            f"Nominal: <b>{format_rupiah(billed)}</b>\n"
            f"Status pesanan: {esc(late_order['payment_status'])}\n\n"
            "Periksa dashboard SekaliPay dan tindak lanjuti manual "
            "(refund atau buat pesanan baru).",
        )
        return False

    if order_kind == "nokos":
        ok, message = await nokos_service.approve_payment(bot, db, order_id, 0)
    else:
        ok, message = await order_service.approve_payment(bot, db, order_id, 0)

    await notify.notify_admins(
        bot,
        "⚡ <b>Pembayaran SekaliPay Lunas</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Nominal: <b>{format_rupiah(billed)}</b>\n"
        f"Referensi: <code>{esc(row.get('gateway_ref'))}</code>\n"
        f"Status verifikasi: {'✅ diteruskan' if ok else '⚠️ perlu dicek'}"
        + ("" if ok else f"\nAlasan: {esc(message)}"),
    )
    return ok


async def settle_webhook(
    bot, db: Database, reference: str, data: Mapping[str, Any]
) -> "tuple[bool, str]":
    """Proses satu webhook SekaliPay berdasarkan ``merchant_ref_id``."""

    row = await db.fetchone(
        "SELECT * FROM sekalipay_orders WHERE gateway_ref = ? COLLATE NOCASE LIMIT 1",
        (str(reference or "").strip(),),
    )
    if row is None:
        return False, f"Tidak ada tagihan dengan referensi {reference}."
    current = str(data.get("status") or "").lower()
    if current in ("paid", "completed"):
        ok = await settle_paid(bot, db, row, data)
        return ok, "Pembayaran diterima." if ok else "Pembayaran sudah diproses."
    if current in CLOSED_STATUSES:
        await db.execute(
            "UPDATE sekalipay_orders SET status = ?, gateway_status = ?, "
            "updated_at = ? WHERE id = ? AND status = 'pending'",
            (current, current, utc_iso(), int(row["id"])),
        )
        return True, f"Tagihan ditandai {current}."
    return True, "Status masih menunggu."


async def _sync_row(
    bot,
    db: Database,
    row: Mapping[str, Any],
    data: Mapping[str, Any],
) -> "bool | None":
    """Terapkan satu status gateway. ``True`` bila baru dilunasi."""

    current = str(data.get("status") or "pending").lower()
    if current in ("paid", "completed"):
        if await settle_paid(bot, db, row, data):
            return True
        return None
    if current in CLOSED_STATUSES:
        await db.execute(
            "UPDATE sekalipay_orders SET status = ?, gateway_status = ?, "
            "updated_at = ? WHERE id = ? AND status = 'pending'",
            (current, current, utc_iso(), int(row["id"])),
        )
        return None
    if current == "pending":
        expires = parse_dt(row.get("expires_at"))
        if expires is not None and expires < now_utc():
            await db.execute(
                "UPDATE sekalipay_orders SET status = 'expired', "
                "gateway_status = 'pending', updated_at = ? "
                "WHERE id = ? AND status = 'pending'",
                (utc_iso(), int(row["id"])),
            )
    return None


async def check_and_settle(
    bot,
    db: Database,
    settings: Mapping[str, Any],
    order_kind: str,
    order_id: int,
) -> "tuple[bool, str, dict[str, Any] | None]":
    """Periksa status satu tagihan sekarang (tombol pembeli)."""

    row = await db.fetchone(
        "SELECT * FROM sekalipay_orders WHERE order_kind = ? AND order_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (order_kind, int(order_id)),
    )
    if row is None:
        return False, "Tagihan belum dibuat. Buka kembali info pembayaran.", None
    if str(row["status"]) == "paid":
        return False, "Pembayaran ini sudah lunas.", dict(row)
    if not is_ready(settings):
        return False, "SekaliPay belum diaktifkan admin.", dict(row)
    try:
        data = await _run(settings, "payment_status", str(row["gateway_ref"]))
    except SekalipayError as exc:
        return False, f"Gagal memeriksa pembayaran: {exc}", dict(row)

    current = str(data.get("status") or "").lower()
    if current in ("paid", "completed"):
        settled = await settle_paid(bot, db, row, data)
        return (
            True,
            "Pembayaran diterima. Pesanan sedang diproses."
            if settled
            else "Pembayaran sudah tercatat sebelumnya.",
            dict(row),
        )
    if current in CLOSED_STATUSES:
        await _sync_row(bot, db, row, data)
        return False, f"Tagihan {status_label(current).lower()}. Silakan buat ulang.", dict(row)
    awaiting = await _sync_row(bot, db, row, data)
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
    """Tutup tagihan di bot. SekaliPay tidak menyediakan API pembatalan."""

    lock = _order_lock(order_kind, int(order_id))
    async with lock:
        row = await db.fetchone(
            "SELECT * FROM sekalipay_orders WHERE order_kind = ? AND order_id = ? "
            "ORDER BY id DESC LIMIT 1",
            (order_kind, int(order_id)),
        )
        if row is None:
            return False, "Tagihan belum dibuat."
        status = str(row.get("status") or "pending").lower()
        if status == "paid":
            return False, "Pembayaran ini sudah lunas."
        if status in CLOSED_STATUSES:
            return (
                False,
                f"Tagihan sudah {status_label(status).lower()}. "
                "Buat tagihan baru bila ingin membayar.",
            )
        if is_ready(settings):
            try:
                data = await _run(settings, "payment_status", str(row["gateway_ref"]))
                if str(data.get("status") or "").lower() in ("paid", "completed"):
                    await settle_paid(bot, db, row, data)
                    return (
                        False,
                        "Pembayaran ternyata sudah diterima. Pesanan diproses, "
                        "tagihan tidak dibatalkan.",
                    )
            except SekalipayError as exc:
                logger.info("Cek status sebelum batal gagal: %s", exc)

        changed = await db.execute(
            "UPDATE sekalipay_orders SET status = 'cancelled', "
            "gateway_status = COALESCE(gateway_status, 'pending'), updated_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (utc_iso(), int(row["id"])),
        )
        if not changed:
            return False, "Tagihan sudah tidak aktif."
        return (
            True,
            "Pembayaran dibatalkan di bot. Bila link tetap dibayar, admin "
            "diberi tahu agar memeriksa.",
        )


async def poll_pending(bot, db: Database, limit: int = 5) -> int:
    """Periksa tagihan yang masih menunggu pembayaran."""

    settings = await db.get_settings()
    if not is_ready(settings):
        return 0
    rows = await db.fetchall(
        "SELECT * FROM sekalipay_orders WHERE status = 'pending' "
        "ORDER BY id ASC LIMIT ?",
        (limit,),
    )
    settled = 0
    for row in rows:
        try:
            data = await _run(settings, "payment_status", str(row["gateway_ref"]))
        except SekalipayError as exc:
            logger.info("Cek status SekaliPay %s gagal: %s", row["gateway_ref"], exc)
            continue
        if await _sync_row(bot, db, row, data):
            settled += 1
    return settled


def qr_image(invoice: object, transaction: object) -> None:
    """SekaliPay memakai halaman pembayaran; bot tidak menyimpan QR lokal."""

    return None


def payment_text(
    order: Mapping[str, Any], transaction: Mapping[str, Any], store: str
) -> str:
    """Teks instruksi pembayaran SekaliPay."""

    base = int(transaction.get("base_amount") or order.get("total_price") or 0)
    total = int(transaction.get("total_amount") or base)
    deadline = fmt_deadline(
        transaction.get("expires_at"), order.get("payment_deadline")
    )
    link = str(transaction.get("payment_link") or "").strip()
    lines = [
        f"⚡ <b>{esc(transaction.get('method_label') or LABEL)}</b>",
        "",
        f"🏪 Toko: <b>{esc(store)}</b>",
        f"Invoice: <code>{esc(order['invoice'])}</code>",
        f"Layanan: {esc(order.get('service_name') or '-')}",
        f"Nominal: <b>{format_rupiah(base)}</b>",
    ]
    if total and total != base:
        lines.append(
            f"Total Bayar: <b>{format_rupiah(total)}</b> "
            "(termasuk biaya layanan)"
        )
    lines += [
        f"Status: <b>{esc(status_label(transaction.get('status')))}</b>",
        f"Batas Waktu: {deadline}",
        "",
        "<b>Cara bayar</b>",
        "1. Buka link pembayaran di bawah.",
        "2. Pilih QRIS atau kanal lain, lalu bayar sesuai nominal.",
        "3. Setelah membayar, tekan tombol 🔄 CEK PEMBAYARAN.",
        "Pembayaran dicek sistem tiap 20 detik; pesanan diproses tanpa menunggu admin.",
    ]
    if link:
        lines += ["", f"Link Pembayaran:\n{esc(link)}"]
    if transaction.get("invoice"):
        lines.append("")
        lines.append(f"Nomor Tagihan: <code>{esc(transaction.get('invoice'))}</code>")
    return "\n".join(lines)


__all__ = [
    "GatewayError",
    "LABEL",
    "MIN_AMOUNT",
    "active_transaction",
    "cancel_transaction",
    "check_and_settle",
    "deadline_passed",
    "ensure_transaction",
    "is_ready",
    "payment_text",
    "poll_pending",
    "qr_image",
    "settle_paid",
    "settle_webhook",
    "status_label",
]
