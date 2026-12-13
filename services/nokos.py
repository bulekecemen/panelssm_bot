"""Logika layanan Nokos (nomor virtual).

Alur wajib (sama seperti layanan SMM):
    pilih negara → layanan → operator → invoice → pembayaran manual →
    bukti → verifikasi admin → nomor DIBELI dari provider → kode SMS → selesai.

Nomor hanya dibeli setelah admin memverifikasi pembayaran. Pembelian bersifat
idempoten (klaim status dengan UPDATE bersyarat) agar satu invoice tidak
membeli nomor dua kali.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from decimal import ROUND_CEILING, Decimal
from typing import Any, Mapping

import aiosqlite
from telegram import Bot

from config import FIVESIM_API_KEY
from database import Database
from services import (
    animations,
    channel,
    history,
    mutations,
    notify,
    receipts,
    recovery,
    userbot as userbot_service,
)
from services.nokos_api import NokosError, NokosProviderClient
from services.orders import payment_label
from utils.helpers import (
    LOCAL_TZ,
    esc,
    format_rupiah,
    now_utc,
    parse_dt,
    to_decimal,
    utc_iso,
)

logger = logging.getLogger(__name__)

NOKOS_ORDER_LABELS = {
    "waiting_payment": "Menunggu Pembayaran",
    "waiting_verification": "Menunggu Verifikasi Admin",
    "waiting_resend": "Menunggu Pengiriman Ulang Bukti",
    "payment_rejected": "Pembayaran Ditolak",
    "payment_expired": "Kedaluwarsa",
    "manual_review": "Manual Review Admin",
    "queued": "Siap Dibeli",
    "buying": "Sedang Membeli Nomor",
    "submission_failed": "Gagal Membeli Nomor",
    "pending": "Menunggu SMS",
    "received": "Menunggu SMS",
    "completed": "Selesai",
    "canceled": "Dibatalkan",
    "expired": "Nomor Kedaluwarsa",
    "failed": "Gagal",
}

FINAL_STATUSES = {
    "completed",
    "canceled",
    "expired",
    "failed",
    "payment_expired",
}

# Pemetaan status provider -> status internal bot.
PROVIDER_STATUS = {
    "PENDING": "pending",
    "RECEIVED": "received",
    "FINISHED": "completed",
    "CANCELED": "canceled",
    "TIMEOUT": "expired",
    "BANNED": "failed",
}

ZERO = Decimal("0")
ONE = Decimal("1")
HUNDRED = Decimal("100")

# Jeda sebelum pesanan yang tertahan di ``buying`` dianggap macet. Jauh di atas
# HTTP_TIMEOUT (30 detik) supaya pembelian yang masih berjalan tidak tersentuh.
STUCK_PURCHASE_GRACE_MINUTES = 15


def order_label(value: Any) -> str:
    return NOKOS_ORDER_LABELS.get(str(value or ""), str(value or "-"))


async def _scalar_conn(
    conn: aiosqlite.Connection, sql: str, params: "tuple[Any, ...]" = ()
) -> Any:
    """Ambil satu nilai di dalam transaksi yang sedang berjalan."""

    cursor = await conn.execute(sql, params)
    row = await cursor.fetchone()
    await cursor.close()
    return row[0] if row is not None else 0


def is_final_status(value: Any) -> bool:
    return str(value or "") in FINAL_STATUSES


def status_from_provider(value: Any) -> str:
    return PROVIDER_STATUS.get(str(value or "").upper(), "pending")


# ------------------------------------------------------------------ pengaturan
def is_enabled(settings: Mapping[str, Any]) -> bool:
    raw = str(settings.get("nokos_enabled", "1")).strip().lower()
    return raw not in ("0", "false", "off", "no", "")


def api_key(settings: Mapping[str, Any]) -> str:
    return str(settings.get("nokos_api_key") or "").strip() or FIVESIM_API_KEY


def is_configured(settings: Mapping[str, Any]) -> bool:
    return bool(api_key(settings))


def get_client(settings: Mapping[str, Any]) -> NokosProviderClient:
    return NokosProviderClient(api_key(settings))


# --------------------------------------------------------------------- harga
def price_idr(cost_usd: Any, settings: Mapping[str, Any]) -> "tuple[int, int]":
    """(harga jual, modal) dalam rupiah dari harga provider (USD)."""

    kurs = to_decimal(settings.get("nokos_kurs") or 16000)
    percent = to_decimal(settings.get("nokos_markup_percent") or 0)
    cost = (to_decimal(cost_usd) * kurs).quantize(Decimal("1"), rounding=ROUND_CEILING)
    sell = (
        cost * (ONE + percent / HUNDRED)
    ).quantize(Decimal("1"), rounding=ROUND_CEILING)
    return max(0, int(sell)), max(0, int(cost))


# ---------------------------------------------------------------- otorisasi
async def nokos_order_belongs_to(
    db: Database, order_id: int, telegram_id: int
) -> bool:
    """True bila pesanan nokos milik pengguna tersebut.

    Dipakai handler pelanggan sebelum cek SMS, menandai selesai, atau mengirim
    ulang struk agar callback_data milik pesanan orang lain tidak diproses.
    """

    try:
        return bool(
            await db.scalar(
                "SELECT COUNT(*) FROM nokos_orders "
                "WHERE id = ? AND user_telegram_id = ?",
                (int(order_id), int(telegram_id)),
                default=0,
            )
        )
    except (TypeError, ValueError):
        return False


# ------------------------------------------------------------------ pembuatan
async def _next_invoice(conn: aiosqlite.Connection) -> str:
    day = now_utc().astimezone(LOCAL_TZ).strftime("%Y%m%d")
    cursor = await conn.execute(
        "SELECT COUNT(*) AS c FROM nokos_orders WHERE invoice LIKE ?",
        (f"NKS-{day}-%",),
    )
    row = await cursor.fetchone()
    await cursor.close()
    sequence = (int(row["c"]) if row else 0) + 1
    return f"NKS-{day}-{sequence:04d}"


async def create_order(
    db: Database,
    user: Mapping[str, Any],
    *,
    country: str,
    country_text: str,
    operator: str,
    product: str,
    product_text: str,
    cost_usd: Any,
    settings: Mapping[str, Any],
) -> "dict[str, Any]":
    """Buat invoice nokos (belum dibayar) dan kembalikan baris pesanan."""

    sell, cost = price_idr(cost_usd, settings)
    timeout_minutes = mutations.expire_minutes(settings)
    bank = mutations.bank_config(settings)
    now = utc_iso()
    deadline = utc_iso(now_utc() + timedelta(minutes=timeout_minutes))

    order_id: "int | None" = None
    async with db.transaction() as conn:
        for _ in range(8):
            invoice = await _next_invoice(conn)
            unique_code, pay_amount = await mutations.allocate_unique_code(
                conn, sell, bank["code_min"], bank["code_max"]
            )
            payment_method = "transfer_bank"
            try:
                cursor = await conn.execute(
                    """
                    INSERT INTO nokos_orders(
                        invoice, user_id, user_telegram_id, country, country_text,
                        operator, product, product_text, provider_price,
                        provider_cost, total_price, payment_status, order_status,
                        created_at, payment_deadline, unique_code, pay_amount,
                        payment_method, updated_at
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        invoice,
                        int(user["id"]),
                        int(user["telegram_id"]),
                        country,
                        country_text,
                        operator,
                        product,
                        product_text,
                        str(to_decimal(cost_usd)),
                        cost,
                        sell,
                        "pending_payment",
                        "waiting_payment",
                        now,
                        deadline,
                        unique_code,
                        pay_amount,
                        payment_method,
                        now,
                    ),
                )
                order_id = int(cursor.lastrowid)
                break
            except aiosqlite.IntegrityError:
                # Nomor invoice bentrok -> coba nomor berikutnya.
                continue
        if order_id is None:
            raise RuntimeError("Gagal membuat nomor invoice unik.")
        await conn.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) VALUES(?, ?, ?, ?)",
            (
                int(user["telegram_id"]),
                "nokos_order_created",
                f"{invoice} {country}/{product}/{operator} total={sell} "
                f"kode={unique_code} bayar={pay_amount}",
                now,
            ),
        )

    order = await db.fetchone("SELECT * FROM nokos_orders WHERE id = ?", (order_id,))
    if order is None:  # pragma: no cover - proteksi tambahan
        raise RuntimeError("Pesanan nokos gagal dibaca setelah dibuat.")
    await userbot_service.notify_owner(db, "nokos_new", _notify_row(order))
    return order


