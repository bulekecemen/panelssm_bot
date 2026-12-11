"""Klien sinkron ZANNPAY v1 (framework-agnostic).

Semua aksi dikirim ke satu endpoint ``POST https://api.zannpay.com/v1`` dengan
body JSON. Field ``request`` menentukan aksi. Setiap request wajib memuat
``merchant`` dan ``signature``:

* ``new``/``status``/``cancel``: sha256(merchant + secret_key + trx_id)
* ``profile``: sha256(merchant + secret_key + pin)
* ``payment_methods``: sha256(merchant + secret_key)

Modul ini hanya bergantung pada ``httpx`` dan tidak pernah mencatat secret key
mentah.
"""

from __future__ import annotations

import hashlib
import logging
import time
from typing import Any, Mapping

import httpx

from .exceptions import RateLimited, ZannpayError, error_from_response
from .models import MerchantProfile, PaymentStatus, QrisTransaction, as_dict

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.zannpay.com/v1"
MIN_AMOUNT = 1_000
MAX_AMOUNT = 100_000_000
EXPIRED_VALUES = ("30m", "1h", "24h")
TYPE_FEE_VALUES = ("user", "merchant")
# Aksi daftar metode dibatasi 1 request / 2 menit per merchant.
METHODS_CACHE_SECONDS = 120.0

_METHODS_CACHE: "dict[str, tuple[float, list[dict[str, Any]]]]" = {}


def sign(merchant: str, secret_key: str, extra: str = "") -> str:
    """Signature SHA-256 huruf kecil dari ``merchant + secret + extra``."""

    raw = f"{str(merchant or '').strip()}{str(secret_key or '').strip()}{extra}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _retry_after(response: httpx.Response, body: Mapping[str, Any]) -> float:
    raw = response.headers.get("Retry-After")
    if not raw:
        raw = body.get("retry_after")
    try:
        return max(0.0, float(str(raw or 0)))
    except ValueError:
        return 0.0


