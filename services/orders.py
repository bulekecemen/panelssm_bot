"""Alur pesanan & pembayaran manual.

Aturan penting:
- Pesanan TIDAK dikirim ke provider sebelum admin memverifikasi pembayaran.
- Pengiriman ke provider bersifat idempoten: klaim status dilakukan dengan
  UPDATE bersyarat + cek rowcount, jadi satu pesanan tidak mungkin terkirim dua
  kali meski tombol ditekan berulang atau bot restart.
- Pembayaran yang ditolak/kedaluwarsa tidak pernah diproses.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Mapping

import aiosqlite
from telegram import Bot

from database import Database
from services import channel, history, mutations, notify, pricing, qris_dynamic, receipts, recovery
from services.smm_api import ProviderError, get_adapter
from utils.helpers import (
    LOCAL_TZ,
    esc,
    format_rupiah,
    now_utc,
    parse_dt,
    utc_iso,
)

logger = logging.getLogger(__name__)

PAYMENT_LABELS = {
    "pending_payment": "Menunggu Pembayaran",
    "awaiting_verification": "Menunggu Verifikasi Admin",
    "resend_requested": "Menunggu Pengiriman Ulang Bukti",
    "rejected": "Pembayaran Ditolak",
    "expired": "Kedaluwarsa",
    "paid": "Pembayaran Diterima",
    "canceled": "Dibatalkan Pembeli",
    "manual_review": "Manual Review Admin",
}

ORDER_LABELS = {
    "waiting_payment": "Menunggu Pembayaran",
    "waiting_verification": "Menunggu Verifikasi Admin",
    "waiting_resend": "Menunggu Pengiriman Ulang Bukti",
    "payment_rejected": "Pembayaran Ditolak",
    "payment_expired": "Kedaluwarsa",
    "queued": "Sedang Diproses",
    "submitting": "Sedang Diproses",
    "submission_failed": "Gagal Dikirim ke Provider",
    "pending": "Pending",
    "processing": "Processing",
    "completed": "Completed",
    "partial": "Partial",
    "canceled": "Canceled",
    "failed": "Failed",
}

FINAL_ORDER_STATUSES = {"completed", "partial", "canceled", "failed", "payment_expired"}

MANUAL_STATUSES = (
    "pending",
    "processing",
    "completed",
    "partial",
    "canceled",
    "failed",
)

# Jeda sebelum pesanan yang tertahan di ``submitting`` dianggap macet. Jauh di
# atas HTTP_TIMEOUT (30 detik) supaya pesanan yang masih dikirim proses lain
# tidak ikut dipulihkan.
STUCK_SUBMISSION_GRACE_MINUTES = 15


def payment_label(value: Any) -> str:
    return PAYMENT_LABELS.get(str(value or ""), str(value or "-"))


def order_label(value: Any) -> str:
    return ORDER_LABELS.get(str(value or ""), str(value or "-"))


def is_final_status(value: Any) -> bool:
    return str(value or "") in FINAL_ORDER_STATUSES


def order_progress(payment_status: Any, order_status: Any) -> str:
    """Representasi visual (emoji) tahapan pesanan untuk UX pelanggan."""

    ps = str(payment_status or "")
    os_ = str(order_status or "")
    if ps == "expired" or os_ in ("payment_expired",):
        return "❌ Kedaluwarsa"
    if ps == "manual_review" or os_ == "manual_review":
        return "⚠️ Manual review admin"
    if ps == "resend_requested" or os_ == "waiting_resend":
        return "🔁 Menunggu pengiriman ulang bukti"
    if ps == "rejected" or os_ in ("payment_rejected",):
        return "❌ Pembayaran ditolak"
    if os_ == "canceled":
        return "⛔ Dibatalkan"
    if os_ == "failed":
        return "❌ Gagal"
    if os_ == "submission_failed":
        return "⚠️ Gagal dikirim ke provider"
    if os_ in ("completed",):
        step = 4
    elif os_ in ("partial",):
        step = 3
    elif os_ in ("pending", "processing"):
        step = 3
    elif os_ in ("queued", "submitting"):
        step = 2
    elif ps == "paid":
        step = 2
    elif ps == "awaiting_verification":
        step = 1
    else:
        step = 0
    steps = ["Pembayaran", "Verifikasi", "Proses", "Selesai"]
    parts: list[str] = []
    for i, name in enumerate(steps):
        if i < step:
            parts.append(f"✅ {name}")
        elif i == step:
            parts.append(f"🔄 {name}")
        else:
            parts.append(f"⬜ {name}")
    return " → ".join(parts)


# ---------------------------------------------------------------- otorisasi
async def order_belongs_to(db: Database, order_id: int, telegram_id: int) -> bool:
    """True bila pesanan milik pengguna tersebut.

    Dipakai handler pelanggan sebelum menampilkan struk/bukti atau memanggil
    provider, karena callback_data (mis. ``ck:12``) bisa dipalsukan oleh klien
    Telegram non-resmi.
    """

    try:
        return bool(
            await db.scalar(
                "SELECT COUNT(*) FROM orders WHERE id = ? AND user_telegram_id = ?",
                (int(order_id), int(telegram_id)),
                default=0,
            )
        )
    except (TypeError, ValueError):
        return False


# ---------------------------------------------------------------- pembuatan
async def _next_invoice(conn: aiosqlite.Connection) -> str:
    day = now_utc().astimezone(LOCAL_TZ).strftime("%Y%m%d")
    cursor = await conn.execute(
        "SELECT COUNT(*) AS c FROM orders WHERE invoice LIKE ?", (f"INV-{day}-%",)
    )
    row = await cursor.fetchone()
    await cursor.close()
    sequence = (int(row["c"]) if row else 0) + 1
    return f"INV-{day}-{sequence:04d}"


async def create_order(
    db: Database,
    user: Mapping[str, Any],
    service: Mapping[str, Any],
    quantity: int,
    target: str,
    settings: Mapping[str, Any],
) -> "dict[str, Any]":
    """Buat invoice baru (belum dibayar) dan kembalikan baris pesanan."""

    unit_price = pricing.service_unit_price(service, settings)
    total = pricing.order_total(unit_price, quantity)
    cost = pricing.provider_cost(service["provider_rate"], quantity)
    timeout_minutes = mutations.expire_minutes(settings)
    bank = mutations.bank_config(settings)
    now = utc_iso()
    deadline = utc_iso(now_utc() + timedelta(minutes=timeout_minutes))

    order_id: "int | None" = None
    qr_temp: "str | None" = None
    async with db.transaction() as conn:
        for _ in range(8):
            invoice = await _next_invoice(conn)
            unique_code, pay_amount = await mutations.allocate_unique_code(
                conn, total, bank["code_min"], bank["code_max"]
            )
            # QR dinamis dibuat dari nominal final. Bila QRIS belum/tidak sah
            # dikonfigurasi, order tetap memakai kartu transfer bank.
            try:
                qr_payload, qr_temp = qris_dynamic.prepare_order_qr(
                    settings, pay_amount, "smm"
                )
            except qris_dynamic.QRISError as exc:
                # QR gagal dibuat (mis. Pillow belum terpasang): invoice tetap
                # dibuat dengan transfer bank, jangan hilangkan pesanan.
                logger.warning(
                    "QRIS gagal dibuat untuk %s (%s); memakai transfer bank.",
                    invoice,
                    exc,
                )
                qr_payload, qr_temp = None, None
            payment_method = "qris" if qr_payload else "transfer_bank"
            try:
                cursor = await conn.execute(
                    """
                    INSERT INTO orders(
                        invoice, user_id, user_telegram_id, service_id, provider_id,
                        provider_service_id, service_name, target, quantity,
                        provider_rate, provider_cost, unit_price, total_price,
                        payment_status, order_status, created_at, payment_deadline,
                        unique_code, pay_amount, payment_method, qris_payload,
                        updated_at
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        invoice,
                        int(user["id"]),
                        int(user["telegram_id"]),
                        int(service["id"]),
                        int(service["provider_id"]),
                        str(service["provider_service_id"]),
                        str(service["name"]),
                        target,
                        int(quantity),
                        str(service["provider_rate"]),
                        cost,
                        str(unit_price),
                        total,
                        "pending_payment",
                        "waiting_payment",
                        now,
                        deadline,
                        unique_code,
                        pay_amount,
                        payment_method,
                        qr_payload or None,
                        now,
                    ),
                )
                order_id = int(cursor.lastrowid)
                break
            except aiosqlite.IntegrityError:
                # Invoice bentrok (dua user bersamaan) -> coba nomor berikutnya.
                qris_dynamic.discard_temp(qr_temp)
                qr_temp = None
                continue
        if order_id is None:
            raise RuntimeError("Gagal membuat nomor invoice unik.")
        await conn.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) VALUES(?, ?, ?, ?)",
            (
                int(user["telegram_id"]),
                "order_created",
                f"{invoice} service={service['id']} qty={quantity} total={total} "
                f"kode={unique_code} bayar={pay_amount}",
                now,
            ),
        )

    order = await db.fetchone("SELECT * FROM orders WHERE id = ?", (order_id,))
    if order is None:  # pragma: no cover - proteksi tambahan
        raise RuntimeError("Pesanan gagal dibaca setelah dibuat.")
    if qr_temp:
        try:
            image_path = qris_dynamic.place_order_qr(qr_temp, "smm", order_id)
            await db.execute(
                "UPDATE orders SET qris_image = ? WHERE id = ?",
                (image_path, order_id),
            )
            order["qris_image"] = image_path
        except Exception:  # noqa: BLE001 - order tetap ada, QR bisa dikirim ulang
            logger.exception("Gagal menyimpan gambar QR order %s", invoice)
            qris_dynamic.discard_temp(qr_temp)
    return order


