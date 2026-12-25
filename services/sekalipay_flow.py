"""Pembayaran QRIS otomatis lewat **SekaliPay Reseller API**.

Alur:

1. Pembeli memilih metode ber-``kind = 'sekalipay'``. Bot membuat invoice
   top up saldo lewat ``POST /v1/balance`` (header ``X-APIKEY``) pada channel
   QRIS dari ``GET /v1/balance/channels``. Tagihan disimpan di
   ``sekalipay_orders`` dengan ``gateway_ref`` = ``ref_id`` top up.
2. Yang dibayar pembeli adalah ``amount`` dari respons (nominal + biaya
   channel). ``price`` adalah saldo reseller yang masuk dan dipakai untuk
   mencocokkan kredit.
3. Job ``sekalipay_sync`` memeriksa ``GET /v1/balance/mutations``
   (``direction=credit``, ``type=topup``) tiap 20 detik; tombol Cek Pembayaran
   memeriksa saat itu juga.
4. Saat kredit cocok, pesanan diverifikasi otomatis seperti pembayaran yang
   disetujui admin.

Klien Reseller bersifat sinkron, jadi panggilan HTTP dijalankan di thread
terpisah lewat ``asyncio.to_thread`` agar event loop bot tidak macet.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any, Mapping

from database import Database
from sekalipay.reseller import SekalipayResellerError
from services import sekalipay_pay as settings_service
from utils.helpers import esc, fmt_deadline, format_rupiah, now_utc, parse_dt, utc_iso

logger = logging.getLogger(__name__)

LABEL = "Pembayaran Otomatis (SEKALIPAY)"
MIN_AMOUNT = 100
# Tagihan top up berlaku terbatas; dipakai bila API tidak mengirim batas.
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
    "mismatch": "Nominal tidak sesuai — diperiksa admin",
}
# GatewayError dipakai handler agar dispatch gateway seragam.
GatewayError = SekalipayResellerError


def is_ready(settings: Mapping[str, Any]) -> bool:
    """True bila API key Reseller SekaliPay sudah diisi admin."""

    return settings_service.is_configured(settings)


def status_label(status: Any) -> str:
    """Label status yang aman ditampilkan ke pembeli."""

    key = str(status or "pending").lower()
    return STATUS_LABELS.get(key, "Menunggu pembayaran")


def _int(value: Any, default: int = 0) -> int:
    from services import skp

    return skp.parse_amount(value, default)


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
    return text.strip("-_. ") or f"PSSM-{int(time.time())}"


async def _gateway_ref(db: Database, invoice: object) -> str:
    """``ref_id`` unik top up (maks 50 karakter, tidak diawali awalan sistem)."""

    base = _sanitize_ref(f"PSSM-{invoice}-{int(time.time())}")[:50]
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
        candidate = base[: 50 - len(tail)] + tail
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


async def _refresh_row(
    db: Database, settings: Mapping[str, Any], row: Mapping[str, Any]
) -> "dict[str, Any]":
    """Lengkapi link/QR yang belum terbit dengan ``ref_id`` yang SAMA."""

    current = dict(row)
    if settings_service.link_of(current):
        return current
    ref_id = str(current.get("gateway_ref") or "").strip()
    if not ref_id:
        return current
    try:
        data = await asyncio.to_thread(
            settings_service.topup_sync,
            settings,
            ref_id,
            str(current.get("payment_code") or ""),
            int(current.get("base_amount") or 0),
        )
    except Exception:  # noqa: BLE001 - link belum siap bukan error fatal
        logger.warning("Gagal melengkapi link top up SekaliPay %s.", ref_id, exc_info=True)
        return current
    link = settings_service.link_of(data)
    changes: "dict[str, Any]" = {}
    if link:
        changes["payment_link"] = link
        changes["checkout_url"] = link
    qr = str(data.get("qr_link") or "").strip()
    if qr:
        changes["qr_url"] = qr
    invoice = str(data.get("invoice") or "").strip()
    if invoice and not current.get("invoice"):
        changes["invoice"] = invoice
    total = _int(data.get("amount"), 0)
    if total:
        changes["total_amount"] = total
    expires = str(data.get("expired_at") or data.get("expires_at") or "").strip()
    if expires and not current.get("expires_at"):
        changes["expires_at"] = expires
    if not changes:
        return current
    sets = ", ".join(f"{key} = ?" for key in changes)
    await db.execute(
        f"UPDATE sekalipay_orders SET {sets}, updated_at = ? WHERE id = ?",
        list(changes.values()) + [utc_iso(), int(current["id"])],
    )
    fresh = await db.fetchone(
        "SELECT * FROM sekalipay_orders WHERE id = ?", (int(current["id"]),)
    )
    return dict(fresh) if fresh is not None else current


async def _ensure_transaction(
    db: Database,
    order_kind: str,
    order: Mapping[str, Any],
    settings: Mapping[str, Any],
    method: Mapping[str, Any],
    payment_code: str = "",
) -> "dict[str, Any]":
    if not is_ready(settings):
        raise SekalipayResellerError(
            "API key Reseller SekaliPay belum diisi admin. Pilih metode lain "
            "atau hubungi admin.",
            "NOT_CONFIGURED",
        )
    order_id = int(order["id"])
    deadline = parse_dt(order.get("payment_deadline"))
    if deadline is not None and deadline <= now_utc():
        raise SekalipayResellerError(
            "Batas waktu pembayaran sudah lewat. Silakan buat pesanan baru.",
            "DEADLINE_PASSED",
        )
    amount = _int(order.get("total_price"), 0)
    if amount <= 0:
        raise SekalipayResellerError("Total pesanan tidak valid.", "INVALID_AMOUNT")
    if amount < MIN_AMOUNT:
        raise SekalipayResellerError(
            f"Nominal minimum SekaliPay adalah {format_rupiah(MIN_AMOUNT)}.",
            "AMOUNT_MINIMUM",
        )

    existing = await db.fetchone(
        "SELECT * FROM sekalipay_orders WHERE order_kind = ? AND order_id = ? "
        "AND status = 'pending'",
        (order_kind, order_id),
    )
    if existing is not None:
        fresh = await _refresh_row(db, settings, existing)
        if not deadline_passed(order, fresh):
            return fresh
        await db.execute(
            "UPDATE sekalipay_orders SET status = 'expired', updated_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (utc_iso(), int(fresh["id"])),
        )

    try:
        channel = await asyncio.to_thread(settings_service.resolve_channel, settings)
    except SekalipayResellerError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise SekalipayResellerError(
            f"Gagal membaca channel SekaliPay: {exc}", "CHANNEL_ERROR"
        ) from exc
    if channel is None:
        raise SekalipayResellerError(
            "Tidak ada channel QRIS aktif di akun SekaliPay Reseller. "
            "Aktifkan channel di dashboard SekaliPay atau hubungi admin.",
            "CODE_NOT_FOUND_OR_INACTIVE",
        )
    code = str(channel.get("service") or "").strip()
    minimum = _int(channel.get("minimum"), 0)
    maximum = _int(channel.get("maximum"), 0)
    if minimum and amount < minimum:
        raise SekalipayResellerError(
            f"Channel {channel.get('name') or code} minimal {format_rupiah(minimum)}.",
            f"AMOUNT_MINIMUM_IS_{minimum}",
        )
    if maximum and amount > maximum:
        raise SekalipayResellerError(
            f"Channel {channel.get('name') or code} maksimal {format_rupiah(maximum)}.",
            f"AMOUNT_MAXIMUM_IS_{maximum}",
        )

    reference = await _gateway_ref(db, order.get("invoice"))
    try:
        data = await asyncio.to_thread(
            settings_service.topup_sync, settings, reference, code, amount
        )
    except SekalipayResellerError as exc:
        friendly = settings_service.friendly_error(exc)
        logger.warning("SekaliPay gagal membuat top up %s: %s", order.get("invoice"), exc)
        raise SekalipayResellerError(
            f"Pembayaran otomatis gagal dibuat: {friendly}", str(exc.code or "")
        ) from exc

    now = utc_iso()
    expires = parse_dt(data.get("expired_at") or data.get("expires_at"))
    if expires is None:
        expires = now_utc() + timedelta(seconds=DEFAULT_TTL_SECONDS)
    if deadline is not None and deadline < expires:
        expires = deadline
    total = _int(data.get("amount"), amount) or amount
    link = settings_service.link_of(data)
    invoice = str(data.get("invoice") or "").strip()
    qr_link = str(data.get("qr_link") or "").strip()
    payment_name = str(channel.get("name") or code)[:120]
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
            invoice,
            amount,
            total,
            link,
            qr_link,
            link,
            str(data.get("payment_code") or code),
            payment_name,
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
        raise SekalipayResellerError("Tagihan SekaliPay gagal disimpan.", "STORE_ERROR")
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
    paid_total = int(row.get("total_amount") or base) or base
    credited = int(data.get("price") or data.get("amount") or base) or base
    method_label = str(row.get("method_label") or LABEL)
    method_id = int(row.get("method_id") or 0) or None

    if base and credited < base:
        changed = await db.execute(
            "UPDATE sekalipay_orders SET status = 'mismatch', gateway_status = 'mismatch', "
            "updated_at = ? WHERE id = ? AND status = 'pending'",
            (now, int(row["id"])),
        )
        if changed:
            logger.warning(
                "Nominal SekaliPay %s kurang dari tagihan: %s < %s.",
                row.get("gateway_ref"),
                credited,
                base,
            )
            await notify.notify_admins(
                bot,
                "⚠️ <b>Nominal SekaliPay tidak sama</b>\n\n"
                f"Invoice: <code>{esc(row.get('invoice') or row.get('gateway_ref'))}</code>\n"
                f"Saldo masuk: <b>{format_rupiah(credited)}</b>\n"
                f"Tagihan: <b>{format_rupiah(base)}</b>\n\n"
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
            (paid_total, now, now, int(row["id"])),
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
                    f"{order['invoice']} amount={credited} "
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
                    paid_total or base,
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
                f"{order['invoice']} amount={credited} ref={row.get('gateway_ref')}",
                now,
            ),
        )

    if late_order is not None:
        await notify.notify_admins(
            bot,
            "⚠️ <b>Pembayaran SekaliPay masuk setelah invoice ditutup</b>\n\n"
            f"Invoice: <code>{esc(late_order['invoice'])}</code>\n"
            f"Nominal: <b>{format_rupiah(credited)}</b>\n"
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
        f"Total dibayar: <b>{format_rupiah(paid_total)}</b>\n"
        f"Saldo masuk: <b>{format_rupiah(credited)}</b>\n"
        f"Referensi: <code>{esc(row.get('gateway_ref'))}</code>\n"
        f"Status verifikasi: {'✅ diteruskan' if ok else '⚠️ perlu dicek'}"
        + ("" if ok else f"\nAlasan: {esc(message)}"),
    )
    return ok


async def settle_webhook(
    bot, db: Database, reference: str, data: Mapping[str, Any]
) -> "tuple[bool, str]":
    """Proses webhook lama berdasarkan referensi. Aman karena kredit tetap dicek."""

    row = await db.fetchone(
        "SELECT * FROM sekalipay_orders WHERE gateway_ref = ? COLLATE NOCASE LIMIT 1",
        (str(reference or "").strip(),),
    )
    if row is None:
        return False, f"Tidak ada tagihan dengan referensi {reference}."
    settings = await db.get_settings()
    entry = None
    if is_ready(settings):
        try:
            entry = await asyncio.to_thread(
                settings_service.credit_for,
                settings,
                str(row.get("gateway_ref") or ""),
                str(row.get("invoice") or ""),
            )
        except Exception:  # noqa: BLE001 - webhook tanpa kredit valid ditolak
            logger.warning("Cek kredit webhook SekaliPay gagal.", exc_info=True)
    if entry is None:
        return True, "Status masih menunggu kredit top up."
    ok = await settle_paid(bot, db, row, entry)
    return ok, "Pembayaran diterima." if ok else "Pembayaran sudah diproses."


async def _mark_expired(db: Database, row: Mapping[str, Any]) -> None:
    await db.execute(
        "UPDATE sekalipay_orders SET status = 'expired', updated_at = ? "
        "WHERE id = ? AND status = 'pending'",
        (utc_iso(), int(row["id"])),
    )


async def check_and_settle(
    bot,
    db: Database,
    settings: Mapping[str, Any],
    order_kind: str,
    order_id: int,
) -> "tuple[bool, str, dict[str, Any] | None]":
    """Periksa kredit top up satu tagihan sekarang (tombol pembeli)."""

    row = await db.fetchone(
        "SELECT * FROM sekalipay_orders WHERE order_kind = ? AND order_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (order_kind, int(order_id)),
    )
    if row is None:
        return False, "Tagihan belum dibuat. Buka kembali info pembayaran.", None
    current_row = dict(row)
    state = str(current_row.get("status") or "").lower()
    if state == "paid":
        return False, "Pembayaran ini sudah lunas.", current_row
    if state == "mismatch":
        return (
            False,
            "Nominal pembayaran tidak sesuai. Admin sedang memeriksa.",
            current_row,
        )
    if state in CLOSED_STATUSES:
        return (
            False,
            f"Tagihan {status_label(state).lower()}. Silakan buat ulang.",
            current_row,
        )
    if not is_ready(settings):
        return False, "SekaliPay belum diaktifkan admin.", current_row
    try:
        current_row = await _refresh_row(db, settings, current_row)
        entry = await asyncio.to_thread(
            settings_service.credit_for,
            settings,
            str(current_row.get("gateway_ref") or ""),
            str(current_row.get("invoice") or ""),
        )
    except Exception as exc:  # noqa: BLE001 - tampilkan pesan aman
        logger.warning("Gagal memeriksa pembayaran SekaliPay: %s", exc)
        return False, "Gagal memeriksa pembayaran. Coba lagi sebentar.", current_row
    if entry is not None:
        settled = await settle_paid(bot, db, current_row, entry)
        fresh = await db.fetchone(
            "SELECT * FROM sekalipay_orders WHERE id = ?", (int(current_row["id"]),)
        )
        return (
            settled,
            "Pembayaran diterima. Pesanan sedang diproses."
            if settled
            else "Pembayaran sudah tercatat atau perlu dicek admin.",
            dict(fresh) if fresh is not None else current_row,
        )
    expires = parse_dt(current_row.get("expires_at"))
    if expires is not None and expires <= now_utc():
        await _mark_expired(db, current_row)
        fresh = await db.fetchone(
            "SELECT * FROM sekalipay_orders WHERE id = ?", (int(current_row["id"]),)
        )
        return (
            False,
            "Tagihan kedaluwarsa. Silakan buat ulang.",
            dict(fresh) if fresh is not None else current_row,
        )
    return (
        False,
        "Pembayaran belum terdeteksi. Tunggu sebentar lalu cek lagi.",
        current_row,
    )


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
                entry = await asyncio.to_thread(
                    settings_service.credit_for,
                    settings,
                    str(row.get("gateway_ref") or ""),
                    str(row.get("invoice") or ""),
                )
                if entry is not None:
                    await settle_paid(bot, db, row, entry)
                    return (
                        False,
                        "Pembayaran ternyata sudah diterima. Pesanan diproses, "
                        "tagihan tidak dibatalkan.",
                    )
            except Exception as exc:  # noqa: BLE001
                logger.info("Cek kredit sebelum batal gagal: %s", exc)

        changed = await db.execute(
            "UPDATE sekalipay_orders SET status = 'cancelled', "
            "updated_at = ? WHERE id = ? AND status = 'pending'",
            (utc_iso(), int(row["id"])),
        )
        if not changed:
            return False, "Tagihan sudah tidak aktif."
        return (
            True,
            "Pembayaran dibatalkan di bot. Bila tagihan tetap dibayar, admin "
            "diberi tahu agar memeriksa.",
        )


async def poll_pending(bot, db: Database, limit: int = 5) -> int:
    """Periksa kredit top up untuk tagihan yang masih menunggu pembayaran."""

    settings = await db.get_settings()
    if not is_ready(settings):
        return 0
    rows = await db.fetchall(
        "SELECT * FROM sekalipay_orders WHERE status = 'pending' "
        "ORDER BY id ASC LIMIT ?",
        (limit,),
    )
    if not rows:
        return 0
    try:
        entries = await asyncio.to_thread(settings_service.credits_sync, settings)
    except Exception as exc:  # noqa: BLE001 - satu gangguan tidak menghentikan bot
        logger.info("Cek mutasi SekaliPay gagal: %s", exc)
        return 0
    settled = 0
    for row in rows:
        try:
            fresh = await _refresh_row(db, settings, row)
            entry = settings_service.match_credit(
                entries,
                str(fresh.get("gateway_ref") or ""),
                str(fresh.get("invoice") or ""),
            )
            if entry is not None:
                if await settle_paid(bot, db, fresh, entry):
                    settled += 1
                continue
            expires = parse_dt(fresh.get("expires_at"))
            if expires is not None and expires <= now_utc():
                await _mark_expired(db, fresh)
        except Exception:  # noqa: BLE001 - satu tagihan gagal, lanjut
            logger.exception("Cek tagihan SekaliPay %s gagal.", row.get("gateway_ref"))
    return settled


def qr_image(invoice: object, transaction: object) -> None:
    """SekaliPay memakai halaman/link pembayaran; bot tidak menyimpan QR lokal."""

    return None


def payment_text(
    order: Mapping[str, Any], transaction: Mapping[str, Any], store: str
) -> str:
    """Teks instruksi pembayaran QRIS SekaliPay Reseller."""

    base = _int(transaction.get("base_amount"), 0) or _int(order.get("total_price"), 0)
    total = _int(transaction.get("total_amount"), 0) or base
    deadline = fmt_deadline(
        transaction.get("expires_at"), order.get("payment_deadline")
    )
    link = str(
        transaction.get("payment_link") or transaction.get("qr_url") or ""
    ).strip()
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
            "(termasuk biaya channel)"
        )
    lines += [
        f"Status: <b>{esc(status_label(transaction.get('status')))}</b>",
        f"Batas Waktu: {deadline}",
        "",
        "<b>Cara bayar</b>",
        "1. Buka link QRIS di bawah, lalu scan atau bayar lewat halaman itu.",
        "2. Bayar tepat sebesar Total Bayar di atas.",
        "3. Setelah membayar, tekan tombol 🔄 CEK PEMBAYARAN.",
        "Pembayaran dicek sistem tiap 20 detik; pesanan diproses tanpa menunggu admin.",
    ]
    if link:
        lines += ["", f"Link QRIS:\n{esc(link)}"]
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
