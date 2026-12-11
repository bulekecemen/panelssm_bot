"""Pengaturan & pemeriksaan koneksi gateway ZANNPAY.

Merchant ID disimpan apa adanya, sedangkan secret key dan PIN disimpan
terenkripsi di tabel setelan (``zannpay_secret_key``, ``zannpay_pin``). Nilai di
``.env`` hanya cadangan. Modul ini tidak pernah mencetak rahasia ke log atau
pesan Telegram.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone
from typing import Any, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from config import (
    WEBHOOK_URL,
    ZANNPAY_BASE_URL,
    ZANNPAY_CALLBACK_URL,
    ZANNPAY_MERCHANT,
    ZANNPAY_PAYMENT,
    ZANNPAY_PIN,
    ZANNPAY_SECRET_KEY,
    ZANNPAY_TIMEZONE,
    ZANNPAY_TYPE_FEE,
)
from utils import secretbox
from zannpay import DEFAULT_BASE_URL, ZannpayClient, ZannpayError

logger = logging.getLogger(__name__)

MERCHANT_RE = re.compile(r"^[A-Za-z0-9]{3,32}$")
TIMEZONE_FALLBACK = timezone.utc


def merchant(settings: Mapping[str, Any]) -> str:
    """Merchant ID ZANNPAY (huruf besar), dari database atau .env."""

    raw = str(settings.get("zannpay_merchant") or ZANNPAY_MERCHANT or "").strip()
    return raw.upper()


def secret_key(settings: Mapping[str, Any]) -> str:
    """Secret key ZANNPAY; nilai terenkripsi dibuka di sini."""

    raw = str(
        settings.get("zannpay_secret_key") or ZANNPAY_SECRET_KEY or ""
    ).strip()
    return secretbox.unseal(raw).strip() if raw else ""


def pin(settings: Mapping[str, Any]) -> str:
    """PIN 6 digit merchant (opsional, untuk cek profil & saldo)."""

    raw = str(settings.get("zannpay_pin") or ZANNPAY_PIN or "").strip()
    return secretbox.unseal(raw).strip() if raw else ""


def clean_text(text: object) -> str:
    """Buang spasi dan baris baru dari nilai hasil salin admin."""

    return "".join(str(text or "").split())


def clean_merchant(text: object) -> str:
    return clean_text(text).upper()


def is_valid_merchant(text: object) -> bool:
    """True bila teks berbentuk Merchant ID ZANNPAY yang wajar."""

    return bool(MERCHANT_RE.match(clean_merchant(text)))


def is_valid_secret(text: object) -> bool:
    """True bila teks bisa dipakai sebagai secret key ZANNPAY."""

    value = clean_text(text)
    return 16 <= len(value) <= 200 and value.isprintable()


def is_valid_pin(text: object) -> bool:
    """True bila teks berupa PIN 6 angka."""

    value = clean_text(text)
    return value.isdigit() and len(value) == 6


def base_url(settings: Mapping[str, Any]) -> str:
    """Base URL API ZANNPAY; bawaan dari paket atau environment."""

    raw = str(settings.get("zannpay_base_url") or ZANNPAY_BASE_URL or "").strip()
    return (raw or DEFAULT_BASE_URL).rstrip("/")


def payment_code(settings: Mapping[str, Any]) -> str:
    """Kode metode QRIS ZANNPAY (``QRISNB``, ``QRIS2``, ...)."""

    raw = str(settings.get("zannpay_payment") or ZANNPAY_PAYMENT or "").strip()
    return raw.upper() or "QRISNB"


def type_fee(settings: Mapping[str, Any]) -> str:
    """Beban biaya: ``merchant`` agar nominal QRIS sama dengan total pesanan."""

    raw = str(settings.get("zannpay_type_fee") or ZANNPAY_TYPE_FEE or "").strip()
    return raw.lower() if raw.lower() in ("user", "merchant") else "merchant"


def callback_url(settings: Mapping[str, Any]) -> str:
    """URL webhook ZANNPAY; kosong bila admin belum memasang URL publik."""

    raw = str(
        settings.get("zannpay_callback_url") or ZANNPAY_CALLBACK_URL or ""
    ).strip()
    if raw:
        return raw
    if WEBHOOK_URL:
        return f"{WEBHOOK_URL.rstrip('/')}/webhook/pay/zannpay"
    return ""


def is_configured(settings: Mapping[str, Any]) -> bool:
    """True bila merchant dan secret key sudah tersedia."""

    return bool(merchant(settings) and secret_key(settings))


def mask(settings: Mapping[str, Any]) -> str:
    """Tampilan rahasia yang aman untuk pesan admin."""

    value = secret_key(settings)
    return secretbox.mask(value) if value else "belum diisi"


def _gateway_timezone() -> "ZoneInfo | timezone":
    try:
        return ZoneInfo(str(ZANNPAY_TIMEZONE or "").strip())
    except (ZoneInfoNotFoundError, ValueError):
        return TIMEZONE_FALLBACK


def parse_gateway_dt(value: object) -> "datetime | None":
    """Ubah ``YYYY-MM-DD HH:MM:SS`` WIB dari ZANNPAY menjadi datetime UTC."""

    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_gateway_timezone())
    return parsed.astimezone(timezone.utc)


def _client(settings: Mapping[str, Any]) -> ZannpayClient:
    return ZannpayClient(
        merchant(settings),
        secret_key(settings),
        base_url=base_url(settings),
        timeout=20.0,
    )


def _probe(settings: Mapping[str, Any]) -> str:
    """Baca profil (bila PIN ada) atau daftar metode; tanpa transaksi.

    Bila profil gagal dibaca (mis. PIN atau jalur profil ditolak), daftar
    metode tetap dipakai agar tes koneksi tidak memberi hasil palsu.
    """

    with _client(settings) as client:
        code = pin(settings)
        if code:
            try:
                profile = client.profile(code)
            except ZannpayError as exc:
                logger.info("Profil ZANNPAY tidak terbaca, memakai daftar metode: %s", exc)
            else:
                name = profile.nama_pemilik or profile.merchant or "-"
                saldo = profile.saldo_tersedia or "-"
                return f"Merchant terbaca: {name}, saldo tersedia {saldo}"
        methods = client.payment_methods(panduan=False)
    return f"Koneksi berhasil. {len(methods)} metode pembayaran terbaca."


async def check_connection(settings: Mapping[str, Any]) -> "tuple[bool, str]":
    """Tes merchant & secret key tanpa membuat transaksi."""

    if not is_configured(settings):
        return False, "Merchant ID atau secret key ZANNPAY belum disimpan."
    try:
        message = await asyncio.to_thread(_probe, settings)
    except ZannpayError as exc:
        return False, f"Koneksi gagal: {exc}"
    except Exception as exc:  # noqa: BLE001 - panel admin tidak boleh crash
        return False, f"Koneksi gagal: {exc}"
    return True, message


__all__ = [
    "base_url",
    "callback_url",
    "check_connection",
    "clean_merchant",
    "clean_text",
    "is_configured",
    "is_valid_merchant",
    "is_valid_pin",
    "is_valid_secret",
    "mask",
    "merchant",
    "parse_gateway_dt",
    "payment_code",
    "pin",
    "secret_key",
    "type_fee",
]