async def _scalar_conn(
    conn: aiosqlite.Connection, sql: str, params: "tuple[Any, ...]" = ()
) -> Any:
    """Ambil satu nilai di dalam transaksi yang sedang berjalan."""

    cursor = await conn.execute(sql, params)
    row = await cursor.fetchone()
    await cursor.close()
    return row[0] if row is not None else 0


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
    """Simpan bukti pembayaran & ubah status menjadi menunggu verifikasi."""

    now = utc_iso()
    async with db.transaction() as conn:
        cursor = await conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,))
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            return False, "Pesanan tidak ditemukan.", None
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

        # Kirim ulang setelah ditolak/diminta ulang tetap memakai invoice yang
        # sama, jadi batas waktu awal tidak boleh membatalkannya.
        if not resubmit:
            deadline = parse_dt(order.get("payment_deadline"))
            if deadline is not None and deadline < now_utc():
                await conn.execute(
                    "UPDATE orders SET payment_status = 'expired', order_status = 'payment_expired', "
                    "updated_at = ? WHERE id = ? AND payment_status = 'pending_payment'",
                    (now, order_id),
                )
                return False, "Batas waktu pembayaran sudah lewat. Silakan buat pesanan baru.", order

        allowed = "('pending_payment', 'rejected', 'resend_requested')"
        cursor = await conn.execute(
            "UPDATE orders SET payment_status = 'awaiting_verification', "
            "order_status = 'waiting_verification', admin_note = NULL, updated_at = ? "
            f"WHERE id = ? AND payment_status IN {allowed}",
            (now, order_id),
        )
        if cursor.rowcount != 1:
            await cursor.close()
            return False, "Status pesanan sudah berubah. Silakan cek menu Cek Pesanan.", order
        await cursor.close()

        method_id = int(method["id"]) if method and method.get("id") else None
        method_label = str(method["label"]) if method and method.get("label") else "Transfer Manual"
        attempt = int(
            await _scalar_conn(
                conn, "SELECT COUNT(*) FROM payments WHERE order_id = ?", (order_id,)
            )
        ) + 1
        await conn.execute(
            """
            INSERT INTO payments(
                order_id, method_id, method_label, amount, proof_file_id,
                proof_chat_id, sender_id, proof_message_id, proof_type, attempt,
                status, submitted_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'waiting', ?)
            """,
            (
                order_id,
                method_id,
                method_label,
                int(order["total_price"]),
                file_id,
                chat_id,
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
                "proof_resubmitted" if resubmit else "proof_submitted",
                f"{order['invoice']} via {method_label} (bukti ke-{attempt})",
                now,
            ),
        )
        await history.record(
            conn,
            "smm",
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
    """Kirim struk setelah pembayaran lunas; kegagalan tidak membatalkan order."""

    try:
        await receipts.issue(bot, db, "smm", order_id)
    except Exception:  # noqa: BLE001 - struk tidak boleh menghentikan alur order
        logger.exception("Gagal membuat struk lunas untuk order %s", order_id)


# --------------------------------------------------------------- verifikasi
async def approve_payment(bot: Bot, db: Database, order_id: int, admin_id: int) -> "tuple[bool, str]":
    """Verifikasi pembayaran lalu kirim pesanan ke provider (idempoten)."""

    now = utc_iso()
    async with db.transaction() as conn:
        cursor = await conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,))
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            return False, "Pesanan tidak ditemukan."
        order = dict(row)

        if order["payment_status"] == "paid":
            return False, "Pembayaran pesanan ini sudah diverifikasi sebelumnya."
        if order["payment_status"] != "awaiting_verification":
            return False, (
                f"Status pembayaran saat ini: {payment_label(order['payment_status'])}. "
                "Hanya bukti yang menunggu verifikasi yang dapat disetujui."
            )

        cursor = await conn.execute(
            "UPDATE orders SET payment_status = 'paid', order_status = 'queued', "
            "paid_at = ?, updated_at = ?, admin_note = NULL "
            "WHERE id = ? AND payment_status = 'awaiting_verification'",
            (now, now, order_id),
        )
        if cursor.rowcount != 1:
            await cursor.close()
            return False, "Pesanan sudah diproses admin lain."
        await cursor.close()

        await conn.execute(
            "UPDATE payments SET status = 'verified', reviewed_at = ?, reviewed_by = ? "
            "WHERE order_id = ? AND status = 'waiting'",
            (now, admin_id, order_id),
        )
        await conn.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) VALUES(?, ?, ?, ?)",
            (admin_id, "payment_verified", f"{order['invoice']} total={order['total_price']}", now),
        )
        await history.record(
            conn,
            "smm",
            order,
            "paid",
            "queued",
            actor_id=admin_id,
            note="Pembayaran diverifikasi admin",
        )

    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "✅ <b>Pembayaran Diverifikasi</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Layanan: {esc(order['service_name'])}\n"
            f"Total: <b>{format_rupiah(order['total_price'])}</b>\n\n"
            "Pesanan kamu sedang diteruskan ke provider. "
            "Kami akan mengirim notifikasi ketika status pesanan berubah.\n"
            f"Progress: {order_progress('paid', 'queued')}"
        ),
    )
    await channel.notify(
        bot,
        db,
        "payments",
        "✅ <b>Pembayaran Terverifikasi</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Total: <b>{format_rupiah(order['total_price'])}</b>\n"
        "Metode: Transfer Manual (bukti diperiksa admin)",
        event_key=f"chan:paid:{order['invoice']}",
    )

    await _issue_receipt_safe(bot, db, order_id)

    ok, message = await submit_to_provider(bot, db, order_id)
    if not ok:
        await notify.notify_admins(
            bot,
            "⚠️ <b>Pembayaran terverifikasi, tetapi pengiriman ke provider gagal</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Alasan: {esc(message)}\n\n"
            "Buka Panel Admin → Daftar Pesanan untuk mencoba kirim ulang.",
        )
    return True, message


