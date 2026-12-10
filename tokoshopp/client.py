"""Klien sinkron TOKOSHOPP (framework-agnostic).

Modul ini hanya bergantung pada ``httpx`` (sudah dipakai project bot ini) dan
tidak mengimpor library bot apa pun. Semua pemanggilan memakai header
``x-api-key`` + ``X-API-Version: v2`` dan tidak pernah mencatat API key mentah.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections import deque
from typing import Any, Mapping

import httpx

from .exceptions import (
    ApiError,
    OrderInProgress,
    PendingQrisExists,
    RateLimited,
    error_from_response,
)
from .models import (
    Balance,
    DepositHistory,
    DepositRecord,
    HolidayStatus,
    PaymentStatus,
    QrisTransaction,
    Watermark,
    WithdrawHistory,
    WithdrawResult,
    WithdrawService,
    payload_data,
)
from .qris import mask_secret

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://tokoshopp.web.id"
API_VERSION = "v2"
MIN_AMOUNT = 1_000
MAX_AMOUNT = 1_000_000_000
ORDER_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

# Batas request per menit (path prefix, jumlah). Urutan dari paling spesifik.
_RATE_LIMITS = (
    ("/api/v1/withdraw/automatic", 15),
    ("/api/v1/withdraw/manual", 10),
    ("/api/v1/withdraw", 60),
    ("/api/payment/create", 20),
    ("/api/payment/", 30),
    ("/api/v1/deposit", 60),
    ("/api/payment/history", 60),
    ("/api/watermark", 60),
)


class _RateGuard:
    """Penjaga sederhana: satu jendela 60 detik per bucket."""

    def __init__(self) -> None:
        self._hits: "dict[str, deque[float]]" = {}

    def wait(self, bucket: str, limit: int) -> None:
        if limit <= 0:
            return
        now = time.monotonic()
        hits = self._hits.setdefault(bucket, deque())
        while hits and now - hits[0] >= 60.0:
            hits.popleft()
        if len(hits) >= limit:
            delay = 60.0 - (now - hits[0]) + 0.05
            logger.info("Batas %s tercapai; menunggu %.1f detik.", bucket, delay)
            time.sleep(max(delay, 0.05))
            now = time.monotonic()
            while hits and now - hits[0] >= 60.0:
                hits.popleft()
        hits.append(now)


def _bucket(path: str) -> "tuple[str, int]":
    for prefix, limit in _RATE_LIMITS:
        if path.startswith(prefix):
            return prefix, limit
    return "default", 60


def _validate_order_id(order_id: str) -> str:
    value = str(order_id or "").strip()
    if not ORDER_ID_RE.match(value):
        raise ValueError(
            "order_id harus 1-64 karakter: huruf, angka, titik, garis bawah, minus."
        )
    return value


def _validate_amount(amount: object) -> int:
    try:
        value = int(amount)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ValueError("amount harus berupa angka.") from exc
    if not MIN_AMOUNT <= value <= MAX_AMOUNT:
        raise ValueError(
            f"amount harus antara {MIN_AMOUNT} dan {MAX_AMOUNT} rupiah."
        )
    return value


def make_idempotency_key(prefix: str, key: "str | None" = None) -> str:
    """Buat (atau pakai ulang) Idempotency-Key."""

    if key:
        return str(key).strip()
    return f"{str(prefix or 'wd')[:16]}-{uuid.uuid4()}"


class TokoshoppClient:
    """Klien API Key TOKOSHOPP untuk pembayaran QRIS dan withdraw."""

    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 45.0,
        session: "httpx.Client | None" = None,
    ) -> None:
        key = str(api_key or "").strip()
        if not key:
            raise ValueError("api_key wajib diisi.")
        self.api_key = key
        self.base_url = str(base_url or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = float(timeout)
        self._http = session or httpx.Client(timeout=self.timeout)
        self._guard = _RateGuard()
        logger.debug("Klien TOKOSHOPP dibuat dengan key %s", mask_secret(key))

    # ------------------------------------------------------------ transport
    def _request(
        self,
        method: str,
        path: str,
        body: "Mapping[str, Any] | None" = None,
        extra_headers: "Mapping[str, str] | None" = None,
        use_key: bool = True,
        params: "Mapping[str, Any] | None" = None,
    ) -> "dict[str, Any]":
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-API-Version": API_VERSION,
        }
        if use_key:
            headers["x-api-key"] = self.api_key
        headers.update({k: v for k, v in (extra_headers or {}).items()})
        bucket, limit = _bucket(path)
        self._guard.wait(bucket, limit)
        url = f"{self.base_url}{path}"
        logger.debug("%s %s", method.upper(), path)
        try:
            response = self._http.request(
                method.upper(),
                url,
                json=dict(body) if body is not None else None,
                params=dict(params) if params else None,
                headers=headers,
                timeout=self.timeout,
            )
        except httpx.TimeoutException as exc:
            raise ApiError(f"Timeout saat memanggil {path}.") from exc
        except httpx.HTTPError as exc:
            raise ApiError(f"Gagal terhubung ke {path}: {exc}") from exc

        try:
            data = response.json()
        except ValueError:
            data = {}
        payload = data if isinstance(data, dict) else {}
        if response.status_code >= 400:
            retry_after = 0.0
            try:
                retry_after = float(response.headers.get("Retry-After", "0") or 0)
            except ValueError:
                retry_after = 0.0
            raise error_from_response(response.status_code, payload, retry_after)
        if payload.get("success") is False:
            raise error_from_response(response.status_code, payload)
        return payload

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "TokoshoppClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------- payment
    def create_payment(
        self, order_id: str, amount: object, attempts: int = 3
    ) -> QrisTransaction:
        """Buat QRIS. Retry memakai ``order_id`` dan ``amount`` yang sama."""

        oid = _validate_order_id(order_id)
        nominal = _validate_amount(amount)
        last_error: "Exception | None" = None
        for attempt in range(1, max(1, int(attempts)) + 1):
            try:
                data = self._request(
                    "POST", "/api/payment/create", {"order_id": oid, "amount": nominal}
                )
                record = QrisTransaction.from_dict(payload_data(data))
                if record.replayed:
                    logger.info("Create payment %s memakai hasil sebelumnya.", oid)
                return record
            except RateLimited as exc:
                last_error = exc
                if attempt >= attempts:
                    break
                time.sleep(exc.retry_after or 5.0)
            except (OrderInProgress, ApiError) as exc:
                last_error = exc
                permanent = (
                    exc.http_status in (400, 403, 426)
                    or isinstance(exc, PendingQrisExists)
                )
                if permanent or attempt >= attempts:
                    raise
                logger.info(
                    "Create payment %s gagal sementara (%s); ulangi dalam 3 detik.",
                    oid,
                    exc,
                )
                time.sleep(3.0)
        if isinstance(last_error, ApiError):
            raise last_error
        raise ApiError(f"Create payment gagal setelah {attempts} percobaan.")

    def get_payment_status(self, transaction_id: str) -> PaymentStatus:
        data = self._request(
            "POST",
            "/api/payment/status",
            {"transaction_id": str(transaction_id or "").strip()},
        )
        return PaymentStatus.from_dict(payload_data(data))

    def cancel_payment(
        self, transaction_id: "str | None" = None, order_id: "str | None" = None
    ) -> "dict[str, Any]":
        body: "dict[str, Any]" = {}
        if transaction_id:
            body["transaction_id"] = str(transaction_id).strip()
        elif order_id:
            body["order_id"] = str(order_id).strip()
        else:
            raise ValueError("Isi transaction_id atau order_id.")
        return self._request("POST", "/api/payment/cancel", body)

    def list_deposit_history(
        self,
        source: str = "all",
        status: str = "",
        order_id: str = "",
        date_from: str = "",
        date_to: str = "",
        limit: int = 20,
        offset: int = 0,
    ) -> DepositHistory:
        params = {
            "source": source or "all",
            "limit": max(1, min(int(limit), 100)),
            "offset": max(0, int(offset)),
        }
        for key, value in (
            ("status", status),
            ("order_id", order_id),
            ("from", date_from),
            ("to", date_to),
        ):
            if value:
                params[key] = value
        data = self._request("GET", "/api/v1/deposit/history", params=params)
        return DepositHistory.from_dict(data)

    def get_deposit_detail(self, transaction_id: str) -> DepositRecord:
        data = self._request(
            "GET", f"/api/v1/deposit/{str(transaction_id or '').strip()}"
        )
        return DepositRecord.from_dict(payload_data(data))

    def get_watermark(self) -> Watermark:
        """Ambil watermark publik (tanpa API key)."""

        data = self._request("GET", "/api/watermark", use_key=False)
        return Watermark.from_dict(data)

    # ------------------------------------------------------------ withdraw
    def get_balance(self) -> Balance:
        data = self._request("GET", "/api/v1/withdraw/balance")
        return Balance.from_dict(data)

    def list_wd_services(self) -> "list[WithdrawService]":
        data = self._request("GET", "/api/v1/withdraw/automatic/services")
        rows = data.get("data")
        if not isinstance(rows, list):
            return []
        return [WithdrawService.from_dict(row) for row in rows if isinstance(row, Mapping)]

    def create_wd_automatic(
        self,
        code: str,
        nomor: str,
        idempotency_key: "str | None" = None,
    ) -> WithdrawResult:
        key = make_idempotency_key("wd-auto", idempotency_key)
        data = self._request(
            "POST",
            "/api/v1/withdraw/automatic",
            {"code": str(code or "").strip(), "nomor": str(nomor or "").strip()},
            extra_headers={"Idempotency-Key": key},
        )
        return WithdrawResult.from_dict(payload_data(data))

    def get_wd_automatic_status(self, transaction_id: str) -> WithdrawResult:
        data = self._request(
            "GET",
            f"/api/v1/withdraw/automatic/{str(transaction_id or '').strip()}/status",
        )
        return WithdrawResult.from_dict(payload_data(data))

    def create_wd_manual(
        self,
        jenis: str,
        bank: str,
        nomor: str,
        nama: str,
        jumlah: object,
        idempotency_key: "str | None" = None,
    ) -> WithdrawResult:
        from .fees import calc_manual_fee, normalize_bank, validate_amount

        kind = str(jenis or "").strip().lower()
        amount = validate_amount(jumlah)
        calc_manual_fee(kind, amount)
        body = {
            "jenis": kind,
            "bank": normalize_bank(kind, bank),
            "nomor": str(nomor or "").strip(),
            "nama": str(nama or "").strip(),
            "jumlah": amount,
        }
        key = make_idempotency_key("wd-manual", idempotency_key)
        data = self._request(
            "POST",
            "/api/v1/withdraw/manual",
            body,
            extra_headers={"Idempotency-Key": key},
        )
        return WithdrawResult.from_dict(payload_data(data))

    def list_wd_history(
        self,
        kind: str = "all",
        status: str = "",
        date_from: str = "",
        date_to: str = "",
        limit: int = 20,
        offset: int = 0,
    ) -> WithdrawHistory:
        params: "dict[str, Any]" = {
            "kind": kind or "all",
            "limit": max(1, min(int(limit), 100)),
            "offset": max(0, int(offset)),
        }
        for key, value in (
            ("status", status),
            ("from", date_from),
            ("to", date_to),
        ):
            if value:
                params[key] = value
        data = self._request("GET", "/api/v1/withdraw/history", params=params)
        return WithdrawHistory.from_dict(data)

    def get_wd_manual_status(self, transaction_id: str) -> WithdrawResult:
        data = self._request(
            "GET", f"/api/v1/withdraw/manual/{str(transaction_id or '').strip()}/status"
        )
        return WithdrawResult.from_dict(payload_data(data))

    def get_manual_holiday(self) -> HolidayStatus:
        data = self._request("GET", "/api/v1/withdraw/manual/holiday")
        return HolidayStatus.from_dict(data)


__all__ = [
    "DEFAULT_BASE_URL",
    "MAX_AMOUNT",
    "MIN_AMOUNT",
    "ORDER_ID_RE",
    "TokoshoppClient",
    "make_idempotency_key",
]