# --------------------------------------------------------------- bukti bayar
async def attach_proof(
    db: Database,
    order_id: int,
    method: "Mapping[str, Any] | None",
    file_id: "str | None",
    chat_id: "int | None",
    message_id: "int | None",
    proof_type: str = "photo",
) -> "tuple[bool, str, dict[str, Any] | None]":
    """Simpan bukti pembayaran nokos & ubah status ke menunggu verifikasi."""

    now = utc_iso()
    async with db.transaction() as conn:
        cursor = await conn.execute(
            "SELECT * FROM nokos_orders WHERE id = ?", (order_id,)
        )
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            return False, "Pesanan nokos tidak ditemukan.", None
        order = dict(row)

        status = order["payment_status"]
        if status == "awaiting_verification":
            return False, (
                "Bukti pembayaran untuk invoice ini sudah dikirim. "
                "Mohon tunggu verifikasi admin."
            ), order
        if status == "paid":
            return False, "Pembayaran invoice ini sudah diverifikasi admin.", order
        if status in ("expired", "canceled"):
            return False, f"Invoice ini sudah {payment_label(status).lower()} dan tidak bisa dibayar lagi.", order
        resubmit = status in ("rejected", "resend_requested")
        if not resubmit and status != "pending_payment":
            return False, "Status pesanan tidak valid untuk mengirim bukti pembayaran.", order

        if not resubmit:
            deadline = parse_dt(order.get("payment_deadline"))
            if deadline is not None and deadline < now_utc():
                await conn.execute(
                    "UPDATE nokos_orders SET payment_status = 'expired', "
                    "order_status = 'payment_expired', updated_at = ? "
                    "WHERE id = ? AND payment_status = 'pending_payment'",
                    (now, order_id),
                )
                return False, "Batas waktu pembayaran sudah lewat. Silakan buat pesanan baru.", order

        method_id = int(method["id"]) if method and method.get("id") else None
        method_label = (
            str(method["label"]) if method and method.get("label") else "Transfer Manual"
        )
        cursor = await conn.execute(
            "UPDATE nokos_orders SET payment_status = 'awaiting_verification', "
            "order_status = 'waiting_verification', admin_note = NULL, "
            "method_id = ?, method_label = ?, "
            "proof_file_id = ?, proof_chat_id = ?, proof_message_id = ?, "
            "proof_type = ?, updated_at = ? "
            "WHERE id = ? AND payment_status IN "
            "('pending_payment', 'rejected', 'resend_requested')",
            (
                method_id,
                method_label,
                file_id,
                chat_id,
                message_id,
                proof_type,
                now,
                order_id,
            ),
        )
        if cursor.rowcount != 1:
            await cursor.close()
            return False, "Status pesanan sudah berubah. Silakan cek menu Nokos.", order
        await cursor.close()

        attempt = int(
            await _scalar_conn(
                conn,
                "SELECT COUNT(*) FROM nokos_payments WHERE order_id = ?",
                (order_id,),
            )
        ) + 1
        await conn.execute(
            """
            INSERT INTO nokos_payments(
                order_id, method_id, method_label, amount, proof_file_id,
                proof_chat_id, proof_message_id, proof_type, attempt, status,
                submitted_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, 'waiting', ?)
            """,
            (
                order_id,
                method_id,
                method_label,
                int(order.get("pay_amount") or order["total_price"]),
                file_id,
                chat_id,
                message_id,
                proof_type,
                attempt,
                now,
            ),
        )
        await conn.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) VALUES(?, ?, ?, ?)",
            (
                order["user_telegram_id"],
                "nokos_proof_resubmitted" if resubmit else "nokos_proof_submitted",
                f"{order['invoice']} via {method_label} (bukti ke-{attempt})",
                now,
            ),
        )
        await history.record(
            conn,
            "nokos",
            order,
            "awaiting_verification",
            "waiting_verification",
            actor_id=order["user_telegram_id"],
            note=f"Bukti pembayaran ke-{attempt}",
        )
        order["payment_status"] = "awaiting_verification"
        order["order_status"] = "waiting_verification"
        order["admin_note"] = None
        order["updated_at"] = now

    if resubmit:
        return True, f"Bukti pembayaran ulang (ke-{attempt}) diterima.", order
    return True, "Bukti pembayaran diterima.", order


async def _issue_receipt_safe(bot, db: Database, order_id: int) -> None:
    """Kirim struk setelah pembayaran nokos lunas tanpa mengganggu alur."""

    try:
        await receipts.issue(bot, db, "nokos", order_id)
    except Exception:  # noqa: BLE001
        logger.exception("Gagal membuat struk nokos lunas %s", order_id)