async def confirm_online_payment(
    bot: Bot,
    db: Database,
    order_id: int,
    label: "str | None" = None,
    mutation_id: "int | None" = None,
) -> "tuple[bool, str]":
    """Tandai pesanan lunas dari mutasi bank, lalu kirim ke provider.

    Klaim dilakukan dengan UPDATE bersyarat sehingga satu invoice tidak
    mungkin diproses dua kali walau mutasi/CSV yang sama diterima berulang.
    """

    if not label:
        label = mutations.bank_label(await db.get_settings())
    now = utc_iso()
    async with db.transaction() as conn:
        cursor = await conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,))
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            return False, "Pesanan tidak ditemukan."
        order = dict(row)

        if order["payment_status"] == "paid":
            return False, "Pembayaran pesanan ini sudah lunas."
        if order["payment_status"] not in ("pending_payment", "awaiting_verification"):
            return False, (
                f"Status pembayaran saat ini: {payment_label(order['payment_status'])}."
            )

        # Pembayaran online juga menimpa bukti manual yang masih menunggu review,
        # supaya satu invoice tidak diverifikasi dua kali.
        cursor = await conn.execute(
            "UPDATE orders SET payment_status = 'paid', order_status = 'queued', "
            "paid_at = ?, updated_at = ?, admin_note = NULL, "
            "paid_mutation_id = COALESCE(?, paid_mutation_id) "
            "WHERE id = ? AND payment_status IN "
            "('pending_payment', 'awaiting_verification')",
            (now, now, mutation_id, order_id),
        )
        if cursor.rowcount != 1:
            await cursor.close()
            return False, "Pesanan sudah diproses sebelumnya."
        await cursor.close()

        await conn.execute(
            "UPDATE payments SET status = 'verified', reviewed_at = ?, "
            "note = ? WHERE order_id = ? AND status = 'waiting'",
            (now, f"Digantikan pembayaran transfer via {label}", order_id),
        )
        await conn.execute(
            """
            INSERT INTO payments(
                order_id, method_id, method_label, amount, proof_type,
                status, submitted_at, reviewed_at, note, idempotency_key
            ) VALUES(?, NULL, ?, ?, 'transfer', 'verified', ?, ?, ?, ?)
            """,
            (
                order_id,
                label,
                int(order.get("pay_amount") or order["total_price"]),
                now,
                now,
                f"Dibayar dari mutasi bank #{mutation_id}" if mutation_id else f"Dibayar via {label}",
                f"mutation:{mutation_id}" if mutation_id else order.get("idempotency_key"),
            ),
        )
        await conn.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) VALUES(?, ?, ?, ?)",
            (
                order["user_telegram_id"],
                "payment_bank",
                f"{order['invoice']} via {label} nominal={order.get('pay_amount')} "
                f"mutasi={mutation_id}",
                now,
            ),
        )

    order["payment_status"] = "paid"
    order["order_status"] = "queued"

    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "✅ <b>Pembayaran Diterima</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Layanan: {esc(order['service_name'])}\n"
            f"Total: <b>{format_rupiah(order['total_price'])}</b>\n"
            f"Metode: {esc(label)}\n\n"
            "Pesanan kamu sedang diteruskan ke provider. "
            "Kami akan mengirim notifikasi ketika status pesanan berubah.\n"
            f"Progress: {order_progress('paid', 'queued')}"
        ),
    )
    await notify.notify_admins(
        bot,
        "💳 <b>Pembayaran Diterima</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Nominal: <b>{format_rupiah(order.get('pay_amount') or order['total_price'])}</b>\n"
        f"Metode: {esc(label)}",
    )
    await channel.notify(
        bot,
        db,
        "payments",
        "✅ <b>Pembayaran Diterima</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Nominal: <b>{format_rupiah(order.get('pay_amount') or order['total_price'])}</b>\n"
        f"Metode: {esc(label)}",
        event_key=f"chan:transfer:{order['invoice']}",
    )

    await _issue_receipt_safe(bot, db, order_id)

    ok, message = await submit_to_provider(bot, db, order_id)
    if not ok:
        await notify.notify_admins(
            bot,
            "⚠️ <b>Pembayaran online terverifikasi, tetapi pengiriman gagal</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Alasan: {esc(message)}\n\n"
            "Buka Panel Admin → Daftar Pesanan untuk mencoba kirim ulang.",
        )
    return True, message


