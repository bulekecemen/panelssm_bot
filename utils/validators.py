"""Validasi input pengguna & admin."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

USERNAME_RE = re.compile(r"^@?[A-Za-z0-9._\-]{2,64}$")
DIGITS_RE = re.compile(r"[^0-9]")


def validate_target(value: "str | None") -> "str | None":
    """Validasi link/username target pesanan.

    Menerima URL http(s) yang valid, atau username/@username (banyak layanan
    SMM memakai username sebagai target). Mengembalikan nilai bersih atau None.
    """

    if not value:
        return None
    target = value.strip()
    if not (2 <= len(target) <= 500):
        return None
    if any(ch.isspace() for ch in target):
        return None
    if "://" in target:
        parts = urlsplit(target)
        if parts.scheme.lower() not in ("http", "https"):
            return None
        if not parts.netloc or "." not in parts.netloc:
            return None
        return target
    # Tanpa skema: harus terlihat seperti username/handle yang wajar.
    if USERNAME_RE.match(target):
        return target.lstrip("@")
    return None


def parse_quantity(text: "str | None", minimum: int, maximum: int) -> "tuple[int | None, str]":
    """Parse jumlah pesanan. Kembalikan (nilai, pesan_error)."""

    if not text:
        return None, "Jumlah pesanan tidak boleh kosong."
    cleaned = DIGITS_RE.sub("", text.strip())
    if not cleaned:
        return None, "Jumlah pesanan harus berupa angka (contoh: 1000)."
    try:
        quantity = int(cleaned)
    except ValueError:
        return None, "Jumlah pesanan tidak valid."
    if quantity <= 0:
        return None, "Jumlah pesanan harus lebih dari 0."
    if quantity < int(minimum):
        return None, f"Jumlah minimal untuk layanan ini adalah {minimum:,}.".replace(",", ".")
    if quantity > int(maximum):
        return None, f"Jumlah maksimal untuk layanan ini adalah {maximum:,}.".replace(",", ".")
    return quantity, ""


def parse_percent(value: "str | None") -> "Decimal | None":
    """Markup persen, boleh negatif (maks -100%) sampai 1000%."""

    if value is None:
        return None
    raw = value.strip().replace("%", "").replace(",", ".")
    if not raw:
        return None
    try:
        number = Decimal(raw)
    except InvalidOperation:
        return None
    if number < Decimal("-100") or number > Decimal("1000"):
        return None
    return number


def parse_amount(value: "str | None") -> "Decimal | None":
    """Nominal tetap >= 0 (menerima titik/koma sebagai pemisah ribuan)."""

    if value is None:
        return None
    raw = value.strip().replace("Rp", "").replace("rp", "").strip()
    raw = raw.replace(".", "").replace(",", ".")
    if not raw:
        return None
    try:
        number = Decimal(raw)
    except InvalidOperation:
        return None
    if number < 0 or number > Decimal("100000000"):
        return None
    return number


def parse_price(value: "str | None") -> "Decimal | None":
    """Harga manual per 1000 (> 0)."""

    amount = parse_amount(value)
    if amount is None or amount <= 0:
        return None
    return amount


def parse_positive_int(value: "str | None", minimum: int = 1, maximum: int = 10**9) -> "int | None":
    if not value:
        return None
    cleaned = DIGITS_RE.sub("", value.strip())
    if not cleaned:
        return None
    try:
        number = int(cleaned)
    except ValueError:
        return None
    if number < minimum or number > maximum:
        return None
    return number
