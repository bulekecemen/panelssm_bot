"""Klien dashboard TOKOSHOPP (login token) untuk TopUp dan Withdraw manual."""

from __future__ import annotations

import logging
from typing import Any, Mapping

import httpx

from .client import DEFAULT_BASE_URL
from .exceptions import ApiError, AuthenticationError, error_from_response
from .models import TopupProduct, TopupResult, WithdrawResult, payload_data
from .qris import mask_secret

logger = logging.getLogger(__name__)

VALID_GROUPS = ("emoney", "kuota")


class DashboardClient:
    """Klien endpoint dashboard. Token tidak pernah dipanggil dari frontend."""

    def __init__(
        self,
        username: "str | None" = None,
        password: "str | None" = None,
        token: "str | None" = None,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 45.0,
        session: "httpx.Client | None" = None,
    ) -> None:
        self.username = str(username or "").strip()
        self.password = str(password or "").strip()
        self.token = str(token or "").strip()
        self.base_url = str(base_url or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = float(timeout)
        self._http = session or httpx.Client(timeout=self.timeout)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "DashboardClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------ transport
    def _raw_request(
        self,
        method: str,
        path: str,
        body: "Mapping[str, Any] | None" = None,
        params: "Mapping[str, Any] | None" = None,
        token: str = "",
    ) -> "dict[str, Any]":
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if token:
            headers["token"] = token
        url = f"{self.base_url}{path}"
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
            raise error_from_response(response.status_code, payload)
        if payload.get("success") is False:
            raise error_from_response(response.status_code, payload)
        return payload

    def _request(
        self,
        method: str,
        path: str,
        body: "Mapping[str, Any] | None" = None,
        params: "Mapping[str, Any] | None" = None,
    ) -> "dict[str, Any]":
        if not self.token:
            self.login()
        try:
            return self._raw_request(method, path, body, params, token=self.token)
        except AuthenticationError:
            # Token bisa kedaluwarsa; coba login ulang sekali.
            self.login()
            return self._raw_request(method, path, body, params, token=self.token)

    # ----------------------------------------------------------------- auth
    def login(self) -> str:
        if not self.username or not self.password:
            raise AuthenticationError(
                "Username dan password dashboard wajib diisi untuk login."
            )
        data = self._raw_request(
            "POST",
            "/login",
            {"username": self.username, "password": self.password},
        )
        token = str(data.get("token") or (data.get("data") or {}).get("token") or "").strip()
        if not token:
            raise AuthenticationError("Login berhasil tanpa token; periksa respons.")
        self.token = token
        logger.info("Login dashboard TOKOSHOPP berhasil untuk %s", self.username)
        logger.debug("Token dashboard: %s", mask_secret(token))
        return token

    # --------------------------------------------------------------- topup
    def list_topup_services(self, group: str = "emoney") -> "list[TopupProduct]":
        value = str(group or "emoney").strip().lower()
        if value not in VALID_GROUPS:
            raise ValueError("group harus 'emoney' atau 'kuota'.")
        data = self._request("GET", "/api/topup/list", params={"group": value})
        rows = data.get("data")
        if not isinstance(rows, list):
            return []
        return [TopupProduct.from_dict(row) for row in rows if isinstance(row, Mapping)]

    def create_topup(self, code: str, nomor: str) -> TopupResult:
        data = self._request(
            "POST",
            "/topup",
            {"code": str(code or "").strip(), "nomor": str(nomor or "").strip()},
        )
        return TopupResult.from_dict(payload_data(data))

    def check_topup(self, transaction_id: str) -> TopupResult:
        data = self._request(
            "POST",
            "/topup/check-status",
            {"transactionId": str(transaction_id or "").strip()},
        )
        return TopupResult.from_dict(payload_data(data))

    # ------------------------------------------------------------ withdraw
    def withdraw(
        self, jenis: str, bank: str, nomor: str, nama: str, jumlah: object
    ) -> WithdrawResult:
        from .fees import normalize_bank, validate_amount

        kind = str(jenis or "").strip().lower()
        amount = validate_amount(jumlah)
        body = {
            "jenis": kind,
            "bank": normalize_bank(kind, bank),
            "nomor": str(nomor or "").strip(),
            "nama": str(nama or "").strip(),
            "jumlah": amount,
        }
        data = self._request("POST", "/withdraw", body)
        return WithdrawResult.from_dict(payload_data(data))


__all__ = ["VALID_GROUPS", "DashboardClient"]