# ---------------------------------------------------------------- verifikasi
async def approve_payment(
    bot: Bot, db: Database, order_id: int, admin_id: int
) -> "tuple[bool, str]":
    """Verifikasi pembayaran lalu beli nomor dari provider (idempoten)."""

    now = utc_iso()
    async with db.transaction() as conn:
        cursor = await conn.execute(
            "SELECT * FROM nokos_orders WHERE id = ?", (order_id,)
        )
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            return False, "Pesanan nokos tidak ditemukan."
        order = dict(row)

        if order["payment_status"] == "paid":
            return False, "Pembayaran pesanan ini sudah diverifikasi sebelumnya."
        if order["payment_status"] != "awaiting_verification":
            return False, (
                f"Status pembayaran saat ini: {payment_label(order['payment_status'])}. "
                "Hanya bukti yang menunggu verifikasi yang dapat disetujui."
            )

        cursor = await conn.execute(
            "UPDATE nokos_orders SET payment_status = 'paid', order_status = 'queued', "
            "paid_at = ?, updated_at = ?, admin_note = NULL "
            "WHERE id = ? AND payment_status = 'awaiting_verification'",
            (now, now, order_id),
        )
        if cursor.rowcount != 1:
            await cursor.close()
            return False, "Pesanan sudah diproses admin lain."
        await cursor.close()
        await conn.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) VALUES(?, ?, ?, ?)",
            (
                admin_id,
                "nokos_payment_verified",
                f"{order['invoice']} total={order['total_price']}",
                now,
            ),
        )
        await history.record(
            conn,
            "nokos",
            order,
            "paid",
            "queued",
            actor_id=admin_id,
            note="Pembayaran diverifikasi admin",
        )

    await userbot_service.notify_owner(
        db, "nokos_paid", _notify_row(order)
    )
    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "✅ <b>Pembayaran Diverifikasi</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Layanan: {esc(order['product_text'])} — {esc(order['country_text'])}\n"
            f"Total: <b>{format_rupiah(order['total_price'])}</b>\n\n"
            "Nomor virtual sedang dibeli otomatis. "
            "Kamu akan menerima pesan berisi nomor setelah berhasil."
        ),
    )

    await channel.notify(
        bot,
        db,
        "payments",
        "✅ <b>Pembayaran Nokos Terverifikasi</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Total: <b>{format_rupiah(order['total_price'])}</b>",
        event_key=f"chan:nks-paid:{order['invoice']}",
    )

    # Confetti hanya setelah status paid tersimpan dan idempoten per pesanan.
    try:
        settings = await db.get_settings()
        await animations.paid_celebration(
            bot,
            db,
            order["user_telegram_id"],
            settings,
            kind="nokos",
            order_id=order_id,
            invoice=str(order["invoice"]),
        )
    except Exception:  # noqa: BLE001 - animasi tidak boleh menggagalkan order
        logger.debug("Animasi pembayaran nokos lunas gagal.", exc_info=True)

    await _issue_receipt_safe(bot, db, order_id)

    ok, message = await buy_number(bot, db, order_id)
    if not ok:
        await notify.notify_admins(
            bot,
            "⚠️ <b>Pembayaran nokos terverifikasi, tetapi pembelian nomor gagal</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Alasan: {esc(message)}\n\n"
            "Buka Menu Admin → Pesanan Nokos untuk mencoba lagi.",
        )
    return True, message


async def pay_with_balance(
    bot: Bot, db: Database, order_id: int, telegram_id: int
) -> "tuple[bool, str]":
    """Bayar invoice nokos memakai saldo. Potong saldo, tandai lunas, lalu
    beli nomor dalam satu alur. Idempoten lewat ``ref = nokos:<id>``."""

    now = utc_iso()
    invoice = ""
    total = 0
    async with db.transaction() as conn:
        cursor = await conn.execute(
            "SELECT * FROM nokos_orders WHERE id = ?", (order_id,)
        )
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            return False, "Pesanan nokos tidak ditemukan."
        order = dict(row)
        if int(order["user_telegram_id"]) != int(telegram_id):
            return False, "Pesanan ini bukan milikmu."
        if order["payment_status"] == "paid":
            return False, "Pesanan ini sudah dibayar."
        if order["payment_status"] not in (
            "pending_payment",
            "rejected",
            "resend_requested",
        ):
            return False, (
                "Status pembayaran: "
                f"{payment_label(order['payment_status'])}. Saldo tidak bisa dipakai."
            )
        deadline = str(order.get("payment_deadline") or "")
        if deadline and deadline < now:
            return False, "Waktu pembayaran sudah lewat. Buat pesanan baru."

        invoice = str(order["invoice"])
        total = int(order.get("total_price") or 0)
        if total <= 0:
            return False, "Nominal pesanan tidak valid."

        cursor = await conn.execute(
            "SELECT COALESCE(balance, 0) FROM users WHERE telegram_id = ?",
            (int(telegram_id),),
        )
        account = await cursor.fetchone()
        await cursor.close()
        if account is None:
            return False, "Pengguna tidak ditemukan."
        balance = int(account[0] or 0)
        if balance < total:
            return False, (
                "Saldo tidak cukup. Saldo: "
                f"{format_rupiah(balance)}, butuh {format_rupiah(total)}."
            )

        cursor = await conn.execute(
            "UPDATE users SET balance = balance - ? "
            "WHERE telegram_id = ? AND balance >= ?",
            (total, int(telegram_id), total),
        )
        if cursor.rowcount != 1:
            await cursor.close()
            return False, "Saldo berubah saat diproses. Coba lagi."
        await cursor.close()
        await conn.execute(
            "INSERT INTO balance_logs(telegram_id, amount, note, admin_id, "
            "created_at, ref, kind) VALUES (?, ?, ?, NULL, ?, ?, 'order')",
            (
                int(telegram_id),
                -total,
                f"Bayar invoice {invoice}",
                now,
                f"nokos:{int(order_id)}",
            ),
        )

        cursor = await conn.execute(
            "UPDATE nokos_orders SET payment_status = 'paid', "
            "order_status = 'queued', paid_at = ?, updated_at = ?, "
            "admin_note = NULL WHERE id = ? AND payment_status IN "
            "('pending_payment','rejected','resend_requested')",
            (now, now, order_id),
        )
        if cursor.rowcount != 1:
            await cursor.close()
            raise RuntimeError("Status pesanan berubah saat diproses.")
        await cursor.close()
        await conn.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) "
            "VALUES(?, ?, ?, ?)",
            (int(telegram_id), "nokos_payment_saldo", f"{invoice} total={total}", now),
        )
        await history.record(
            conn,
            "nokos",
            order,
            "paid",
            "queued",
            actor_id=int(telegram_id),
            note="Dibayar dengan saldo",
        )

    new_balance = balance - total
    await userbot_service.notify_owner(db, "nokos_paid", _notify_row(order))
    await notify.notify_user(
        bot,
        int(telegram_id),
        "💰 <b>Pembayaran dengan Saldo Berhasil</b>\n\n"
        f"Invoice: <code>{esc(invoice)}</code>\n"
        f"Total: <b>{format_rupiah(total)}</b>\n"
        f"Sisa saldo: <b>{format_rupiah(new_balance)}</b>\n\n"
        "Nomor virtual sedang dibeli otomatis.",
    )
    await channel.notify(
        bot,
        db,
        "payments",
        "💰 <b>Pembayaran Nokos dengan Saldo</b>\n\n"
        f"Invoice: <code>{esc(invoice)}</code>\n"
        f"Total: <b>{format_rupiah(total)}</b>",
        event_key=f"chan:nks-paid:{invoice}",
    )
    await _issue_receipt_safe(bot, db, order_id)
    ok, message = await buy_number(bot, db, order_id)
    if not ok:
        await notify.notify_admins(
            bot,
            "⚠️ <b>Pembayaran saldo nokos diterima, pembelian nomor gagal</b>\n\n"
            f"Invoice: <code>{esc(invoice)}</code>\n"
            f"Alasan: {esc(message)}",
        )
    return True, "Pembayaran saldo berhasil."


