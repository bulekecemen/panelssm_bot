"""Tabel fee Withdraw Manual dan validasi dasar."""

from __future__ import annotations

MIN_WITHDRAW = 3_000
MAX_WITHDRAW = 100_000_000

EWALLETS = ("DANA", "OVO", "GOPAY")
BANKS = ("BANK BNI", "BANK BRI", "BANK MANDIRI", "BANK BCA", "SEABANK")
WD_JENIS = ("ewallet", "bank")


class FeeError(ValueError):
    """Parameter withdraw tidak valid."""


def normalize_bank(jenis: str, bank: str) -> str:
    """Ubah nama bank/e-wallet menjadi bentuk baku."""

    kind = str(jenis or "").strip().lower()
    name = " ".join(str(bank or "").split()).upper()
    if kind == "ewallet":
        if name not in EWALLETS:
            raise FeeError(f"E-Wallet tidak didukung: {bank}. Pilihan: {', '.join(EWALLETS)}.")
        return name
    if kind == "bank":
        if name not in BANKS:
            raise FeeError(f"Bank tidak didukung: {bank}. Pilihan: {', '.join(BANKS)}.")
        return name
    raise FeeError(f"Jenis withdraw tidak valid: {jenis}. Pilihan: ewallet, bank.")


def validate_amount(jumlah: object) -> int:
    """Pastikan jumlah withdraw berupa angka dalam rentang yang diizinkan."""

    try:
        value = int(jumlah)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise FeeError("Jumlah withdraw harus berupa angka.") from exc
    if value < MIN_WITHDRAW:
        raise FeeError(f"Jumlah minimal Rp{MIN_WITHDRAW:,}".replace(",", "."))
    if value > MAX_WITHDRAW:
        raise FeeError(f"Jumlah maksimal Rp{MAX_WITHDRAW:,}".replace(",", "."))
    return value


def calc_manual_fee(jenis: str, jumlah: object) -> int:
    """Fee Withdraw Manual sesuai tabel resmi."""

    kind = str(jenis or "").strip().lower()
    if kind not in WD_JENIS:
        raise FeeError(f"Jenis withdraw tidak valid: {jenis}. Pilihan: ewallet, bank.")
    amount = validate_amount(jumlah)
    if kind == "ewallet":
        if amount <= 100_000:
            return 500
        if amount <= 500_000:
            return 1_000
        return 2_500
    if amount <= 100_000:
        return 1_000
    if amount <= 500_000:
        return 2_500
    return 3_500


def total_deducted(jenis: str, jumlah: object) -> int:
    """Jumlah + fee yang dipotong dari saldo."""

    return validate_amount(jumlah) + calc_manual_fee(jenis, jumlah)


__all__ = [
    "BANKS",
    "EWALLETS",
    "FeeError",
    "MAX_WITHDRAW",
    "MIN_WITHDRAW",
    "WD_JENIS",
    "calc_manual_fee",
    "normalize_bank",
    "total_deducted",
    "validate_amount",
]