async def reject_payment(
    bot: Bot, db: Database, order_id: int, admin_id: int, reason: str = ""
) -> "tuple[bool, str]":
    now = utc_iso()
    note = reason.strip()[:400] or "Bukti pembayaran tidak valid."
    async with db.transaction() as conn:
        cursor = await conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,))
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            return False, "Pesanan tidak ditemukan."
        order = dict(row)
        if order["payment_status"] != "awaiting_verification":
            return False, f"Status pembayaran: {payment_label(order['payment_status'])}."

        cursor = await conn.execute(
            "UPDATE orders SET payment_status = 'rejected', order_status = 'payment_rejected', "
            "admin_note = ?, updated_at = ? "
            "WHERE id = ? AND payment_status = 'awaiting_verification'",
            (note, now, order_id),
        )
        if cursor.rowcount != 1:
            await cursor.close()
            return False, "Pesanan sudah diproses admin lain."
        await cursor.close()

        await conn.execute(
            "UPDATE payments SET status = 'rejected', reviewed_at = ?, reviewed_by = ?, note = ? "
            "WHERE order_id = ? AND status = 'waiting'",
            (now, admin_id, note, order_id),
        )
        await conn.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) VALUES(?, ?, ?, ?)",
            (admin_id, "payment_rejected", f"{order['invoice']}: {note}", now),
        )
        await history.record(
            conn,
            "smm",
            order,
            "rejected",
            "payment_rejected",
            actor_id=admin_id,
            note=note,
        )

    # Bukti lama tidak dihapus: pelanggan boleh mengirim bukti baru memakai
    # invoice yang sama lewat tombol di bawah.
    from keyboards import menus  # impor lokal agar tidak ada import melingkar

    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "❌ <b>Pembayaran Ditolak</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Layanan: {esc(order['service_name'])}\n"
            f"Total: {format_rupiah(order['total_price'])}\n\n"
            f"Alasan: {esc(note)}\n\n"
            "Pesanan tidak diproses. Kamu tetap bisa mengirim bukti pembayaran "
            "yang benar memakai invoice yang sama (tanpa membuat pesanan baru)."
        ),
        kb=menus.proof_resend(int(order["id"])),
    )
    await channel.notify(
        bot,
        db,
        "payments",
        "❌ <b>Pembayaran Ditolak</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Total: {format_rupiah(order['total_price'])}",
        event_key=f"chan:rejected:{order['invoice']}",
    )
    return True, "Pembayaran ditolak dan pelanggan sudah diberi tahu."


