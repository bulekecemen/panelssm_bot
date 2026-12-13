"""Webhook pembayaran generik untuk pesanan SMM dan nokos.

Modul ini menerima callback dari gateway pembayaran apa pun. Format payload
dibuat longgar karena tiap penyedia memakai nama field yang berbeda:

* referensi  : ``reference``, ``invoice``, ``merchant_ref``, ``external_id``
* status     : ``status``, ``payment_status``, ``transaction_status``
* nominal    : ``amount``, ``total``, ``nominal``, ``gross_amount``
* ID gateway : ``id``, ``transaction_id``, ``invoice_id``, ``trx_id``

Keamanan:

* Body mentah diverifikasi HMAC-SHA256 dengan ``PAY_WEBHOOK_SECRET``.
  Header ``X-Signature`` berisi ``sha256=<hex>`` (prefix opsional).
* Tanpa secret, endpoint menolak semua permintaan (503).
* Khusus provider ``zannpay``, signature memakai rumus resmi ZANNPAY
  ``sha256(merchant + secret_key + trx_id)`` dari body ``{"data": ...}``,
  bukan HMAC body.
* Signature salah ditolak (401) dan payload tidak diproses.

Aturan pemrosesan:

* Hanya status lunas yang mengubah pesanan: pesanan ditandai
  ``awaiting_verification`` lalu dilunasi lewat ``approve_payment`` yang sudah
  idempoten, sama seperti pembayaran QRIS otomatis lain.
* Status gagal/kedaluwarsa hanya menutup pesanan yang belum dibayar.
* Event yang sama (provider + referensi + status + ID gateway) dicatat sekali
  lewat ``fingerprint`` unik. Event status berikutnya tetap diterima.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
from typing import Any, Mapping

from database import Database
from utils.helpers import esc, utc_iso

logger = logging.getLogger(__name__)

SIGNATURE_HEADERS = (
    "X-Signature",
    "X-Webhook-Signature",
    "X-Callback-Signature",
    "X-Hub-Signature-256",
)
PROVIDER_RE = re.compile(r"^[a-z0-9_-]{1,32}$")

PAID_STATUSES = {
    "paid",
    "success",
    "settlement",
    "settled",
    "completed",
    "capture",
    "captured",
}
FAILED_STATUSES = {
    "failed",
    "failure",
    "expire",
    "expired",
    "cancel",
    "cancelled",
    "canceled",
    "deny",
    "denied",
}
PENDING_STATUSES = {"pending", "process", "processing", "authorize", "authorized"}
KNOWN_STATUSES = PAID_STATUSES | FAILED_STATUSES | PENDING_STATUSES

PROCESSED_PENDING = 0
PROCESSED_OK = 1
PROCESSED_DUPLICATE = 2
PROCESSED_UNMATCHED = 3
PROCESSED_ERROR = 4

REFERENCE_FIELDS = (
    "reference",
    "invoice",
    "merchant_ref",
    "external_id",
    "ref_id",
    "order_id",
)
STATUS_FIELDS = ("status", "payment_status", "transaction_status", "trx_status")
AMOUNT_FIELDS = (
    "amount",
    "total",
    "nominal",
    "gross_amount",
    "total_amount",
    "paid_amount",
)
EXTERNAL_FIELDS = ("id", "transaction_id", "invoice_id", "trx_id", "payment_id")


class WebhookError(Exception):
    """Payload webhook tidak valid; pesan aman ditampilkan ke admin."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def signature_matches(secret: str, header: str, body: bytes) -> bool:
    """True bila header sama dengan HMAC-SHA256 body memakai secret."""

    secret = str(secret or "").strip()
    header = str(header or "").strip()
    if not secret or not header:
        return False
    value = header.split("=", 1)[1].strip() if "=" in header else header
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, value.lower())


def token_matches(secret: str, token: str) -> bool:
    """True bila token yang dikirim sama persis dengan secret provider.

    Dipakai layanan web yang tidak bisa membuat HMAC dan hanya bisa mengirim
    token di header atau URL.
    """

    secret = str(secret or "").strip()
    token = str(token or "").strip()
    if not secret or not token:
        return False
    return hmac.compare_digest(secret, token)


