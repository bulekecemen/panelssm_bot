"""Transfer bank manual: rekening tujuan, kode unik, dan batas bayar.

Alur inti:

1. Setiap order yang menunggu pembayaran mendapat kode unik (100-999) yang
   hanya dipakai satu order aktif, sehingga nominal ``total + kode`` unik.
2. Pembeli mentransfer **manual** ke rekening toko, lalu mengirim foto bukti
   lewat bot atau menekan tombol "Saya sudah transfer".
3. Admin memeriksa bukti tersebut di Panel Admin dan memutuskan
   verifikasi/tolak. Tidak ada pencocokan mutasi rekening otomatis, sehingga
   status lunas selalu berasal dari keputusan admin.

Modul ini tidak lagi memuat parser CSV/SMS/webhook maupun matcher mutasi;
yang tersisa hanya pengaturan rekening, alokasi kode unik, dan job kedaluwarsa.
"""

from __future__ import annotations

import random
import re
from typing import Any, Iterable, Mapping

from config import (
    BANK_ACCOUNT_HOLDER,
    BANK_ACCOUNT_NUMBER,
    BANK_NAME,
    PAYMENT_EXPIRE_MINUTES,
    UNIQUE_CODE_MAX,
    UNIQUE_CODE_MIN,
)


# ------------------------------------------------------------------ pengaturan
def _int_setting(
    settings: Mapping[str, Any], key: str, default: int, minimum: int, maximum: int
) -> int:
    try:
        value = int(str(settings.get(key) or default).strip())
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def bank_config(settings: Mapping[str, Any]) -> dict[str, Any]:
    """Rekening tujuan & aturan kode unik (dapat diubah dari panel admin)."""

    name = str(settings.get("bank_name") or BANK_NAME or "BCA").strip() or "BCA"
    number = str(
        settings.get("bank_account_number") or BANK_ACCOUNT_NUMBER or ""
    ).strip()
    holder = str(
        settings.get("bank_account_holder") or BANK_ACCOUNT_HOLDER or ""
    ).strip()
    code_min = _int_setting(settings, "unique_code_min", UNIQUE_CODE_MIN, 1, 999)
    code_max = _int_setting(settings, "unique_code_max", UNIQUE_CODE_MAX, 1, 999)
    if code_min > code_max:
        code_min, code_max = code_max, code_min
    return {
        "bank_name": name,
        "account_number": number,
        "account_holder": holder,
        "code_min": code_min,
        "code_max": code_max,
        "expire_minutes": _int_setting(
            settings, "payment_expire_minutes", PAYMENT_EXPIRE_MINUTES, 5, 1440
        ),
    }


def expire_minutes(settings: Mapping[str, Any]) -> int:
    return int(bank_config(settings)["expire_minutes"])


def mask_account(number: Any) -> str:
    """BCA •••• 7890 — nomor rekening tidak pernah tampil mentah ke channel."""

    digits = re.sub(r"\D", "", str(number or ""))
    if not digits:
        return "Belum diatur"
    tail = digits[-4:] if len(digits) >= 4 else digits
    return f"•••• {tail}"


def bank_label(settings: Mapping[str, Any]) -> str:
    return f"Transfer Bank — {bank_config(settings)['bank_name']}"


# ------------------------------------------------------------------ kode unik
def generate_unique_code(
    used: Iterable[int], minimum: int = UNIQUE_CODE_MIN, maximum: int = UNIQUE_CODE_MAX
) -> int:
    """Kode 3 digit yang belum dipakai order aktif lain."""

    taken = {int(value) for value in used if value is not None}
    if minimum > maximum:
        minimum, maximum = maximum, minimum
    options = [code for code in range(minimum, maximum + 1) if code not in taken]
    if not options:
        raise ValueError(
            "Tidak ada kode unik tersisa. Selesaikan atau batalkan sebagian order "
            "yang menunggu pembayaran."
        )
    return random.choice(options)


async def allocate_unique_code(conn, total: int, minimum: int, maximum: int) -> "tuple[int, int]":
    """Pilih kode unik dan hitung nominal bayar di dalam transaksi penulisan.

    Dipanggil dari dalam ``BEGIN IMMEDIATE`` sehingga dua order yang dibuat
    bersamaan tidak mungkin mendapat kode/nominal yang sama.
    """

    cursor = await conn.execute(
        "SELECT pay_amount FROM orders WHERE pay_amount IS NOT NULL "
        "AND payment_status IN ('pending_payment', 'awaiting_verification') "
        "UNION "
        "SELECT pay_amount FROM nokos_orders WHERE pay_amount IS NOT NULL "
        "AND payment_status IN ('pending_payment', 'awaiting_verification')"
    )
    rows = await cursor.fetchall()
    await cursor.close()
    used_amounts = {int(row[0]) for row in rows if row[0] is not None}
    code = generate_unique_code(
        (amount - int(total) for amount in used_amounts), minimum, maximum
    )
    pay_amount = int(total) + code
    if pay_amount in used_amounts:
        raise ValueError("Nominal berkode bentrok; coba lagi.")
    return code, pay_amount


# ------------------------------------------------------------------- kedaluwarsa
async def expire_old_orders(bot, db) -> int:
    """Tandai order yang melewati batas waktu (kode unik otomatis bebas).

    Dijalankan job setiap menit (efektif tiap 5 menit pada jadwal job), dan
    tetap memakai job expiry yang sudah ada agar tidak ada dua mekanisme.
    """

    from services import nokos as nokos_service
    from services import orders as order_service

    return await order_service.expire_overdue_invoices(
        bot, db
    ) + await nokos_service.expire_overdue_invoices(bot, db)