# ------------------------------------------------------------ kirim provider
async def request_resend(
    bot: Bot, db: Database, order_id: int, admin_id: int, reason: str = ""
) -> "tuple[bool, str]":
    """Minta pelanggan mengirim ulang bukti tanpa menutup pesanan.

    Berbeda dengan penolakan final: status menjadi ``resend_requested`` dan
    pesanan tetap menunggu bukti baru pada invoice yang sama.
    """

    now = utc_iso()
    note = reason.strip()[:400] or "Bukti pembayaran kurang jelas, mohon kirim ulang."
    async with db.transaction() as conn:
        cursor = await conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,))
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            return False, "Pesanan tidak ditemukan."
        order = dict(row)
        if order["payment_status"] != "awaiting_verification":
            return False, f"Status pembayaran: {payment_label(order['payment_status'])}."

        cursor = await conn.execute(
            "UPDATE orders SET payment_status = 'resend_requested', "
            "order_status = 'waiting_resend', admin_note = ?, updated_at = ? "
            "WHERE id = ? AND payment_status = 'awaiting_verification'",
            (note, now, order_id),
        )
        if cursor.rowcount != 1:
            await cursor.close()
            return False, "Pesanan sudah diproses admin lain."
        await cursor.close()
        await conn.execute(
            "UPDATE payments SET status = 'resend_requested', reviewed_at = ?, "
            "reviewed_by = ?, note = ? WHERE order_id = ? AND status = 'waiting'",
            (now, admin_id, note, order_id),
        )
        await conn.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) VALUES(?, ?, ?, ?)",
            (admin_id, "payment_resend_requested", f"{order['invoice']}: {note}", now),
        )
        await history.record(
            conn,
            "smm",
            order,
            "resend_requested",
            "waiting_resend",
            actor_id=admin_id,
            note=note,
        )

    from keyboards import menus  # impor lokal agar tidak ada import melingkar

    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "🔁 <b>Kirim Ulang Bukti Pembayaran</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Layanan: {esc(order['service_name'])}\n"
            f"Total: {format_rupiah(order['total_price'])}\n\n"
            f"Catatan admin: {esc(note)}\n\n"
            "Pembayaranmu tidak dianggap gagal. Kirim foto bukti terbaru "
            "memakai invoice yang sama; bukti sebelumnya tetap tersimpan."
        ),
        kb=menus.proof_resend(int(order["id"])),
    )
    return True, "Pelanggan diminta mengirim ulang bukti pembayaran."


async def _mark_submission_failed(
    bot: Bot, db: Database, order: Mapping[str, Any], reason: str
) -> "tuple[bool, str]":
    await db.execute(
        "UPDATE orders SET order_status = 'submission_failed', provider_message = ?, "
        "updated_at = ? WHERE id = ?",
        (str(reason)[:500], utc_iso(), order["id"]),
    )
    await db.audit(
        None, "submission_failed", f"{order['invoice']}: {str(reason)[:200]}"
    )
    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "⚠️ <b>Pesanan Belum Terkirim</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            "Pembayaranmu sudah kami terima, tetapi pesanan gagal dikirim ke "
            "provider. Admin akan menindaklanjuti pesanan ini secara manual.\n"
            f"Progress: {order_progress('paid', 'submission_failed')}"
        ),
    )
    await channel.notify(
        bot,
        db,
        "orders",
        "⚠️ <b>Pesanan Gagal Dikirim ke Provider</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        "Pembayaran sudah diterima; admin akan menindaklanjuti secara manual.",
        event_key=f"chan:submitfail:{order['invoice']}",
    )
    return False, f"Gagal mengirim ke provider: {reason}"


async def _restore_late_submission(
    bot: Bot,
    db: Database,
    order: Mapping[str, Any],
    result: Mapping[str, Any],
    status: str,
) -> bool:
    """Simpan hasil provider yang tiba setelah pesanan ditandai gagal-kirim.

    Inilah pengaman pesanan dobel: status dikembalikan ke status provider
    sehingga tombol Kirim Ulang tidak lagi tersedia untuk pesanan ini.
    """

    restored = await db.execute(
        "UPDATE orders SET provider_order_id = ?, order_status = ?, "
        "provider_message = ?, submitted_at = ?, updated_at = ? "
        "WHERE id = ? AND order_status IN ('submitting', 'submission_failed')",
        (
            str(result["order_id"]),
            status,
            "Provider menerima pesanan setelah status sempat dipulihkan.",
            utc_iso(),
            utc_iso(),
            order["id"],
        ),
    )
    if restored == 1:
        await db.audit(
            None,
            "submission_late_accepted",
            f"{order['invoice']} -> provider order {result['order_id']} ({status})",
        )
        await notify.notify_admins(
            bot,
            "⚠️ <b>Pesanan Diterima Provider Setelah Dipulihkan</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"ID Provider: <code>{esc(result['order_id'])}</code>\n"
            f"Status: {order_label(status)}\n\n"
            "JANGAN kirim ulang pesanan ini: provider sudah menerimanya, "
            "jadi pengiriman kedua akan membuat pesanan dobel.",
        )
        return True

    await notify.notify_admins(
        bot,
        "⚠️ <b>Hasil Provider Datang Terlambat</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"ID Provider: <code>{esc(result['order_id'])}</code>\n\n"
        "Status pesanan sudah berubah sehingga hasil ini tidak bisa disimpan "
        "otomatis. Periksa manual agar tidak terjadi pesanan dobel.",
    )
    return False


