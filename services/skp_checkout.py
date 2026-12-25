"""Gateway pembayaran pesanan katalog SKP lewat SekaliPay Reseller.

Autentikasi **hanya** header ``X-APIKEY`` (``sekalipay.reseller``). Tidak ada
secret key, ``X-Signature``, ``X-Timestamp``, atau HMAC.

Alur:

1. Pembeli memilih channel dari ``GET /v1/balance/channels`` (QRIS, VA,
   e-wallet). Channel ``status: off`` tetap tampil, ditandai tidak tersedia.
2. Bot membuat invoice ``POST /v1/balance`` sebesar harga pesanan. Tagihan
   disimpan di ``skp_topups`` dengan ``ref_id`` unik (maks 50 karakter).
3. Job ``skp_topup`` memantau ``GET /v1/balance/mutations``
   (``type=topup``, ``direction=credit``). Saat kredit cocok, pesanan
   ditandai lunas lalu langsung dikirim ke ``POST /v1/trx`` memakai saldo
   reseller. Satu pesanan tidak pernah punya dua POST ``/v1/trx``.

Yang dibayar pembeli adalah ``amount`` dari respons ``POST /v1/balance``
(nominal top up + biaya channel), bukan hitungan sendiri. ``expired_at`` dari
respons menjadi satu-satunya batas waktu bayar.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Mapping

from database import Database
from sekalipay.reseller import SekalipayResellerError
from services import skp
from utils.helpers import esc, fmt_deadline, format_rupiah

logger = logging.getLogger(__name__)

#: Metode gateway lama. Tidak lagi ditawarkan untuk pesanan katalog.
LEGACY_KINDS = ("sekalipay", "zannpay", "tokoshopp")
CHANNEL_TTL = 180
TYPE_ICONS = {"qris": "📱", "va": "🏦", "ewallet": "👛"}
TYPE_LABELS = {"qris": "QRIS", "va": "Virtual Account", "ewallet": "E-Wallet"}

_channel_cache: "tuple[float, str, list[dict[str, Any]]]" = (0.0, "", [])


def _int(value: Any, default: int = 0) -> int:
    """Nominal channel/tagihan dengan pembaca angka yang sama seperti katalog."""

    return skp.parse_amount(value, default)


async def channels(
    db: Database, force: bool = False, max_age: int = CHANNEL_TTL
) -> "list[dict[str, Any]]":
    """Daftar channel top up aktif dan nonaktif (cache beberapa menit)."""

    global _channel_cache
    key = await skp.api_key(db)
    stamp, cached_key, rows = _channel_cache
    cached_ok = bool(cached_key == key and rows)
    if not force and cached_ok and time.time() - stamp < max_age:
        return rows
    client = await skp.build_client(db)
    try:
        rows = await asyncio.to_thread(client.channels)
    except Exception:
        if cached_ok:
            logger.warning(
                "Gagal ambil channel SekaliPay; pakai daftar cache.", exc_info=True
            )
            return rows
        raise
    finally:
        client.close()
    rows = sorted(
        (row for row in rows if isinstance(row, dict)),
        key=lambda row: (
            0 if str(row.get("status")).lower() == "on" else 1,
            _int(row.get("sort_order")),
            str(row.get("name") or ""),
        ),
    )
    _channel_cache = (time.time(), key, rows)
    return rows


def icon(row: Mapping[str, Any]) -> str:
    return TYPE_ICONS.get(str(row.get("type") or "").lower(), "💳")


def channel_label(row: Mapping[str, Any]) -> str:
    """Label tombol: nama channel + perkiraan biaya (final dari tagihan)."""

    name = str(row.get("name") or row.get("service") or "Channel").strip()
    label = f"{icon(row)} {name}"
    fee = _int(row.get("fee_flat"))
    try:
        percent = float(str(row.get("fee_percentage") or 0).replace(",", "."))
    except (TypeError, ValueError):
        percent = 0.0
    parts: "list[str]" = []
    if fee > 0:
        parts.append(format_rupiah(fee))
    if percent > 0:
        parts.append(f"{percent:g}%")
    if parts:
        label += f" (+{' + '.join(parts)})"
    return label


async def start(
    db: Database, order: Mapping[str, Any], code: str
) -> "dict[str, Any]":
    """Buat (atau pakai ulang) invoice top up untuk satu pesanan."""

    amount = _int(order.get("sell_price"))
    if amount <= 0:
        raise SekalipayResellerError(
            "Harga pesanan tidak valid.", "INVALID_AMOUNT"
        )
    rows = await channels(db)
    row = next(
        (item for item in rows if str(item.get("service")) == str(code)), None
    )
    if row is None or str(row.get("status")).lower() != "on":
        raise SekalipayResellerError(
            "Channel pembayaran tidak aktif. Muat ulang metode.",
            "CODE_NOT_FOUND_OR_INACTIVE",
        )
    minimum = _int(row.get("minimum"))
    maximum = _int(row.get("maximum"))
    if minimum and amount < minimum:
        raise SekalipayResellerError(
            f"Channel ini minimal {format_rupiah(minimum)}. Pilih channel lain "
            "atau transfer manual.",
            "AMOUNT_MINIMUM",
        )
    if maximum and amount > maximum:
        raise SekalipayResellerError(
            f"Channel ini maksimal {format_rupiah(maximum)}. Pilih channel lain.",
            "AMOUNT_MAXIMUM",
        )
    return await skp.create_topup(
        db,
        str(row.get("service") or code),
        amount,
        order_id=int(order["id"]),
        channel_row=row,
    )


async def check(
    db: Database, bot: Any, order_id: int
) -> "tuple[str, str]":
    """Periksa kredit top up pesanan; kirim pesanan otomatis bila sudah lunas."""

    row = await db.fetchone(
        "SELECT ref_id FROM skp_topups WHERE order_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (int(order_id),),
    )
    if row is None:
        return "missing", "Belum ada tagihan untuk pesanan ini. Pilih metode lagi."
    return await skp.check_topup(db, str(row["ref_id"]), bot)


def text(order: Mapping[str, Any], row: Mapping[str, Any]) -> str:
    """Instruksi pembayaran: nominal tagihan dari respons top up."""

    amount = _int(row.get("amount"))
    price = _int(row.get("price"))
    fees = _int(row.get("fees"))
    code = str(row.get("code") or "").strip()
    lines = [
        "⚡ <b>PEMBAYARAN OTOMATIS</b>",
        "",
        f"Invoice: <code>{esc(order.get('invoice'))}</code>",
        f"Produk: {esc(order.get('product_name'))} — {esc(order.get('variant_name'))}",
        "",
        f"Total bayar: <b>{format_rupiah(amount)}</b>",
    ]
    if fees:
        lines.append(
            f"Saldo masuk: {format_rupiah(price)} + biaya {format_rupiah(fees)}"
        )
    lines += [
        f"Batas waktu: {fmt_deadline(row.get('expired_at'))}",
        f"Channel: {esc(code or '-')}",
        "",
        "Pembayaran dicek otomatis. Pesanan langsung dikirim setelah "
        "pembayaran diterima.",
    ]
    link = str(row.get("payment_link") or "").strip()
    if link:
        lines += ["", f"Link pembayaran:\n{esc(link)}"]
    elif row.get("qr_link"):
        lines += ["", f"QR / Link:\n{esc(row.get('qr_link'))}"]
    else:
        lines += [
            "",
            "⚠️ Link/QR belum siap. Jangan buat tagihan baru — tekan "
            "🔄 Cek Pembayaran beberapa saat lagi.",
        ]
    lines += ["", f"ref_id: <code>{esc(row.get('ref_id'))}</code>"]
    return "\n".join(lines)


__all__ = [
    "CHANNEL_TTL",
    "LEGACY_KINDS",
    "channel_label",
    "channels",
    "check",
    "icon",
    "start",
    "text",
]