def signature_from_headers(headers: Mapping[str, str]) -> str:
    for name in SIGNATURE_HEADERS:
        value = headers.get(name) or headers.get(name.lower())
        if value:
            return str(value)
    return ""


def status_group(status: str) -> str:
    """``paid``, ``failed``, ``pending``, atau ``unknown``."""

    value = str(status or "").strip().lower()
    if value in PAID_STATUSES:
        return "paid"
    if value in FAILED_STATUSES:
        return "failed"
    if value in PENDING_STATUSES:
        return "pending"
    return "unknown"


def _first(payload: Mapping[str, Any], names: tuple[str, ...]) -> str:
    for name in names:
        value = payload.get(name)
        if value not in (None, ""):
            return str(value).strip()
    return ""


def _amount(value: object) -> int:
    digits = "".join(ch for ch in str(value if value is not None else "") if ch.isdigit())
    return int(digits) if digits else 0


def parse_payload(provider: str, payload: Mapping[str, Any]) -> "dict[str, Any]":
    """Ambil field penting dari payload gateway apa pun."""

    if not isinstance(payload, Mapping):
        raise WebhookError("payload_invalid", "Payload bukan objek JSON.")
    merged = dict(payload)
    data = payload.get("data")
    if isinstance(data, Mapping):
        # Sebagian gateway membungkus field penting di dalam ``data``.
        for name in REFERENCE_FIELDS + STATUS_FIELDS + AMOUNT_FIELDS + EXTERNAL_FIELDS:
            if merged.get(name) in (None, "") and data.get(name) not in (None, ""):
                merged[name] = data.get(name)
    reference = _first(merged, REFERENCE_FIELDS).upper()
    if not reference:
        raise WebhookError(
            "payload_invalid",
            "Field referensi (reference/invoice/merchant_ref) wajib diisi.",
        )
    status = _first(merged, STATUS_FIELDS).lower()
    if not status:
        raise WebhookError("payload_invalid", "Field status wajib diisi.")
    if status not in KNOWN_STATUSES:
        logger.info("Status webhook pembayaran belum dikenal: %s", status)
    return {
        "provider": provider,
        "reference": reference,
        "status": status,
        "amount": _amount(_first(merged, AMOUNT_FIELDS)),
        "external_id": _first(merged, EXTERNAL_FIELDS),
        "fingerprint": (
            f"{provider}:{reference}:{status}:{_first(merged, EXTERNAL_FIELDS)}"
        ),
        "payload": merged,
    }


async def record(
    db: Database,
    parsed: "dict[str, Any] | None",
    raw: str,
    signature_ok: bool,
    error: "str | None" = None,
) -> "tuple[int, bool]":
    """Simpan event webhook; kembalikan ``(log_id, duplikat)``."""

    fingerprint = (
        parsed["fingerprint"]
        if parsed is not None
        else f"invalid:{utc_iso()}:{raw[:40]}"
    )
    inserted = (
        await db.execute(
            "INSERT OR IGNORE INTO pay_webhooks("
            "provider, event, fingerprint, reference, external_id, status, amount, "
            "signature_ok, processed, error, payload, created_at"
            ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                (parsed or {}).get("provider") or "",
                (parsed or {}).get("status") or "",
                fingerprint,
                (parsed or {}).get("reference") or None,
                (parsed or {}).get("external_id") or None,
                (parsed or {}).get("status") or None,
                int((parsed or {}).get("amount") or 0),
                1 if signature_ok else 0,
                PROCESSED_ERROR if (error or not signature_ok) else PROCESSED_PENDING,
                (error or "")[:500] or None,
                raw[:4000],
                utc_iso(),
            ),
        )
        == 1
    )
    row = await db.fetchone(
        "SELECT id FROM pay_webhooks WHERE fingerprint = ?", (fingerprint,)
    )
    if row is None:  # pragma: no cover - proteksi tambahan
        raise WebhookError("database_error", "Log webhook gagal disimpan.")
    return int(row["id"]), not inserted


async def _mark(
    db: Database, log_id: int, processed: int, error: "str | None" = None
) -> None:
    await db.execute(
        "UPDATE pay_webhooks SET processed = ?, error = ?, processed_at = ? "
        "WHERE id = ?",
        (processed, (error or "")[:500] or None, utc_iso(), int(log_id)),
    )


