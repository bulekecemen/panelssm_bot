"""Hierarki exception untuk klien TOKOSHOPP.

Semua error dipetakan dari HTTP status dan/atau field ``success: false`` pada
body. Pemanggil cukup menangkap ``TokoshoppError`` atau sub-kelas yang lebih
spesifik.
"""

from __future__ import annotations

from typing import Any, Mapping


class TokoshoppError(Exception):
    """Error dasar; menyimpan status HTTP, kode, dan payload asli."""

    def __init__(
        self,
        message: str,
        http_status: int = 0,
        code: str = "",
        payload: "Mapping[str, Any] | None" = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.http_status = http_status
        self.code = code
        self.payload = dict(payload or {})

    def __str__(self) -> str:
        detail = f" [{self.code}]" if self.code else ""
        status = f" (HTTP {self.http_status})" if self.http_status else ""
        return f"{self.message}{detail}{status}"


class ApiError(TokoshoppError):
    """Kesalahan umum dari API (termasuk HTTP 200 dengan ``success: false``)."""


class ValidationError(ApiError):
    """Parameter tidak valid (HTTP 400)."""


class AuthenticationError(ApiError):
    """API key atau token salah/kosong (HTTP 401)."""


class ForbiddenError(ApiError):
    """Akun tidak aktif atau QRIS ditutup sementara (HTTP 403)."""


class NotFoundError(ApiError):
    """Transaksi tidak ditemukan atau bukan milik key (HTTP 404)."""


class ConflictError(ApiError):
    """Konflik status transaksi (HTTP 409)."""


class PendingQrisExists(ConflictError):
    """Sudah ada QRIS pending; tunggu sampai dibayar/expired/dibatalkan."""


class OrderInProgress(ConflictError):
    """Order yang sama sedang diproses; ulangi dengan order_id yang sama."""


class OrderAlreadyUsed(ConflictError):
    """Order id sudah dipakai transaksi lain."""


class AlreadyPaid(ConflictError):
    """Transaksi sudah dibayar; pembatalan ditolak."""


class IdempotencyConflict(ConflictError):
    """Idempotency-Key sama dipakai dengan payload berbeda."""


class HolidayError(ApiError):
    """Withdraw manual ditutup karena libur (HTTP 423)."""


class VersionRequiredError(ApiError):
    """Header ``X-API-Version: v2`` belum dikirim (HTTP 426)."""


class RateLimited(ApiError):
    """Batas request per menit terlampaui (HTTP 429)."""

    def __init__(self, message: str, retry_after: float = 0.0, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.retry_after = retry_after


class ProviderError(ApiError):
    """Provider gagal menerima order withdraw (HTTP 502)."""


class QueueFullError(ApiError):
    """Antrean nominal penuh pada create payment (HTTP 503)."""


class InsufficientBalance(ApiError):
    """Saldo akun tidak mencukupi."""


class PaymentExpired(ApiError):
    """QRIS kedaluwarsa sebelum dibayar (hasil polling)."""


class PaymentCancelled(ApiError):
    """QRIS dibatalkan sebelum dibayar (hasil polling)."""


# Kode 409 yang punya sub-kelas khusus.
_CONFLICT_CODES = {
    "PENDING_QRIS_EXISTS": PendingQrisExists,
    "ORDER_IN_PROGRESS": OrderInProgress,
    "ORDER_ALREADY_USED": OrderAlreadyUsed,
    "ALREADY_PAID": AlreadyPaid,
    "IDEMPOTENCY_CONFLICT": IdempotencyConflict,
}


def _code(body: Mapping[str, Any]) -> str:
    for key in ("code", "error_code", "error"):
        value = body.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().upper()
    return ""


def _message(body: Mapping[str, Any], fallback: str) -> str:
    for key in ("message", "error", "pesan", "detail"):
        value = body.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return fallback


def error_from_response(
    http_status: int,
    body: "Mapping[str, Any] | None",
    retry_after: float = 0.0,
) -> TokoshoppError:
    """Buat exception yang tepat dari status HTTP dan body JSON."""

    data = dict(body or {})
    code = _code(data)
    message = _message(data, f"Permintaan gagal (HTTP {http_status}).")
    kwargs = {"http_status": http_status, "code": code, "payload": data}
    low = message.lower()

    if http_status == 400:
        if "saldo" in low:
            return InsufficientBalance(message, **kwargs)
        return ValidationError(message, **kwargs)
    if http_status == 401:
        return AuthenticationError(message, **kwargs)
    if http_status == 403:
        return ForbiddenError(message, **kwargs)
    if http_status == 404:
        return NotFoundError(message, **kwargs)
    if http_status == 409:
        cls = _CONFLICT_CODES.get(code, ConflictError)
        return cls(message, **kwargs)
    if http_status == 423:
        return HolidayError(message, **kwargs)
    if http_status == 426:
        return VersionRequiredError(message, **kwargs)
    if http_status == 429:
        return RateLimited(message, retry_after=retry_after, **kwargs)
    if http_status == 502:
        return ProviderError(message, **kwargs)
    if http_status == 503:
        return QueueFullError(message, **kwargs)
    if code in _CONFLICT_CODES:
        return _CONFLICT_CODES[code](message, **kwargs)
    return ApiError(message, **kwargs)
