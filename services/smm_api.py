"""Adapter API SMM Panel.

Format default mengikuti API SMM Panel standar (POST form + key + action):
    action=services
    action=add      & service & link & quantity
    action=status   & order
    action=balance

Provider yang formatnya berbeda dapat disesuaikan lewat `extra_config` (JSON)
tanpa mengubah kode:

{
  "method": "POST",
  "auth": {"mode": "body", "param": "key", "header": "X-API-KEY"},
  "actions": {"services": "services", "add": "add", "status": "status", "balance": "balance"},
  "extra_params": {"api_token": "..."},
  "service_fields": {"id": "service", "name": "name", "rate": "rate"}
}

Dengan demikian adapter tetap fleksibel terhadap berbagai dokumentasi provider.

Selain format standar, modul ini menyertakan adapter bawaan untuk
PusatPanelSMM (`https://pusatpanelsmm.com/api/json.php`) yang memakai
`api_key` + `secret_key` dan respons berenkapsulasi `{"status": ..., "data": ...}`.
"""

from __future__ import annotations

import json
import logging
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

import httpx

from config import HTTP_TIMEOUT

logger = logging.getLogger(__name__)


class ProviderError(Exception):
    """Kesalahan komunikasi atau respons API provider."""


STATUS_MAP = {
    "pending": "pending",
    "in progress": "processing",
    "inprogress": "processing",
    "in_progress": "processing",
    "processing": "processing",
    "completed": "completed",
    "complete": "completed",
    "success": "completed",
    "partial": "partial",
    "canceled": "canceled",
    "cancelled": "canceled",
    "cancel": "canceled",
    "fail": "failed",
    "failed": "failed",
    "error": "failed",
}


def normalize_status(raw: Any) -> str:
    key = str(raw or "").strip().lower()
    return STATUS_MAP.get(key, key or "pending")


def _decimal_str(value: Any) -> str:
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        return "0"
    return format(number.normalize(), "f")


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