async def reject_payment(
    bot: Bot, db: Database, order_id: int, admin_id: int, reason: str = ""
) -> "tuple[bool, str]":
    now = utc_iso()
    note = reason.strip()[:400] or "Bukti pembayaran tidak valid."
    async with db.transaction() as conn:
        cursor = await conn.execute(
            "SELECT * FROM nokos_orders WHERE id = ?", (order_id,)
        )
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            return False, "Pesanan nokos tidak ditemukan."
        order = dict(row)
        if order["payment_status"] != "awaiting_verification":
            return False, f"Status pembayaran: {payment_label(order['payment_status'])}."

        cursor = await conn.execute(
            "UPDATE nokos_orders SET payment_status = 'rejected', "
            "order_status = 'payment_rejected', admin_note = ?, updated_at = ? "
            "WHERE id = ? AND payment_status = 'awaiting_verification'",
            (note, now, order_id),
        )
        if cursor.rowcount != 1:
            await cursor.close()
            return False, "Pesanan sudah diproses admin lain."
        await cursor.close()
        await conn.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) VALUES(?, ?, ?, ?)",
            (admin_id, "nokos_payment_rejected", f"{order['invoice']}: {note}", now),
        )
        await conn.execute(
            "UPDATE nokos_payments SET status = 'rejected', reviewed_at = ?, "
            "reviewed_by = ?, note = ? WHERE order_id = ? AND status = 'waiting'",
            (now, admin_id, note, order_id),
        )
        await history.record(
            conn,
            "nokos",
            order,
            "rejected",
            "payment_rejected",
            actor_id=admin_id,
            note=note,
        )

    from keyboards import nokos_kb  # impor lokal agar tidak ada import melingkar

    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "❌ <b>Pembayaran Ditolak</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Layanan: {esc(order['product_text'])}\n"
            f"Total: {format_rupiah(order['total_price'])}\n\n"
            f"Alasan: {esc(note)}\n\n"
            "Nomor tidak dibeli. Kamu tetap bisa mengirim bukti pembayaran yang "
            "benar memakai invoice yang sama."
        ),
        kb=nokos_kb.proof_resend(int(order["id"])),
    )
    await channel.notify(
        bot,
        db,
        "payments",
        "❌ <b>Pembayaran Nokos Ditolak</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Total: {format_rupiah(order['total_price'])}",
        event_key=f"chan:nks-rejected:{order['invoice']}",
    )
    try:
        await animations.failed(
            bot, order["user_telegram_id"], await db.get_settings()
        )
    except Exception:  # noqa: BLE001 - animasi tidak boleh menggagalkan alur
        logger.debug("Animasi pembayaran nokos ditolak gagal.", exc_info=True)
    return True, "Pembayaran ditolak dan pelanggan sudah diberi tahu."


# ------------------------------------------------------------- beli nomor
async def request_resend(
    bot: Bot, db: Database, order_id: int, admin_id: int, reason: str = ""
) -> "tuple[bool, str]":
    """Minta pelanggan nokos mengirim ulang bukti pada invoice yang sama."""

    now = utc_iso()
    note = reason.strip()[:400] or "Bukti pembayaran kurang jelas, mohon kirim ulang."
    async with db.transaction() as conn:
        cursor = await conn.execute(
            "SELECT * FROM nokos_orders WHERE id = ?", (order_id,)
        )
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            return False, "Pesanan nokos tidak ditemukan."
        order = dict(row)
        if order["payment_status"] != "awaiting_verification":
            return False, f"Status pembayaran: {payment_label(order['payment_status'])}."

        cursor = await conn.execute(
            "UPDATE nokos_orders SET payment_status = 'resend_requested', "
            "order_status = 'waiting_resend', admin_note = ?, updated_at = ? "
            "WHERE id = ? AND payment_status = 'awaiting_verification'",
            (note, now, order_id),
        )
        if cursor.rowcount != 1:
            await cursor.close()
            return False, "Pesanan sudah diproses admin lain."
        await cursor.close()
        await conn.execute(
            "UPDATE nokos_payments SET status = 'resend_requested', reviewed_at = ?, "
            "reviewed_by = ?, note = ? WHERE order_id = ? AND status = 'waiting'",
            (now, admin_id, note, order_id),
        )
        await conn.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) VALUES(?, ?, ?, ?)",
            (admin_id, "nokos_resend_requested", f"{order['invoice']}: {note}", now),
        )
        await history.record(
            conn,
            "nokos",
            order,
            "resend_requested",
            "waiting_resend",
            actor_id=admin_id,
            note=note,
        )

    from keyboards import nokos_kb  # impor lokal agar tidak ada import melingkar

    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "🔁 <b>Kirim Ulang Bukti Pembayaran</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Layanan: {esc(order['product_text'])} — {esc(order['country_text'])}\n"
            f"Total: {format_rupiah(order['total_price'])}\n\n"
            f"Catatan admin: {esc(note)}\n\n"
            "Nomor belum dibeli. Kirim foto bukti terbaru memakai invoice yang "
            "sama; bukti sebelumnya tetap tersimpan."
        ),
        kb=nokos_kb.proof_resend(int(order["id"])),
    )
    return True, "Pelanggan diminta mengirim ulang bukti pembayaran."


