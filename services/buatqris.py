"""Integrasi Open API BuatQris (QRIS dinamis + verifikasi otomatis).

Alur:

1. Pembeli memilih metode pembayaran berjenis ``qris`` yang aktif di panel.
2. Bila integrasi BuatQris aktif, bot memanggil ``api_create_qris`` dengan
   nominal pesanan lalu menyimpan ``transaction_id`` di tabel
   ``qris_transactions`` (satu baris per transaksi, unik).
3. Gambar QR dari respons (``qr_url`` / ``qris_image``) dikirim ke pembeli.
4. Status lunas datang dari webhook bertanda tangan HMAC **atau** dari
   pengecekan berkala ``api_check_status`` (aman untuk VPS/Termux tanpa IP
   publik). Keduanya memanggil jalur pelunasan yang sama dan idempoten.
5. Pesanan hanya dilunasi sekali: klaim event ``buatqris:<id>`` + UPDATE
   bersyarat di ``confirm_online_payment``.

Catatan: ``qris_string``/``qris_url``/``direct_url`` dari API selalu null dan
tidak pernah dipakai. Yang dipakai hanya ``qr_url``, ``qris_image`` (data URI),
dan ``payment_url``.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import time
from datetime import timedelta
from pathlib import Path
from typing import Any, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from config import (
    BASE_DIR,
    BUATQRIS_ACCOUNT_ID,
    BUATQRIS_BASE_URL,
    BUATQRIS_ENABLED,
    BUATQRIS_FEE_BY,
    BUATQRIS_QRIS_METHOD,
    BUATQRIS_SECRET_TOKEN,
    BUATQRIS_SIGNING_SECRET,
    QR_IMAGE_DIR,
)
from utils.helpers import format_rupiah, now_utc, utc_iso

logger = logging.getLogger(__name__)

# Batas nominal yang diizinkan API (bisa berbeda tiap merchant, tapi ini
# default resmi dokumen). Nominal di luar rentang ditolak sebelum request.
MIN_AMOUNT = 1_000
MAX_AMOUNT = 5_000_000
# Jeda aman antar cek status untuk satu transaksi (batas API 1/20 detik).
CHECK_INTERVAL_SECONDS = 25
# Transaksi lebih tua dari ini tidak dicek lagi (order sudah kedaluwarsa).
PENDING_MAX_AGE = timedelta(hours=4)
TRUE_VALUES = {"1", "true", "yes", "on", "ya"}
FEE_BY_VALUES = ("user", "buyer")
QRIS_METHODS = ("", "qris_one", "qris_two", "qris_three", "qris_four")


class BuatQrisError(ValueError):
    """Request ditolak API atau konfigurasi belum lengkap."""


class BuatQrisRateLimit(BuatQrisError):
    """API membalas HTTP 429 / rate_limited; coba lagi nanti."""

    def __init__(self, message: str, retry_after: int = CHECK_INTERVAL_SECONDS) -> None:
        super().__init__(message)
        self.retry_after = int(retry_after)


def _flag(value: Any, default: bool = False) -> bool:
    text = str(value if value is not None else "").strip().lower()
    if not text:
        return default
    return text in TRUE_VALUES


def _resolve_path(raw: Any, default: Any) -> Path:
    path = Path(str(raw or default)).expanduser()
    if not path.is_absolute():
        path = BASE_DIR / path
    return path


def buatqris_config(settings: Mapping[str, Any]) -> "dict[str, Any]":
    """Konfigurasi efektif (panel admin menang atas ``.env``)."""

    enabled = _flag(settings.get("buatqris_enabled"), _flag(BUATQRIS_ENABLED))
    account_id = str(
        settings.get("buatqris_account_id") or BUATQRIS_ACCOUNT_ID or ""
    ).strip()
    secret = str(
        settings.get("buatqris_secret_token") or BUATQRIS_SECRET_TOKEN or ""
    ).strip()
    signing = str(
        settings.get("buatqris_signing_secret") or BUATQRIS_SIGNING_SECRET or ""
    ).strip()
    method = str(
        settings.get("buatqris_qris_method") or BUATQRIS_QRIS_METHOD or ""
    ).strip()
    if method not in QRIS_METHODS:
        method = ""
    fee_by = str(settings.get("buatqris_fee_by") or BUATQRIS_FEE_BY or "user").strip()
    if fee_by not in FEE_BY_VALUES:
        fee_by = "user"
    base_url = str(
        settings.get("buatqris_base_url") or BUATQRIS_BASE_URL or "https://api.buatqris.site"
    ).strip().rstrip("/")
    directory = _resolve_path(settings.get("qris_image_dir") or QR_IMAGE_DIR, QR_IMAGE_DIR)
    error = ""
    if enabled:
        if not account_id:
            error = "account_id BuatQris belum diisi."
        elif len(secret) < 20:
            error = "secret_token BuatQris belum diisi / kurang dari 20 karakter."
        elif not base_url.startswith("http"):
            error = "Base URL BuatQris tidak valid."
    return {
        "enabled": enabled and not error,
        "requested": enabled,
        "account_id": account_id,
        "secret_token": secret,
        "signing_secret": signing,
        "qris_method": method,
        "fee_by": fee_by,
        "test": _flag(settings.get("buatqris_test")),
        "callback_url": str(settings.get("buatqris_callback_url") or "").strip(),
        "base_url": base_url,
        "dir": directory,
        "error": error,
    }


# ------------------------------------------------------------------ HTTP client
def _post_form(url: str, fields: "dict[str, Any]", timeout: float = 25.0) -> "dict[str, Any]":
    body = urlencode({key: str(value) for key, value in fields.items()}).encode("utf-8")
    request = Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": "PENELSSMSTORE-Bot/1.0",
        },
    )
    try:
        with urlopen(request, timeout=timeout) as response:  # noqa: S310 - URL dari konfigurasi admin
            raw = response.read().decode("utf-8", errors="replace")
            code = int(getattr(response, "status", 200) or 200)
    except HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        code = int(exc.code or 0)
    except (URLError, TimeoutError, OSError) as exc:
        raise BuatQrisError(f"Tidak bisa menghubungi BuatQris: {exc}") from exc
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError as exc:
        raise BuatQrisError("Respons BuatQris bukan JSON.") from exc
    if not isinstance(payload, dict):
        raise BuatQrisError("Respons BuatQris tidak dikenali.")
    if code == 429 or str(payload.get("error") or "") == "rate_limited":
        retry = int(payload.get("retry_after") or CHECK_INTERVAL_SECONDS)
        raise BuatQrisRateLimit(
            str(payload.get("message") or "Batas cek status BuatQris tercapai."), retry
        )
    if payload.get("success") is not True:
        raise BuatQrisError(
            str(payload.get("message") or f"BuatQris menolak permintaan (HTTP {code}).")
        )
    data = payload.get("data")
    if not isinstance(data, dict):
        raise BuatQrisError("Respons BuatQris tidak memuat data transaksi.")
    return data


async def _call(cfg: Mapping[str, Any], fields: "dict[str, Any]") -> "dict[str, Any]":
    if not cfg["account_id"] or not cfg["secret_token"]:
        raise BuatQrisError("Kredensial BuatQris belum lengkap.")
    payload = {
        "account_id": cfg["account_id"],
        "secret_token": cfg["secret_token"],
        **fields,
    }
    return await asyncio.to_thread(_post_form, str(cfg["base_url"]), payload)


async def create_transaction(
    settings: Mapping[str, Any], amount: int, description: str, *, test: bool = False
) -> "dict[str, Any]":
    """Buat transaksi QRIS baru; mengembalikan ``data`` dari API."""

    cfg = buatqris_config(settings)
    if not cfg["requested"]:
        raise BuatQrisError("Integrasi BuatQris belum diaktifkan admin.")
    if cfg["error"]:
        raise BuatQrisError(cfg["error"])
    amount = int(amount)
    if amount < MIN_AMOUNT:
        raise BuatQrisError(
            f"Nominal {format_rupiah(amount)} di bawah batas minimum "
            f"QRIS otomatis ({format_rupiah(MIN_AMOUNT)})."
        )
    if amount > MAX_AMOUNT:
        raise BuatQrisError(
            f"Nominal {format_rupiah(amount)} melebihi batas maksimum "
            f"QRIS otomatis ({format_rupiah(MAX_AMOUNT)})."
        )
    fields: "dict[str, Any]" = {
        "action": "api_create_qris",
        "amount": amount,
        "description": str(description or "Pembayaran via API")[:100],
        "fee_by": cfg["fee_by"],
        "app_name": "PENELSSMSTORE",
        "app_version": "1.0",
    }
    if cfg["qris_method"]:
        fields["qris_method"] = cfg["qris_method"]
    if cfg["callback_url"]:
        fields["callback_url"] = cfg["callback_url"]
    if test or cfg["test"]:
        fields["test"] = "1"
    return await _call(cfg, fields)


async def check_transaction(
    settings: Mapping[str, Any], transaction_id: str
) -> "dict[str, Any]":
    """Cek status satu transaksi (maksimal 1 kali / 20 detik per transaksi)."""

    cfg = buatqris_config(settings)
    if not cfg["account_id"] or not cfg["secret_token"]:
        raise BuatQrisError("Kredensial BuatQris belum lengkap.")
    return await _call(
        cfg,
        {
            "action": "api_check_status",
            "transaction_id": str(transaction_id),
            "app_name": "PENELSSMSTORE",
        },
    )


# ------------------------------------------------------------------- webhook
def verify_signature(signing_secret: str, raw_body: bytes, header: str) -> bool:
    """Verifikasi ``X-BuatQris-Signature`` memakai body MENTAH."""

    secret = str(signing_secret or "").strip()
    supplied = str(header or "").strip()
    if not secret or not supplied or not raw_body:
        return False
    calculated = "sha256=" + hmac.new(
        secret.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(calculated, supplied)


def parse_event(payload: Any) -> "tuple[str, str, str]":
    """Ambil ``(event, transaction_id, status)`` dari body webhook."""

    if not isinstance(payload, Mapping):
        return "", "", ""
    event = str(payload.get("event") or "").strip().lower()
    transaction_id = str(
        payload.get("transaction_id")
        or payload.get("withdrawal_id")
        or payload.get("id")
        or ""
    ).strip()
    status = str(payload.get("status") or "").strip().lower()
    if not status and event.startswith("payment."):
        status = event.split(".", 1)[1]
    return event, transaction_id, status


# ------------------------------------------------------------------ penyimpanan
def _store_qr_image(
    cfg: Mapping[str, Any], data: Mapping[str, Any], kind: str, order_id: int, tx_id: str
) -> "str | None":
    """Simpan gambar QR dari ``qris_image`` (data URI) atau ``qr_url``.

    Bila keduanya gagal, ``None`` dikembalikan supaya pemanggil memakai URL
    sebagai ``photo`` (Telegram bisa mengambil URL langsung).
    """

    directory = Path(str(cfg["dir"]))
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        logger.warning("Folder gambar QRIS tidak bisa dibuat: %s", directory)

    raw_image = str(data.get("qris_image") or "").strip()
    if raw_image.startswith("data:"):
        try:
            header, _, encoded = raw_image.partition(",")
            if ";base64" in header:
                blob = base64.b64decode(encoded)
                target = directory / f"{kind}-{int(order_id)}-{tx_id}.png"
                target.write_bytes(blob)
                return str(target)
        except (ValueError, OSError):
            logger.warning("Gambar QRIS base64 gagal disimpan.", exc_info=True)

    url = str(data.get("qr_url") or "").strip()
    if url.startswith("http"):
        try:
            request = Request(url, headers={"User-Agent": "PENELSSMSTORE-Bot/1.0"})
            with urlopen(request, timeout=20) as response:  # noqa: S310 - URL dari API resmi
                blob = response.read()
            if blob:
                target = directory / f"{kind}-{int(order_id)}-{tx_id}.png"
                target.write_bytes(blob)
                return str(target)
        except (URLError, TimeoutError, OSError):
            logger.warning("Gambar QRIS dari URL gagal diunduh.", exc_info=True)
    return None


async def create_for_order(
    db, kind: str, order: Mapping[str, Any], amount: int
) -> "dict[str, Any]":
    """Buat transaksi QRIS untuk satu pesanan lalu simpan relasinya.

    ``amount`` adalah nominal yang diminta ke BuatQris (nominal pesanan).
    BuatQris menambahkan kode uniknya sendiri; nominal final
    (``total_amount``) disimpan sebagai ``pay_amount`` pesanan agar
    pencocokan mutasi dan tampilan struk tetap konsisten.
    """

    settings = await db.get_settings()
    cfg = buatqris_config(settings)
    if not cfg["enabled"]:
        raise BuatQrisError(cfg["error"] or "Integrasi BuatQris belum aktif.")
    invoice = str(order.get("invoice") or order.get("id"))
    data = await create_transaction(
        settings, int(amount), f"Pembayaran {invoice} - PENELSSMSTORE"
    )
    transaction_id = str(data.get("transaction_id") or "").strip()
    if not transaction_id:
        raise BuatQrisError("BuatQris tidak mengembalikan transaction_id.")
    total = int(data.get("total_amount") or amount)
    if total <= 0:
        total = int(amount)
    total_price = int(order.get("total_price") or 0)
    unique_code = max(0, total - total_price) if total_price else 0
    order_id = int(order["id"])
    try:
        image = await asyncio.to_thread(
            _store_qr_image, cfg, data, kind, order_id, transaction_id
        )
    except Exception:  # noqa: BLE001 - gambar opsional, transaksi tetap sah
        logger.warning("Gagal menyiapkan gambar QR BuatQris.", exc_info=True)
        image = None
    qr_url = str(data.get("qr_url") or "").strip()
    photo = image or (qr_url if qr_url.startswith("http") else None)
    now = utc_iso()
    table = "nokos_orders" if kind == "nokos" else "orders"
    async with db.transaction() as conn:
        await conn.execute(
            """
            INSERT INTO qris_transactions(
                transaction_id, order_kind, order_id, amount, total_amount,
                admin_fee, credit_amount, fee_by, qris_method, status,
                qr_url, payment_url, expired_at, is_test, raw,
                created_at, updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(transaction_id) DO UPDATE SET
                order_kind = excluded.order_kind,
                order_id = excluded.order_id,
                amount = excluded.amount,
                total_amount = excluded.total_amount,
                status = CASE WHEN qris_transactions.status = 'success'
                              THEN 'success' ELSE excluded.status END,
                qr_url = excluded.qr_url,
                payment_url = excluded.payment_url,
                expired_at = excluded.expired_at,
                updated_at = excluded.updated_at
            """,
            (
                transaction_id,
                kind,
                order_id,
                int(data.get("amount") or amount),
                total,
                int(data.get("admin_fee") or 0),
                int(data.get("credit_amount") or 0),
                str(data.get("fee_by") or cfg["fee_by"])[:10],
                str(data.get("qris_method") or cfg["qris_method"])[:20],
                qr_url,
                str(data.get("payment_url") or "").strip(),
                str(data.get("expired_at") or "").strip(),
                1 if data.get("is_test") else 0,
                json.dumps(data, ensure_ascii=False)[:4000],
                now,
                now,
            ),
        )
        await conn.execute(
            f"UPDATE {table} SET pay_amount = ?, unique_code = ?, "
            "payment_method = 'qris', qris_transaction_id = ?, "
            "qris_image = COALESCE(?, qris_image), updated_at = ? "
            "WHERE id = ?",
            (total, unique_code, transaction_id, photo, now, order_id),
        )
    logger.info(
        "QRIS BuatQris %s dibuat untuk %s (%s): %s",
        transaction_id,
        invoice,
        kind,
        format_rupiah(total),
    )
    return {
        "transaction_id": transaction_id,
        "amount": int(data.get("amount") or amount),
        "total_amount": total,
        "unique_code": unique_code,
        "qr_url": qr_url,
        "photo": photo,
        "payment_url": str(data.get("payment_url") or "").strip(),
        "expired_at": str(data.get("expired_at") or "").strip(),
        "is_test": bool(data.get("is_test")),
    }


async def _mark_transaction(db, transaction_id: str, status: str, *, paid: bool = False) -> None:
    now = utc_iso()
    if paid:
        await db.execute(
            "UPDATE qris_transactions SET status = 'success', paid_at = ?, "
            "updated_at = ? WHERE transaction_id = ? AND status <> 'success'",
            (now, now, transaction_id),
        )
        return
    await db.execute(
        "UPDATE qris_transactions SET status = ?, updated_at = ? "
        "WHERE transaction_id = ?",
        (status, now, transaction_id),
    )


async def apply_status(bot, db, transaction_id: str, status: str) -> "tuple[bool, str]":
    """Terapkan status transaksi QRIS ke pesanan (idempoten)."""

    transaction_id = str(transaction_id or "").strip()
    status = str(status or "").strip().lower()
    if not transaction_id:
        return False, "transaction_id kosong."
    row = await db.fetchone(
        "SELECT * FROM qris_transactions WHERE transaction_id = ?", (transaction_id,)
    )
    if row is None:
        return False, f"Transaksi QRIS {transaction_id} tidak dikenal."
    tx = dict(row)
    if status == "pending":
        return True, "Pembayaran masih menunggu."
    if status not in ("success", "expired", "failed"):
        return False, f"Status QRIS tidak dikenal: {status}."

    kind = str(tx.get("order_kind") or "smm")
    order_id = int(tx.get("order_id") or 0)
    table = "nokos_orders" if kind == "nokos" else "orders"
    order = await db.fetchone(
        f"SELECT * FROM {table} WHERE id = ?", (order_id,)
    )

    if status != "success":
        if str(tx.get("status")) == "success":
            return True, "Transaksi sudah lunas; status akhir tidak diubah."
        await _mark_transaction(db, transaction_id, status)
        logger.info("Transaksi QRIS %s berstatus %s.", transaction_id, status)
        return True, f"Transaksi QRIS ditandai {status}."

    if order is not None and str(order.get("payment_status")) == "paid":
        await _mark_transaction(db, transaction_id, "success", paid=True)
        return True, "Pesanan sudah lunas sebelumnya."

    key = f"buatqris:{transaction_id}"
    if not await db.claim_event(key):
        return True, "Pembayaran QRIS ini sudah diproses."
    await _mark_transaction(db, transaction_id, "success", paid=True)

    if order is None:
        await db.release_event(key)
        return False, "Pesanan untuk transaksi QRIS ini tidak ditemukan."

    label = f"QRIS Otomatis — {format_rupiah(tx.get('total_amount') or order.get('pay_amount'))}"
    try:
        if kind == "nokos":
            from services import nokos as nokos_service

            service = nokos_service
        else:
            from services import orders as order_service

            service = order_service
        ok, message = await service.confirm_online_payment(
            bot, db, order_id, label
        )
    except Exception as exc:  # noqa: BLE001 - jangan biarkan webhook crash
        logger.exception("Gagal melunasi order %s dari QRIS BuatQris.", order_id)
        await db.release_event(key)
        return False, f"Gagal melunasi pesanan: {exc}"
    if not ok:
        await db.release_event(key)
        logger.warning(
            "QRIS %s lunas tetapi order %s gagal dilunasi: %s",
            transaction_id,
            order_id,
            message,
        )
        return False, message
    return True, "Pembayaran QRIS diterima."


async def status_for_order(db, kind: str, order_id: int) -> "dict[str, Any] | None":
    """Ambil transaksi QRIS terakhir milik satu pesanan."""

    return await db.fetchone(
        "SELECT * FROM qris_transactions WHERE order_kind = ? AND order_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (kind, int(order_id)),
    )


async def refresh_order(bot, db, kind: str, order_id: int) -> "tuple[bool, str]":
    """Cek status transaksi QRIS pesanan ini sekarang (dipakai tombol pembeli)."""

    row = await status_for_order(db, kind, order_id)
    if row is None:
        return False, "Pesanan ini belum punya transaksi QRIS otomatis."
    tx = dict(row)
    if str(tx.get("status")) == "success":
        return True, "Pembayaran QRIS sudah diterima."
    settings = await db.get_settings()
    try:
        data = await check_transaction(settings, str(tx["transaction_id"]))
    except BuatQrisRateLimit as exc:
        return False, str(exc)
    except BuatQrisError as exc:
        return False, str(exc)
    return await apply_status(bot, db, str(tx["transaction_id"]), str(data.get("status") or ""))


async def sync_pending(bot, db, limit: int = 8) -> int:
    """Cek transaksi pending (pengganti webhook untuk Termux tanpa IP publik)."""

    settings = await db.get_settings()
    cfg = buatqris_config(settings)
    if not cfg["enabled"]:
        return 0
    oldest = utc_iso(now_utc() - PENDING_MAX_AGE)
    rows = await db.fetchall(
        "SELECT transaction_id FROM qris_transactions WHERE status = 'pending' "
        "AND created_at >= ? ORDER BY id ASC LIMIT ?",
        (oldest, int(limit)),
    )
    handled = 0
    for row in rows:
        transaction_id = str(row["transaction_id"])
        started = time.monotonic()
        try:
            data = await check_transaction(settings, transaction_id)
            ok, _ = await apply_status(
                bot, db, transaction_id, str(data.get("status") or "")
            )
            if ok:
                handled += 1
        except BuatQrisRateLimit:
            continue
        except BuatQrisError as exc:
            logger.warning("Cek QRIS %s gagal: %s", transaction_id, exc)
        except Exception:  # noqa: BLE001 - satu transaksi gagal, lanjut sisanya
            logger.exception("Cek QRIS %s gagal.", transaction_id)
        finally:
            # Hormati batas 1 cek / 20 detik per transaksi.
            elapsed = time.monotonic() - started
            if elapsed < 0.5 and len(rows) > 1:
                await asyncio.sleep(0.5)
    return handled
