"""Pembayaran QRIS otomatis untuk pesanan katalog SKP.

Tiga gateway yang sudah ada dipakai ulang: SekaliPay **Reseller API** (top up
QRIS), ZANNPAY, dan TOKOSHOPP. Tagihan disimpan di ``skp_gateway_orders``
(satu baris per pesanan).

Alur: ``create_payment`` membuat tagihan, webhook atau job ``skp_pay`` (20
detik) mendeteksi lunas, lalu ``settle`` menandai pesanan lunas dan langsung
memanggil ``skp.submit_order``.

Pelunasan dijamin sekali. Klaim baris gateway dan perubahan status pesanan
dilakukan dalam satu transaksi dengan syarat ``status = 'pending'``. Pemanggil
kedua (webhook atau polling) tidak mendapat klaim dan berhenti.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from pathlib import Path
from typing import Any, Mapping

from database import Database
from services import notify, skp, sekalipay_pay, tokoshopp_pay, zannpay_pay
from sekalipay.reseller import SekalipayResellerError
from tokoshopp import TokoshoppClient
from utils.helpers import esc, fmt_deadline, format_rupiah, now_utc, parse_dt, utc_iso
from zannpay import ZannpayClient

logger = logging.getLogger(__name__)

AUTO_KINDS = ("sekalipay", "zannpay", "tokoshopp")
LABELS = {
    "sekalipay": "Pembayaran Otomatis (SEKALIPAY)",
    "zannpay": "Pembayaran Otomatis (ZANNPAY)",
    "tokoshopp": "Pembayaran Otomatis (TOKOSHOPP)",
}
DEFAULT_TTL_SECONDS = 1800
MIN_AMOUNT = 1000
PAID_STATUSES = {"paid", "completed", "success", "settlement", "settled", "capture"}
CLOSED_STATUSES = {
    "expired",
    "expire",
    "canceled",
    "cancelled",
    "cancel",
    "failed",
    "failure",
    "deny",
    "denied",
}
PAYABLE_ORDER_STATUSES = ("waiting_payment", "waiting_verification")


class SkpPayError(Exception):
    """Tagihan otomatis gagal dibuat/diperiksa; pesan aman ditampilkan."""


def is_auto(method: Mapping[str, Any]) -> bool:
    return str(method.get("kind") or "").strip().lower() in AUTO_KINDS


def ready(settings: Mapping[str, Any], kind: str) -> bool:
    """True bila kredensial gateway sudah diisi admin."""

    check = {
        "sekalipay": sekalipay_pay.is_configured,
        "zannpay": zannpay_pay.is_configured,
        "tokoshopp": tokoshopp_pay.is_configured,
    }.get(str(kind or "").lower())
    return bool(check and check(settings))


def _client(kind: str, settings: Mapping[str, Any]) -> Any:
    """Klien gateway siap pakai (sinkron)."""

    if kind == "zannpay":
        return ZannpayClient(
            zannpay_pay.merchant(settings),
            zannpay_pay.secret_key(settings),
            base_url=zannpay_pay.base_url(settings),
            timeout=30.0,
        )
    if kind == "tokoshopp":
        return TokoshoppClient(
            tokoshopp_pay.api_key(settings),
            base_url=tokoshopp_pay.base_url(settings),
            timeout=45.0,
        )
    raise SkpPayError("Gateway pembayaran otomatis tidak dikenal.")


def _call(client: Any, method: str, *args: Any, **kwargs: Any) -> Any:
    """Jalankan satu panggilan klien gateway lalu tutup koneksinya."""

    try:
        return getattr(client, method)(*args, **kwargs)
    finally:
        client.close()


def _reference(invoice: object) -> str:
    base = f"{str(invoice or 'SKP')}-{int(time.time())}"
    return "".join(ch for ch in base if ch.isalnum() or ch in "-_")[:50]


async def _customer_name(db: Database, order: Mapping[str, Any]) -> str:
    telegram_id = int(order.get("user_telegram_id") or 0)
    if telegram_id:
        row = await db.fetchone(
            "SELECT full_name FROM users WHERE telegram_id = ?", (telegram_id,)
        )
        if row and row["full_name"]:
            return str(row["full_name"])[:100]
    return f"Pelanggan {telegram_id}"[:100]


# ------------------------------------------------------------------ creation
def _create_sync(
    kind: str,
    settings: Mapping[str, Any],
    reference: str,
    amount: int,
    name: str,
) -> "dict[str, Any]":
    """Buat satu tagihan lewat klien gateway yang sudah ada (sinkron)."""

    note = f"Invoice {reference}"
    if kind == "sekalipay":
        try:
            channel = sekalipay_pay.resolve_channel(settings)
            if channel is None:
                raise SkpPayError(
                    "Tidak ada channel QRIS aktif di akun SekaliPay Reseller."
                )
            data = sekalipay_pay.topup_sync(
                settings,
                reference,
                str(channel.get("service") or ""),
                int(amount),
            )
        except SekalipayResellerError as exc:
            raise SkpPayError(
                f"Pembayaran otomatis gagal dibuat: {sekalipay_pay.friendly_error(exc)}"
            ) from exc
        except SkpPayError:
            raise
        except Exception as exc:  # noqa: BLE001 - pesan aman untuk pembeli
            raise SkpPayError(f"Pembayaran otomatis gagal dibuat: {exc}") from exc
        link = sekalipay_pay.link_of(data)
        return {
            "external_id": data.get("invoice") or "",
            "pay_amount": skp.parse_amount(data.get("amount"), int(amount)) or int(amount),
            "payment_link": link,
            "qr_url": data.get("qr_link") or "",
            "checkout_url": link,
            "expires_at": data.get("expired_at") or data.get("expires_at"),
            "gateway_status": data.get("status") or "pending",
        }

    if kind == "zannpay":
        trx = _call(
            _client(kind, settings),
            "create_qris",
            reference,
            amount,
            callback_url=zannpay_pay.callback_url(settings),
            note=note[:120],
            expired_time="30m",
            type_fee=zannpay_pay.type_fee(settings),
            payment=zannpay_pay.payment_code(settings),
        )
        checkout = str(getattr(trx, "checkout_url", "") or "")
        return {
            "external_id": getattr(trx, "trx_id", "") or reference,
            "pay_amount": int(getattr(trx, "amount", 0) or amount),
            "payment_link": checkout,
            "qr_content": getattr(trx, "qr_content", "") or "",
            "qr_url": getattr(trx, "qr_url", "") or "",
            "checkout_url": checkout,
            "expires_at": getattr(trx, "expired_at", ""),
            "gateway_status": getattr(trx, "status", "") or "pending",
        }

    if kind == "tokoshopp":
        trx = _call(_client(kind, settings), "create_payment", reference, amount)
        return {
            "external_id": getattr(trx, "transaction_id", "") or "",
            "pay_amount": int(getattr(trx, "total", 0) or amount),
            "qr_url": getattr(trx, "qr_image", "") or "",
            "expires_at": getattr(trx, "expires_at", ""),
            "gateway_status": getattr(trx, "status", "") or "pending",
        }

    raise SkpPayError("Gateway pembayaran otomatis tidak dikenal.")


async def create_payment(
    db: Database,
    order: Mapping[str, Any],
    method: Mapping[str, Any],
    settings: "Mapping[str, Any] | None" = None,
) -> "dict[str, Any]":
    """Buat (atau pakai ulang) tagihan otomatis untuk satu pesanan SKP."""

    current = dict(settings or await db.get_settings())
    kind = str(method.get("kind") or "").lower()
    if kind not in AUTO_KINDS:
        raise SkpPayError("Metode ini bukan pembayaran otomatis.")
    if not ready(current, kind):
        raise SkpPayError(f"{kind.upper()} belum diatur admin. Pilih metode lain.")
    amount = int(order.get("sell_price") or 0)
    if amount < MIN_AMOUNT:
        raise SkpPayError(
            f"Nominal minimum pembayaran otomatis adalah {format_rupiah(MIN_AMOUNT)}."
        )
    existing = await db.fetchone(
        "SELECT * FROM skp_gateway_orders WHERE order_id = ? AND provider = ? "
        "AND status = 'pending'",
        (int(order["id"]), kind),
    )
    if existing and not _expired(existing):
        return existing

    reference = _reference(order.get("invoice"))
    try:
        data = await asyncio.to_thread(
            _create_sync,
            kind,
            current,
            reference,
            amount,
            await _customer_name(db, order),
        )
    except Exception as exc:  # noqa: BLE001 - semua error gateway jadi pesan aman
        logger.warning(
            "Gagal membuat tagihan SKP %s (%s): %s", order.get("invoice"), kind, exc
        )
        raise SkpPayError(f"Pembayaran otomatis gagal dibuat: {exc}") from exc

    expires = parse_dt(data.get("expires_at")) or (
        now_utc() + timedelta(seconds=DEFAULT_TTL_SECONDS)
    )
    now = utc_iso()
    external = str(data.get("external_id") or "")
    await db.execute(
        "INSERT INTO skp_gateway_orders(order_id, provider, reference, invoice, "
        "external_id, base_amount, pay_amount, payment_link, qr_content, qr_url, "
        "checkout_url, status, gateway_status, method_id, method_label, expires_at, "
        "created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,'pending',?,?,?,?,?,?) "
        "ON CONFLICT(order_id) DO UPDATE SET provider = excluded.provider, "
        "reference = excluded.reference, invoice = excluded.invoice, "
        "external_id = excluded.external_id, base_amount = excluded.base_amount, "
        "pay_amount = excluded.pay_amount, payment_link = excluded.payment_link, "
        "qr_content = excluded.qr_content, qr_url = excluded.qr_url, "
        "checkout_url = excluded.checkout_url, status = 'pending', "
        "gateway_status = excluded.gateway_status, method_id = excluded.method_id, "
        "method_label = excluded.method_label, expires_at = excluded.expires_at, "
        "paid_at = NULL, created_at = excluded.created_at, updated_at = excluded.updated_at",
        (
            int(order["id"]),
            kind,
            reference,
            external,
            external,
            amount,
            int(data.get("pay_amount") or amount),
            str(data.get("payment_link") or ""),
            str(data.get("qr_content") or ""),
            str(data.get("qr_url") or ""),
            str(data.get("checkout_url") or ""),
            str(data.get("gateway_status") or "pending")[:40],
            int(method.get("id") or 0) or None,
            str(method.get("label") or LABELS[kind])[:120],
            utc_iso(expires),
            now,
            now,
        ),
    )
    row = await db.fetchone(
        "SELECT * FROM skp_gateway_orders WHERE order_id = ?", (int(order["id"]),)
    )
    if row is None:  # pragma: no cover - proteksi tambahan
        raise SkpPayError("Tagihan otomatis gagal disimpan.")
    if kind == "tokoshopp" and not row.get("qr_url"):
        raise SkpPayError("TOKOSHOPP tidak mengirim gambar QRIS. Coba lagi.")
    return row


def _expired(row: Mapping[str, Any]) -> bool:
    expires = parse_dt(row.get("expires_at"))
    return expires is not None and expires <= now_utc()


def qr_path(invoice: object, row: Mapping[str, Any]) -> "Path | None":
    """Path gambar QR untuk ZANNPAY/TOKOSHOPP, atau ``None``."""

    provider = str(row.get("provider") or "")
    try:
        if provider == "zannpay":
            from services import zannpay_flow

            return zannpay_flow.qr_image(invoice, row)
        if provider == "tokoshopp":
            from services import tokoshopp_flow

            return tokoshopp_flow.qr_image(
                invoice, {"qr_image": str(row.get("qr_url") or "")}
            )
    except Exception:  # noqa: BLE001 - QR gagal dibuat tidak membatalkan tagihan
        logger.exception("Gagal membuat gambar QR SKP %s.", invoice)
    return None


# -------------------------------------------------------------------- status
def _fetch_status(
    kind: str, settings: Mapping[str, Any], row: Mapping[str, Any]
) -> "tuple[str, int]":
    """Baca status tagihan dari gateway; kembalikan ``(status, nominal)``."""

    if kind == "sekalipay":
        entries = sekalipay_pay.credits_sync(settings)
        entry = sekalipay_pay.match_credit(
            entries,
            str(row.get("reference") or ""),
            str(row.get("external_id") or ""),
        )
        if entry is not None:
            return "paid", skp.parse_amount(entry.get("amount"), 0)
        return "pending", 0

    if kind == "zannpay":
        status = _call(_client(kind, settings), "get_status", str(row["reference"]))
    elif kind == "tokoshopp":
        status = _call(
            _client(kind, settings),
            "get_payment_status",
            str(row.get("external_id") or row["reference"]),
        )
    else:
        raise SkpPayError("Gateway tidak dikenal.")
    return (
        str(getattr(status, "status", "") or "").lower(),
        int(getattr(status, "amount", 0) or 0),
    )


async def _expire(db: Database, row: Mapping[str, Any], gateway: str = "") -> None:
    """Tutup tagihan yang masih pending (kedaluwarsa atau batal)."""

    await db.execute(
        "UPDATE skp_gateway_orders SET status = 'expired', gateway_status = ?, "
        "updated_at = ? WHERE id = ? AND status = 'pending'",
        (gateway or "pending", utc_iso(), int(row["id"])),
    )


async def _alert(bot, text: str) -> None:
    if bot is not None:
        await notify.notify_admins(bot, text)


async def settle(db: Database, bot, row: Mapping[str, Any], amount: int = 0) -> bool:
    """Tandai lunas dan kirim ke SekaliPay Reseller. Aman dari balapan."""

    base = int(row.get("base_amount") or 0)
    amount = int(amount or row.get("pay_amount") or 0)
    now = utc_iso()

    if base and amount and amount < base:
        changed = await db.execute(
            "UPDATE skp_gateway_orders SET status = 'mismatch', updated_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (now, int(row["id"])),
        )
        if changed:
            await _alert(
                bot,
                "⚠️ <b>Nominal QRIS SKP tidak sesuai</b>\n\n"
                f"Invoice: <code>{esc(row.get('invoice'))}</code>\n"
                f"Tagihan: {format_rupiah(base)}\nDiterima: {format_rupiah(amount)}\n\n"
                "Pesanan TIDAK dikirim otomatis. Periksa dashboard gateway.",
            )
        return False

    paid_order: "dict[str, Any] | None" = None
    late_order: "dict[str, Any] | None" = None
    async with db.transaction() as conn:
        cursor = await conn.execute(
            "UPDATE skp_gateway_orders SET status = 'paid', gateway_status = 'paid', "
            "paid_at = ?, updated_at = ? WHERE id = ? AND status = 'pending'",
            (now, now, int(row["id"])),
        )
        won = cursor.rowcount == 1
        await cursor.close()
        if not won:
            return False

        cursor = await conn.execute(
            "SELECT * FROM skp_orders WHERE id = ?", (int(row["order_id"]),)
        )
        found = await cursor.fetchone()
        await cursor.close()
        if found is None:
            return False
        order = dict(found)
        if order["status"] in PAYABLE_ORDER_STATUSES:
            cursor = await conn.execute(
                "UPDATE skp_orders SET status = 'paid', paid_at = ?, updated_at = ? "
                "WHERE id = ? AND status IN ('waiting_payment','waiting_verification')",
                (now, now, int(order["id"])),
            )
            won_order = cursor.rowcount == 1
            await cursor.close()
            if won_order:
                paid_order = order
            else:
                late_order = order
        else:
            late_order = order
        await conn.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) VALUES(?,?,?,?)",
            (
                0,
                "skp_pay_paid" if paid_order else "skp_pay_late",
                f"{order['invoice']} {row.get('provider')} {row.get('reference')}",
                now,
            ),
        )

    if late_order is not None:
        await _alert(
            bot,
            "⚠️ <b>Pembayaran SKP masuk setelah pesanan ditutup</b>\n\n"
            f"Invoice: <code>{esc(late_order['invoice'])}</code>\n"
            f"Status pesanan: {esc(late_order['status'])}\n\n"
            "Periksa gateway dan tindak lanjuti manual.",
        )
        return False
    if paid_order is None:  # pragma: no cover - dijaga transaksi
        return False

    if bot is not None:
        await notify.notify_user(
            bot,
            int(paid_order["user_telegram_id"]),
            "✅ <b>Pembayaran diterima</b>\n\n"
            f"Invoice: <code>{esc(paid_order['invoice'])}</code>\n"
            f"Total: {format_rupiah(paid_order['sell_price'])}\n\n"
            "Pesanan langsung diproses otomatis.",
        )
    ok, message = await skp.submit_order(bot, db, int(paid_order["id"]))
    await _alert(
        bot,
        "⚡ <b>Pembayaran QRIS SKP lunas</b>\n\n"
        f"Invoice: <code>{esc(paid_order['invoice'])}</code>\n"
        f"Gateway: {esc(row.get('provider'))}\n"
        f"Nominal: {format_rupiah(amount or base)}\n"
        f"Kirim ke SekaliPay: {'✅' if ok else '⚠️'} {esc(message)}",
    )
    return True


async def check(db: Database, bot, order_id: int) -> "tuple[bool, str]":
    """Periksa satu tagihan sekarang (tombol pembeli / job)."""

    row = await db.fetchone(
        "SELECT * FROM skp_gateway_orders WHERE order_id = ?", (int(order_id),)
    )
    if row is None:
        return False, "Tagihan otomatis belum dibuat."
    status = str(row["status"])
    if status == "paid":
        return True, "Pembayaran ini sudah lunas."
    if status == "mismatch":
        return False, "Nominal pembayaran tidak sesuai. Admin sedang memeriksa."
    if status in CLOSED_STATUSES:
        return False, "Tagihan sudah kedaluwarsa. Pilih metode pembayaran lagi."

    settings = await db.get_settings()
    kind = str(row.get("provider") or "")
    if not ready(settings, kind):
        return False, f"{kind.upper()} belum diatur admin."
    try:
        gateway_status, amount = await asyncio.to_thread(
            _fetch_status, kind, settings, row
        )
    except Exception as exc:  # noqa: BLE001
        return False, f"Gagal memeriksa pembayaran: {exc}"

    if gateway_status in PAID_STATUSES:
        ok = await settle(db, bot, row, amount)
        return (
            ok,
            "Pembayaran diterima. Pesanan diproses."
            if ok
            else "Pembayaran sudah tercatat atau perlu dicek admin.",
        )
    if gateway_status in CLOSED_STATUSES or _expired(row):
        await _expire(db, row, gateway_status)
        return False, "Tagihan kedaluwarsa. Pilih metode pembayaran lagi."
    return False, "Pembayaran belum terdeteksi. Tunggu sebentar lalu cek lagi."


async def settle_reference(
    db: Database,
    bot,
    provider: str,
    reference: str,
    status: str,
    amount: int = 0,
) -> "tuple[bool, str] | None":
    """Dipakai webhook gateway. ``None`` bila referensi bukan tagihan SKP."""

    row = await db.fetchone(
        "SELECT * FROM skp_gateway_orders WHERE provider = ? AND reference = ? "
        "COLLATE NOCASE LIMIT 1",
        (str(provider or "").lower(), str(reference or "").strip()),
    )
    if row is None:
        return None
    current = str(status or "").lower()
    if current in PAID_STATUSES:
        ok = await settle(db, bot, row, amount)
        return ok, "Pembayaran SKP diterima." if ok else "Pembayaran SKP sudah diproses."
    if current in CLOSED_STATUSES:
        await _expire(db, row, current)
        return True, f"Tagihan SKP ditandai {current}."
    return True, "Status SKP masih menunggu."


async def poll_pending(bot, db: Database, limit: int = 5) -> int:
    rows = await db.fetchall(
        "SELECT order_id FROM skp_gateway_orders WHERE status = 'pending' "
        "ORDER BY id ASC LIMIT ?",
        (limit,),
    )
    settled = 0
    for row in rows:
        try:
            ok, _ = await check(db, bot, int(row["order_id"]))
            if ok:
                settled += 1
        except Exception:  # noqa: BLE001 - satu tagihan gagal, lanjut
            logger.exception("Cek tagihan SKP untuk pesanan %s gagal.", row["order_id"])
    return settled


def payment_text(order: Mapping[str, Any], row: Mapping[str, Any]) -> str:
    """Teks instruksi pembayaran otomatis SKP."""

    base = int(row.get("base_amount") or order.get("sell_price") or 0)
    total = int(row.get("pay_amount") or base)
    label = row.get("method_label") or LABELS.get(
        str(row.get("provider")), "Pembayaran Otomatis"
    )
    lines = [
        f"⚡ <b>{esc(label)}</b>",
        "",
        f"Invoice: <code>{esc(order.get('invoice'))}</code>",
        f"Produk: {esc(order.get('product_name'))} — {esc(order.get('variant_name'))}",
        f"Nominal: <b>{format_rupiah(base)}</b>",
    ]
    if total and total != base:
        lines.append(f"Total Bayar: <b>{format_rupiah(total)}</b> (termasuk biaya)")
    lines += [
        f"Batas Waktu: {fmt_deadline(row.get('expires_at'))}",
        "",
        "Pembayaran dicek otomatis. Pesanan langsung dikirim setelah lunas.",
    ]
    link = str(row.get("payment_link") or "").strip()
    if link:
        lines += ["", f"Link Pembayaran:\n{esc(link)}"]
    if row.get("invoice"):
        lines += ["", f"Nomor Tagihan: <code>{esc(row.get('invoice'))}</code>"]
    return "\n".join(lines)


__all__ = [
    "AUTO_KINDS",
    "LABELS",
    "SkpPayError",
    "check",
    "create_payment",
    "is_auto",
    "payment_text",
    "poll_pending",
    "qr_path",
    "ready",
    "settle",
    "settle_reference",
]