def _notify_row(order: Mapping[str, Any]) -> dict[str, Any]:
    """Bentuk data pesanan nokos untuk notifikasi userbot."""

    return {
        "id": order.get("id"),
        "invoice": order.get("invoice"),
        "service_name": (
            f"{order.get('product_text') or '-'} — "
            f"{order.get('country_text') or '-'}"
        ),
        "target": order.get("operator") or "-",
        "quantity": 1,
        "total_price": order.get("total_price"),
        "user_telegram_id": order.get("user_telegram_id"),
        "phone": order.get("phone"),
    }


async def _mark_failed(
    bot: Bot, db: Database, order: Mapping[str, Any], reason: str
) -> "tuple[bool, str]":
    await db.execute(
        "UPDATE nokos_orders SET order_status = 'submission_failed', "
        "provider_message = ?, updated_at = ? WHERE id = ?",
        (str(reason)[:500], utc_iso(), order["id"]),
    )
    await db.audit(
        None, "nokos_buy_failed", f"{order['invoice']}: {str(reason)[:200]}"
    )
    await userbot_service.notify_owner(
        db, "nokos_failed", _notify_row(order), str(reason)
    )
    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "⚠️ <b>Nomor Belum Terbeli</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            "Pembayaranmu sudah kami terima, tetapi nomor gagal dibeli dari "
            "provider. Admin akan menindaklanjuti pesanan ini.\n\n"
            f"Catatan: {esc(str(reason)[:200])}"
        ),
    )
    await channel.notify(
        bot,
        db,
        "orders",
        "⚠️ <b>Pembelian Nomor Gagal</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        "Pembayaran sudah diterima; admin akan menindaklanjuti.",
        event_key=f"chan:nks-fail:{order['invoice']}",
    )
    return False, f"Gagal membeli nomor: {reason}"


async def buy_number(bot: Bot, db: Database, order_id: int) -> "tuple[bool, str]":
    """Beli nomor dari provider. Hanya bisa sekali per pesanan (klaim status)."""

    now = utc_iso()
    async with db.transaction() as conn:
        cursor = await conn.execute(
            "UPDATE nokos_orders SET order_status = 'buying', updated_at = ? "
            "WHERE id = ? AND payment_status = 'paid' "
            "AND order_status IN ('queued', 'submission_failed')",
            (now, order_id),
        )
        claimed = cursor.rowcount
        await cursor.close()
        if claimed != 1:
            return False, "Pesanan tidak dalam status yang bisa dibelikan nomor."

    order = await db.fetchone("SELECT * FROM nokos_orders WHERE id = ?", (order_id,))
    if order is None:
        return False, "Pesanan nokos tidak ditemukan."

    settings = await db.get_settings()
    if not api_key(settings):
        return await _mark_failed(
            bot, db, order, "API key provider belum diatur di menu admin."
        )

    client = get_client(settings)
    try:
        data = await client.buy_activation(
            order["country"], order["operator"], order["product"]
        )
    except NokosError as exc:
        logger.warning("Beli nomor %s gagal: %s", order["invoice"], exc)
        return await _mark_failed(bot, db, order, str(exc))
    except Exception as exc:  # noqa: BLE001 - jangan sampai bot berhenti
        logger.exception("Error tak terduga saat beli nomor %s", order["invoice"])
        return await _mark_failed(bot, db, order, f"Kesalahan internal: {exc}")

    provider_order_id = str(data.get("id") or "").strip()
    if not provider_order_id:
        return await _mark_failed(bot, db, order, "Sistem tidak mengembalikan ID pesanan.")

    phone = str(data.get("phone") or "").strip()
    status = status_from_provider(data.get("status"))
    expires_at = data.get("expires")
    sms_list = data.get("sms") or []
    sms_code = sms_text = None
    if isinstance(sms_list, list) and sms_list and isinstance(sms_list[-1], dict):
        sms_code = str(sms_list[-1].get("code") or "").strip() or None
        sms_text = str(sms_list[-1].get("text") or "").strip() or None

    stored = await db.execute(
        "UPDATE nokos_orders SET provider_order_id = ?, phone = ?, order_status = ?, "
        "expires_at = ?, sms_code = COALESCE(?, sms_code), "
        "sms_text = COALESCE(?, sms_text), provider_message = ?, "
        "submitted_at = ?, updated_at = ? WHERE id = ? AND order_status = 'buying'",
        (
            provider_order_id,
            phone or None,
            status,
            str(expires_at) if expires_at else None,
            sms_code,
            sms_text,
            "Nomor berhasil dibeli.",
            utc_iso(),
            utc_iso(),
            order_id,
        ),
    )
    late_recovered = False
    if stored != 1:
        # Job pemulihan bisa menandai 'submission_failed' saat respons provider baru
        # tiba. Nomor ternyata SUDAH terbeli, jadi hasilnya disimpan agar tidak
        # ada pembelian kedua (nomor dobel & saldo terbuang).
        restored = await db.execute(
            "UPDATE nokos_orders SET provider_order_id = ?, phone = ?, "
            "order_status = ?, expires_at = ?, sms_code = COALESCE(?, sms_code), "
            "sms_text = COALESCE(?, sms_text), provider_message = ?, "
            "submitted_at = ?, updated_at = ? WHERE id = ? "
            "AND order_status IN ('buying', 'submission_failed')",
            (
                provider_order_id,
                phone or None,
                status,
                str(expires_at) if expires_at else None,
                sms_code,
                sms_text,
                "Provider menerima pembelian setelah status sempat dipulihkan.",
                utc_iso(),
                utc_iso(),
                order_id,
            ),
        )
        late_recovered = restored == 1
        if late_recovered:
            await db.audit(
                None,
                "nokos_buy_late_accepted",
                f"{order['invoice']} -> provider {provider_order_id} ({status})",
            )
            await notify.notify_admins(
                bot,
                "⚠️ <b>Nomor Terbeli Setelah Status Dipulihkan</b>\n\n"
                f"Invoice: <code>{esc(order['invoice'])}</code>\n"
                f"Nomor: <code>{esc(phone or '-')}</code>\n"
                f"ID Provider: <code>{esc(provider_order_id)}</code>\n\n"
                "JANGAN beli ulang pesanan ini: provider sudah menerimanya, jadi "
                "pembelian kedua akan memakai saldo untuk nomor yang tidak perlu.",
            )
        else:
            await notify.notify_admins(
                bot,
                "⚠️ <b>Hasil Provider Datang Terlambat</b>\n\n"
                f"Invoice: <code>{esc(order['invoice'])}</code>\n"
                f"ID Provider: <code>{esc(provider_order_id)}</code>\n\n"
                "Status pesanan sudah berubah sehingga hasil ini tidak bisa "
                "disimpan otomatis. Periksa manual agar tidak terjadi pembelian "
                "dobel.",
            )
    await db.audit(
        None,
        "nokos_bought",
        f"{order['invoice']} -> provider {provider_order_id} ({status})",
    )

    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "📱 <b>Nomor Virtual Siap</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Layanan: {esc(order['product_text'])} — {esc(order['country_text'])}\n"
            f"Operator: {esc(order['operator'])}\n"
            f"Nomor: <code>{esc(phone or '-')}</code>\n"
            f"Status: <b>{order_label(status)}</b>\n\n"
            "Masukkan nomor di atas pada layanan tujuan, lalu tekan "
            "<b>🔄 Cek SMS</b> untuk melihat kode yang masuk. "
            "Tekan <b>✅ Selesai</b> setelah kode diterima."
        ),
        _order_keyboard(order_id, provider_order_id, status),
    )
    if not late_recovered:
        await notify.notify_admins(
            bot,
            "✅ <b>Nomor nokos berhasil dibeli</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Nomor: <code>{esc(phone or '-')}</code>\n"
            f"ID Provider: <code>{esc(provider_order_id)}</code>",
        )
    await channel.notify(
        bot,
        db,
        "orders",
        "📱 <b>Pembelian Nomor</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Layanan: {esc(order['product_text'])} — {esc(order['country_text'])}\n"
        f"Operator: {esc(order['operator'])}\n"
        "Status: Nomor berhasil dibeli",
    )
    return True, f"Nomor berhasil dibeli: {phone or provider_order_id}."


