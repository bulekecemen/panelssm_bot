"""Pengaturan & pemeriksaan koneksi gateway TOKOSHOPP.

API key disimpan terenkripsi di tabel setelan (``tokoshopp_api_key``) dan bisa
juga diisi dari environment ``TOKOSHOPP_API_KEY`` sebagai cadangan. Modul ini
tidak pernah mencetak key mentah ke log atau pesan Telegram.
"""

from __future__ import annotations

import asyncio
from typing import Any, Mapping

from config import TOKOSHOPP_API_KEY, TOKOSHOPP_BASE_URL
from tokoshopp import DEFAULT_BASE_URL, TokoshoppClient, TokoshoppError
from utils import secretbox


def api_key(settings: Mapping[str, Any]) -> str:
    """API key TOKOSHOPP; nilai terenkripsi di database dibuka di sini."""

    raw = str(settings.get("tokoshopp_api_key") or TOKOSHOPP_API_KEY or "").strip()
    return secretbox.unseal(raw).strip() if raw else ""


def clean_api_key(text: object) -> str:
    """Buang spasi dan baris baru dari key hasil salin admin."""

    return "".join(str(text or "").split())


def is_valid_api_key(text: object) -> bool:
    """True bila teks bisa dipakai sebagai API key TOKOSHOPP."""

    key = clean_api_key(text)
    return 8 <= len(key) <= 200 and key.isprintable()


def base_url(settings: Mapping[str, Any]) -> str:
    """Base URL API TOKOSHOPP; bawaan dari paket atau environment."""

    raw = str(settings.get("tokoshopp_base_url") or TOKOSHOPP_BASE_URL or "").strip()
    return (raw or DEFAULT_BASE_URL).rstrip("/")


def is_configured(settings: Mapping[str, Any]) -> bool:
    """True bila API key sudah tersedia."""

    return bool(api_key(settings))


def mask(settings: Mapping[str, Any]) -> str:
    """Tampilan key yang aman untuk pesan admin."""

    key = api_key(settings)
    return secretbox.mask(key) if key else "belum diisi"


def _probe(key: str, url: str) -> str:
    """Ambil saldo lewat API (tanpa membuat transaksi)."""

    with TokoshoppClient(key, base_url=url, timeout=20.0) as client:
        balance = client.get_balance()
    name = f" ({balance.username})" if balance.username else ""
    amount = f"{balance.balance:,}".replace(",", ".")
    return f"Saldo terbaca: {amount} {balance.currency}{name}"


async def check_connection(settings: Mapping[str, Any]) -> "tuple[bool, str]":
    """Tes API key dengan membaca saldo. Tidak pernah membuat transaksi."""

    key = api_key(settings)
    if not key:
        return False, "API key TOKOSHOPP belum disimpan."
    try:
        message = await asyncio.to_thread(_probe, key, base_url(settings))
    except TokoshoppError as exc:
        return False, f"Koneksi gagal: {exc}"
    except Exception as exc:  # noqa: BLE001 - panel admin tidak boleh crash
        return False, f"Koneksi gagal: {exc}"
    return True, message