async def _notify(bot, db: Database, chat_id: int, key: str, text: str) -> None:
    if bot is None or not chat_id:
        return
    if not await db.claim_event(key):
        return
    try:
        await bot.send_message(int(chat_id), text, parse_mode="HTML")
    except Exception:  # noqa: BLE001 - notifikasi gagal bukan alasan rollback
        await db.release_event(key)
        logger.exception("Notifikasi webhook pembayaran gagal dikirim.")


async def _find_order(db: Database, reference: str) -> "dict[str, Any] | None":
    for table in ("orders", "nokos_orders"):
        row = await db.fetchone(
            f"SELECT * FROM {table} WHERE invoice = ? LIMIT 1", (reference,)
        )
        if row is not None:
            order = dict(row)
            order["_table"] = table
            order["_kind"] = "nokos" if table == "nokos_orders" else "smm"
            return order
    return None


async def _settle(
    db: Database, bot, order: "dict[str, Any]", parsed: "dict[str, Any]"
) -> "tuple[int, str]":
    from services import nokos as nokos_service
    from services import orders as order_service

    table = order["_table"]
    kind = order["_kind"]
    order_id = int(order["id"])
    expected = int(order.get("pay_amount") or order.get("total_price") or 0)
    amount = int(parsed.get("amount") or 0)
    if amount and expected and amount != expected:
        return PROCESSED_ERROR, (
            f"Nominal webhook {amount} tidak sama dengan tagihan {expected}; "
            "pesanan tidak dilunasi."
        )

    handler = nokos_service if kind == "nokos" else order_service
    now = utc_iso()
    late = False
    async with db.transaction() as conn:
        cursor = await conn.execute(f"SELECT * FROM {table} WHERE id = ?", (order_id,))
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            return PROCESSED_UNMATCHED, "Pesanan tidak ditemukan."
        current = dict(row)

        if current["payment_status"] == "paid":
            return PROCESSED_DUPLICATE, "Pesanan sudah lunas."
        if current["payment_status"] in ("expired", "canceled"):
            late = True
            await conn.execute(
                "INSERT INTO audit_log(actor_id, action, detail, created_at) "
                "VALUES(?, ?, ?, ?)",
                (
                    0,
                    "pay_webhook_paid_late",
                    f"{current['invoice']} amount={amount} "
                    f"status={current['payment_status']}",
                    now,
                ),
            )
        elif current["payment_status"] == "awaiting_verification":
            pass
        else:
            cursor = await conn.execute(
                f"UPDATE {table} SET payment_status = 'awaiting_verification', "
                "order_status = 'waiting_verification', admin_note = NULL, "
                "payment_url = COALESCE(payment_url, ?), updated_at = ? "
                "WHERE id = ? AND payment_status IN "
                "('pending_payment', 'rejected', 'resend_requested')",
                (parsed["external_id"] or None, now, order_id),
            )
            changed = cursor.rowcount == 1
            await cursor.close()
            if not changed:
                return PROCESSED_UNMATCHED, (
                    "Status pesanan tidak menerima pelunasan otomatis: "
                    f"{current['payment_status']}."
                )

            payments_table = "nokos_payments" if kind == "nokos" else "payments"
            attempt = int(
                await _scalar(
                    conn,
                    f"SELECT COUNT(*) FROM {payments_table} WHERE order_id = ?",
                    (order_id,),
                )
            ) + 1
            label = f"Pembayaran Otomatis ({parsed['provider'].title()})"[:120]
            if kind == "nokos":
                await conn.execute(
                    "INSERT INTO nokos_payments(order_id, method_id, method_label, "
                    "amount, proof_type, attempt, status, submitted_at) "
                    "VALUES(?, ?, ?, ?, 'qris', ?, 'waiting', ?)",
                    (
                        order_id,
                        current.get("method_id"),
                        label,
                        amount or expected,
                        attempt,
                        now,
                    ),
                )
            else:
                await conn.execute(
                    "INSERT INTO payments(order_id, method_id, method_label, "
                    "amount, proof_type, attempt, status, submitted_at) "
                    "VALUES(?, ?, ?, ?, 'qris', ?, 'waiting', ?)",
                    (order_id, None, label, amount or expected, attempt, now),
                )

    if late:
        await _notify(
            bot,
            db,
            int(order["user_telegram_id"]),
            f"pay-wh:{parsed['reference']}:late",
            "ℹ️ <b>Pembayaran Diterima Setelah Batas</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n\n"
            "Admin sudah diberi tahu dan akan menghubungi kamu.",
        )
        return PROCESSED_OK, "Pesanan sudah ditutup; admin diberi tahu."

    if bot is None:
        return PROCESSED_ERROR, "Bot tidak aktif; pembayaran belum diteruskan."

    ok, message = await handler.approve_payment(bot, db, order_id, 0)
    if not ok:
        return PROCESSED_ERROR, message
    return PROCESSED_OK, message