def _order_keyboard(order_id: int, provider_order_id: str, status: str):
    """Keyboard untuk pesan notifikasi nokos (hindari impor melingkar)."""

    from keyboards import nokos_kb

    return nokos_kb.order_actions(
        order_id,
        can_refresh=bool(provider_order_id) and not is_final_status(status),
        can_finish=bool(provider_order_id) and not is_final_status(status),
    )


# ------------------------------------------------- pemulihan pesanan macet
NOKOS_STUCK = recovery.StuckOrder(
    table="nokos_orders",
    stuck_status="buying",
    failed_status="submission_failed",
    audit_action="nokos_buy_recovered",
    admin_title="Pembelian Nokos Macet Dipulihkan",
    channel_title="Pembelian Nokos Macet Dipulihkan",
    event_key_prefix="chan:nks-stuck:",
    failed_message=(
        "Proses berhenti saat membeli nomor sehingga status tidak pasti. "
        "Periksa dashboard sistem sebelum membeli ulang."
    ),
    status_label="Gagal Membeli Nomor",
    details=lambda order: [
        f"Layanan: {esc(order['product_text'])} — {esc(order['country_text'])}",
    ],
    instructions=(
        "Proses bot berhenti saat membeli nomor ini, jadi statusnya tidak pasti. "
        "Periksa dashboard sistem dulu: bila nomor SUDAH terbeli di sana, buka Menu Admin → "
        "Nokos lalu tekan Isi ID Pesanan supaya nomor tidak dibeli dobel. Bila "
        "belum ada, tekan Beli Nomor."
    ),
    provider_guard="(provider_order_id IS NULL OR provider_order_id = '')",
    log_label="pesanan nokos",
)


async def recover_stuck_purchases(
    bot: Bot, db: Database, grace_minutes: int = STUCK_PURCHASE_GRACE_MINUTES
) -> int:
    """Pulihkan pesanan nokos yang macet di status ``buying``.

    Sama seperti SMM: status diklaim tepat sebelum provider dipanggil, jadi proses
    yang berhenti di antaranya meninggalkan pesanan tertahan. Pesanan ditandai
    ``submission_failed`` agar bisa diperiksa admin, TIDAK dibeli ulang otomatis
    karena nomor pertama mungkin sudah terbeli di provider.

    Mekanisme klaim, audit, dan notifikasi ada di ``services/recovery.py``.
    """

    return await recovery.recover_stuck(bot, db, NOKOS_STUCK, grace_minutes)


async def attach_provider_number(
    bot: Bot,
    db: Database,
    order_id: int,
    raw: str,
    admin_id: "int | None" = None,
) -> "tuple[bool, str]":
    """Catat ID provider & nomor untuk pesanan gagal-beli yang ternyata sudah ada.

    Format input: ``ID|NOMOR``. Status dipindah ke ``pending`` supaya
    tombol Beli Nomor hilang, sehingga nomor tidak terbeli dua kali. Admin bisa
    menekan Cek SMS untuk menyegarkan status dari provider.
    """

    parts = [part.strip() for part in str(raw or "").split("|", 1)]
    if len(parts) != 2:
        return (
            False,
            "Format salah. Kirim: ID|NOMOR, contoh: 12345|+628123456789",
        )
    provider_order_id, phone = parts
    digits = phone.lstrip("+")
    if (
        not provider_order_id
        or len(provider_order_id) > 64
        or any(ch.isspace() for ch in provider_order_id)
    ):
        return False, "ID provider tidak valid. Kirim ID tanpa spasi, contoh: 12345"
    if not digits.isdigit() or not 6 <= len(digits) <= 20:
        return False, "Nomor tidak valid. Contoh: +628123456789"

    order = await db.fetchone("SELECT * FROM nokos_orders WHERE id = ?", (order_id,))
    if order is None:
        return False, "Pesanan nokos tidak ditemukan."

    claimed = await db.execute(
        "UPDATE nokos_orders SET provider_order_id = ?, phone = ?, "
        "order_status = 'pending', provider_message = ?, submitted_at = ?, "
        "updated_at = ? WHERE id = ? AND payment_status = 'paid' "
        "AND order_status = 'submission_failed' "
        "AND (provider_order_id IS NULL OR provider_order_id = '')",
        (
            provider_order_id,
            phone,
            "ID provider & nomor diisi admin setelah pemeriksaan manual.",
            utc_iso(),
            utc_iso(),
            order_id,
        ),
    )
    if claimed != 1:
        return False, (
            "Pesanan ini sudah punya ID provider atau statusnya bukan gagal-beli, "
            "jadi tidak ada yang diubah."
        )

    await db.audit(
        admin_id,
        "nokos_provider_manual",
        f"{order['invoice']} -> provider {provider_order_id} ({phone})",
    )
    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "📱 <b>Nomor Virtual Siap</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Layanan: {esc(order['product_text'])} — {esc(order['country_text'])}\n"
            f"Nomor: <code>{esc(phone)}</code>\n"
            f"Status: <b>{order_label('pending')}</b>\n\n"
            "Masukkan nomor di atas pada layanan tujuan, lalu tekan "
            "<b>🔄 Cek SMS</b> untuk melihat kode yang masuk."
        ),
        _order_keyboard(order_id, provider_order_id, "pending"),
    )
    await channel.notify(
        bot,
        db,
        "orders",
        "📱 <b>Pembelian Nomor</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Nomor: <code>{esc(phone)}</code>\n"
        "Status: ID provider diisi admin",
        event_key=f"chan:nks-manualid:{order['invoice']}",
    )
    return True, (
        f"Nomor <code>{esc(phone)}</code> (ID provider "
        f"<code>{esc(provider_order_id)}</code>) disimpan sehingga nomor tidak "
        "bisa dibeli ulang. Tekan Cek SMS untuk menyegarkan status."
    )