class ZannpayClient:
    """Klien API ZANNPAY v1 untuk pembayaran otomatis."""

    def __init__(
        self,
        merchant: str,
        secret_key: str,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 30.0,
        session: "httpx.Client | None" = None,
    ) -> None:
        self.merchant = str(merchant or "").strip()
        self.secret_key = str(secret_key or "").strip()
        if not self.merchant:
            raise ValueError("merchant wajib diisi.")
        if not self.secret_key:
            raise ValueError("secret_key wajib diisi.")
        self.base_url = str(base_url or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = float(timeout)
        self._http = session or httpx.Client(timeout=self.timeout)

    # ------------------------------------------------------------ transport
    def _post(
        self, body: "dict[str, Any]", attempts: int = 1
    ) -> "dict[str, Any]":
        """Kirim satu aksi; ulangi hanya bila kena rate limit (429)."""

        url = self.base_url
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        attempts = max(1, int(attempts))
        last: "ZannpayError | None" = None
        for attempt in range(1, attempts + 1):
            try:
                response = self._http.post(
                    url, json=body, headers=headers, timeout=self.timeout
                )
            except httpx.TimeoutException as exc:
                raise ZannpayError("Timeout saat memanggil ZANNPAY.") from exc
            except httpx.HTTPError as exc:
                raise ZannpayError(f"Gagal terhubung ke ZANNPAY: {exc}") from exc

            try:
                data = response.json()
            except ValueError:
                data = {}
            payload = data if isinstance(data, dict) else {}
            if response.status_code >= 400:
                error = error_from_response(
                    response.status_code, payload, _retry_after(response, payload)
                )
            elif payload.get("status") is False:
                error = error_from_response(response.status_code, payload)
            else:
                return payload
            if (
                isinstance(error, RateLimited)
                and attempt < attempts
                and error.retry_after
            ):
                logger.info(
                    "ZANNPAY membatasi request; menunggu %.1f detik.",
                    error.retry_after,
                )
                time.sleep(min(error.retry_after, 30.0))
                last = error
                continue
            raise error
        raise last or ZannpayError("Permintaan ZANNPAY gagal.")

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "ZannpayClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------- payment
    def create_qris(
        self,
        trx_id: str,
        amount: object,
        callback_url: str = "",
        note: str = "",
        expired_time: str = "30m",
        type_fee: str = "merchant",
        payment: str = "QRISNB",
        return_url: str = "",
        customer_name: str = "",
        attempts: int = 2,
    ) -> QrisTransaction:
        """Buat transaksi QRIS baru lewat aksi ``new``."""

        invoice = str(trx_id or "").strip()
        if not invoice:
            raise ValueError("trx_id wajib diisi.")
        nominal = int(amount)
        if not MIN_AMOUNT <= nominal <= MAX_AMOUNT:
            raise ValueError(
                f"amount harus antara {MIN_AMOUNT} dan {MAX_AMOUNT} rupiah."
            )
        expired = str(expired_time or "30m").strip()
        if expired not in EXPIRED_VALUES:
            expired = "30m"
        fee_owner = str(type_fee or "merchant").strip().lower()
        if fee_owner not in TYPE_FEE_VALUES:
            fee_owner = "merchant"
        body: "dict[str, Any]" = {
            "request": "new",
            "merchant": self.merchant,
            "trx_id": invoice,
            "payment": str(payment or "QRISNB").strip() or "QRISNB",
            "amount": nominal,
            "note": str(note or f"Pembayaran {invoice}").strip()[:120],
            "expired_time": expired,
            "type_fee": fee_owner,
            "signature": sign(self.merchant, self.secret_key, invoice),
        }
        # callback_url tidak wajib untuk transaksi: tanpa URL publik, status
        # tetap dicek lewat polling. Jangan kirim string kosong karena
        # sebagian gateway menolaknya.
        callback = str(callback_url or "").strip()
        if callback:
            body["callback_url"] = callback
        if return_url:
            body["return_url"] = str(return_url).strip()
        if customer_name:
            body["customer_name"] = str(customer_name).strip()[:100]
        data = self._post(body, attempts=attempts)
        return QrisTransaction.from_dict(as_dict(data.get("data")))

    def get_status(self, trx_id: str) -> PaymentStatus:
        """Cek status transaksi lewat aksi ``status``."""

        invoice = str(trx_id or "").strip()
        if not invoice:
            raise ValueError("trx_id wajib diisi.")
        body = {
            "request": "status",
            "merchant": self.merchant,
            "trx_id": invoice,
            "signature": sign(self.merchant, self.secret_key, invoice),
        }
        data = self._post(body)
        return PaymentStatus.from_dict(as_dict(data.get("data")))

    def cancel(self, trx_id: str) -> "dict[str, Any]":
        """Batalkan transaksi yang masih ``Pending``."""

        invoice = str(trx_id or "").strip()
        if not invoice:
            raise ValueError("trx_id wajib diisi.")
        body = {
            "request": "cancel",
            "merchant": self.merchant,
            "trx_id": invoice,
            "signature": sign(self.merchant, self.secret_key, invoice),
        }
        return as_dict(self._post(body).get("data"))

    def profile(self, pin: str) -> MerchantProfile:
        """Ambil profil & saldo merchant (butuh PIN 6 digit)."""

        pin_text = str(pin or "").strip()
        body = {
            "request": "profile",
            "merchant": self.merchant,
            "pin": pin_text,
            "secret_key": self.secret_key,
            "signature": sign(self.merchant, self.secret_key, pin_text),
        }
        data = self._post(body)
        return MerchantProfile.from_dict(as_dict(data.get("data")))

    def payment_methods(self, panduan: bool = False) -> "list[dict[str, Any]]":
        """Daftar metode pembayaran (cache 2 menit sesuai batas API)."""

        fetched, cached = _METHODS_CACHE.get(self.merchant, (0.0, []))
        if cached and time.monotonic() - fetched < METHODS_CACHE_SECONDS:
            return cached
        body: "dict[str, Any]" = {
            "request": "payment_methods",
            "merchant": self.merchant,
            "signature": sign(self.merchant, self.secret_key),
        }
        if panduan:
            body["panduan"] = True
        data = self._post(body, attempts=1)
        rows = data.get("data")
        methods = (
            [dict(row) for row in rows if isinstance(row, Mapping)]
            if isinstance(rows, list)
            else []
        )
        _METHODS_CACHE[self.merchant] = (time.monotonic(), methods)
        return methods


__all__ = [
    "DEFAULT_BASE_URL",
    "EXPIRED_VALUES",
    "MAX_AMOUNT",
    "METHODS_CACHE_SECONDS",
    "MIN_AMOUNT",
    "ZannpayClient",
    "sign",
]