async def _scalar(conn, query: str, params: tuple) -> object:
    cursor = await conn.execute(query, params)
    row = await cursor.fetchone()
    await cursor.close()
    if row is None:
        return 0
    return row[0]


async def process(
    db: Database, bot, parsed: "dict[str, Any]"
) -> "tuple[int, str]":
    """Proses satu event webhook pembayaran."""

    # Deposit otomatis dicocokkan lebih dulu lewat referensi gateway.
    from services import deposit_pay

    deposit_result = await deposit_pay.settle_reference(
        db,
        bot,
        parsed["provider"],
        parsed["reference"],
        parsed["status"],
        parsed["amount"],
    )
    if deposit_result is not None:
        ok, message = deposit_result
        return (PROCESSED_OK if ok else PROCESSED_ERROR), message

    group = status_group(parsed["status"])
    order = await _find_order(db, parsed["reference"])
    if order is None:
        return PROCESSED_UNMATCHED, (
            f"Tidak ada pesanan dengan referensi {parsed['reference']}."
        )

    if group == "paid":
        return await _settle(db, bot, order, parsed)

    if group == "failed":
        if str(order["payment_status"]) != "pending_payment":
            return PROCESSED_OK, "Pesanan tidak dalam status menunggu pembayaran."
        table = order["_table"]
        now = utc_iso()
        async with db.transaction() as conn:
            cursor = await conn.execute(
                f"UPDATE {table} SET payment_status = 'expired', "
                "order_status = 'payment_expired', updated_at = ? "
                "WHERE id = ? AND payment_status = 'pending_payment'",
                (now, int(order["id"])),
            )
            changed = cursor.rowcount == 1
            await cursor.close()
        if not changed:
            return PROCESSED_OK, "Pesanan sudah diproses."
        await _notify(
            bot,
            db,
            int(order["user_telegram_id"]),
            f"pay-wh:{parsed['reference']}:{parsed['status']}",
            "❌ <b>Pembayaran Tidak Berhasil</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Status: {esc(parsed['status'])}\n\n"
            "Silakan buat pembayaran baru atau hubungi admin.",
        )
        return PROCESSED_OK, f"Pesanan ditandai {parsed['status']}."

    return PROCESSED_OK, "Status masih menunggu; pesanan belum diubah."