# -------------------------------------------------------------- cek SMS
async def refresh_order(
    bot: Bot, db: Database, order_id: int
) -> "tuple[bool, str]":
    """Cek status & SMS terbaru ke provider, lalu simpan/notifikasi bila berubah."""

    order = await db.fetchone("SELECT * FROM nokos_orders WHERE id = ?", (order_id,))
    if order is None:
        return False, "Pesanan nokos tidak ditemukan."
    if not order.get("provider_order_id"):
        return False, "Nomor belum dibeli."
    if order["order_status"] in FINAL_STATUSES:
        return True, f"Status akhir: {order_label(order['order_status'])}."

    settings = await db.get_settings()
    if not api_key(settings):
        return False, "API key belum diatur di menu admin."

    try:
        data = await get_client(settings).check(str(order["provider_order_id"]))
    except NokosError as exc:
        return False, f"Gagal cek status: {exc}"

    new_status = status_from_provider(data.get("status"))
    phone = str(data.get("phone") or order.get("phone") or "")
    expires_at = data.get("expires") or order.get("expires_at")
    sms_list = data.get("sms") or []
    code = text = None
    if isinstance(sms_list, list) and sms_list and isinstance(sms_list[-1], dict):
        code = str(sms_list[-1].get("code") or "").strip() or None
        text = str(sms_list[-1].get("text") or "").strip() or None

    old_code = str(order.get("sms_code") or "").strip()
    old_text = str(order.get("sms_text") or "").strip()
    new_code = code or old_code or None
    new_text = text or old_text or None
    sms_is_new = bool(code or text) and (code or text) != (old_code or old_text)

    await db.execute(
        "UPDATE nokos_orders SET order_status = ?, phone = ?, expires_at = ?, "
        "sms_code = ?, sms_text = ?, updated_at = ? WHERE id = ?",
        (
            new_status,
            phone or None,
            str(expires_at) if expires_at else None,
            new_code,
            new_text,
            utc_iso(),
            order_id,
        ),
    )

    if sms_is_new:
        await db.audit(
            None, "nokos_sms_received", f"{order['invoice']} code={new_code or '-'}"
        )
        await notify.notify_user(
            bot,
            order["user_telegram_id"],
            (
                "📨 <b>Kode SMS Diterima</b>\n\n"
                f"Invoice: <code>{esc(order['invoice'])}</code>\n"
                f"Nomor: <code>{esc(phone or '-')}</code>\n"
                f"Kode: <b>{esc(new_code or '-')}</b>\n\n"
                f"Pesan: {esc(new_text or '-')}\n\n"
                "Masukkan kode sebelum nomor kedaluwarsa, lalu tekan "
                "<b>✅ Selesai</b>."
            ),
            _order_keyboard(order_id, str(order["provider_order_id"]), new_status),
        )
        await notify.notify_admins(
            bot,
            "📨 SMS nokos diterima — "
            f"<code>{esc(order['invoice'])}</code> kode <b>{esc(new_code or '-')}</b>",
        )
        await channel.notify(
            bot,
            db,
            "orders",
            "📨 <b>OTP Diterima</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Layanan: {esc(order['product_text'])} — {esc(order['country_text'])}\n"
            "Kode dikirim ke pembeli melalui bot (tidak dipublikasikan di channel).",
            event_key=f"chan:otp:{order['invoice']}:{new_code or new_text}",
        )
    elif new_status != order["order_status"]:
        if new_status in ("expired", "failed", "canceled"):
            await notify.notify_user(
                bot,
                order["user_telegram_id"],
                (
                    "⌛ <b>Nomor Tidak Aktif</b>\n\n"
                    f"Invoice: <code>{esc(order['invoice'])}</code>\n"
                    f"Status: <b>{order_label(new_status)}</b>\n\n"
                    "Nomor sudah tidak bisa menerima SMS. Hubungi admin bila "
                    "kamu belum menerima kode."
                ),
            )
            await channel.notify(
                bot,
                db,
                "orders",
                "⌛ <b>Nomor Nokos Tidak Aktif</b>\n\n"
                f"Invoice: <code>{esc(order['invoice'])}</code>\n"
                f"Status: <b>{order_label(new_status)}</b>",
            )

    # Struk dibuat sekali saat status berubah menjadi selesai, baik karena SMS
    # diterima pada putaran ini maupun sebelumnya.
    if new_status == "completed" and new_status != order["order_status"]:
        try:
            await receipts.issue(bot, db, "nokos", order_id)
        except Exception:  # noqa: BLE001 - struk tidak boleh menghentikan bot
            logger.exception("Gagal membuat struk nokos %s", order["invoice"])

    if code or text:
        return True, f"Kode SMS: {new_code or new_text}"
    return True, f"Status provider: {order_label(new_status)}. Belum ada SMS masuk."


