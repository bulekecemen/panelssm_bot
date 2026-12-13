"""Deposit saldo otomatis lewat gateway pembayaran yang sudah ada.

Gateway yang dipakai sama dengan pesanan: ZANNPAY, SekaliPay, dan TOKOSHOPP.
Alur:

1. Pengguna memilih nominal dan gateway. Bot membuat tagihan dan menyimpan
   barisnya di ``deposit_payments``.
2. Webhook gateway atau job ``deposit_sync`` (20 detik) memeriksa pembayaran.
3. Saat lunas, ``services.deposits.approve`` menambah saldo tepat satu kali.

Keamanan:

* Baris tagihan diklaim dengan syarat ``status = 'pending'`` di dalam satu
  perintah database. Pemanggil kedua (webhook dan polling) tidak mendapat
  klaim, jadi saldo tidak bisa masuk dua kali.
* Nominal yang diterima tidak boleh kurang dari nominal deposit. Bila kurang,
  status menjadi ``mismatch`` dan admin diberi tahu; saldo tidak berubah.
* Bukti foto tidak dipakai di alur ini. Saldo hanya dari pembayaran gateway.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from pathlib import Path
from typing import Any, Mapping

from database import Database
from services import deposits, notify, skp_pay
from utils import i18n
from utils.helpers import esc, format_rupiah, now_utc, parse_dt, utc_iso

logger = logging.getLogger(__name__)

AUTO_KINDS = skp_pay.AUTO_KINDS
LABELS = skp_pay.LABELS
DEFAULT_TTL_SECONDS = skp_pay.DEFAULT_TTL_SECONDS
MIN_AMOUNT = skp_pay.MIN_AMOUNT
PAID_STATUSES = skp_pay.PAID_STATUSES
CLOSED_STATUSES = skp_pay.CLOSED_STATUSES


class DepositPayError(Exception):
    """Tagihan deposit gagal dibuat/diperiksa; pesan aman ditampilkan."""


def ready_kinds(settings: Mapping[str, Any]) -> "list[str]":
    """Gateway otomatis yang kredensialnya sudah siap, urut tetap."""

    return [kind for kind in AUTO_KINDS if skp_pay.ready(settings, kind)]


def label(kind: str) -> str:
    return LABELS.get(str(kind or "").lower(), "Pembayaran Otomatis")


def _reference(code: object) -> str:
    """Referensi gateway unik per percobaan (ZANNPAY menolak yang dipakai ulang)."""

    base = f"{str(code or 'DEP')}-{int(time.time())}"
    return "".join(ch for ch in base if ch.isalnum() or ch in "-_")[:50]


def _expired(row: Mapping[str, Any]) -> bool:
    expires = parse_dt(row.get("expires_at"))
    return expires is not None and expires <= now_utc()


async def _customer_name(db: Database, telegram_id: int) -> str:
    row = await db.fetchone(
        "SELECT full_name FROM users WHERE telegram_id = ?", (int(telegram_id),)
    )
    name = str((row or {}).get("full_name") or "").strip()
    return (name or f"Pelanggan {telegram_id}")[:100]


async def _lang_for(db: Database, telegram_id: int) -> str:
    row = await db.fetchone(
        "SELECT lang FROM users WHERE telegram_id = ?", (int(telegram_id),)
    )
    return i18n.normalize((row or {}).get("lang"))


async def get_payment(db: Database, deposit_id: int) -> "dict[str, Any] | None":
    row = await db.fetchone(
        "SELECT * FROM deposit_payments WHERE deposit_id = ?", (int(deposit_id),)
    )
    return dict(row) if row is not None else None


async def create_payment(
    db: Database,
    deposit: Mapping[str, Any],
    kind: str,
    settings: "Mapping[str, Any] | None" = None,
) -> "dict[str, Any]":
    """Buat tagihan otomatis untuk satu deposit (atau pakai yang masih aktif)."""

    current = dict(settings or await db.get_settings())
    kind = str(kind or "").strip().lower()
    if kind not in AUTO_KINDS:
        raise DepositPayError("Gateway pembayaran otomatis tidak dikenal.")
    if not skp_pay.ready(current, kind):
        raise DepositPayError(f"{kind.upper()} belum diatur admin.")

    if str(deposit.get("status") or "") != deposits.STATUS_PENDING:
        raise DepositPayError("Deposit ini sudah selesai. Buat deposit baru.")

    amount = int(deposit.get("amount") or 0)
    if amount < MIN_AMOUNT:
        raise DepositPayError(
            f"Nominal minimum pembayaran otomatis adalah {format_rupiah(MIN_AMOUNT)}."
        )

    existing = await get_payment(db, int(deposit["id"]))
    if existing is not None:
        state = str(existing["status"])
        # Tagihan yang sudah dibayar tidak boleh dibuat ulang: uang bisa masuk
        # dua kali tanpa saldo tambahan.
        if state == "paid":
            raise DepositPayError("Pembayaran deposit ini sudah lunas.")
        if state == "mismatch":
            raise DepositPayError("Pembayaran deposit ini sedang diperiksa admin.")
        if state == "pending" and not _expired(existing):
            return existing

    reference = _reference(deposit.get("code"))
    try:
        data = await asyncio.to_thread(
            skp_pay._create_sync,
            kind,
            current,
            reference,
            amount,
            await _customer_name(db, int(deposit["telegram_id"])),
        )
    except Exception as exc:  # noqa: BLE001 - semua error gateway jadi pesan aman
        logger.warning(
            "Gagal membuat tagihan deposit %s (%s): %s",
            deposit.get("code"),
            kind,
            exc,
        )
        raise DepositPayError(f"Pembayaran otomatis gagal dibuat: {exc}") from exc

    expires = parse_dt(data.get("expires_at")) or (
        now_utc() + timedelta(seconds=DEFAULT_TTL_SECONDS)
    )
    now = utc_iso()
    external = str(data.get("external_id") or "")
    await db.execute(
        "INSERT INTO deposit_payments(deposit_id, provider, reference, external_id, "
        "amount, pay_amount, payment_link, qr_content, qr_url, checkout_url, status, "
        "gateway_status, expires_at, created_at, updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,'pending',?,?,?,?) "
        "ON CONFLICT(deposit_id) DO UPDATE SET provider = excluded.provider, "
        "reference = excluded.reference, external_id = excluded.external_id, "
        "amount = excluded.amount, pay_amount = excluded.pay_amount, "
        "payment_link = excluded.payment_link, qr_content = excluded.qr_content, "
        "qr_url = excluded.qr_url, checkout_url = excluded.checkout_url, "
        "status = 'pending', gateway_status = excluded.gateway_status, "
        "expires_at = excluded.expires_at, paid_at = NULL, "
        "created_at = excluded.created_at, updated_at = excluded.updated_at",
        (
            int(deposit["id"]),
            kind,
            reference,
            external,
            amount,
            int(data.get("pay_amount") or amount),
            str(data.get("payment_link") or ""),
            str(data.get("qr_content") or ""),
            str(data.get("qr_url") or ""),
            str(data.get("checkout_url") or ""),
            str(data.get("gateway_status") or "pending")[:40],
            utc_iso(expires),
            now,
            now,
        ),
    )
    await db.execute(
        "UPDATE deposits SET method = ?, updated_at = ? "
        "WHERE id = ? AND status = 'pending'",
        (kind, now, int(deposit["id"])),
    )
    row = await get_payment(db, int(deposit["id"]))
    if row is None:  # pragma: no cover - proteksi tambahan
        raise DepositPayError("Tagihan otomatis gagal disimpan.")
    if kind == "tokoshopp" and not row.get("qr_url"):
        raise DepositPayError("TOKOSHOPP tidak mengirim gambar QRIS. Coba lagi.")
    return row


def qr_path(code: object, row: Mapping[str, Any]) -> "Path | None":
    """Gambar QR untuk ZANNPAY/TOKOSHOPP, atau ``None``."""

    try:
        return skp_pay.qr_path(code, row)
    except Exception:  # noqa: BLE001 - QR gagal dibuat tidak membatalkan tagihan
        logger.exception("Gagal membuat gambar QR deposit %s.", code)
        return None


async def close(db: Database, deposit_id: int, gateway: str = "") -> None:
    """Tutup tagihan otomatis yang belum dibayar dan batalkan depositnya."""

    deposit = await deposits.get(db, int(deposit_id))
    now = utc_iso()
    await db.execute(
        "UPDATE deposit_payments SET status = 'expired', gateway_status = ?, "
        "updated_at = ? WHERE deposit_id = ? AND status = 'pending'",
        (gateway or "expired", now, int(deposit_id)),
    )
    if deposit is not None and str(deposit["status"]) == deposits.STATUS_PENDING:
        await deposits.cancel(db, int(deposit_id), int(deposit["telegram_id"]))


async def settle(
    db: Database, bot, row: Mapping[str, Any], amount: int = 0
) -> bool:
    """Tandai lunas lalu tambah saldo lewat ``deposits.approve`` (sekali saja)."""

    base = int(row.get("amount") or 0)
    paid = int(amount or row.get("pay_amount") or 0)
    now = utc_iso()

    if base and paid and paid < base:
        changed = await db.execute(
            "UPDATE deposit_payments SET status = 'mismatch', updated_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (now, int(row["id"])),
        )
        if changed:
            await notify.notify_admins(
                bot,
                "⚠️ <b>Nominal deposit otomatis tidak sesuai</b>\n\n"
                f"Kode: <code>{esc(row.get('reference'))}</code>\n"
                f"Deposit: {format_rupiah(base)}\n"
                f"Diterima: {format_rupiah(paid)}\n\n"
                "Saldo TIDAK ditambahkan. Periksa dashboard gateway.",
            )
        return False

    claimed = await db.execute(
        "UPDATE deposit_payments SET status = 'paid', gateway_status = 'paid', "
        "paid_at = ?, updated_at = ? WHERE id = ? AND status = 'pending'",
        (now, now, int(row["id"])),
    )
    if claimed != 1:
        return False

    try:
        result = await deposits.approve(db, int(row["deposit_id"]), None)
    except Exception:  # noqa: BLE001 - saldo tidak boleh tercatat setengah jalan
        logger.exception("Kredit deposit otomatis %s gagal.", row.get("deposit_id"))
        await db.execute(
            "UPDATE deposit_payments SET status = 'pending', paid_at = NULL, "
            "gateway_status = 'paid', updated_at = ? WHERE id = ? AND status = 'paid'",
            (utc_iso(), int(row["id"])),
        )
        return False

    if result is None:
        # Deposit sudah dibatalkan/diproses lebih dulu; jangan kredit.
        await db.execute(
            "UPDATE deposit_payments SET status = 'closed', updated_at = ? "
            "WHERE id = ? AND status = 'paid'",
            (utc_iso(), int(row["id"])),
        )
        logger.warning(
            "Pembayaran deposit %s masuk setelah deposit ditutup.", row.get("deposit_id")
        )
        if bot is not None:
            await notify.notify_admins(
                bot,
                "⚠️ <b>Pembayaran deposit masuk setelah deposit ditutup</b>\n\n"
                f"Kode: <code>{esc(row.get('reference'))}</code>\n"
                f"Gateway: {esc(str(row.get('provider')).upper())}\n"
                f"Nominal: {format_rupiah(base or paid)}\n\n"
                "Saldo TIDAK ditambahkan otomatis. Periksa gateway lalu "
                "kembalikan dana atau tambah saldo lewat menu pengguna.",
            )
        return False

    if bot is None:  # pemanggilan dari uji tanpa bot
        return True
    lang = await _lang_for(db, int(result["telegram_id"]))
    await notify.send(
        bot,
        int(result["telegram_id"]),
        i18n.t(
            lang,
            "dep_auto_paid",
            code=esc(result["code"]),
            amount=format_rupiah(result["amount"]),
            balance=format_rupiah(result.get("balance") or 0),
        ),
    )
    await notify.notify_admins(
        bot,
        "💳 <b>Deposit Otomatis Lunas</b>\n\n"
        f"Kode: <code>{esc(result['code'])}</code>\n"
        f"Pengguna: <code>{int(result['telegram_id'])}</code>\n"
        f"Gateway: {esc(str(row.get('provider')).upper())}\n"
        f"Nominal: <b>{format_rupiah(result['amount'])}</b>\n"
        f"Saldo baru: <b>{format_rupiah(result.get('balance') or 0)}</b>",
    )
    return True


async def check(db: Database, bot, deposit_id: int) -> "tuple[bool, str]":
    """Periksa satu tagihan deposit sekarang (tombol pengguna atau job)."""

    row = await get_payment(db, int(deposit_id))
    if row is None:
        return False, "Tagihan otomatis belum dibuat."
    deposit_row = await deposits.get(db, int(deposit_id))
    if deposit_row is not None and str(deposit_row["status"]) == deposits.STATUS_APPROVED:
        return True, "Deposit ini sudah lunas."
    status = str(row["status"])
    if status == "paid":
        return True, "Pembayaran ini sudah lunas."
    if status == "mismatch":
        return False, "Nominal pembayaran tidak sesuai. Admin sedang memeriksa."
    if status in CLOSED_STATUSES or status == "closed":
        return False, "Tagihan sudah kedaluwarsa. Buat deposit baru."

    settings = await db.get_settings()
    provider = str(row.get("provider") or "")
    if not skp_pay.ready(settings, provider):
        return False, f"{provider.upper()} belum diatur admin."
    try:
        gateway_status, amount = await asyncio.to_thread(
            skp_pay._fetch_status, provider, settings, row
        )
    except Exception as exc:  # noqa: BLE001 - tampilkan alasan yang aman
        return False, f"Gagal memeriksa pembayaran: {exc}"

    if gateway_status in PAID_STATUSES:
        ok = await settle(db, bot, row, amount)
        return (
            ok,
            "Pembayaran diterima. Saldo ditambahkan."
            if ok
            else "Pembayaran sudah tercatat atau perlu dicek admin.",
        )
    if gateway_status in CLOSED_STATUSES or _expired(row):
        await close(db, int(deposit_id), gateway_status)
        return False, "Tagihan kedaluwarsa. Buat deposit baru."
    return False, "Pembayaran belum terdeteksi. Tunggu sebentar lalu cek lagi."


async def settle_reference(
    db: Database,
    bot,
    provider: str,
    reference: str,
    status: str,
    amount: int = 0,
) -> "tuple[bool, str] | None":
    """Dipakai webhook gateway. ``None`` bila referensi bukan tagihan deposit."""

    row = await db.fetchone(
        "SELECT * FROM deposit_payments WHERE provider = ? AND reference = ? "
        "COLLATE NOCASE LIMIT 1",
        (str(provider or "").lower(), str(reference or "").strip()),
    )
    if row is None:
        return None
    current = str(status or "").lower()
    if current in PAID_STATUSES:
        ok = await settle(db, bot, row, amount)
        return ok, "Deposit diterima." if ok else "Deposit sudah diproses."
    if current in CLOSED_STATUSES:
        await close(db, int(row["deposit_id"]), current)
        return True, f"Tagihan deposit ditandai {current}."
    return True, "Status deposit masih menunggu."


async def poll_pending(bot, db: Database, limit: int = 5) -> int:
    """Cek tagihan deposit yang masih menunggu; kembalikan jumlah yang lunas."""

    rows = await db.fetchall(
        "SELECT deposit_id FROM deposit_payments WHERE status = 'pending' "
        "ORDER BY id ASC LIMIT ?",
        (int(limit),),
    )
    settled = 0
    for row in rows:
        try:
            ok, _ = await check(db, bot, int(row["deposit_id"]))
            if ok:
                settled += 1
        except Exception:  # noqa: BLE001 - satu tagihan gagal, lanjut sisanya
            logger.exception(
                "Cek tagihan deposit %s gagal.", row.get("deposit_id")
            )
    return settled


__all__ = [
    "AUTO_KINDS",
    "DepositPayError",
    "check",
    "close",
    "create_payment",
    "get_payment",
    "label",
    "poll_pending",
    "qr_path",
    "ready_kinds",
    "settle",
    "settle_reference",
]
