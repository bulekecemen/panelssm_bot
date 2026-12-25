"""Klien SekaliPay **Reseller API** (``https://sekalipay.com/api``).

Berbeda dari ``sekalipay.client`` (Merchant Gateway untuk tagihan QRIS), modul
ini memakai autentikasi header ``X-APIKEY`` dan endpoint ``/v1/...``:

* ``GET  /v1/item``            -- katalog item (kategori -> produk -> varian)
* ``GET  /v1/item/{id}``       -- detail item + purchase check
* ``POST /v1/item/validate``   -- validasi akun/tujuan
* ``POST /v1/trx``             -- buat order memakai saldo reseller
* ``GET  /v1/trx/{ref}``       -- detail transaksi
* ``GET  /v1/balance``         -- saldo reseller
* ``POST /v1/balance``         -- top up saldo reseller
* ``GET  /v1/balance/channels``
* ``GET  /v1/balance/mutations``
* ``GET/PUT /v1/webhook``, ``POST /v1/webhook/test``

API key tidak pernah dicetak ke log.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Mapping

import httpx

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://sekalipay.com/api"


class SekalipayResellerError(Exception):
    """Kesalahan API reseller dengan kode aman untuk ditampilkan ke admin."""

    def __init__(
        self, message: str, code: str = "", status: int = 0, data: Any = None
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.data = data


class SekalipayResellerClient:
    """Klien sinkron untuk SekaliPay Reseller API."""

    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 25.0,
        session: "httpx.Client | None" = None,
    ) -> None:
        self.api_key = str(api_key or "").strip()
        if not self.api_key:
            raise ValueError("API key SekaliPay Reseller wajib diisi.")
        self.base_url = str(base_url or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = float(timeout)
        self._http = session or httpx.Client(timeout=self.timeout)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "SekalipayResellerClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------ transport
    def request(
        self,
        method: str,
        path: str,
        params: "Mapping[str, Any] | None" = None,
        payload: "Mapping[str, Any] | None" = None,
    ) -> "dict[str, Any]":
        """Kirim satu request; kembalikan JSON utuh (bukan hanya ``data``)."""

        headers = {"X-APIKEY": self.api_key, "Accept": "application/json"}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        clean_params = {
            key: value
            for key, value in (params or {}).items()
            if value is not None and str(value) != ""
        }
        try:
            response = self._http.request(
                method.upper(),
                f"{self.base_url}/{path.lstrip('/')}",
                params=clean_params or None,
                content=body,
                headers=headers,
                timeout=self.timeout,
            )
        except httpx.TimeoutException as exc:
            raise SekalipayResellerError(
                "Request ke SekaliPay timeout; status transaksi perlu direkonsiliasi.",
                "REQUEST_TIMEOUT",
            ) from exc
        except httpx.HTTPError as exc:
            raise SekalipayResellerError(
                "Gagal terhubung ke SekaliPay.", "CONNECTION_ERROR"
            ) from exc

        raw = response.text
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            raise SekalipayResellerError(
                f"SekaliPay mengembalikan response non-JSON (HTTP {response.status_code}).",
                "INVALID_RESPONSE",
                response.status_code,
            ) from None
        if not isinstance(data, dict):
            data = {"data": data}
        if not 200 <= response.status_code < 300:
            code = str(
                data.get("message") or data.get("error") or f"HTTP_{response.status_code}"
            ).strip()
            errors = data.get("errors")
            if isinstance(errors, list) and errors:
                first = errors[0]
                if isinstance(first, dict):
                    code = str(first.get("code") or first.get("message") or code)
                elif first:
                    code = str(first)
            elif isinstance(errors, dict) and errors:
                first = next(iter(errors.values()))
                code = str(first[0] if isinstance(first, list) and first else first)
            raise SekalipayResellerError(
                f"SekaliPay {response.status_code}: {code}",
                code,
                response.status_code,
                data,
            )
        return data

    # --------------------------------------------------------------- katalog
    def items(self, updated_since: str = "", per_page: str = "all") -> Any:
        """Response utuh (``data`` + ``server_time``) untuk sinkronisasi delta."""

        params: "dict[str, Any]" = {"per_page": per_page}
        if updated_since:
            params["updated_since"] = updated_since
        return self.request("GET", "/v1/item", params)

    def item(
        self, item_id: Any, quantity: "int | None" = None, provider_qty: "int | None" = None
    ) -> "dict[str, Any]":
        params: "dict[str, Any]" = {}
        if quantity is not None:
            params["quantity"] = int(quantity)
        if provider_qty is not None:
            params["provider_qty"] = int(provider_qty)
        data = self.request("GET", f"/v1/item/{item_id}", params or None)
        return data.get("data") if isinstance(data.get("data"), dict) else data

    def validate(
        self, item_id: Any, customer_id: str, zone_id: str = ""
    ) -> "dict[str, Any]":
        payload: "dict[str, Any]" = {
            "item_id": item_id,
            "customer_id": str(customer_id).strip(),
        }
        if zone_id:
            payload["zone_id"] = str(zone_id).strip()
        data = self.request("POST", "/v1/item/validate", payload=payload)
        return data.get("data") if isinstance(data.get("data"), dict) else data

    # ------------------------------------------------------------------ trx
    def inquiry(self, item_id: Any, target: str) -> "dict[str, Any]":
        """Cek tagihan pascabayar (POST /v1/trx/inquiry)."""

        payload = {"item_id": item_id, "target": str(target).strip()}
        data = self.request("POST", "/v1/trx/inquiry", payload=payload)
        return data.get("data") if isinstance(data.get("data"), dict) else data

    def create_transaction(self, payload: "Mapping[str, Any]") -> "dict[str, Any]":
        data = self.request("POST", "/v1/trx", payload=payload)
        return data.get("data") if isinstance(data.get("data"), dict) else data

    def transaction(self, ref: str) -> "dict[str, Any]":
        body = self.request("GET", f"/v1/trx/{ref}")
        data = body.get("data") if isinstance(body.get("data"), dict) else body
        # Dokumentasi Reseller API menaruh h2h_results dan smm_results di level
        # atas respons, sejajar dengan data. Bawa keduanya agar hasil SN/SMM
        # bisa dibaca pemanggil.
        if isinstance(data, dict) and data is not body:
            merged = dict(data)
            for key in ("h2h_results", "smm_results"):
                if key in body and key not in merged:
                    merged[key] = body[key]
            return merged
        return data

    def transactions(self, page: int = 1, per_page: int = 10) -> Any:
        data = self.request(
            "GET", "/v1/trx", {"page": page, "per_page": per_page}
        )
        return data.get("data") if "data" in data else data

    # --------------------------------------------------------------- saldo
    def balance(self) -> Any:
        data = self.request("GET", "/v1/balance")
        value = data.get("data")
        if isinstance(value, dict):
            return value.get("balance", 0)
        return value or 0

    def channels(self) -> "list[dict[str, Any]]":
        data = self.request("GET", "/v1/balance/channels")
        rows = data.get("data")
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    def topup(self, ref_id: str, code: str, amount: int) -> "dict[str, Any]":
        payload = {"ref_id": ref_id, "code": code, "amount": int(amount)}
        data = self.request("POST", "/v1/balance", payload=payload)
        return data.get("data") if isinstance(data.get("data"), dict) else data

    def mutations(
        self,
        page: int = 1,
        per_page: int = 10,
        direction: str = "",
        type_: str = "",
    ) -> "dict[str, Any]":
        params: "dict[str, Any]" = {"page": page, "per_page": per_page}
        if direction:
            params["direction"] = direction
        if type_:
            params["type"] = type_
        data = self.request("GET", "/v1/balance/mutations", params)
        return data

    # -------------------------------------------------------------- webhook
    def webhook_config(self) -> "dict[str, Any]":
        data = self.request("GET", "/v1/webhook")
        return data.get("data") if isinstance(data.get("data"), dict) else data

    def set_webhook(self, callback_url: str, enabled: bool = True) -> "dict[str, Any]":
        payload = {"callback_url": str(callback_url).strip(), "webhook_enabled": bool(enabled)}
        data = self.request("PUT", "/v1/webhook", payload=payload)
        return data.get("data") if isinstance(data.get("data"), dict) else data

    def test_webhook(self) -> "dict[str, Any]":
        data = self.request("POST", "/v1/webhook/test")
        return data

    def sandbox(self, payload: "Mapping[str, Any]") -> "dict[str, Any]":
        data = self.request("POST", "/v1/order/sandbox", payload=payload)
        return data.get("data") if isinstance(data.get("data"), dict) else data


__all__ = [
    "DEFAULT_BASE_URL",
    "SekalipayResellerClient",
    "SekalipayResellerError",
]