async def finish_order(
    bot: Bot, db: Database, order_id: int
) -> "tuple[bool, str]":
    order = await db.fetchone("SELECT * FROM nokos_orders WHERE id = ?", (order_id,))
    if order is None:
        return False, "Pesanan nokos tidak ditemukan."
    if order["order_status"] in FINAL_STATUSES:
        return False, f"Pesanan sudah berstatus {order_label(order['order_status'])}."
    if not order.get("provider_order_id"):
        return False, "Nomor belum dibeli."

    settings = await db.get_settings()
    note = ""
    try:
        await get_client(settings).finish(str(order["provider_order_id"]))
    except NokosError as exc:
        note = f" ({exc})"
        logger.info("Finish nokos %s: %s", order["invoice"], exc)

    await db.execute(
        "UPDATE nokos_orders SET order_status = 'completed', provider_message = ?, "
        "updated_at = ? WHERE id = ?",
        (f"Diselesaikan oleh pengguna.{note}"[:500], utc_iso(), order_id),
    )
    await db.audit(None, "nokos_finished", str(order["invoice"]))
    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "✅ <b>Pesanan Nokos Selesai</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Nomor: <code>{esc(order.get('phone') or '-')}</code>\n\n"
            "Terima kasih sudah berbelanja. Nomor sudah dilepas dari sistem."
        ),
    )
    await channel.notify(
        bot,
        db,
        "orders",
        "✅ <b>Pesanan Nokos Selesai</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Layanan: {esc(order['product_text'])} — {esc(order['country_text'])}",
    )
    try:
        await animations.done_celebration(
            bot,
            db,
            order["user_telegram_id"],
            await db.get_settings(),
            kind="nokos",
            order_id=order_id,
            invoice=str(order["invoice"]),
        )
    except Exception:  # noqa: BLE001 - animasi tidak boleh menggagalkan alur
        logger.debug("Animasi pesanan nokos selesai gagal.", exc_info=True)
    try:
        await receipts.issue(bot, db, "nokos", order_id)
    except Exception:  # noqa: BLE001
        logger.exception("Gagal membuat struk nokos %s", order["invoice"])
    return True, "Pesanan nokos ditandai selesai."


async def cancel_order(
    bot: Bot, db: Database, order_id: int, admin_id: int, reason: str = ""
) -> "tuple[bool, str]":
    order = await db.fetchone("SELECT * FROM nokos_orders WHERE id = ?", (order_id,))
    if order is None:
        return False, "Pesanan nokos tidak ditemukan."
    if order["order_status"] in FINAL_STATUSES:
        return False, f"Pesanan sudah berstatus {order_label(order['order_status'])}."

    note = reason.strip()[:400] or "Dibatalkan oleh admin."
    if order.get("provider_order_id"):
        settings = await db.get_settings()
        try:
            await get_client(settings).cancel(str(order["provider_order_id"]))
        except NokosError as exc:
            logger.info("Cancel nokos %s di provider gagal: %s", order["invoice"], exc)
            note += f" (provider: {exc})"

    await db.execute(
        "UPDATE nokos_orders SET order_status = 'canceled', admin_note = ?, "
        "updated_at = ? WHERE id = ?",
        (note[:400], utc_iso(), order_id),
    )
    await db.audit(admin_id, "nokos_canceled", f"{order['invoice']}: {note}")
    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "⛔ <b>Pesanan Nokos Dibatalkan</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Alasan: {esc(note)}\n\n"
            "Hubungi admin untuk pengembalian dana bila kamu sudah membayar."
        ),
    )
    await channel.notify(
        bot,
        db,
        "orders",
        "⛔ <b>Pesanan Nokos Dibatalkan</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>",
        event_key=f"chan:nks-canceled:{order['invoice']}",
    )
    return True, "Pesanan nokos dibatalkan."


async def cancel_by_user(
    bot: Bot, db: Database, order_id: int, telegram_id: int
) -> "tuple[bool, str]":
    """Pembeli membatalkan order nokos yang belum dibayar."""

    order = await db.fetchone(
        "SELECT * FROM nokos_orders WHERE id = ? AND user_telegram_id = ?",
        (int(order_id), int(telegram_id)),
    )
    if order is None:
        return False, "Pesanan nokos tidak ditemukan."
    changed = await db.execute(
        "UPDATE nokos_orders SET payment_status = 'canceled', "
        "order_status = 'canceled', updated_at = ? "
        "WHERE id = ? AND payment_status = 'pending_payment'",
        (utc_iso(), int(order_id)),
    )
    if changed != 1:
        return False, (
            f"Order tidak bisa dibatalkan (status {payment_label(order['payment_status'])})."
        )
    await db.audit(telegram_id, "nokos_canceled_buyer", order["invoice"])
    await channel.notify(
        bot,
        db,
        "orders",
        "⛔ <b>Order Nokos Dibatalkan Pembeli</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>",
        event_key=f"chan:nks-buyercancel:{order['invoice']}",
    )
    return True, "Order nokos dibatalkan. Kode unik dilepas untuk order lain."


# ------------------------------------------------------------------- expiry
async def expire_overdue_invoices(bot: Bot, db: Database) -> int:
    rows = await db.fetchall(
        "SELECT id, invoice, user_telegram_id FROM nokos_orders "
        "WHERE payment_status = 'pending_payment' AND payment_deadline IS NOT NULL "
        "AND payment_deadline < ?",
        (utc_iso(),),
    )
    expired = 0
    for row in rows:
        changed = await db.execute(
            "UPDATE nokos_orders SET payment_status = 'expired', "
            "order_status = 'payment_expired', updated_at = ? "
            "WHERE id = ? AND payment_status = 'pending_payment'",
            (utc_iso(), row["id"]),
        )
        if changed == 1:
            expired += 1
            await notify.notify_user(
                bot,
                row["user_telegram_id"],
                (
                    "⏰ <b>Invoice Nokos Kedaluwarsa</b>\n\n"
                    f"Invoice: <code>{esc(row['invoice'])}</code>\n"
                    "Batas waktu pembayaran telah lewat sehingga pesanan "
                    "otomatis dibatalkan. Silakan buat pesanan baru."
                ),
            )
    if expired:
        logger.info("Menandai %s invoice nokos kedaluwarsa.", expired)
    return expired


# ------------------------------------------------------------------ statistik
async def stats(db: Database) -> "dict[str, int]":
    row = await db.fetchone(
        "SELECT "
        "(SELECT COUNT(*) FROM nokos_orders) AS total, "
        "(SELECT COUNT(*) FROM nokos_orders WHERE payment_status = 'paid') AS paid, "
        "(SELECT COUNT(*) FROM nokos_orders "
        " WHERE payment_status = 'awaiting_verification') AS pending_verify, "
        "(SELECT COALESCE(SUM(total_price), 0) FROM nokos_orders "
        " WHERE payment_status = 'paid') AS revenue, "
        "(SELECT COUNT(*) FROM nokos_orders WHERE order_status IN "
        " ('pending','received')) AS active"
    )
    if not row:
        return {
            "total": 0,
            "paid": 0,
            "pending_verify": 0,
            "revenue": 0,
            "active": 0,
        }
    return {key: int(row[key] or 0) for key in row}
