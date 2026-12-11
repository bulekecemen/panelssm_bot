"""Hierarki exception untuk klien ZANNPAY.

ZANNPAY memakai satu endpoint untuk semua aksi. Error dipetakan dari status HTTP
dan/atau field ``status: false`` pada body. Pemanggil cukup menangkap
``ZannpayError``.
"""

from __future__ import annotations

from typing import Any, Mapping


class ZannpayError(Exception):
    """Error dasar; menyimpan status HTTP, kode, dan payload asli."""

    def __init__(
        self,
        message: str,
        http_status: int = 0,
        code: str = "",
        retry_after: float = 0.0,
        payload: "Mapping[str, Any] | None" = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.http_status = http_status
        self.code = code
        self.retry_after = float(retry_after or 0.0)
        self.payload = dict(payload or {})

    def __str__(self) -> str:
        detail = f" [{self.code}]" if self.code else ""
        status = f" (HTTP {self.http_status})" if self.http_status else ""
        return f"{self.message}{detail}{status}"


class AuthenticationError(ZannpayError):
    """Merchant, secret key, atau signature ditolak (HTTP 400/403)."""


class NotFoundError(ZannpayError):
    """Transaksi tidak ditemukan (HTTP 404)."""


class RateLimited(ZannpayError):
    """Batas request per menit terlampaui (HTTP 429)."""


def _message(body: Mapping[str, Any], fallback: str) -> str:
    for key in ("message", "msg", "error", "pesan"):
        value = body.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return fallback


def error_from_response(
    http_status: int,
    body: "Mapping[str, Any] | None",
    retry_after: float = 0.0,
) -> ZannpayError:
    """Buat exception yang tepat dari status HTTP dan body JSON."""

    data = dict(body or {})
    message = _message(data, f"Permintaan gagal (HTTP {http_status}).")
    code = str(data.get("code") or "").strip()
    kwargs: "dict[str, Any]" = {
        "http_status": http_status,
        "code": code,
        "payload": data,
    }
    low = message.lower()
    if http_status in (400, 403):
        if "signature" in low or "merchant" in low or "secret" in low:
            return AuthenticationError(message, **kwargs)
        return ZannpayError(message, **kwargs)
    if http_status == 404:
        return NotFoundError(message, **kwargs)
    if http_status == 429:
        return RateLimited(message, retry_after=retry_after, **kwargs)
    return ZannpayError(message, **kwargs)


__all__ = [
    "AuthenticationError",
    "NotFoundError",
    "RateLimited",
    "ZannpayError",
    "error_from_response",
]
