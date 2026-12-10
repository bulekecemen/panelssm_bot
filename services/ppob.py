"""Produk PPOB prabayar dari Atlantic H2H (harga, beli, status).

Harga Atlantic adalah harga modal per item. Baris katalog menyimpan
``provider_rate`` sebesar harga x 1000 supaya rumus harga yang sudah ada
(rate per 1.000 unit) menghasilkan harga per item saat jumlah pesanan 1.

Pesanan PPOB memakai tabel ``orders`` yang sama, jadi pembayaran QRIS,
invoice, dan verifikasi admin bekerja tanpa alur baru. Pengiriman ke Atlantic
dilakukan adapter ``atlantic_ppob`` setelah pembayaran lunas.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping

from services import catalog
from services.smm_api import ProviderError, SMMAdapter
from utils import secretbox
from utils.helpers import utc_iso

logger = logging.getLogger(__name__)

ADAPTER = "atlantic_ppob"
PROVIDER_NAME = "Atlantic PPOB"
PROVIDER_URL = "https://atlantich2h.com"
PER_THOUSAND = 1000

# Status Atlantic -> status pesanan bot.
STATUS_MAP = {
    "pending": "pending",
    "processing": "processing",
    "success": "completed",
    "completed": "completed",
    "failed": "failed",
    "expired": "failed",
    "cancel": "failed",
    "canceled": "failed",
    "cancelled": "failed",
}


def _int(value: Any) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return 0


def status_from_atlantic(value: Any) -> str:
    """Petakan status transaksi Atlantic ke status pesanan bot."""

    return STATUS_MAP.get(str(value or "").strip().lower(), "pending")


def service_payload(raw: Mapping[str, Any]) -> "dict[str, Any] | None":
    """Ubah satu produk price list Atlantic menjadi baris layanan katalog."""

    code = str(raw.get("code") or "").strip()
    name = str(raw.get("name") or "").strip()
    price = _int(raw.get("price"))
    if not code or not name or price <= 0:
        return None
    return {
        "provider_service_id": code,
        "name": name[:200],
        "category": str(raw.get("category") or "PPOB").strip()[:120] or "PPOB",
        "type": str(raw.get("type") or "Prabayar").strip()[:60],
        "description": str(raw.get("note") or "").strip()[:1000],
        "provider_rate": str(price * PER_THOUSAND),
        "min_order": 1,
        "max_order": 1,
        "avg_time": "Otomatis",
    }


class AtlanticPPOBAdapter(SMMAdapter):
    """Adapter katalog & transaksi prabayar Atlantic H2H."""

    adapter_name = ADAPTER

    def _settings(self) -> "dict[str, Any]":
        return {
            "atlantic_api_key": secretbox.unseal(self.api_key),
            "atlantic_base_url": self.api_url,
        }

    async def _endpoint(self, path: str, payload: "dict[str, Any]") -> "dict[str, Any]":
        """Panggil endpoint Atlantic dan ubah error-nya ke ProviderError."""

        from services import atlantic

        try:
            return await atlantic._call(self._settings(), "POST", path, payload)
        except atlantic.AtlanticError as exc:
            raise ProviderError(exc.message) from exc

    async def fetch_services(self) -> "list[dict[str, Any]]":
        data = await self._endpoint("/layanan/price_list", {"type": "prabayar"})
        items = data.get("items") or []
        services: "list[dict[str, Any]]" = []
        for raw in items:
            if not isinstance(raw, Mapping):
                continue
            item = service_payload(raw)
            if item:
                services.append(item)
        if not services:
            raise ProviderError("Atlantic tidak mengembalikan produk prabayar.")
        return services

    async def create_order(
        self,
        provider_service_id: str,
        link: str,
        quantity: int,
        reff_id: str = "",
    ) -> "dict[str, Any]":
        if int(quantity) != 1:
            raise ProviderError("Produk PPOB hanya bisa dibeli 1 per pesanan.")
        reference = str(reff_id or "").strip()
        if not reference:
            raise ProviderError("reff_id pesanan kosong; pesanan tidak dikirim.")
        data = await self._endpoint(
            "/transaksi/create",
            {
                "code": str(provider_service_id),
                "reff_id": reference,
                "target": str(link),
            },
        )
        order_id = str(data.get("id") or "").strip()
        if not order_id:
            raise ProviderError("Atlantic tidak mengembalikan ID transaksi.")
        return {
            "order_id": order_id,
            "status": status_from_atlantic(data.get("status")),
            "raw": data,
        }

    async def order_status(self, provider_order_id: str) -> "dict[str, Any]":
        data = await self._endpoint(
            "/transaksi/status",
            {"id": str(provider_order_id), "type": "prabayar"},
        )
        return {
            "status": status_from_atlantic(data.get("status")),
            "sn": str(data.get("sn") or "").strip(),
            "raw": data,
        }

    async def balance(self) -> "dict[str, Any]":
        # Endpoint saldo/profil tidak termasuk dokumentasi H2H yang dipakai.
        raise ProviderError("Saldo Atlantic tidak tersedia lewat API ini.")


async def _provider_row(db, settings: "Mapping[str, Any]") -> "Mapping[str, Any]":
    from services import atlantic

    key = atlantic.api_key(settings)
    if not key:
        raise ProviderError("API key Atlantic belum diisi admin.")
    url = atlantic.base_url(settings)
    now = utc_iso()
    async with db.transaction() as conn:
        cursor = await conn.execute(
            "SELECT * FROM providers WHERE adapter = ? ORDER BY id LIMIT 1", (ADAPTER,)
        )
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            cursor = await conn.execute(
                "INSERT INTO providers(name, api_url, api_key, adapter, is_active, "
                "created_at) VALUES(?, ?, ?, ?, 1, ?)",
                (PROVIDER_NAME, url, secretbox.seal(key), ADAPTER, now),
            )
            provider_id = int(cursor.lastrowid)
            await cursor.close()
        else:
            provider_id = int(row["id"])
            await conn.execute(
                "UPDATE providers SET api_url = ?, api_key = ?, is_active = 1 "
                "WHERE id = ?",
                (url, secretbox.seal(key), provider_id),
            )
    return {"id": provider_id, "api_url": url, "api_key": key, "adapter": ADAPTER}


async def sync_catalog(
    db, settings: "Mapping[str, Any]"
) -> "dict[str, Any]":
    """Simpan produk prabayar Atlantic ke katalog (upsert + nonaktifkan hilang)."""

    provider = await _provider_row(db, settings)
    stats = await catalog.sync_provider_services(db, int(provider["id"]))
    logger.info(
        "Sinkron PPOB Atlantic: %s produk, %s baru, %s diperbarui.",
        stats.get("total"),
        stats.get("created"),
        stats.get("updated"),
    )
    return stats


# ------------------------------------------------------------------ katalog
async def list_categories(db) -> "list[dict[str, Any]]":
    """Kategori PPOB yang masih punya produk aktif."""

    return await db.fetchall(
        """
        SELECT c.id, c.name, COUNT(s.id) AS total
        FROM categories c
        JOIN services  s ON s.category_id = c.id AND s.is_active = 1
        JOIN providers p ON p.id = c.provider_id AND p.is_active = 1
        WHERE c.is_active = 1 AND p.adapter = ?
        GROUP BY c.id
        ORDER BY c.name COLLATE NOCASE ASC
        """,
        (ADAPTER,),
    )


async def category_name(db, category_id: int) -> str:
    value = await db.scalar(
        "SELECT name FROM categories WHERE id = ?", (int(category_id),), default=""
    )
    return str(value or "")


async def products_in_category(db, category_id: int) -> "list[dict[str, Any]]":
    return await db.fetchall(
        catalog.SERVICE_SELECT
        + """
        WHERE s.category_id = ? AND s.is_active = 1
          AND c.is_active = 1 AND p.is_active = 1 AND p.adapter = ?
        ORDER BY s.name COLLATE NOCASE ASC
        """,
        (int(category_id), ADAPTER),
    )


async def get_product(db, service_id: int) -> "dict[str, Any] | None":
    return await db.fetchone(
        catalog.SERVICE_SELECT
        + """
        WHERE s.id = ? AND s.is_active = 1
          AND c.is_active = 1 AND p.is_active = 1 AND p.adapter = ?
        """,
        (int(service_id), ADAPTER),
    )


async def product_count(db) -> int:
    value = await db.scalar(
        "SELECT COUNT(*) FROM services s JOIN providers p ON p.id = s.provider_id "
        "WHERE s.is_active = 1 AND p.adapter = ?",
        (ADAPTER,),
        default=0,
    )
    return int(value or 0)


def is_ppob_provider(provider: "Mapping[str, Any]") -> bool:
    return str(provider.get("adapter") or "").strip().lower() == ADAPTER