class SMMAdapter:
    """Adapter standar yang kompatibel dengan sebagian besar SMM Panel."""

    adapter_name = "standard"
    default_actions = {
        "services": "services",
        "add": "add",
        "status": "status",
        "balance": "balance",
    }

    def __init__(self, provider: Mapping[str, Any], timeout: "float | None" = None) -> None:
        self.provider = dict(provider)
        self.api_url = str(provider.get("api_url") or "").strip()
        self.api_key = str(provider.get("api_key") or "").strip()
        self.timeout = float(timeout or HTTP_TIMEOUT)

        raw_config = provider.get("extra_config") or "{}"
        if isinstance(raw_config, Mapping):
            config = dict(raw_config)
        else:
            try:
                config = json.loads(str(raw_config))
            except (ValueError, TypeError):
                logger.warning("extra_config provider %s bukan JSON valid.", provider.get("id"))
                config = {}
        if not isinstance(config, dict):
            config = {}
        self.config: dict[str, Any] = config

        self.method = str(config.get("method") or "POST").upper()
        if self.method not in ("GET", "POST"):
            self.method = "POST"

        self.actions = dict(self.default_actions)
        configured_actions = config.get("actions")
        if isinstance(configured_actions, dict):
            self.actions.update({k: str(v) for k, v in configured_actions.items()})

        auth = config.get("auth") if isinstance(config.get("auth"), dict) else {}
        self.auth_mode = str(auth.get("mode") or "body").lower()
        if self.auth_mode not in ("body", "header", "query"):
            self.auth_mode = "body"
        self.auth_param = str(auth.get("param") or "key")
        self.auth_header = str(auth.get("header") or "X-API-KEY")
        self.extra_params = (
            dict(config.get("extra_params"))
            if isinstance(config.get("extra_params"), dict)
            else {}
        )
        self.service_fields = (
            config.get("service_fields")
            if isinstance(config.get("service_fields"), dict)
            else {}
        )

    # ------------------------------------------------------------------ HTTP
    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json", "User-Agent": "PENELSSMSTORE/1.0"}
        if self.auth_mode == "header" and self.api_key:
            headers[self.auth_header] = self.api_key
        return headers

    def _payload(self, action: str, extra: "dict[str, Any] | None" = None) -> dict[str, Any]:
        payload: dict[str, Any] = dict(self.extra_params)
        payload["action"] = self.actions.get(action, action)
        if extra:
            payload.update({k: v for k, v in extra.items() if v is not None})
        if self.auth_mode in ("body", "query") and self.api_key:
            payload[self.auth_param] = self.api_key
        return payload

    async def _request(self, action: str, extra: "dict[str, Any] | None" = None) -> Any:
        if not self.api_url:
            raise ProviderError("URL API SMM belum diatur.")
        if not self.api_key:
            raise ProviderError("API Key belum diatur.")

        payload = self._payload(action, extra)
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout, follow_redirects=True
            ) as client:
                if self.method == "GET":
                    response = await client.get(
                        self.api_url, params=payload, headers=self._headers()
                    )
                else:
                    response = await client.post(
                        self.api_url, data=payload, headers=self._headers()
                    )
        except httpx.TimeoutException as exc:
            raise ProviderError("API SMM tidak merespons (timeout).") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Gagal menghubungi API SMM: {exc}") from exc

        if response.status_code >= 400:
            raise ProviderError(f"API SMM membalas HTTP {response.status_code}.")

        text = (response.text or "").strip()
        if not text:
            raise ProviderError("API SMM membalas dengan respons kosong.")
        try:
            return response.json()
        except ValueError as exc:
            snippet = text[:120].replace("\n", " ")
            raise ProviderError(f"Respons API SMM bukan JSON valid: {snippet}") from exc

    @staticmethod
    def _error_text(data: Any) -> str:
        if isinstance(data, dict):
            for key in ("error", "errors", "message"):
                value = data.get(key)
                if value:
                    if isinstance(value, (list, tuple)):
                        return "; ".join(str(item) for item in value)
                    return str(value)
        return ""

    # -------------------------------------------------------------- services
    def _pick(self, raw: Mapping[str, Any], key: str, *fallbacks: str) -> Any:
        mapped = self.service_fields.get(key)
        if mapped and raw.get(mapped) is not None:
            return raw.get(mapped)
        for name in (key,) + fallbacks:
            if raw.get(name) is not None:
                return raw.get(name)
        return None

    def _normalize_service(self, raw: Any) -> "dict[str, Any] | None":
        if not isinstance(raw, dict):
            return None
        service_id = self._pick(raw, "id", "service", "service_id")
        name = self._pick(raw, "name", "title")
        if service_id is None or not name:
            return None
        rate = self._pick(raw, "rate", "price", "selling_price")
        category = self._pick(raw, "category", "category_name", "group") or "Lainnya"
        description = self._pick(raw, "description", "desc", "note") or ""
        avg_time = (
            self._pick(raw, "avg_time", "average_time", "time", "speed", "duration") or ""
        )
        return {
            "provider_service_id": str(service_id).strip(),
            "name": str(name).strip()[:200],
            "category": str(category).strip()[:120] or "Lainnya",
            "type": str(self._pick(raw, "type", "service_type") or "Default")[:60],
            "description": str(description).strip()[:1000],
            "provider_rate": _decimal_str(rate if rate is not None else "0"),
            "min_order": max(1, _safe_int(self._pick(raw, "min", "min_order"), 1)),
            "max_order": max(1, _safe_int(self._pick(raw, "max", "max_order"), 1_000_000)),
            "avg_time": str(avg_time).strip()[:80],
        }

    async def fetch_services(self) -> "list[dict[str, Any]]":
        data = await self._request("services")
        items: "list[Any] | None" = None
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            if isinstance(data.get("data"), list):
                items = data["data"]
            elif isinstance(data.get("services"), list):
                items = data["services"]
            elif data and all(isinstance(v, dict) for v in data.values()):
                # Sebagian panel mengembalikan objek { "<id>": { ... } }
                items = list(data.values())
        if items is None:
            error = self._error_text(data)
            raise ProviderError(error or "Format daftar layanan tidak dikenali.")

        services: "list[dict[str, Any]]" = []
        for raw in items:
            normalized = self._normalize_service(raw)
            if normalized:
                services.append(normalized)
        if not services:
            raise ProviderError("API SMM tidak mengembalikan layanan yang valid.")
        return services

    # ----------------------------------------------------------------- order
    async def create_order(
        self,
        provider_service_id: str,
        link: str,
        quantity: int,
        reff_id: str = "",
    ) -> "dict[str, Any]":
        data = await self._request(
            "add",
            {"service": provider_service_id, "link": link, "quantity": quantity},
        )
        error = self._error_text(data)
        if error:
            raise ProviderError(error)
        order_id = None
        status = "pending"
        if isinstance(data, dict):
            order_id = data.get("order") or data.get("order_id") or data.get("id")
            status = data.get("status") or status
        if not order_id:
            raise ProviderError("Respons API tidak berisi ID pesanan.")
        return {
            "order_id": str(order_id),
            "status": normalize_status(status),
            "raw": data,
        }

    async def order_status(self, provider_order_id: str) -> "dict[str, Any]":
        data = await self._request("status", {"order": provider_order_id})
        error = self._error_text(data)
        if error:
            raise ProviderError(error)
        payload: "dict[str, Any] | None" = None
        if isinstance(data, dict) and data.get("status") is not None:
            payload = data
        elif isinstance(data, list) and data and isinstance(data[0], dict):
            payload = data[0]
        if payload is None:
            raise ProviderError("Status pesanan tidak ditemukan pada respons API.")
        return {
            "status": normalize_status(payload.get("status")),
            "start_count": payload.get("start_count"),
            "remains": payload.get("remains"),
            "charge": payload.get("charge"),
            "currency": payload.get("currency"),
            "raw": payload,
        }

    async def cancel_order(self, provider_order_id: str) -> "dict[str, Any]":
        data = await self._request("cancel", {"order": provider_order_id})
        error = self._error_text(data)
        if error:
            raise ProviderError(error)
        return data if isinstance(data, dict) else {"raw": data}

    # --------------------------------------------------------------- balance
    async def balance(self) -> "dict[str, Any]":
        data = await self._request("balance")
        error = self._error_text(data)
        if error:
            raise ProviderError(error)
        if not isinstance(data, dict):
            raise ProviderError("Format saldo tidak dikenali.")
        balance = data.get("balance")
        if balance is None:
            raise ProviderError("Respons API tidak berisi saldo.")
        return {
            "balance": _decimal_str(balance),
            "currency": str(data.get("currency") or "IDR"),
            "raw": data,
        }

    # ------------------------------------------------------------------- test
    async def test_connection(self) -> "dict[str, Any]":
        """Uji koneksi: minimal salah satu dari saldo/layanan harus berhasil."""

        report: "dict[str, Any]" = {}
        try:
            info = await self.balance()
            report["balance"] = info["balance"]
            report["currency"] = info["currency"]
        except ProviderError as exc:
            report["balance_error"] = str(exc)
        try:
            services = await self.fetch_services()
            report["services"] = len(services)
        except ProviderError as exc:
            report["services_error"] = str(exc)
        report["ok"] = "services" in report
        return report


