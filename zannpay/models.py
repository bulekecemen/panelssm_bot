"""Model data ZANNPAY (dataclass sederhana, tanpa dependensi bot).

Nilai dari API berupa string atau angka; semua diubah ke tipe yang aman di sini
agar pemanggil tidak perlu memeriksa tipe lagi.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

PAID_ALIASES = {"success", "paid", "settlement", "settled", "completed"}
FAILED_ALIASES = {"failed", "failure", "deny", "denied", "error"}
EXPIRED_ALIASES = {"expired", "expire"}
CANCELLED_ALIASES = {"canceled", "cancelled", "cancel"}


def normalize_status(value: object) -> str:
    """Ubah status ZANNPAY menjadi ``paid``/``pending``/``expired``/``cancelled``/``failed``."""

    raw = str(value or "").strip().lower()
    if raw in PAID_ALIASES:
        return "paid"
    if raw in EXPIRED_ALIASES:
        return "expired"
    if raw in CANCELLED_ALIASES:
        return "cancelled"
    if raw in FAILED_ALIASES:
        return "failed"
    return "pending"


def to_int(value: object) -> int:
    """Angka rupiah dari string/angka; nilai aneh menjadi 0."""

    if isinstance(value, bool):
        return 0
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return 0


def as_dict(value: object) -> "dict[str, Any]":
    """Ambil dict dari payload ``data`` bila bentuknya benar."""

    return dict(value) if isinstance(value, Mapping) else {}


@dataclass
class QrisTransaction:
    """Transaksi QRIS baru dari aksi ``new``."""

    trx_svr: str = ""
    trx_id: str = ""
    method_code: str = ""
    method_name: str = ""
    status: str = "pending"
    amount: int = 0
    fee: int = 0
    diterima: int = 0
    qr_url: str = ""
    qr_content: str = ""
    checkout_url: str = ""
    expired_at: str = ""
    note: str = ""
    extra: "dict[str, Any]" = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: object) -> "QrisTransaction":
        raw = as_dict(data)
        return cls(
            trx_svr=str(raw.get("trx_svr") or "").strip(),
            trx_id=str(raw.get("trx_id") or "").strip(),
            method_code=str(raw.get("method_code") or "").strip(),
            method_name=str(raw.get("method_name") or "").strip(),
            status=normalize_status(raw.get("status")),
            amount=to_int(raw.get("amount")),
            fee=to_int(raw.get("fee")),
            diterima=to_int(raw.get("diterima")),
            qr_url=str(raw.get("qr_url") or "").strip(),
            qr_content=str(raw.get("qr_content") or "").strip(),
            checkout_url=str(raw.get("checkout_url") or "").strip(),
            expired_at=str(raw.get("expired_at") or "").strip(),
            note=str(raw.get("note") or "").strip(),
            extra=raw,
        )


@dataclass
class PaymentStatus:
    """Status transaksi dari aksi ``status`` atau webhook."""

    trx_svr: str = ""
    trx_id: str = ""
    status: str = "pending"
    amount: int = 0
    fee: int = 0
    diterima: int = 0
    paid_at: str = ""
    expires_at: str = ""
    issuer_bank: str = ""
    rrn: str = ""
    extra: "dict[str, Any]" = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: object) -> "PaymentStatus":
        raw = as_dict(data)
        return cls(
            trx_svr=str(raw.get("trx_svr") or "").strip(),
            trx_id=str(raw.get("trx_id") or "").strip(),
            status=normalize_status(raw.get("status")),
            amount=to_int(raw.get("amount")),
            fee=to_int(raw.get("fee")),
            diterima=to_int(raw.get("diterima")),
            paid_at=str(raw.get("paid_at") or "").strip(),
            expires_at=str(raw.get("expired_at") or "").strip(),
            issuer_bank=str(raw.get("issuer_bank") or "").strip(),
            rrn=str(raw.get("rrn") or "").strip(),
            extra=raw,
        )


@dataclass
class MerchantProfile:
    """Profil merchant dari aksi ``profile``."""

    nama_pemilik: str = ""
    merchant: str = ""
    saldo_tersedia: str = ""
    saldo_kliring: str = ""
    whatsapp: str = ""
    email: str = ""

    @classmethod
    def from_dict(cls, data: object) -> "MerchantProfile":
        raw = as_dict(data)
        return cls(
            nama_pemilik=str(raw.get("nama_pemilik") or "").strip(),
            merchant=str(raw.get("merchant") or "").strip(),
            saldo_tersedia=str(raw.get("saldo_tersedia") or "").strip(),
            saldo_kliring=str(raw.get("saldo_kliring") or "").strip(),
            whatsapp=str(raw.get("whatsapp") or "").strip(),
            email=str(raw.get("email") or "").strip(),
        )


__all__ = [
    "MerchantProfile",
    "PaymentStatus",
    "QrisTransaction",
    "as_dict",
    "normalize_status",
    "to_int",
]