async def _ingest_zannpay(
    db: Database, bot, payload: Mapping[str, Any], raw: str
) -> "tuple[int, int, str]":
    """Webhook ZANNPAY: signature ``sha256(merchant + secret + trx_id)``.

    ZANNPAY mengirim body ``{"data": {...}}``. Signature tidak memakai HMAC
    body, jadi verifikasi memakai rumus resmi ZANNPAY dan bukan
    ``PAY_WEBHOOK_SECRET``.
    """

    from services import zannpay_flow, zannpay_pay
    from zannpay import sign

    settings = await db.get_settings()
    merchant = zannpay_pay.merchant(settings)
    secret = zannpay_pay.secret_key(settings)
    if not merchant or not secret:
        return 503, 0, "Merchant atau secret key ZANNPAY belum diatur."

    data = payload.get("data") if isinstance(payload.get("data"), Mapping) else payload
    fields = dict(data) if isinstance(data, Mapping) else {}
    trx_id = str(fields.get("trx_id") or "").strip()
    if not trx_id:
        return 400, 0, "Field trx_id wajib diisi."
    signature = str(fields.get("signature") or "").strip().lower()
    valid = hmac.compare_digest(sign(merchant, secret, trx_id), signature)

    status = str(fields.get("status") or "").strip().lower()
    amount = _amount(fields.get("amount"))
    trx_svr = str(fields.get("trx_svr") or "").strip()
    parsed = {
        "provider": "zannpay",
        "reference": trx_id,
        "status": status,
        "amount": amount,
        "external_id": trx_svr,
        "fingerprint": f"zannpay:{trx_id}:{status}:{trx_svr}",
        "payload": fields,
    }
    log_id, duplicate = await record(
        db,
        parsed,
        raw,
        valid,
        error=None if valid else "Signature ZANNPAY tidak valid.",
    )
    if not valid:
        return 401, log_id, "Signature tidak valid."
    if duplicate:
        log = await db.fetchone("SELECT * FROM pay_webhooks WHERE id = ?", (log_id,))
        if log is not None and int(log["processed"]) in (PROCESSED_OK, PROCESSED_DUPLICATE):
            await _mark(db, log_id, PROCESSED_DUPLICATE)
            return 200, log_id, "Webhook sudah diproses."

    # Pesanan katalog SKP memakai tabel gateway sendiri.
    from services import skp_pay

    skp_result = await skp_pay.settle_reference(
        db, bot, "zannpay", trx_id, status, amount
    )
    if skp_result is not None:
        ok, message = skp_result
        await _mark(db, log_id, PROCESSED_OK if ok else PROCESSED_ERROR, None if ok else message)
        return 200, log_id, message

    # Tagihan deposit otomatis memakai tabelnya sendiri.
    from services import deposit_pay

    deposit_result = await deposit_pay.settle_reference(
        db, bot, "zannpay", trx_id, status, amount
    )
    if deposit_result is not None:
        ok, message = deposit_result
        await _mark(db, log_id, PROCESSED_OK if ok else PROCESSED_ERROR, None if ok else message)
        return 200, log_id, message

    group = status_group(status)
    if group == "paid":
        ok, message = await zannpay_flow.settle_webhook(
            bot, db, trx_id, {"status": "paid", "amount": amount}
        )
        await _mark(db, log_id, PROCESSED_OK if ok else PROCESSED_ERROR, None if ok else message)
        return 200, log_id, message
    if group == "failed":
        await db.execute(
            "UPDATE zannpay_orders SET status = 'expired', gateway_status = ?, "
            "updated_at = ? WHERE gateway_order_id = ? AND status = 'pending'",
            (status, utc_iso(), trx_id),
        )
        await _mark(db, log_id, PROCESSED_OK)
        return 200, log_id, f"Transaksi ditandai {status}."
    await _mark(db, log_id, PROCESSED_OK)
    return 200, log_id, "Status masih menunggu; pesanan belum diubah."


async def _ingest_sekalipay(
    db: Database, bot, payload: Mapping[str, Any], raw: str, signature: str
) -> "tuple[int, int, str]":
    """Webhook SekaliPay: ``X-Signature`` = HMAC-SHA256 body mentah.

    Secret key diambil dari pengaturan gateway (menu SekaliPay), bukan dari
    ``PAY_WEBHOOK_SECRETS``, supaya admin hanya mengisi satu nilai.
    """

    from services import sekalipay_flow, sekalipay_pay

    settings = await db.get_settings()
    secret = sekalipay_pay.webhook_secret(settings)
    if not secret:
        return 503, 0, "Secret key SekaliPay belum diatur."
    inner = payload.get("data")
    if isinstance(inner, Mapping):
        # Format event lama membungkus field penting di dalam ``data``.
        payload = inner

    valid = signature_matches(secret, signature, raw.encode())
    reference = str(
        payload.get("merchant_ref_id") or payload.get("ref_id") or ""
    ).strip()
    status = str(payload.get("status") or "").strip().lower()
    invoice = str(payload.get("invoice") or "").strip()
    amount = _amount(payload.get("amount"))
    parsed = {
        "provider": "sekalipay",
        "reference": reference.upper(),
        "status": status,
        "amount": amount,
        "external_id": invoice,
        "fingerprint": (
            f"sekalipay:{reference}:{status}:{invoice}:{1 if valid else 0}"
        ),
        "payload": dict(payload),
    }
    log_id, duplicate = await record(
        db,
        parsed if reference else None,
        raw,
        valid,
        error=None if valid else "Signature SekaliPay tidak valid.",
    )
    if not valid:
        return 401, log_id, "Signature tidak valid."
    if not reference:
        await _mark(db, log_id, PROCESSED_ERROR, "merchant_ref_id kosong.")
        return 400, log_id, "Field merchant_ref_id wajib diisi."
    if duplicate:
        log = await db.fetchone("SELECT * FROM pay_webhooks WHERE id = ?", (log_id,))
        if log is not None and int(log["processed"]) in (
            PROCESSED_OK,
            PROCESSED_DUPLICATE,
        ):
            await _mark(db, log_id, PROCESSED_DUPLICATE)
            return 200, log_id, "Webhook sudah diproses."

    # Pesanan katalog SKP memakai tabel gateway sendiri.
    from services import skp_pay

    skp_result = await skp_pay.settle_reference(
        db, bot, "sekalipay", reference, status, amount
    )
    if skp_result is not None:
        ok, message = skp_result
        await _mark(
            db, log_id, PROCESSED_OK if ok else PROCESSED_ERROR, None if ok else message
        )
        return 200, log_id, message

    # Tagihan deposit otomatis memakai tabelnya sendiri.
    from services import deposit_pay

    deposit_result = await deposit_pay.settle_reference(
        db, bot, "sekalipay", reference, status, amount
    )
    if deposit_result is not None:
        ok, message = deposit_result
        await _mark(
            db, log_id, PROCESSED_OK if ok else PROCESSED_ERROR, None if ok else message
        )
        return 200, log_id, message

    ok, message = await sekalipay_flow.settle_webhook(bot, db, reference, payload)
    await _mark(db, log_id, PROCESSED_OK if ok else PROCESSED_ERROR, None if ok else message)
    return 200, log_id, message


