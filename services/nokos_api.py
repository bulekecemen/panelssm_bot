"""Klien API penyedia nomor virtual untuk layanan Nokos (nomor virtual / OTP).

Catatan penting:
- Harga dari API memakai USD (contoh: ``"cost": 0.0513``).
- Autentikasi memakai header ``Authorization: Bearer <token>``.
- Endpoint ``guest`` (negara, produk, harga) tidak membutuhkan token,
  sedangkan pembelian & cek pesanan wajib memakai token.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

import httpx

from config import FIVESIM_BASE_URL, HTTP_TIMEOUT

logger = logging.getLogger(__name__)


class NokosError(Exception):
    """Kesalahan komunikasi atau respons API provider."""


ERROR_HINTS = {
    "no free phones": "Nomor sedang kosong untuk pilihan ini. Coba operator atau negara lain.",
    "not enough user balance": "Saldo akun provider tidak mencukupi.",
    "not enough rating": "Rating akun provider belum memenuhi syarat untuk pembelian ini.",
    "select country": "Negara belum dipilih.",
    "select operator": "Operator belum dipilih.",
    "bad country": "Negara tidak tersedia di provider.",
    "bad operator": "Operator tidak tersedia untuk layanan ini.",
    "no product": "Layanan tidak tersedia untuk negara ini.",
    "server offline": "Server provider sedang offline. Coba beberapa saat lagi.",
    "reuse not possible": "Nomor tidak bisa dipakai ulang.",
    "reuse expired": "Masa pakai ulang nomor sudah habis.",
    "product is incorrect": "Layanan tidak tersedia untuk negara ini.",
    "country is incorrect": "Negara tidak tersedia di provider.",
    "order not found": "Pesanan tidak ditemukan di provider.",
    "order expired": "Nomor sudah kedaluwarsa.",
    "order has sms": "Nomor sudah menerima SMS sehingga tidak bisa dibatalkan.",
    "hosting order": "Pesanan hosting tidak dapat diproses dengan cara ini.",
}


def friendly_error(message: Any) -> str:
    """Ubah pesan mentah provider menjadi kalimat yang mudah dipahami."""

    raw = str(message or "").strip().strip('"')
    lower = raw.lower()
    for key, value in ERROR_HINTS.items():
        if key in lower:
            return value
    return raw[:200] or "Terjadi kesalahan pada provider."


class NokosProviderClient:
    """Klien minimal API provider: profil, katalog, pembelian, dan cek SMS."""

    def __init__(
        self,
        api_key: str = "",
        base_url: str = FIVESIM_BASE_URL,
        timeout: "float | None" = None,
    ) -> None:
        self.api_key = str(api_key or "").strip()
        self.base_url = str(base_url or FIVESIM_BASE_URL).rstrip("/")
        self.timeout = float(timeout or HTTP_TIMEOUT)

    # ------------------------------------------------------------------ HTTP
    async def _request(
        self,
        path: str,
        *,
        auth: bool = False,
        params: "dict[str, Any] | None" = None,
    ) -> Any:
        if auth and not self.api_key:
            raise NokosError(
                "API key provider belum diatur. Buka Panel Admin → Nokos untuk mengisinya."
            )

        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = {
            "Accept": "application/json",
            "User-Agent": "PENELSSMSTORE/1.0",
        }
        if auth:
            headers["Authorization"] = f"Bearer {self.api_key}"

        try:
            async with httpx.AsyncClient(
                timeout=self.timeout, follow_redirects=True
            ) as client:
                response = await client.get(url, params=params or None, headers=headers)
        except httpx.TimeoutException as exc:
            raise NokosError("Provider tidak merespons (timeout).") from exc
        except httpx.HTTPError as exc:
            raise NokosError(f"Gagal menghubungi provider: {exc}") from exc

        text = (response.text or "").strip()
        if response.status_code >= 400:
            raise NokosError(self._status_error(response.status_code, text))
        if not text:
            raise NokosError("Provider membalas dengan respons kosong.")

        try:
            return response.json()
        except ValueError as exc:
            raise NokosError(friendly_error(text)) from exc

    @staticmethod
    def _status_error(status_code: int, text: str) -> str:
        if status_code == 401:
            return "API key provider tidak valid atau sudah kedaluwarsa."
        if status_code == 404:
            return friendly_error(text) if text else "Data tidak ditemukan di provider."
        if status_code == 429:
            return "Terlalu banyak permintaan ke provider. Coba lagi beberapa saat."
        if status_code == 503:
            return "Provider sedang sibuk. Coba lagi beberapa saat."
        return friendly_error(text) or f"Provider membalas HTTP {status_code}."

    # --------------------------------------------------------------- profil
    async def profile(self) -> "dict[str, Any]":
        data = await self._request("user/profile", auth=True)
        if not isinstance(data, dict):
            raise NokosError("Format profil provider tidak dikenali.")
        return data

    # -------------------------------------------------------------- katalog
    async def countries(self) -> "dict[str, Any]":
        data = await self._request("guest/countries")
        if not isinstance(data, dict):
            raise NokosError("Format daftar negara provider tidak dikenali.")
        return data

    async def products(
        self, country: str, operator: str = "any"
    ) -> "dict[str, Any]":
        path = f"guest/products/{quote(str(country), safe='')}/{quote(str(operator), safe='')}"
        data = await self._request(path)
        if not isinstance(data, dict):
            raise NokosError("Format daftar layanan provider tidak dikenali.")
        return data

    async def prices(
        self, country: "str | None" = None, product: "str | None" = None
    ) -> "dict[str, Any]":
        params: "dict[str, str]" = {}
        if country:
            params["country"] = str(country)
        if product:
            params["product"] = str(product)
        data = await self._request("guest/prices", params=params or None)
        if not isinstance(data, dict):
            raise NokosError("Format daftar harga provider tidak dikenali.")
        return data

    # ------------------------------------------------------------ pembelian
    async def buy_activation(
        self, country: str, operator: str, product: str
    ) -> "dict[str, Any]":
        path = (
            "user/buy/activation/"
            f"{quote(str(country), safe='')}/"
            f"{quote(str(operator), safe='')}/"
            f"{quote(str(product), safe='')}"
        )
        data = await self._request(path, auth=True)
        if not isinstance(data, dict):
            raise NokosError("Provider tidak mengembalikan data nomor.")
        return data

    async def check(self, order_id: str) -> "dict[str, Any]":
        data = await self._request(
            f"user/check/{quote(str(order_id), safe='')}", auth=True
        )
        if not isinstance(data, dict):
            raise NokosError("Provider tidak mengembalikan data pesanan.")
        return data

    async def finish(self, order_id: str) -> "dict[str, Any]":
        data = await self._request(
            f"user/finish/{quote(str(order_id), safe='')}", auth=True
        )
        return data if isinstance(data, dict) else {"raw": data}

    async def cancel(self, order_id: str) -> "dict[str, Any]":
        data = await self._request(
            f"user/cancel/{quote(str(order_id), safe='')}", auth=True
        )
        return data if isinstance(data, dict) else {"raw": data}

    # ------------------------------------------------------------------ uji
    async def test_connection(self) -> "dict[str, Any]":
        report: "dict[str, Any]" = {}
        try:
            profile = await self.profile()
            report["balance"] = profile.get("balance")
            report["rating"] = profile.get("rating")
            report["vendor"] = profile.get("vendor")
        except NokosError as exc:
            report["profile_error"] = str(exc)
        try:
            countries = await self.countries()
            report["countries"] = len(countries)
        except NokosError as exc:
            report["countries_error"] = str(exc)
        report["ok"] = "profile_error" not in report
        return report


def mask_key(key: "str | None") -> str:
    """Tampilkan API key tersamarkan (tidak pernah utuh)."""

    value = str(key or "")
    if len(value) <= 6:
        return "••••••"
    return f"{value[:4]}••••{value[-2:]}"
