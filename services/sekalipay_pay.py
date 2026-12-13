"""Pengaturan & pemeriksaan koneksi gateway SekaliPay.

API key dan secret key disimpan terenkripsi di tabel setelan
(``sekalipay_api_key``, ``sekalipay_secret_key``). Nilai di ``.env`` hanya
cadangan. Modul ini tidak pernah mencetak rahasia ke log atau pesan Telegram.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Mapping

from config import (
    SEKALIPAY_API_KEY,
    SEKALIPAY_BASE_URL,
    SEKALIPAY_CALLBACK_URL,
    SEKALIPAY_PAYMENT_CODE,
    SEKALIPAY_RETURN_URL,
    SEKALIPAY_SECRET_KEY,
    WEBHOOK_URL,
)
from sekalipay import DEFAULT_BASE_URL, SekalipayClient, SekalipayError
from utils import secretbox

logger = logging.getLogger(__name__)

KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{8,200}$")


def api_key(settings: Mapping[str, Any]) -> str:
    """API key SekaliPay; nilai terenkripsi dibuka di sini."""

    raw = str(settings.get("sekalipay_api_key") or SEKALIPAY_API_KEY or "").strip()
    return secretbox.unseal(raw).strip() if raw else ""


def secret_key(settings: Mapping[str, Any]) -> str:
    """Secret key SekaliPay (tanda tangan POST dan verifikasi webhook)."""

    raw = str(
        settings.get("sekalipay_secret_key") or SEKALIPAY_SECRET_KEY or ""
    ).strip()
    return secretbox.unseal(raw).strip() if raw else ""


def has_key(settings: Mapping[str, Any]) -> bool:
    """True bila API key sudah diisi (cukup untuk tes koneksi GET)."""

    return bool(api_key(settings))


def clean_text(text: object) -> str:
    """Buang spasi dan baris baru dari nilai hasil salin admin."""

    return "".join(str(text or "").split())


def is_valid_key(text: object) -> bool:
    """True bila teks bisa dipakai sebagai API/secret key SekaliPay."""

    value = clean_text(text)
    return bool(KEY_RE.match(value)) or (16 <= len(value) <= 200 and value.isprintable())


def base_url(settings: Mapping[str, Any]) -> str:
    """Base URL API SekaliPay."""

    raw = str(settings.get("sekalipay_base_url") or SEKALIPAY_BASE_URL or "").strip()
    return (raw or DEFAULT_BASE_URL).rstrip("/")


def payment_code(settings: Mapping[str, Any]) -> str:
    """Kode metode SekaliPay, mis. ``QRIS`` atau ``QRIS_SP``."""

    raw = str(
        settings.get("sekalipay_payment_code") or SEKALIPAY_PAYMENT_CODE or ""
    ).strip()
    return raw.upper() or "QRIS"


def callback_url(settings: Mapping[str, Any]) -> str:
    """URL webhook SekaliPay; kosong = pakai URL dashboard SekaliPay."""

    raw = str(
        settings.get("sekalipay_callback_url") or SEKALIPAY_CALLBACK_URL or ""
    ).strip()
    if raw:
        return raw
    if WEBHOOK_URL:
        return f"{WEBHOOK_URL.rstrip('/')}/webhook/pay/sekalipay"
    return ""


def return_url(settings: Mapping[str, Any]) -> str:
    """URL halaman kembali setelah pembeli membayar."""

    return str(
        settings.get("sekalipay_return_url") or SEKALIPAY_RETURN_URL or ""
    ).strip()


def is_configured(settings: Mapping[str, Any]) -> bool:
    """True bila API key dan secret key siap untuk membuat tagihan."""

    return bool(api_key(settings) and secret_key(settings))


def mask(settings: Mapping[str, Any]) -> str:
    """Tampilan rahasia yang aman untuk pesan admin."""

    value = secret_key(settings)
    return secretbox.mask(value) if value else "belum diisi"


def _probe(settings: Mapping[str, Any]) -> str:
    """Baca daftar metode aktif (tanpa membuat transaksi)."""

    with SekalipayClient(
        api_key(settings),
        secret_key(settings),
        base_url=base_url(settings),
        timeout=20.0,
    ) as client:
        methods = client.payment_methods()
    if not methods:
        return "Koneksi berhasil, tetapi belum ada metode pembayaran aktif."
    names = ", ".join(
        str(row.get("payment_name") or row.get("payment_code") or "?")
        for row in methods[:5]
    )
    return f"Koneksi berhasil. {len(methods)} metode aktif: {names}."


async def check_connection(settings: Mapping[str, Any]) -> "tuple[bool, str]":
    """Tes API key & secret key tanpa membuat tagihan."""

    if not has_key(settings):
        return False, "API key SekaliPay belum disimpan."
    try:
        message = await asyncio.to_thread(_probe, settings)
    except SekalipayError as exc:
        code = str(getattr(exc, "code", "") or "")
        if code == "INVALID_API_KEY":
            return False, (
                "Koneksi gagal: INVALID_API_KEY.\n\n"
                "Artinya API key tidak dikenali gateway merchant. Periksa: "
                "\n1. Pakai API key merchant (biasanya diawali <code>mk_</code>) "
                "dari merchant.sekalipay.com → API Settings → API Keys.\n"
                "2. API key Reseller (dari sekalipay.com → Settings → API) tidak "
                "berlaku di gateway ini.\n"
                "3. Key lama yang sudah diganti tidak berlaku lagi."
            )
        if code == "IP_NOT_WHITELISTED":
            return False, (
                "Koneksi gagal: alamat IP server belum terdaftar. Buka "
                "merchant.sekalipay.com → API Settings → Mode &amp; access, "
                "lalu daftarkan IP server atau matikan IP Whitelist."
            )
        if code == "IP_WHITELIST_NOT_CONFIGURED":
            return False, (
                "Koneksi gagal: mode IP Whitelist aktif, tetapi belum ada IP "
                "terdaftar. Daftarkan IP server atau matikan IP Whitelist di "
                "dashboard merchant."
            )
        if code == "MERCHANT_KYC_INCOMPLETE":
            return False, (
                "Koneksi gagal: verifikasi merchant belum selesai. Lengkapi dulu "
                "data merchant di dashboard SekaliPay."
            )
        return False, f"Koneksi gagal: {exc}"
    except Exception as exc:  # noqa: BLE001 - panel admin tidak boleh crash
        return False, f"Koneksi gagal: {exc}"
    if not secret_key(settings):
        message += (
            "\n\n⚠️ Secret key belum diisi. Tes koneksi memakai GET, jadi lolos; "
            "tetapi tagihan (POST) tidak bisa dibuat tanpa secret key."
        )
    return True, message


__all__ = [
    "api_key",
    "base_url",
    "callback_url",
    "check_connection",
    "clean_text",
    "is_configured",
    "is_valid_key",
    "mask",
    "payment_code",
    "return_url",
    "has_key",
    "secret_key",
]
