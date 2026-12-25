"""Pengaturan & pemeriksaan koneksi SekaliPay **Reseller API**.

Gateway pembayaran otomatis memakai Reseller API (``https://sekalipay.com/api``)
dengan header ``X-APIKEY`` saja. Tidak ada secret key, signature, atau HMAC.
QRIS dibuat lewat ``POST /v1/balance`` (top up saldo reseller) memakai channel
dari ``GET /v1/balance/channels``; pelunasan dipantau dari
``GET /v1/balance/mutations``.

API key disimpan terenkripsi di tabel setelan (``sekalipay_api_key``). Bila
kosong, dipakai ``skp_api_key`` (menu SekaliPay Reseller), lalu nilai ``.env``.
Modul ini tidak pernah mencetak rahasia ke log atau pesan Telegram.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, Mapping

from config import (
    SEKALIPAY_API_KEY,
    SEKALIPAY_BASE_URL,
    SEKALIPAY_PAYMENT_CODE,
    SEKALIPAY_RESELLER_API_KEY,
    SEKALIPAY_RESELLER_BASE_URL,
    SEKALIPAY_SECRET_KEY,
)
from sekalipay.reseller import (
    SekalipayResellerClient,
    SekalipayResellerError,
)
from utils import secretbox
from utils.helpers import format_rupiah

logger = logging.getLogger(__name__)

KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{8,200}$")

_TOPUP_FIELDS = (
    "payment_link",
    "payment_url",
    "qr_link",
    "invoice",
    "amount",
    "price",
    "fees",
    "expired_at",
    "expires_at",
)


def api_key(settings: Mapping[str, Any]) -> str:
    """API key Reseller SekaliPay; nilai terenkripsi dibuka di sini."""

    raw = str(
        settings.get("sekalipay_api_key")
        or settings.get("skp_api_key")
        or SEKALIPAY_API_KEY
        or SEKALIPAY_RESELLER_API_KEY
        or ""
    ).strip()
    return secretbox.unseal(raw).strip() if raw else ""


def secret_key(settings: Mapping[str, Any]) -> str:
    """Secret key lama (hanya untuk verifikasi webhook merchant lama)."""

    raw = str(
        settings.get("sekalipay_secret_key") or SEKALIPAY_SECRET_KEY or ""
    ).strip()
    return secretbox.unseal(raw).strip() if raw else ""


def has_key(settings: Mapping[str, Any]) -> bool:
    """True bila API key sudah diisi."""

    return bool(api_key(settings))


def clean_text(text: object) -> str:
    """Buang spasi dan baris baru dari nilai hasil salin admin."""

    return "".join(str(text or "").split())


def is_valid_key(text: object) -> bool:
    """True bila teks bisa dipakai sebagai API key SekaliPay."""

    value = clean_text(text)
    return bool(KEY_RE.match(value)) or (16 <= len(value) <= 200 and value.isprintable())


def base_url(settings: Mapping[str, Any]) -> str:
    """Base URL Reseller API, selalu berakhiran ``/api``."""

    raw = str(
        settings.get("sekalipay_base_url")
        or SEKALIPAY_BASE_URL
        or SEKALIPAY_RESELLER_BASE_URL
        or ""
    ).strip().rstrip("/")
    if raw and not raw.endswith("/api"):
        raw += "/api"
    return raw or "https://sekalipay.com/api"


def payment_code(settings: Mapping[str, Any]) -> str:
    """Kode channel QRIS pilihan admin; bawaan ``QRIS_CUSTOM``."""

    raw = str(
        settings.get("sekalipay_payment_code") or SEKALIPAY_PAYMENT_CODE or ""
    ).strip()
    return raw.upper() or "QRIS_CUSTOM"


def is_configured(settings: Mapping[str, Any]) -> bool:
    """True bila API key Reseller sudah siap membuat tagihan QRIS."""

    return bool(api_key(settings))


def mask(settings: Mapping[str, Any]) -> str:
    """Tampilan API key yang aman untuk pesan admin."""

    value = api_key(settings)
    return secretbox.mask(value) if value else "belum diisi"


def _client(settings: Mapping[str, Any]) -> SekalipayResellerClient:
    return SekalipayResellerClient(
        api_key(settings), base_url=base_url(settings), timeout=25.0
    )


def _int(value: Any, default: int = 0) -> int:
    from services import skp

    return skp.parse_amount(value, default)


def link_of(data: Mapping[str, Any]) -> str:
    """Link bayar atau QR dari respons top up; kosong bila belum siap."""

    return str(
        data.get("payment_link")
        or data.get("payment_url")
        or data.get("qr_link")
        or ""
    ).strip()


def _merge(target: "dict[str, Any]", extra: Mapping[str, Any]) -> None:
    if not isinstance(extra, Mapping):
        return
    for key in _TOPUP_FIELDS:
        value = extra.get(key)
        if value not in (None, "", 0) and not target.get(key):
            target[key] = value
    if not target.get("payment_link") and target.get("payment_url"):
        target["payment_link"] = target["payment_url"]
    if not target.get("expired_at") and target.get("expires_at"):
        target["expired_at"] = target["expires_at"]


def _detail(client: SekalipayResellerClient, ref_id: str) -> "dict[str, Any]":
    """Ambil link/QR top up yang sudah terbit (detail transaksi atau daftar)."""

    found: "dict[str, Any]" = {}
    try:
        data = client.transaction(ref_id)
        if isinstance(data, dict):
            _merge(found, data)
    except SekalipayResellerError:
        pass
    if link_of(found):
        return found
    try:
        rows = client.transactions(1, 100)
    except SekalipayResellerError:
        return found
    if isinstance(rows, dict):
        rows = rows.get("transactions")
    if not isinstance(rows, list):
        return found
    for entry in rows:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("ref_id") or "").strip() == ref_id:
            _merge(found, entry)
            break
    return found


def channels_sync(settings: Mapping[str, Any]) -> "list[dict[str, Any]]":
    """Daftar channel top up reseller (aktif dan nonaktif)."""

    with _client(settings) as client:
        return client.channels()


def pick_channel(
    channels: "list[dict[str, Any]]", preferred: str = ""
) -> "dict[str, Any] | None":
    """Pilih channel aktif: kode pilihan admin, lalu QRIS pertama, lalu aktif pertama."""

    preferred = str(preferred or "").strip()
    active = [
        row
        for row in channels
        if isinstance(row, dict) and str(row.get("status") or "").lower() == "on"
    ]
    if preferred:
        for row in active:
            code = str(row.get("service") or "").strip()
            if code == preferred or code.upper() == preferred.upper():
                return row
    for row in active:
        if str(row.get("type") or "").lower() == "qris":
            return row
    return active[0] if active else None


def resolve_channel(settings: Mapping[str, Any]) -> "dict[str, Any] | None":
    """Ambil channel dari API lalu pilih yang cocok untuk QRIS."""

    return pick_channel(channels_sync(settings), payment_code(settings))


def topup_sync(
    settings: Mapping[str, Any], ref_id: str, code: str, amount: int
) -> "dict[str, Any]":
    """Buat (atau lanjutkan) invoice top up QRIS dengan ``ref_id`` tetap.

    Sesuai dokumentasi Reseller API: ``amount`` di respons adalah total yang
    dibayar pembeli, ``price`` adalah saldo yang masuk. Bila link/QR belum
    terbit, permintaan diulang dengan ``ref_id`` yang sama lalu detail
    transaksi diambil. ``REF_ID_ALREADY_EXIST`` tidak dianggap gagal.
    """

    ref_id = str(ref_id or "").strip()
    if not ref_id:
        raise SekalipayResellerError("ref_id top up wajib diisi.", "INVALID_REF")
    target = int(amount or 0)
    if target <= 0:
        raise SekalipayResellerError("Nominal top up tidak valid.", "INVALID_AMOUNT")
    with _client(settings) as client:
        channel_code = str(code or "").strip()
        if not channel_code:
            channel = pick_channel(client.channels(), payment_code(settings))
            if channel is None:
                raise SekalipayResellerError(
                    "Channel QRIS tidak aktif.", "CODE_NOT_FOUND_OR_INACTIVE"
                )
            channel_code = str(channel.get("service") or "")
        data: "dict[str, Any]" = {}
        try:
            result = client.topup(ref_id, channel_code, target)
            if isinstance(result, dict):
                data.update(result)
        except SekalipayResellerError as exc:
            if str(exc.code or "").upper() != "REF_ID_ALREADY_EXIST":
                raise
            data = _detail(client, ref_id)
        for attempt in range(3):
            if link_of(data):
                break
            if attempt:
                time.sleep(2)
                try:
                    again = client.topup(ref_id, channel_code, target)
                    if isinstance(again, dict):
                        _merge(data, again)
                except SekalipayResellerError as exc:
                    err = str(exc.code or "").upper()
                    if err not in (
                        "REF_ID_ALREADY_EXIST",
                        "REQUEST_TIMEOUT",
                        "INTERNAL_SERVER_ERROR",
                        "CONNECTION_ERROR",
                    ):
                        break
            if not link_of(data):
                _merge(data, _detail(client, ref_id))
        data.setdefault("ref_id", ref_id)
        data.setdefault("payment_code", channel_code)
        return data


def credits_sync(settings: Mapping[str, Any]) -> "list[dict[str, Any]]":
    """Mutasi kredit top up terbaru dari saldo reseller."""

    with _client(settings) as client:
        raw = client.mutations(1, 100, "credit", "topup")
    rows = raw.get("data") if isinstance(raw, Mapping) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def match_credit(
    entries: "list[dict[str, Any]]", ref_id: str = "", invoice: str = ""
) -> "dict[str, Any] | None":
    """Cari mutasi kredit yang cocok dengan ``ref_id`` atau ``invoice``."""

    ref_id = str(ref_id or "").strip()
    invoice = str(invoice or "").strip()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if ref_id and str(entry.get("ref_id") or "").strip() == ref_id:
            return entry
        if invoice and str(entry.get("invoice") or "").strip() == invoice:
            return entry
    return None


def credit_for(
    settings: Mapping[str, Any], ref_id: str = "", invoice: str = ""
) -> "dict[str, Any] | None":
    """Satu panggilan mutasi untuk mencari kredit top up tertentu."""

    return match_credit(credits_sync(settings), ref_id, invoice)


def friendly_error(exc: Exception) -> str:
    """Pesan error Reseller yang aman ditampilkan ke admin/pembeli."""

    try:
        from services import skp

        return skp.error_message(exc)
    except Exception:  # noqa: BLE001 - cadangan
        return str(exc)[:200]


def _probe(settings: Mapping[str, Any]) -> str:
    """Baca saldo dan channel reseller (tanpa membuat transaksi)."""

    with _client(settings) as client:
        balance = client.balance()
        rows = client.channels()
    active = [
        row
        for row in rows
        if isinstance(row, dict) and str(row.get("status") or "").lower() == "on"
    ]
    text = f"Koneksi berhasil. Saldo reseller: {format_rupiah(balance)}."
    qris = [
        row for row in active if str(row.get("type") or "").lower() == "qris"
    ]
    if not active:
        return text + " Namun belum ada channel pembayaran yang aktif."
    text += f" {len(active)} channel aktif"
    if qris:
        row = qris[0]
        text += (
            f"; QRIS: {row.get('name') or 'QRIS'} "
            f"({row.get('service') or '-'})"
        )
        preferred = payment_code(settings)
        if preferred and not any(
            str(item.get("service") or "").upper() == preferred.upper()
            for item in active
        ):
            text += f". Kode pilihan '{preferred}' tidak aktif; sistem memakai QRIS di atas."
    else:
        text += "; belum ada channel bertipe QRIS aktif."
    return text + "."


async def check_connection(settings: Mapping[str, Any]) -> "tuple[bool, str]":
    """Tes API key Reseller dengan membaca saldo dan channel."""

    if not has_key(settings):
        return False, "API key Reseller SekaliPay belum disimpan."
    try:
        message = await asyncio.to_thread(_probe, settings)
    except SekalipayResellerError as exc:
        code = str(getattr(exc, "code", "") or "").upper()
        if code == "INVALID_API_KEY":
            return False, (
                "Koneksi gagal: INVALID_API_KEY.\n\n"
                "Artinya API key tidak dikenali. Periksa:\n"
                "1. Pakai API key Reseller dari sekalipay.com → Settings → API "
                "(bukan API key merchant).\n"
                "2. Key lama yang sudah diganti tidak berlaku lagi."
            )
        if code == "ACCOUNT_MUST_BE_RESELLER":
            return False, (
                "Koneksi gagal: akun SekaliPay belum berstatus reseller. "
                "Daftar sebagai reseller lebih dulu di dashboard SekaliPay."
            )
        if code == "INVALID_IP":
            return False, (
                "Koneksi gagal: alamat IP publik server belum ada di whitelist. "
                "Buka dashboard reseller SekaliPay → Settings/API, lalu "
                "tambahkan IP publik server."
            )
        if code == "THE_ACCOUNT_HAS_BEEN_SUSPENDED":
            return False, "Koneksi gagal: akun SekaliPay ditangguhkan."
        return False, f"Koneksi gagal: {exc}"
    except Exception as exc:  # noqa: BLE001 - panel admin tidak boleh crash
        return False, f"Koneksi gagal: {exc}"
    return True, message


__all__ = [
    "api_key",
    "base_url",
    "channels_sync",
    "check_connection",
    "clean_text",
    "credit_for",
    "credits_sync",
    "friendly_error",
    "has_key",
    "is_configured",
    "is_valid_key",
    "link_of",
    "mask",
    "match_credit",
    "payment_code",
    "pick_channel",
    "resolve_channel",
    "secret_key",
    "topup_sync",
]
