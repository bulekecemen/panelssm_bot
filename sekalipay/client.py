"""Klien sinkron SekaliPay (framework-agnostic).

Endpoint:

* ``POST /api/v1/gateway/payment`` -- buat tagihan
* ``GET  /api/v1/gateway/payment/{merchant_ref_id}`` -- cek status
* ``GET  /api/v1/gateway/payment-methods`` -- daftar metode aktif

Dua mode autentikasi didukung:

* IP Whitelist (bawaan): ``X-API-Key`` + ``X-Signature`` = HMAC-SHA256 body
  mentah dengan secret key. GET tanpa signature.
* Enhanced HMAC: setiap request memakai ``X-Timestamp`` dan signature atas
  ``METHOD|PATH|PARAMS|TIMESTAMP``.

Modul ini mencoba IP Whitelist lebih dulu, lalu Enhanced HMAC bila server
menolak signature. Secret key tidak pernah dicetak ke log.

Secret key hanya dipakai untuk menandatangani ``POST`` (membuat/mengubah
tagihan) dan memeriksa webhook. ``GET`` cukup memakai ``X-API-Key``, jadi tes
koneksi tetap bisa dijalankan walau secret key belum diisi.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from typing import Any, Mapping
from urllib.parse import quote_plus, urlsplit

import httpx

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://sekalipay.com"
API_PREFIX = "api/v1/gateway"
# Mode autentikasi yang sudah terbukti bekerja, per API key (proses lokal).
_MODE_CACHE: "dict[str, str]" = {}


class SekalipayError(Exception):
    """Kesalahan API SekaliPay dengan pesan yang aman ditampilkan."""

    def __init__(self, message: str, code: str = "", data: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.data = data


def body_signature(secret: str, body: bytes) -> str:
    """HMAC-SHA256 heksadesimal dari body mentah."""

    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _php_urlencode(value: object) -> str:
    """encodeURIComponent + aturan PHP ``http_build_query``."""

    text = quote_plus(str(value), safe="-_.~")
    return text.replace("~", "%7E")


def _params_string(params: Mapping[str, Any]) -> str:
    """Gabungan parameter tingkat atas, diurutkan A-Z seperti PHP."""

    parts: "list[str]" = []

    def add(key: str, value: Any) -> None:
        if isinstance(value, str):
            value = value.strip()
        if value is None or value == "":
            return
        if isinstance(value, Mapping):
            for inner, inner_value in value.items():
                add(f"{key}[{inner}]", inner_value)
            return
        if isinstance(value, bool):
            value = 1 if value else 0
        parts.append(f"{_php_urlencode(key)}={_php_urlencode(value)}")

    for name in sorted(params):
        add(str(name), params[name])
    return "&".join(parts)


def enhanced_signature(
    secret: str, method: str, path: str, params: Mapping[str, Any], stamp: int
) -> str:
    """Signature mode Enhanced HMAC."""

    message = (
        f"{method.upper()}|{path.lstrip('/')}|{_params_string(params)}|{int(stamp)}"
    )
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()


class SekalipayClient:
    """Klien API SekaliPay untuk tagihan QRIS/VA/e-wallet."""

    def __init__(
        self,
        api_key: str,
        secret_key: str = "",
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 30.0,
        session: "httpx.Client | None" = None,
    ) -> None:
        self.api_key = str(api_key or "").strip()
        self.secret_key = str(secret_key or "").strip()
        if not self.api_key:
            raise ValueError("api_key wajib diisi.")
        self.base_url = str(base_url or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = float(timeout)
        self._http = session or httpx.Client(timeout=self.timeout)
        self.mode = _MODE_CACHE.get(self.api_key, "")

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "SekalipayClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------ transport
    def _send(
        self,
        method: str,
        path: str,
        payload: "dict[str, Any] | None" = None,
        mode: str = "",
    ) -> "tuple[int, dict[str, Any]]":
        """Kirim satu request dengan mode autentikasi tertentu."""

        body = (
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
            if payload is not None
            else b""
        )
        headers = {
            "Accept": "application/json",
            "X-API-Key": self.api_key,
        }
        chosen = mode or self.mode
        if payload is not None:
            headers["Content-Type"] = "application/json"
        needs_signature = payload is not None or chosen == "hmac"
        if needs_signature and not self.secret_key:
            raise SekalipayError(
                "Secret key SekaliPay belum diisi. Secret key wajib untuk "
                "membuat tagihan (signature POST).",
                "MISSING_SECRET_KEY",
            )
        if chosen == "hmac":
            stamp = int(time.time())
            headers["X-Timestamp"] = str(stamp)
            headers["X-Signature"] = enhanced_signature(
                self.secret_key, method, path, payload or {}, stamp
            )
        elif method == "POST":
            headers["X-Signature"] = body_signature(self.secret_key, body)
        try:
            response = self._http.request(
                method,
                f"{self.base_url}/{path.lstrip('/')}",
                content=body or None,
                headers=headers,
                timeout=self.timeout,
            )
        except httpx.TimeoutException as exc:
            raise SekalipayError("Timeout saat memanggil SekaliPay.") from exc
        except httpx.HTTPError as exc:
            raise SekalipayError(f"Gagal terhubung ke SekaliPay: {exc}") from exc
        try:
            data = response.json()
        except ValueError:
            data = {}
        return response.status_code, data if isinstance(data, dict) else {}

    def _request(
        self, method: str, path: str, payload: "dict[str, Any] | None" = None
    ) -> "dict[str, Any]":
        """Kirim request, pilih mode auth, dan kembalikan objek ``data``."""

        modes = [self.mode] if self.mode else ["ip", "hmac"]
        last: "SekalipayError | None" = None
        for attempt, mode in enumerate(modes):
            status, payload_data = self._send(method, path, payload, mode)
            code = str(
                payload_data.get("error_code") or payload_data.get("message") or ""
            ).strip()
            ok = 200 <= status < 300 and payload_data.get("status") is not False
            if ok:
                if mode != self.mode:
                    self.mode = mode
                    _MODE_CACHE[self.api_key] = mode
                data = payload_data.get("data")
                return data if isinstance(data, dict) else payload_data
            if status == 409 and code == "PAYMENT_ALREADY_EXISTS":
                data = payload_data.get("data")
                if isinstance(data, dict):
                    return data
            auth_error = status == 401 and (
                "SIGNATURE" in code.upper()
                or "HMAC" in code.upper()
                or "TIMESTAMP" in code.upper()
            )
            last = SekalipayError(code or f"HTTP {status}", code, payload_data.get("data"))
            if auth_error and attempt + 1 < len(modes) and not self.mode:
                logger.info("SekaliPay menolak mode %s, mencoba mode lain.", mode)
                continue
            raise last
        raise last or SekalipayError("Permintaan SekaliPay gagal.")

    # -------------------------------------------------------------- payment
    def payment_methods(self) -> "list[dict[str, Any]]":
        """Daftar metode pembayaran yang aktif di akun merchant."""

        data = self._request("GET", f"{API_PREFIX}/payment-methods")
        rows = data.get("data") if isinstance(data.get("data"), list) else data
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    def create_payment(
        self,
        merchant_ref_id: str,
        amount: int,
        payment_code: str,
        customer_name: str,
        customer_email: str,
        customer_phone: str,
        callback_url: str = "",
        return_url: str = "",
        note: str = "",
    ) -> "dict[str, Any]":
        """Buat tagihan baru; ``merchant_ref_id`` adalah kunci idempoten."""

        reference = str(merchant_ref_id or "").strip()
        if not reference:
            raise ValueError("merchant_ref_id wajib diisi.")
        nominal = int(amount)
        if nominal < 100:
            raise ValueError("amount minimal 100 rupiah.")
        payload: "dict[str, Any]" = {
            "merchant_ref_id": reference,
            "amount": nominal,
            "payment_code": str(payment_code or "QRIS").strip(),
            "customer_name": str(customer_name or "Pelanggan").strip()[:100],
            "customer_email": str(customer_email or "").strip()[:100],
            "customer_phone": str(customer_phone or "").strip()[:20],
        }
        if callback_url:
            payload["callback_url"] = str(callback_url).strip()[:500]
        if return_url:
            payload["return_url"] = str(return_url).strip()[:500]
        if note:
            payload["metadata"] = {"note": str(note)[:200]}
        data = self._request("POST", f"{API_PREFIX}/payment", payload)
        if not str(data.get("payment_link") or "").strip():
            raise SekalipayError("SekaliPay tidak mengembalikan payment_link.")
        return data

    def payment_status(self, merchant_ref_id: str) -> "dict[str, Any]":
        """Status terbaru satu tagihan."""

        reference = str(merchant_ref_id or "").strip()
        if not reference:
            raise ValueError("merchant_ref_id wajib diisi.")
        return self._request(
            "GET", f"{API_PREFIX}/payment/{quote_plus(reference, safe='-_')}"
        )


def base_path(value: str) -> str:
    """Path tanpa query untuk signature (dipakai uji)."""

    return urlsplit(value).path.lstrip("/")


__all__ = [
    "DEFAULT_BASE_URL",
    "SekalipayClient",
    "SekalipayError",
    "body_signature",
    "enhanced_signature",
]