async def submit_to_provider(bot: Bot, db: Database, order_id: int) -> "tuple[bool, str]":
    """Kirim pesanan ke API provider. Hanya bisa sekali per pesanan."""

    now = utc_iso()
    async with db.transaction() as conn:
        cursor = await conn.execute(
            "UPDATE orders SET order_status = 'submitting', updated_at = ? "
            "WHERE id = ? AND payment_status = 'paid' "
            "AND order_status IN ('queued', 'submission_failed')",
            (now, order_id),
        )
        claimed = cursor.rowcount
        await cursor.close()
        if claimed != 1:
            return False, "Pesanan tidak dalam status yang bisa dikirim ke provider."

    order = await db.fetchone("SELECT * FROM orders WHERE id = ?", (order_id,))
    if order is None:
        return False, "Pesanan tidak ditemukan."

    provider = await db.fetchone(
        "SELECT * FROM providers WHERE id = ?", (order["provider_id"],)
    )
    if not provider:
        return await _mark_submission_failed(bot, db, order, "Provider tidak ditemukan.")

    adapter = get_adapter(provider)
    try:
        result = await adapter.create_order(
            order["provider_service_id"], order["target"], int(order["quantity"])
        )
    except ProviderError as exc:
        logger.warning("Kirim pesanan %s gagal: %s", order["invoice"], exc)
        return await _mark_submission_failed(bot, db, order, str(exc))
    except Exception as exc:  # noqa: BLE001 - jangan sampai bot berhenti
        logger.exception("Error tak terduga saat kirim pesanan %s", order["invoice"])
        return await _mark_submission_failed(bot, db, order, f"Kesalahan internal: {exc}")

    status = result.get("status") or "pending"
    stored = await db.execute(
        "UPDATE orders SET provider_order_id = ?, order_status = ?, "
        "provider_message = ?, submitted_at = ?, updated_at = ? "
        "WHERE id = ? AND order_status = 'submitting'",
        (
            str(result["order_id"]),
            status,
            "Pesanan diterima provider.",
            utc_iso(),
            utc_iso(),
            order_id,
        ),
    )
    late_recovered = stored != 1 and await _restore_late_submission(
        bot, db, order, result, status
    )
    await db.audit(
        None,
        "order_submitted",
        f"{order['invoice']} -> provider order {result['order_id']} ({status})",
    )

    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "🚀 <b>Pesanan Sedang Diproses</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Layanan: {esc(order['service_name'])}\n"
            f"Target: {esc(order['target'])}\n"
            f"Jumlah: {int(order['quantity']):,}".replace(",", ".")
            + "\n"
            f"ID Pesanan Provider: <code>{esc(result['order_id'])}</code>\n"
            f"Status: {order_label(status)}\n"
            f"Progress: {order_progress('paid', status)}\n\n"
            "Pantau progres melalui menu Cek Pesanan."
        ),
    )
    if not late_recovered:
        await notify.notify_admins(
            bot,
            "✅ <b>Pesanan berhasil dikirim ke provider</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Provider: {esc(provider['name'])}\n"
            f"ID Provider: <code>{esc(result['order_id'])}</code>\n"
            f"Status: {order_label(status)}",
        )
    await channel.notify(
        bot,
        db,
        "orders",
        "🚀 <b>Pesanan Sedang Diproses</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Layanan: {esc(order['service_name'])}\n"
        f"Jumlah: {int(order['quantity']):,}".replace(",", ".")
        + f"\nStatus: {order_label(status)}",
    )
    return True, "Pesanan berhasil dikirim ke provider."


# ------------------------------------------------- pemulihan pesanan macet
SMM_STUCK = recovery.StuckOrder(
    table="orders",
    stuck_status="submitting",
    failed_status="submission_failed",
    audit_action="submission_recovered",
    admin_title="Pesanan Macet Dipulihkan",
    channel_title="Pesanan Macet Dipulihkan",
    event_key_prefix="chan:stuck:",
    failed_message=(
        "Proses berhenti saat mengirim ke provider sehingga status tidak pasti. "
        "Periksa panel provider sebelum kirim ulang."
    ),
    status_label="Gagal Dikirim ke Provider",
    details=lambda order: [
        f"Layanan: {esc(order['service_name'])}",
        f"Target: {esc(order['target'])}",
    ],
    instructions=(
        "Proses bot berhenti saat mengirim pesanan ini, jadi statusnya tidak "
        "pasti. Periksa panel provider dulu: bila pesanan SUDAH ada di sana, "
        "buka Panel Admin → Daftar Pesanan lalu tekan Isi ID Provider supaya "
        "pesanan tidak terkirim dobel. Bila belum ada, tekan Kirim Ulang."
    ),
    log_label="pesanan",
)


async def recover_stuck_submissions(
    bot: Bot, db: Database, grace_minutes: int = STUCK_SUBMISSION_GRACE_MINUTES
) -> int:
    """Pulihkan pesanan yang macet di status ``submitting``.

    Status ``submitting`` diklaim tepat sebelum API provider dipanggil. Bila
    proses bot berhenti di antara klaim dan penyimpanan hasil, pesanan tertahan
    di status itu selamanya. Fungsi ini menandainya ``submission_failed`` supaya
    admin bisa memeriksa provider lalu mengirim ulang atau mengisi ID yang
    ternyata sudah ada.

    Mekanisme klaim, audit, dan notifikasi ada di ``services/recovery.py``.
    """

    return await recovery.recover_stuck(bot, db, SMM_STUCK, grace_minutes)