async def ingest(
    db: Database,
    bot,
    provider: str,
    payload: object,
    raw: str,
    secret: str,
    signature: str,
    token: str = "",
) -> "tuple[int, int, str]":
    """Catat lalu proses satu webhook; kembalikan ``(http, log_id, pesan)``.

    Keamanan: signature HMAC body **atau** token yang sama dengan secret
    provider. Token dipakai layanan web yang tidak bisa membuat HMAC.
    """

    provider = str(provider or "generic").strip().lower()
    if not PROVIDER_RE.match(provider):
        return 400, 0, "Nama provider tidak valid."

    if provider == "zannpay":
        body = payload if isinstance(payload, Mapping) else {}
        return await _ingest_zannpay(db, bot, body, raw)

    if provider == "sekalipay":
        body = payload if isinstance(payload, Mapping) else {}
        return await _ingest_sekalipay(db, bot, body, raw, signature)

    if not secret:
        return 503, 0, "PAY_WEBHOOK_SECRET belum diatur."
    if not (
        signature_matches(secret, signature, raw.encode())
        or token_matches(secret, token)
    ):
        log_id, _ = await record(
            db,
            {"provider": provider, "fingerprint": f"bad-sig:{utc_iso()}"},
            raw,
            False,
            error="Signature tidak valid; payload tidak diproses.",
        )
        return 401, log_id, "Signature tidak valid."

    try:
        parsed = parse_payload(provider, payload if isinstance(payload, Mapping) else {})
    except WebhookError as exc:
        log_id, _ = await record(db, None, raw, True, error=exc.message)
        return 400, log_id, exc.message

    log_id, duplicate = await record(db, parsed, raw, True)
    log = await db.fetchone("SELECT * FROM pay_webhooks WHERE id = ?", (log_id,))
    if log is None:  # pragma: no cover
        return 500, log_id, "Log webhook hilang."
    if duplicate and int(log["processed"]) in (PROCESSED_OK, PROCESSED_DUPLICATE):
        await _mark(db, log_id, PROCESSED_DUPLICATE)
        return 200, log_id, "Webhook sudah diproses."

    try:
        processed, message = await process(db, bot, parsed)
    except Exception as exc:  # noqa: BLE001 - simpan alasan, jangan mengaku sukses
        logger.exception("Pemrosesan webhook pembayaran gagal.")
        await _mark(db, log_id, PROCESSED_ERROR, str(exc))
        return 500, log_id, "Gagal memproses webhook."

    await _mark(db, log_id, processed, None if processed == PROCESSED_OK else message)
    if processed == PROCESSED_UNMATCHED:
        return 404, log_id, message
    if processed == PROCESSED_ERROR:
        return 500, log_id, message
    return 200, log_id, message
