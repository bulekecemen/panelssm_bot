"""Pembayaran QRIS otomatis lewat gateway ZANNPAY.

Alur:

1. Pembeli memilih metode ber-``kind = 'zannpay'``. Bot membuat transaksi lewat
   aksi ``new`` dan menyimpan barisnya di ``zannpay_orders``.
2. Job ``zannpay_sync`` memeriksa aksi ``status`` tiap 20 detik. Webhook
   ZANNPAY (``/webhook/pay/zannpay``) juga bisa melunasi lebih cepat.
3. Saat status menjadi ``Success``, pesanan diverifikasi otomatis seperti
   pembayaran yang disetujui admin.

Klien ZANNPAY bersifat sinkron, jadi semua panggilan HTTP dijalankan di thread
terpisah lewat ``asyncio.to_thread`` agar event loop bot tidak macet. Secret key
tidak pernah dicetak ke log atau pesan Telegram.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from pathlib import Path
from typing import Any, Mapping

import httpx

from config import RECEIPT_DIR
from database import Database
from services import zannpay_pay as settings_service
from utils.helpers import esc, fmt_deadline, format_rupiah, now_utc, parse_dt, utc_iso
from zannpay import ZannpayClient, ZannpayError
from zannpay.models import normalize_status

logger = logging.getLogger(__name__)

LABEL = "Pembayaran Otomatis (ZANNPAY)"
# Nama kelas error dipakai handler agar dispatch gateway bisa seragam.
GatewayError = ZannpayError
# Pembeli boleh memilih kanal selain QRIS (VA, e-wallet, dan seterusnya).
CHANNEL_PICKER = True
CHANNEL_LIMIT = 12
MIN_AMOUNT = 1_000
# Dipakai bila API tidak mengirim ``expired_at``.
DEFAULT_TTL_SECONDS = 1800
PAYABLE_STATUSES = ("pending_payment", "rejected", "resend_requested")
CLOSED_STATUSES = ("expired", "cancelled", "cancel", "failed")
STATUS_LABELS = {
    "pending": "Menunggu pembayaran",
    "paid": "Lunas",
    "expired": "Kedaluwarsa",
    "cancelled": "Dibatalkan",
    "failed": "Gagal",
}
# ZANNPAY hanya menerima 30m, 1h, atau 24h.
_EXPIRED_CHOICES = ((30, "30m"), (60, "1h"), (24 * 60, "24h"))


def is_ready(settings: Mapping[str, Any]) -> bool:
    """True bila merchant & secret key ZANNPAY sudah diisi admin."""

    return settings_service.is_configured(settings)


def status_label(status: Any) -> str:
    """Label status yang aman ditampilkan ke pembeli."""

    return STATUS_LABELS.get(normalize_status(status), "Menunggu pembayaran")


def _channel_code(row: Mapping[str, Any]) -> str:
    return str(
        row.get("code")
        or row.get("payment")
        or row.get("method_code")
        or row.get("metode")
        or ""
    ).strip().upper()


def _channel_name(row: Mapping[str, Any]) -> str:
    return str(
        row.get("name")
        or row.get("method_name")
        or row.get("label")
        or row.get("metode")
        or ""
    ).strip()


def _channel_active(row: Mapping[str, Any]) -> bool:
    """True bila kanal tidak ditandai nonaktif oleh ZANNPAY."""

    status = str(
        row.get("status") or row.get("metode_status") or row.get("active") or ""
    ).strip().lower()
    return status in ("", "1", "true", "aktif", "active", "enabled")


async def channels(settings: Mapping[str, Any]) -> "list[dict[str, str]]":
    """Daftar kanal pembayaran ZANNPAY (kode + nama), QRIS lebih dulu.

    Daftar diambil dari aksi ``payment_methods`` yang sudah di-cache klien
    selama 2 menit sesuai batas API. Bila gagal, kembalikan daftar kosong agar
    pembeli tetap bisa memakai kode bawaan.
    """

    try:
        rows = await _run(settings, "payment_methods")
    except ZannpayError as exc:
        logger.info("Daftar metode ZANNPAY tidak terbaca: %s", exc)
        return []
    except Exception:  # noqa: BLE001 - daftar kanal bersifat opsional
        logger.info("Daftar metode ZANNPAY gagal dibaca.", exc_info=True)
        return []
    result: "list[dict[str, str]]" = []
    seen: "set[str]" = set()
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, Mapping):
            continue
        code = _channel_code(row)
        if not code or code in seen or not _channel_active(row):
            continue
        seen.add(code)
        result.append({"code": code, "name": _channel_name(row) or code})
        if len(result) >= CHANNEL_LIMIT:
            break
    result.sort(key=lambda item: 0 if "QRIS" in item["code"].upper() else 1)
    return result


async def active_transaction(
    db: Database, order_kind: str, order_id: int
) -> "dict[str, Any] | None":
    """Baris transaksi ZANNPAY yang masih menunggu, atau ``None``."""

    row = await db.fetchone(
        "SELECT * FROM zannpay_orders WHERE order_kind = ? AND order_id = ? "
        "AND status = 'pending'",
        (str(order_kind), int(order_id)),
    )
    return dict(row) if row is not None else None


def _client(settings: Mapping[str, Any]) -> ZannpayClient:
    return ZannpayClient(
        settings_service.merchant(settings),
        settings_service.secret_key(settings),
        base_url=settings_service.base_url(settings),
        timeout=30.0,
    )


async def _run(
    settings: Mapping[str, Any], method: str, *args: Any, **kwargs: Any
) -> Any:
    """Jalankan satu panggilan klien ZANNPAY di thread terpisah."""

    def call() -> Any:
        with _client(settings) as client:
            return getattr(client, method)(*args, **kwargs)

    return await asyncio.to_thread(call)


# --------------------------------------------------------------- QRIS image
def _safe_name(invoice: object) -> str:
    safe = "".join(ch for ch in str(invoice) if ch.isalnum() or ch in "-_")
    return safe or "qris"


def _render_qr(invoice: object, content: str) -> "Path | None":
    """Buat gambar PNG dari isi QRIS (``qr_content``)."""

    try:
        import qrcode
    except ImportError:  # pragma: no cover - qrcode ada di requirements
        logger.warning("Pustaka qrcode tidak tersedia; gambar QR dilewati.")
        return None
    folder = Path(RECEIPT_DIR) / "qris"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"znp-{_safe_name(invoice)}.png"
    try:
        image = qrcode.make(content)
        image.save(path)
    except Exception:  # noqa: BLE001 - gambar gagal bukan alasan gagal bayar
        logger.warning("Gagal membuat gambar QRIS ZANNPAY %s.", invoice)
        return None
    return path


def _download_qr(invoice: object, url: str) -> "Path | None":
    """Ambil gambar QR dari ``qr_url`` bila API tidak mengirim ``qr_content``."""

    try:
        response = httpx.get(url, timeout=10.0, follow_redirects=True)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        logger.info("Gambar QR ZANNPAY %s tidak bisa diunduh: %s", invoice, exc)
        return None
    data = response.content
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    folder = Path(RECEIPT_DIR) / "qris"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"znp-{_safe_name(invoice)}.png"
    path.write_bytes(data)
    return path


def qr_image(invoice: object, transaction: Any) -> "Path | None":
    """Path PNG QRIS dari baris transaksi ZANNPAY, atau ``None``."""

    row = transaction if isinstance(transaction, Mapping) else {}
    content = str(row.get("qr_content") or "").strip()
    if content:
        return _render_qr(invoice, content)
    url = str(row.get("qr_url") or "").strip()
    if url:
        return _download_qr(invoice, url)
    return None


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


def _sanitize_trx_id(value: str) -> str:
    """ZANNPAY menerima trx_id buatan toko; jaga tetap pendek dan aman."""

    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")
    text = "".join(ch if ch in allowed else "-" for ch in str(value or ""))
    return text.strip("-")[:64] or f"INV-{int(time.time())}"


async def _gateway_trx_id(db: Database, invoice: object, attempt: int = 1) -> str:
    """``trx_id`` gateway yang belum pernah dipakai transaksi lain.

    ``attempt`` membedakan percobaan ulang dalam detik yang sama, karena
    ZANNPAY menolak ``trx_id`` yang sudah dipakai (termasuk yang gagal).
    """

    stamp = int(time.time())
    base = _sanitize_trx_id(
        f"{invoice}-{stamp}" if attempt <= 1 else f"{invoice}-{stamp}-{attempt}"
    )
    candidate = base
    suffix = 1
    while (
        await db.fetchone(
            "SELECT 1 AS ada FROM zannpay_orders WHERE gateway_order_id = ? "
            "OR transaction_id = ? LIMIT 1",
            (candidate, candidate),
        )
        is not None
    ):
        suffix += 1
        tail = f"-{suffix}"
        candidate = base[: 64 - len(tail)] + tail
    return candidate


def _expired_time(deadline) -> str:
    """Pilih masa berlaku QRIS yang didukung ZANNPAY (30m/1h/24h)."""

    minutes = 30
    if deadline is not None:
        remaining = (deadline - now_utc()).total_seconds() / 60.0
        minutes = max(1, int(remaining))
    for limit, value in _EXPIRED_CHOICES:
        if minutes <= limit:
            return value
    return "24h"


def deadline_passed(
    order: Mapping[str, Any],
    transaction: "Mapping[str, Any] | None" = None,
) -> bool:
    """True bila batas waktu pesanan (atau QRIS) sudah lewat."""

    deadline = parse_dt(order.get("payment_deadline"))
    if transaction is not None:
        # Kolom ``expires_at`` sudah disimpan dalam bentuk UTC ISO.
        stamp = parse_dt(transaction.get("expires_at"))
        if stamp is not None and (deadline is None or stamp < deadline):
            deadline = stamp
    return deadline is not None and deadline <= now_utc()


async def _close_stale(
    db: Database, settings: Mapping[str, Any], row: Mapping[str, Any]
) -> None:
    """Batalkan transaksi lama agar tidak ada dua QRIS aktif (best effort)."""

    trx_id = str(row.get("gateway_order_id") or "").strip()
    if trx_id:
        paid_already = False
        try:
            current = await _run(settings, "get_status", trx_id)
            paid_already = normalize_status(getattr(current, "status", "")) == "paid"
        except ZannpayError as exc:
            logger.info("Cek status QRIS lama %s gagal: %s", trx_id, exc)
        if paid_already:
            # Jangan timpa baris yang ternyata sudah dibayar; biarkan job
            # sinkron melunasi pesanan lebih dulu.
            raise ZannpayError(
                "QRIS sebelumnya ternyata sudah lunas. Tunggu beberapa detik, "
                "lalu buka kembali info pembayaran."
            )
        try:
            await _run(settings, "cancel", trx_id)
        except ZannpayError as exc:
            logger.info("ZANNPAY tidak membatalkan QRIS lama %s: %s", trx_id, exc)
        except Exception:  # noqa: BLE001 - pembatalan lama tidak boleh menghalangi
            logger.info("Gagal membatalkan QRIS lama %s.", trx_id, exc_info=True)
    await db.execute(
        "UPDATE zannpay_orders SET status = 'expired', gateway_status = 'expired', "
        "updated_at = ? WHERE id = ? AND status = 'pending'",
        (utc_iso(), int(row["id"])),
    )


async def ensure_transaction(
    db: Database,
    order_kind: str,
    order: Mapping[str, Any],
    settings: Mapping[str, Any],
    method: Mapping[str, Any],
    payment_code: str = "",
) -> "dict[str, Any]":
    """Ambil transaksi aktif; buat baru bila belum ada/lewat waktu.

    ``payment_code`` memilih kanal dari daftar ``payment_methods`` (mis. QRIS,
    VA, atau e-wallet). Kosong berarti memakai kode bawaan pengaturan.
    """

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
        raise ZannpayError(
            "Merchant atau secret key ZANNPAY belum diisi admin. Pilih metode "
            "lain atau hubungi admin."
        )
    order_id = int(order["id"])
    deadline = parse_dt(order.get("payment_deadline"))
    if deadline is not None and deadline <= now_utc():
        raise ZannpayError(
            "Batas waktu pembayaran sudah lewat. Silakan buat pesanan baru."
        )
    amount = int(order.get("total_price") or 0)
    if amount <= 0:
        raise ZannpayError("Total pesanan tidak valid.")
    if amount < MIN_AMOUNT:
        raise ZannpayError(
            f"Nominal minimum QRIS ZANNPAY adalah {format_rupiah(MIN_AMOUNT)}."
        )

    existing = await db.fetchone(
        "SELECT * FROM zannpay_orders WHERE order_kind = ? AND order_id = ? "
        "AND status = 'pending'",
        (order_kind, order_id),
    )
    if existing is not None and not deadline_passed(order, existing):
        return dict(existing)
    if existing is not None:
        await _close_stale(db, settings, existing)

    callback = settings_service.callback_url(settings)
    if not callback:
        logger.warning(
            "ZANNPAY tanpa callback_url: isi WEBHOOK_URL atau ZANNPAY_CALLBACK_URL."
        )
    expired_time = _expired_time(deadline)
    note = f"Pembayaran {order.get('invoice')}"

    transaction = None
    trx_id = ""
    for attempt in range(1, 4):
        trx_id = await _gateway_trx_id(db, order.get("invoice"), attempt)
        try:
            transaction = await _run(
                settings,
                "create_qris",
                trx_id,
                amount,
                callback_url=callback,
                note=note,
                expired_time=expired_time,
                type_fee=settings_service.type_fee(settings),
                payment=payment_code
                or settings_service.payment_code(settings),
            )
            break
        except ZannpayError as exc:
            message = str(exc).lower()
            reused = "sudah digunakan" in message or "duplicate" in message
            if reused and attempt < 3:
                continue
            logger.warning(
                "ZANNPAY gagal membuat QRIS %s: %s", order.get("invoice"), exc
            )
            raise ZannpayError(f"Pembayaran otomatis gagal dibuat: {exc}") from exc
    if transaction is None:  # pragma: no cover - loop selalu raise/break
        raise ZannpayError("Pembayaran otomatis gagal dibuat.")

    server_id = str(getattr(transaction, "trx_svr", "") or "").strip()
    if not server_id:
        raise ZannpayError("ZANNPAY tidak mengembalikan ID transaksi.")
    qr_content = str(getattr(transaction, "qr_content", "") or "").strip()
    qr_url = str(getattr(transaction, "qr_url", "") or "").strip()
    checkout_url = str(getattr(transaction, "checkout_url", "") or "").strip()
    if not (qr_content or qr_url or checkout_url):
        # Tanpa QR/link pembeli tidak bisa membayar. Batalkan agar tidak
        # menahan transaksi pending di akun merchant.
        try:
            await _run(settings, "cancel", trx_id)
        except Exception:  # noqa: BLE001
            logger.info("Gagal membatalkan QRIS tanpa gambar %s.", trx_id)
        raise ZannpayError("ZANNPAY tidak mengirim gambar QRIS. Coba lagi.")

    parsed_expiry = settings_service.parse_gateway_dt(
        getattr(transaction, "expired_at", "")
    )
    if parsed_expiry is None:
        parsed_expiry = now_utc() + timedelta(seconds=DEFAULT_TTL_SECONDS)
    if deadline is not None and deadline < parsed_expiry:
        parsed_expiry = deadline
    expires_at = utc_iso(parsed_expiry)

    pay_amount = int(getattr(transaction, "amount", 0) or amount)
    used_code = (
        str(payment_code or "").strip()
        or str(getattr(transaction, "method_code", "") or "").strip()
        or settings_service.payment_code(settings)
    )[:40]
    used_name = str(getattr(transaction, "method_name", "") or "").strip()[:80]
    now = utc_iso()
    await db.execute(
        """
        INSERT INTO zannpay_orders(
            order_kind, order_id, transaction_id, gateway_order_id, base_amount,
            pay_amount, qr_content, qr_url, checkout_url, payment_code,
            payment_name, status, gateway_status, method_id, method_label,
            expires_at, created_at, updated_at
        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 'pending', ?, ?, ?, ?, ?)
        ON CONFLICT(order_kind, order_id) DO UPDATE SET
            transaction_id   = excluded.transaction_id,
            gateway_order_id = excluded.gateway_order_id,
            base_amount      = excluded.base_amount,
            pay_amount       = excluded.pay_amount,
            qr_content       = excluded.qr_content,
            qr_url           = excluded.qr_url,
            checkout_url     = excluded.checkout_url,
            payment_code     = excluded.payment_code,
            payment_name     = excluded.payment_name,
            status           = 'pending',
            gateway_status   = 'pending',
            method_id        = excluded.method_id,
            method_label     = excluded.method_label,
            expires_at       = excluded.expires_at,
            paid_at          = NULL,
            created_at       = excluded.created_at,
            updated_at       = excluded.updated_at
        """,
        (
            order_kind,
            order_id,
            server_id,
            trx_id,
            amount,
            pay_amount,
            qr_content or None,
            qr_url or None,
            checkout_url or None,
            used_code or None,
            used_name or None,
            int(method.get("id") or 0) or None,
            str(method.get("label") or LABEL)[:120],
            expires_at,
            now,
            now,
        ),
    )
    row = await db.fetchone(
        "SELECT * FROM zannpay_orders WHERE order_kind = ? AND order_id = ?",
        (order_kind, order_id),
    )
    if row is None:  # pragma: no cover - proteksi tambahan
        raise ZannpayError("Transaksi QRIS gagal disimpan.")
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
    expected = int(row.get("pay_amount") or 0)
    paid_amount = int((status or {}).get("amount") or 0)
    if paid_amount and expected and paid_amount != expected:
        logger.warning(
            "Nominal ZANNPAY %s (%s) tidak sama dengan tagihan %s.",
            row.get("gateway_order_id"),
            paid_amount,
            expected,
        )
        await db.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) "
            "VALUES(?, ?, ?, ?)",
            (
                0,
                "zannpay_amount_mismatch",
                f"{row.get('gateway_order_id')} paid={paid_amount} "
                f"expected={expected}",
                now,
            ),
        )
        # Tandai baris agar job sinkron tidak mengirim peringatan berulang.
        await db.execute(
            "UPDATE zannpay_orders SET status = 'mismatch', gateway_status = 'paid', "
            "updated_at = ? WHERE id = ? AND status = 'pending'",
            (now, int(row["id"])),
        )
        if bot is not None and await db.claim_event(
            f"znp-mismatch:{row.get('gateway_order_id')}"
        ):
            await notify.notify_admins(
                bot,
                "⚠️ <b>Nominal QRIS ZANNPAY tidak cocok</b>\n\n"
                f"Transaksi: <code>{esc(row.get('gateway_order_id'))}</code>\n"
                f"Dibayar: <b>{format_rupiah(paid_amount)}</b>\n"
                f"Tagihan: <b>{format_rupiah(expected)}</b>\n\n"
                "Pesanan tidak dilunasi otomatis. Periksa dashboard ZANNPAY.",
            )
        return False

    pay_amount = paid_amount or expected
    method_label = str(row.get("method_label") or LABEL)
    method_id = int(row.get("method_id") or 0) or None

    late_order: "dict[str, Any] | None" = None
    order: "dict[str, Any] | None" = None
    async with db.transaction() as conn:
        cursor = await conn.execute(
            "UPDATE zannpay_orders SET status = 'paid', gateway_status = 'paid', "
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
                "Pembayaran ZANNPAY masuk setelah pesanan %s ditutup.",
                order["invoice"],
            )
            await conn.execute(
                "INSERT INTO audit_log(actor_id, action, detail, created_at) "
                "VALUES(?, ?, ?, ?)",
                (
                    0,
                    "zannpay_paid_late",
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
                "zannpay_paid",
                f"{order['invoice']} amount={pay_amount} "
                f"trx={row.get('transaction_id')}",
                now,
            ),
        )

    if late_order is not None:
        if bot is not None:
            await notify.notify_admins(
                bot,
                "⚠️ <b>Pembayaran QRIS ZANNPAY masuk setelah invoice ditutup</b>\n\n"
                f"Invoice: <code>{esc(late_order['invoice'])}</code>\n"
                f"Nominal: <b>{format_rupiah(pay_amount)}</b>\n"
                f"Status pesanan: {esc(late_order['payment_status'])}\n\n"
                "Periksa dashboard ZANNPAY dan tindak lanjuti manual "
                "(refund atau buat pesanan baru).",
            )
        return False

    if order_kind == "nokos":
        ok, message = await nokos_service.approve_payment(bot, db, order_id, 0)
    else:
        ok, message = await order_service.approve_payment(bot, db, order_id, 0)

    if bot is not None:
        await notify.notify_admins(
            bot,
            "⚡ <b>QRIS ZANNPAY Lunas</b>\n\n"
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
    row: Mapping[str, Any],
    data: Mapping[str, Any],
) -> "bool | None":
    """Terapkan satu status gateway. ``True`` bila baru dilunasi."""

    current = normalize_status(data.get("status"))
    if current == "paid":
        return True if await settle_paid(bot, db, row, data) else None
    if current in CLOSED_STATUSES:
        await db.execute(
            "UPDATE zannpay_orders SET status = ?, gateway_status = ?, "
            "updated_at = ? WHERE id = ? AND status = 'pending'",
            (current, current, utc_iso(), int(row["id"])),
        )
        return None
    # Status ``Pending`` dibiarkan apa adanya: ZANNPAY sendiri yang menentukan
    # kedaluwarsa. Menutup baris lebih awal bisa membuat pembayaran yang masuk
    # tepat di akhir masa berlaku tidak pernah dilunasi.
    return None


def _status_dict(status: Any) -> dict[str, Any]:
    return {
        "status": normalize_status(getattr(status, "status", "")),
        "amount": int(getattr(status, "amount", 0) or 0),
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
        "SELECT * FROM zannpay_orders WHERE order_kind = ? AND order_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (order_kind, int(order_id)),
    )
    if row is None:
        return False, "Transaksi QRIS belum dibuat. Buka kembali info pembayaran.", None
    if str(row["status"]) == "paid":
        return False, "Pembayaran QRIS ini sudah lunas.", dict(row)
    if str(row["status"]) == "mismatch":
        return (
            False,
            "Pembayaran diterima, tetapi nominalnya tidak sesuai tagihan. "
            "Admin sedang memeriksa transaksi ini.",
            dict(row),
        )
    if not is_ready(settings):
        return False, "QRIS ZANNPAY belum diaktifkan admin.", dict(row)
    try:
        status = await _run(settings, "get_status", str(row["gateway_order_id"]))
    except ZannpayError as exc:
        return False, f"Gagal memeriksa pembayaran: {exc}", dict(row)

    data = _status_dict(status)
    if data["status"] == "paid":
        settled = await settle_paid(bot, db, row, data)
        return (
            True,
            "Pembayaran diterima. Pesanan sedang diproses."
            if settled
            else "Pembayaran sudah tercatat sebelumnya.",
            dict(row),
        )
    if data["status"] in CLOSED_STATUSES:
        await _sync_row(bot, db, row, data)
        return (
            False,
            f"Transaksi QRIS {status_label(data['status']).lower()}. Silakan buat ulang.",
            dict(row),
        )
    if await _sync_row(bot, db, row, data):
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
            "SELECT * FROM zannpay_orders WHERE order_kind = ? AND order_id = ? "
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

        trx_id = str(row.get("gateway_order_id") or "").strip()
        if is_ready(settings) and trx_id:
            try:
                current = await _run(settings, "get_status", trx_id)
                if normalize_status(getattr(current, "status", "")) == "paid":
                    await settle_paid(bot, db, row, _status_dict(current))
                    return (
                        False,
                        "Pembayaran QRIS ternyata sudah diterima. Pesanan "
                        "diproses, QRIS tidak dibatalkan.",
                    )
            except ZannpayError as exc:
                logger.info("Cek status sebelum batal gagal: %s", exc)
            try:
                await _run(settings, "cancel", trx_id)
            except ZannpayError as exc:
                logger.info("ZANNPAY menolak pembatalan %s: %s", trx_id, exc)

        changed = await db.execute(
            "UPDATE zannpay_orders SET status = 'cancelled', "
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
        "SELECT * FROM zannpay_orders WHERE status = 'pending' "
        "ORDER BY id ASC LIMIT ?",
        (limit,),
    )
    settled = 0
    for row in rows:
        try:
            status = await _run(settings, "get_status", str(row["gateway_order_id"]))
        except ZannpayError as exc:
            logger.info("Cek status ZANNPAY %s gagal: %s", row["transaction_id"], exc)
            continue
        data = _status_dict(status)
        if await _sync_row(bot, db, row, data):
            settled += 1
    return settled


async def settle_webhook(
    bot, db: Database, trx_id: str, status: "Mapping[str, Any] | None" = None
) -> "tuple[bool, str]":
    """Lunasi transaksi dari webhook ZANNPAY (idempoten)."""

    reference = str(trx_id or "").strip()
    if not reference:
        return False, "Webhook tanpa trx_id."
    row = await db.fetchone(
        "SELECT * FROM zannpay_orders WHERE gateway_order_id = ? "
        "OR transaction_id = ? ORDER BY id DESC LIMIT 1",
        (reference, reference),
    )
    if row is None:
        return False, f"Tidak ada transaksi QRIS ZANNPAY untuk {reference}."
    if str(row["status"]) == "paid":
        return True, "Pembayaran sudah tercatat."
    if str(row["status"]) != "pending":
        # Pembeli membayar setelah QRIS dibatalkan/kedaluwarsa. Uang tetap harus
        # dilihat admin, jadi jangan diam-diam diabaikan.
        from services import notify

        if bot is not None and await db.claim_event(f"znp-closed:{reference}"):
            await notify.notify_admins(
                bot,
                "⚠️ <b>Pembayaran QRIS ZANNPAY setelah transaksi ditutup</b>\n\n"
                f"Transaksi: <code>{esc(reference)}</code>\n"
                f"Status transaksi: {esc(row['status'])}\n\n"
                "Periksa dashboard ZANNPAY dan tindak lanjuti manual.",
            )
        return False, "Transaksi sudah tidak aktif; admin diberi tahu."
    data = dict(status or {})
    data.setdefault("status", "paid")
    ok = await settle_paid(bot, db, dict(row), data)
    return ok, "Pembayaran diterima." if ok else "Pembayaran belum bisa dilunasi."


def payment_text(
    order: Mapping[str, Any], transaction: Mapping[str, Any], store: str
) -> str:
    """Teks instruksi pembayaran otomatis dari ZANNPAY."""

    amount = int(transaction.get("pay_amount") or order.get("total_price") or 0)
    deadline = fmt_deadline(
        transaction.get("expires_at"), order.get("payment_deadline")
    )
    checkout = str(transaction.get("checkout_url") or "").strip()
    has_qr = bool(
        str(transaction.get("qr_content") or transaction.get("qr_url") or "").strip()
    )
    channel = str(
        transaction.get("payment_name") or transaction.get("payment_code") or ""
    ).strip()
    lines = [
        f"⚡ <b>{esc(transaction.get('method_label') or LABEL)}</b>",
        "",
        f"🏪 Toko: <b>{esc(store)}</b>",
        f"Invoice: <code>{esc(order['invoice'])}</code>",
        f"Layanan: {esc(order.get('service_name') or '-')}",
        f"Nominal: <b>{format_rupiah(amount)}</b>",
    ]
    if channel and "QRIS" not in channel.upper():
        lines.append(f"Kanal: <b>{esc(channel)}</b>")
    lines.extend(
        [
            f"Status: <b>{esc(status_label(transaction.get('status')))}</b>",
            f"Batas Waktu: {deadline}",
            "",
            "<b>Cara bayar</b>",
        ]
    )
    if has_qr:
        lines.extend(
            [
                "1. Buka aplikasi bank atau e-wallet, pilih Scan QRIS.",
                "2. Scan gambar QR di atas. Nominal sudah terisi otomatis, jangan diubah.",
                "3. Setelah membayar, tekan tombol 🔄 CEK PEMBAYARAN.",
            ]
        )
    else:
        lines.extend(
            [
                "1. Buka tautan pembayaran di bawah ini.",
                "2. Ikuti instruksi kanal yang dipilih (VA, e-wallet, atau lainnya).",
                "3. Setelah membayar, tekan tombol 🔄 CEK PEMBAYARAN.",
            ]
        )
    lines.append(
        "Pembayaran dicek sistem tiap 20 detik; pesanan diproses tanpa menunggu admin."
    )
    if checkout:
        lines.append(f"Tautan/invoice: {esc(checkout)}")
    lines.extend(
        [
            "",
            f"Kode Transaksi: <code>{esc(transaction.get('transaction_id'))}</code>",
        ]
    )
    return "\n".join(lines)

__all__ = [
    "CHANNEL_PICKER",
    "CLOSED_STATUSES",
    "GatewayError",
    "LABEL",
    "MIN_AMOUNT",
    "active_transaction",
    "cancel_transaction",
    "channels",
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