class PusatPanelAdapter(SMMAdapter):
    """Adapter PusatPanelSMM (api_key + secret_key, respons {status, data}).

    Dokumentasi: https://pusatpanelsmm.com/api/json.php

    - POST form dengan field `api_key`, `secret_key`, dan `action`.
    - action: `profile`, `services`, `order`, `status`, `refill`, `cancel`.
    - Semua respons dibungkus `{"status": true|false, "data": ...}`.
    - Pesanan memakai field `data` (target) dan `id` untuk cek status.
    """

    adapter_name = "pusatpanel"
    default_actions = {
        "services": "services",
        "add": "order",
        "status": "status",
        "balance": "profile",
        "cancel": "cancel",
    }

    def __init__(self, provider: Mapping[str, Any], timeout: "float | None" = None) -> None:
        super().__init__(provider, timeout)
        self.api_secret = str(provider.get("api_secret") or "").strip()
        auth_config = self.config.get("auth")
        if not isinstance(auth_config, dict) or not auth_config.get("param"):
            self.auth_param = "api_key"

    def _payload(self, action: str, extra: "dict[str, Any] | None" = None) -> dict[str, Any]:
        payload: dict[str, Any] = dict(self.extra_params)
        payload["action"] = self.actions.get(action, action)
        if extra:
            payload.update({k: v for k, v in extra.items() if v is not None})
        if self.auth_mode in ("body", "query"):
            if self.api_key:
                payload[self.auth_param] = self.api_key
            if self.api_secret:
                payload["secret_key"] = self.api_secret
        return payload

    @staticmethod
    def _envelope_error(data: Any) -> str:
        candidates = [data]
        if isinstance(data, (list, tuple)) and data:
            candidates.insert(0, data[0])
        for item in candidates:
            if isinstance(item, dict):
                for key in ("msg", "message", "error"):
                    if item.get(key):
                        return str(item[key])
        return "Permintaan ditolak provider."

    async def _call(self, action: str, extra: "dict[str, Any] | None" = None) -> Any:
        if not self.api_secret:
            raise ProviderError("Secret Key belum diatur.")
        data = await self._request(action, extra)
        if isinstance(data, dict) and "status" in data:
            if data.get("status") in (False, 0, "false", "False", "0"):
                raise ProviderError(self._envelope_error(data.get("data")))
            if "data" in data:
                return data.get("data")
        return data

    # -------------------------------------------------------------- services
    async def fetch_services(self) -> "list[dict[str, Any]]":
        payload = await self._call("services")
        items: "list[Any] | None" = None
        if isinstance(payload, list):
            items = payload
        elif isinstance(payload, dict):
            if isinstance(payload.get("data"), list):
                items = payload["data"]
            elif payload and all(isinstance(v, dict) for v in payload.values()):
                items = list(payload.values())
        if items is None:
            raise ProviderError("Format daftar layanan tidak dikenali.")

        services: "list[dict[str, Any]]" = []
        for raw in items:
            normalized = self._normalize_service(raw)
            if normalized:
                services.append(normalized)
        if not services:
            raise ProviderError("API SMM tidak mengembalikan layanan yang valid.")
        return services

    # ----------------------------------------------------------------- order
    async def create_order(
        self,
        provider_service_id: str,
        link: str,
        quantity: int,
        reff_id: str = "",
    ) -> "dict[str, Any]":
        data = await self._call(
            "order",
            {"service": provider_service_id, "data": link, "quantity": quantity},
        )
        order_id: Any = None
        status: Any = "pending"
        if isinstance(data, dict):
            order_id = data.get("id") or data.get("order") or data.get("order_id")
            status = data.get("status") or status
        elif data not in (None, ""):
            order_id = data
        if order_id is None or str(order_id).strip() == "":
            raise ProviderError("Respons API tidak berisi ID pesanan.")
        return {
            "order_id": str(order_id).strip(),
            "status": normalize_status(status),
            "raw": data,
        }

    async def order_status(self, provider_order_id: str) -> "dict[str, Any]":
        data = await self._call("status", {"id": provider_order_id})
        if isinstance(data, list) and data:
            data = data[0]
        if not isinstance(data, dict) or data.get("status") is None:
            raise ProviderError("Status pesanan tidak ditemukan pada respons API.")
        return {
            "status": normalize_status(data.get("status")),
            "start_count": data.get("start_count"),
            "remains": data.get("remains"),
            "charge": data.get("charge"),
            "currency": data.get("currency"),
            "raw": data,
        }

    async def cancel_order(self, provider_order_id: str) -> "dict[str, Any]":
        data = await self._call("cancel", {"order": provider_order_id})
        if isinstance(data, list) and data:
            first = data[0]
            if isinstance(first, dict) and first.get("status") in (False, 0):
                raise ProviderError(str(first.get("msg") or "Permintaan cancel ditolak."))
            return dict(first) if isinstance(first, dict) else {"raw": data}
        return data if isinstance(data, dict) else {"raw": data}

    # --------------------------------------------------------------- balance
    async def balance(self) -> "dict[str, Any]":
        data = await self._call("profile")
        if isinstance(data, list) and data:
            data = data[0]
        if not isinstance(data, dict) or data.get("balance") is None:
            raise ProviderError("Respons profil tidak berisi saldo.")
        return {
            "balance": _decimal_str(data.get("balance")),
            "currency": str(data.get("currency") or "IDR"),
            "raw": data,
        }


ADAPTERS: "dict[str, type[SMMAdapter]]" = {
    "standard": SMMAdapter,
    "perfectpanel": SMMAdapter,
    "pusatpanel": PusatPanelAdapter,
    "pusatpanelsmm": PusatPanelAdapter,
    "custom": SMMAdapter,
}


def get_adapter(provider: Mapping[str, Any]) -> SMMAdapter:
    name = str(provider.get("adapter") or "standard").strip().lower()
    if name == "atlantic_ppob":
        # Import di dalam fungsi agar services.ppob bebas mengimpor SMMAdapter.
        from services.ppob import AtlanticPPOBAdapter

        return AtlanticPPOBAdapter(provider)
    adapter_class = ADAPTERS.get(name, SMMAdapter)
    return adapter_class(provider)


def mask_key(key: "str | None") -> str:
    """Tampilkan API key tersamarkan (tidak pernah utuh)."""

    value = str(key or "")
    if len(value) <= 6:
        return "••••••"
    return f"{value[:4]}••••{value[-2:]}"