async def attach_provider_order(
    bot: Bot,
    db: Database,
    order_id: int,
    provider_order_id: str,
    admin_id: "int | None" = None,
) -> "tuple[bool, str]":
    """Catat ID provider untuk pesanan gagal-kirim yang ternyata sudah ada.

    Dipakai admin setelah memeriksa panel provider pada pesanan hasil
    pemulihan. Status dipindah ke ``pending`` supaya tombol Kirim Ulang hilang,
    sehingga pesanan yang sudah diterima provider tidak terkirim dua kali.
    Status sebenarnya diambil berikutnya lewat Sinkron Status.
    """

    value = str(provider_order_id or "").strip()
    if not value or len(value) > 64 or any(ch.isspace() for ch in value):
        return (
            False,
            "ID pesanan provider tidak valid. Kirim satu ID tanpa spasi, "
            "contoh: 12345678",
        )

    order = await db.fetchone("SELECT * FROM orders WHERE id = ?", (order_id,))
    if order is None:
        return False, "Pesanan tidak ditemukan."

    claimed = await db.execute(
        "UPDATE orders SET provider_order_id = ?, order_status = 'pending', "
        "provider_message = ?, submitted_at = ?, updated_at = ? "
        "WHERE id = ? AND payment_status = 'paid' "
        "AND order_status = 'submission_failed' AND provider_order_id IS NULL",
        (
            value,
            "ID provider diisi admin setelah pemeriksaan manual.",
            utc_iso(),
            utc_iso(),
            order_id,
        ),
    )
    if claimed != 1:
        return False, (
            "Pesanan ini sudah punya ID provider atau statusnya bukan "
            "gagal-kirim, jadi tidak ada yang diubah."
        )

    await db.audit(
        admin_id,
        "provider_id_manual",
        f"{order['invoice']} -> provider order {value}",
    )
    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "🚀 <b>Pesanan Sedang Diproses</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Layanan: {esc(order['service_name'])}\n"
            f"ID Pesanan Provider: <code>{esc(value)}</code>\n"
            f"Progress: {order_progress('paid', 'pending')}\n\n"
            "Pesananmu ternyata sudah tercatat di provider. Pantau progres "
            "melalui menu Cek Pesanan."
        ),
    )
    await channel.notify(
        bot,
        db,
        "orders",
        "🚀 <b>Pesanan Sedang Diproses</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Layanan: {esc(order['service_name'])}\n"
        "Status: ID provider diisi admin",
        event_key=f"chan:manualid:{order['invoice']}",
    )
    return True, (
        f"ID provider <code>{esc(value)}</code> disimpan sehingga pesanan tidak "
        "bisa dikirim ulang. Tekan Sinkron Status untuk mengambil status "
        "terbarunya."
    )


# -------------------------------------------------------------- cek status
async def refresh_status(bot: Bot, db: Database, order_id: int) -> "tuple[bool, str]":
    order = await db.fetchone("SELECT * FROM orders WHERE id = ?", (order_id,))
    if order is None:
        return False, "Pesanan tidak ditemukan."
    if not order.get("provider_order_id"):
        return False, "Pesanan belum diteruskan ke provider."
    if order["order_status"] in FINAL_ORDER_STATUSES:
        return True, f"Status akhir: {order_label(order['order_status'])}."

    provider = await db.fetchone(
        "SELECT * FROM providers WHERE id = ?", (order["provider_id"],)
    )
    if not provider:
        return False, "Provider tidak ditemukan."

    adapter = get_adapter(provider)
    try:
        result = await adapter.order_status(str(order["provider_order_id"]))
    except ProviderError as exc:
        return False, f"Gagal cek status ke provider: {exc}"

    new_status = result["status"]
    details = []
    if result.get("start_count") is not None:
        details.append(f"Start: {result['start_count']}")
    if result.get("remains") is not None:
        details.append(f"Sisa: {result['remains']}")
    note = " | ".join(str(item) for item in details) or None

    if new_status != order["order_status"]:
        await db.execute(
            "UPDATE orders SET order_status = ?, provider_message = ?, updated_at = ? "
            "WHERE id = ?",
            (new_status, note, utc_iso(), order_id),
        )
        await db.audit(
            None,
            "status_updated",
            f"{order['invoice']}: {order['order_status']} -> {new_status}",
        )
        icon = {
            "completed": "✅",
            "partial": "🟡",
            "canceled": "⛔",
            "failed": "❌",
        }.get(new_status, "🔄")
        detail_lines = [
            f"Invoice: <code>{esc(order['invoice'])}</code>",
            f"Layanan: {esc(order['service_name'])}",
            f"Status: <b>{order_label(new_status)}</b>",
            f"Progress: {order_progress('paid', new_status)}",
        ]
        if note:
            detail_lines.append(f"Info: {esc(note)}")
        await notify.notify_user(
            bot,
            order["user_telegram_id"],
            f"{icon} <b>Update Status Pesanan</b>\n\n<blockquote>"
            + "\n".join(detail_lines)
            + "</blockquote>",
        )
        if new_status in {"completed", "partial", "canceled", "failed"}:
            await notify.notify_admins(
                bot,
                f"{icon} Pesanan {esc(order['invoice'])} berstatus "
                f"<b>{order_label(new_status)}</b>.",
            )
            await channel.notify(
                bot,
                db,
                "orders",
                f"{icon} <b>Update Status Pesanan</b>\n\n"
                f"Invoice: <code>{esc(order['invoice'])}</code>\n"
                f"Status: <b>{order_label(new_status)}</b>",
            )
        if new_status == "completed":
            try:
                await receipts.issue(bot, db, "smm", order_id)
            except Exception:  # noqa: BLE001 - struk tidak boleh menghentikan bot
                logger.exception("Gagal membuat struk %s", order["invoice"])

    return True, f"Status provider: {order_label(new_status)}" + (f" ({note})" if note else "")


# ------------------------------------------------------------------ manual
async def cancel_order(
    bot: Bot, db: Database, order_id: int, admin_id: int, reason: str = ""
) -> "tuple[bool, str]":
    order = await db.fetchone("SELECT * FROM orders WHERE id = ?", (order_id,))
    if order is None:
        return False, "Pesanan tidak ditemukan."
    if order["order_status"] in {"completed", "canceled", "partial"}:
        return False, f"Pesanan sudah berstatus {order_label(order['order_status'])}."

    note = reason.strip()[:400] or "Dibatalkan oleh admin."
    changed = await db.execute(
        "UPDATE orders SET order_status = 'canceled', admin_note = ?, updated_at = ? "
        "WHERE id = ? AND order_status NOT IN ('completed', 'canceled', 'partial')",
        (note, utc_iso(), order_id),
    )
    if changed != 1:
        return False, "Pesanan tidak dapat dibatalkan."
    await db.audit(admin_id, "order_canceled", f"{order['invoice']}: {note}")
    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "⛔ <b>Pesanan Dibatalkan</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Alasan: {esc(note)}"
        ),
    )
    await channel.notify(
        bot,
        db,
        "orders",
        "⛔ <b>Pesanan Dibatalkan</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>",
        event_key=f"chan:canceled:{order['invoice']}",
    )
    return True, "Pesanan dibatalkan."


async def cancel_by_user(
    bot: Bot, db: Database, order_id: int, telegram_id: int
) -> "tuple[bool, str]":
    """Pembeli membatalkan order yang belum dibayar (kode unik dilepas)."""

    order = await db.fetchone(
        "SELECT * FROM orders WHERE id = ? AND user_telegram_id = ?",
        (int(order_id), int(telegram_id)),
    )
    if order is None:
        return False, "Pesanan tidak ditemukan."
    changed = await db.execute(
        "UPDATE orders SET payment_status = 'canceled', order_status = 'canceled', "
        "updated_at = ? WHERE id = ? AND payment_status = 'pending_payment'",
        (utc_iso(), int(order_id)),
    )
    if changed != 1:
        return False, (
            f"Order tidak bisa dibatalkan (status {payment_label(order['payment_status'])})."
        )
    await db.audit(telegram_id, "order_canceled_buyer", order["invoice"])
    await channel.notify(
        bot,
        db,
        "orders",
        "⛔ <b>Order Dibatalkan Pembeli</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>",
        event_key=f"chan:buyercancel:{order['invoice']}",
    )
    return True, "Order dibatalkan. Kode unik dilepas untuk order lain."


async def create_pending_order(
    db: Database,
    user: Mapping[str, Any],
    service: Mapping[str, Any],
    quantity: int,
    target: str,
    settings: Mapping[str, Any],
) -> "dict[str, Any]":
    """Alias eksplisit untuk pembuatan order menunggu pembayaran."""

    return await create_order(db, user, service, quantity, target, settings)


async def set_order_status(
    bot: Bot, db: Database, order_id: int, status: str, admin_id: int
) -> "tuple[bool, str]":
    if status not in MANUAL_STATUSES:
        return False, "Status tidak dikenal."
    order = await db.fetchone("SELECT * FROM orders WHERE id = ?", (order_id,))
    if order is None:
        return False, "Pesanan tidak ditemukan."

    await db.execute(
        "UPDATE orders SET order_status = ?, updated_at = ? WHERE id = ?",
        (status, utc_iso(), order_id),
    )
    await db.audit(admin_id, "status_manual", f"{order['invoice']} -> {status}")
    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        "🔄 <b>Update Status Pesanan</b>\n\n<blockquote>"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Layanan: {esc(order['service_name'])}\n"
        f"Status: <b>{order_label(status)}</b>\n"
        f"Progress: {order_progress(order['payment_status'], status)}\n"
        "Info: Diperbarui oleh admin"
        "</blockquote>",
    )
    await channel.notify(
        bot,
        db,
        "orders",
        "🔄 <b>Update Status Pesanan</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Status: <b>{order_label(status)}</b>",
    )
    if status == "completed":
        try:
            await receipts.issue(bot, db, "smm", order_id)
        except Exception:  # noqa: BLE001
            logger.exception("Gagal membuat struk %s", order["invoice"])
    return True, f"Status diubah menjadi {order_label(status)}."


# ------------------------------------------------------------------- expiry
async def expire_overdue_invoices(bot: Bot, db: Database) -> int:
    rows = await db.fetchall(
        "SELECT id, invoice, user_telegram_id, qris_image FROM orders "
        "WHERE payment_status = 'pending_payment' AND payment_deadline IS NOT NULL "
        "AND payment_deadline < ?",
        (utc_iso(),),
    )
    expired = 0
    for row in rows:
        changed = await db.execute(
            "UPDATE orders SET payment_status = 'expired', order_status = 'payment_expired', "
            "updated_at = ? WHERE id = ? AND payment_status = 'pending_payment'",
            (utc_iso(), row["id"]),
        )
        if changed == 1:
            expired += 1
            # Kode unik otomatis bebas; QR lama tidak boleh bisa dibayar lagi.
            qris_dynamic.remove_qr_image(row["qris_image"])
            await notify.notify_user(
                bot,
                row["user_telegram_id"],
                (
                    "⏰ <b>Invoice Kedaluwarsa</b>\n\n"
                    f"Invoice: <code>{esc(row['invoice'])}</code>\n"
                    "Batas waktu pembayaran telah lewat sehingga pesanan otomatis "
                    "dibatalkan. Silakan buat pesanan baru."
                ),
            )
    if expired:
        logger.info("Menandai %s invoice kedaluwarsa.", expired)
    return expired
