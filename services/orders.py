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
from typing import Any, Mapping, Sequence

import aiosqlite
from telegram import Bot

from database import Database
from services import (
    animations,
    channel,
    history,
    mutations,
    notify,
    pricing,
    receipts,
    recovery,
    userbot as userbot_service,
)
from services.smm_api import ProviderError, get_adapter
from utils import i18n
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
    "submission_failed": "Gagal Dikirim",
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
        return "⚠️ Gagal dikirim"
    # Enam tahap sesuai alur nyata: dibuat -> bayar -> verifikasi -> kirim ->
    # proses -> selesai. ``percent`` dan tahap aktif mengikuti status database,
    # bukan animasi. Tahap "Selesai" hanya aktif saat pesanan benar-benar selesai.
    if os_ == "completed":
        percent, active = 100, 5
    elif os_ == "partial":
        percent, active = 100, 5
    elif ps == "pending_payment":
        percent, active = 15, 0
    elif ps == "awaiting_verification":
        percent, active = 30, 1
    elif os_ in ("pending", "processing") and ps == "paid":
        percent, active = 75, 3
    elif os_ == "submitting":
        percent, active = 60, 2
    elif os_ == "queued" or ps == "paid":
        percent, active = 50, 2
    else:
        percent, active = 0, 0
    steps = ["Pembayaran", "Verifikasi", "Dikirim", "Diproses", "Selesai"]
    parts: list[str] = []
    for index, name in enumerate(steps):
        if index < active:
            parts.append(f"✅ {name}")
        elif index == active:
            parts.append(f"🔄 {name}")
        else:
            parts.append(f"⬜ {name}")
    if os_ == "partial":
        parts[-1] = "✅ Selesai sebagian"
    filled = percent // 10
    bar = "■" * filled + "□" * (10 - filled)
    return f"[{bar}] {percent}%\n" + " → ".join(parts)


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
    if pricing.below_minimum(total):
        raise ValueError(
            f"Total pesanan di bawah batas minimum "
            f"Rp{pricing.MIN_ORDER_TOTAL:,}.".replace(",", ".")
        )
    cost = pricing.provider_cost(service["provider_rate"], quantity)
    timeout_minutes = mutations.expire_minutes(settings)
    bank = mutations.bank_config(settings)
    now = utc_iso()
    deadline = utc_iso(now_utc() + timedelta(minutes=timeout_minutes))

    order_id: "int | None" = None
    async with db.transaction() as conn:
        for _ in range(8):
            invoice = await _next_invoice(conn)
            unique_code, pay_amount = await mutations.allocate_unique_code(
                conn, total, bank["code_min"], bank["code_max"]
            )
            payment_method = "transfer_bank"
            try:
                cursor = await conn.execute(
                    """
                    INSERT INTO orders(
                        invoice, user_id, user_telegram_id, service_id, provider_id,
                        provider_service_id, service_name, target, quantity,
                        provider_rate, provider_cost, unit_price, total_price,
                        payment_status, order_status, created_at, payment_deadline,
                        unique_code, pay_amount, payment_method, updated_at
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        now,
                    ),
                )
                order_id = int(cursor.lastrowid)
                break
            except aiosqlite.IntegrityError:
                # Invoice bentrok (dua user bersamaan) -> coba nomor berikutnya.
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
    await userbot_service.notify_owner(db, "new", order)
    return order


async def _scalar_conn(
    conn: aiosqlite.Connection, sql: str, params: "tuple[Any, ...]" = ()
) -> Any:
    """Ambil satu nilai di dalam transaksi yang sedang berjalan."""

    cursor = await conn.execute(sql, params)
    row = await cursor.fetchone()
    await cursor.close()
    return row[0] if row is not None else 0


# ---------------------------------------------------------- pra-verifikasi
async def set_received_amount(
    db: Database, order_id: int, amount: int, admin_id: int
) -> "tuple[bool, str]":
    """Catat nominal transfer yang benar-benar diterima menurut mutasi bank.

    Bukti pembayaran selalu dibuat dengan nominal tagihan (total + kode unik),
    jadi angka itu belum tentu sama dengan dana yang masuk. Admin mencatat
    nominal asli dari mutasi rekening agar bot bisa memeriksa selisihnya
    sebelum tombol Verifikasi ditekan.
    """

    value = int(amount)
    if value <= 0:
        return False, "Nominal harus lebih dari 0."

    now = utc_iso()
    async with db.transaction() as conn:
        cursor = await conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,))
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            return False, "Pesanan tidak ditemukan."
        order = dict(row)
        if order["payment_status"] != "awaiting_verification":
            return False, (
                "Nominal hanya bisa dicatat saat status pembayaran "
                "Menunggu Verifikasi Admin."
            )

        cursor = await conn.execute(
            "UPDATE payments SET amount = ?, amount_source = 'received' "
            "WHERE id = (SELECT id FROM payments WHERE order_id = ? "
            "AND status = 'waiting' ORDER BY id DESC LIMIT 1)",
            (value, order_id),
        )
        if cursor.rowcount != 1:
            await cursor.close()
            return False, "Tidak ada bukti yang menunggu verifikasi."
        await cursor.close()

        await conn.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) VALUES(?, ?, ?, ?)",
            (
                admin_id,
                "proof_amount_recorded",
                f"{order['invoice']} nominal diterima={value}",
                now,
            ),
        )

    return True, (
        f"Nominal diterima {format_rupiah(value)} dicatat untuk {order['invoice']}."
    )


async def precheck_proofs(
    db: Database, order_ids: "Sequence[int]"
) -> "dict[int, dict[str, Any]]":
    """Ringkas kesiapan bukti sebelum admin menekan Verifikasi.

    Untuk setiap pesanan dikembalikan ``expected`` (tagihan), ``amount``
    (nominal bukti terakhir), ``diff`` (negatif = kurang), ``state``
    (``match``/``under``/``over``/``missing``), ``recorded`` (nominal sudah
    dicatat admin dari mutasi), ``has_proof`` (ada foto), dan ``duplicates``
    (foto bukti yang sama sudah dipakai pesanan SMM/nokos lain).
    """

    ids = sorted({int(item) for item in order_ids})
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    orders = await db.fetchall(
        f"SELECT id, invoice, total_price, pay_amount FROM orders WHERE id IN ({marks})",
        tuple(ids),
    )
    if not orders:
        return {}

    proofs = await db.fetchall(
        f"SELECT * FROM payments WHERE order_id IN ({marks}) ORDER BY id DESC",
        tuple(ids),
    )
    latest: "dict[int, dict[str, Any]]" = {}
    for proof in proofs:
        latest.setdefault(int(proof["order_id"]), proof)

    files: "dict[str, set[int]]" = {}
    for proof in latest.values():
        if proof.get("proof_file_id"):
            files.setdefault(str(proof["proof_file_id"]), set()).add(
                int(proof["order_id"])
            )
    duplicates: "dict[int, list[dict[str, Any]]]" = {}
    if files:
        file_marks = ",".join("?" for _ in files)
        rows = await db.fetchall(
            "SELECT p.proof_file_id, p.order_id, p.status, p.submitted_at, "
            "o.invoice FROM payments p JOIN orders o ON o.id = p.order_id "
            f"WHERE p.proof_file_id IN ({file_marks}) ORDER BY p.id DESC",
            tuple(files),
        )
        nokos_rows = await db.fetchall(
            "SELECT p.proof_file_id, p.order_id, p.status, p.submitted_at, "
            "o.invoice FROM nokos_payments p JOIN nokos_orders o ON o.id = p.order_id "
            f"WHERE p.proof_file_id IN ({file_marks}) ORDER BY p.id DESC",
            tuple(files),
        )
        for kind, items in (("smm", rows), ("nokos", nokos_rows)):
            for item in items:
                owners = files.get(str(item["proof_file_id"])) or set()
                other_id = int(item["order_id"])
                for owner in owners:
                    if owner == other_id:
                        continue
                    found = duplicates.setdefault(owner, [])
                    if any(
                        entry["order_id"] == other_id and entry["kind"] == kind
                        for entry in found
                    ):
                        continue
                    found.append(
                        {
                            "kind": kind,
                            "order_id": other_id,
                            "invoice": str(item.get("invoice") or "-"),
                            "status": str(item.get("status") or "-"),
                            "submitted_at": item.get("submitted_at"),
                        }
                    )

    result: "dict[int, dict[str, Any]]" = {}
    for order in orders:
        order_id = int(order["id"])
        proof = latest.get(order_id)
        expected = int(order.get("pay_amount") or order["total_price"] or 0)
        amount = int(proof["amount"]) if proof and proof.get("amount") is not None else None
        if amount is None:
            state, diff = "missing", 0
        else:
            diff = amount - expected
            state = "match" if diff == 0 else ("under" if diff < 0 else "over")
        result[order_id] = {
            "order_id": order_id,
            "invoice": str(order.get("invoice") or "-"),
            "expected": expected,
            "amount": amount,
            "diff": diff,
            "state": state,
            "recorded": str((proof or {}).get("amount_source") or "") == "received",
            "has_proof": bool(proof and proof.get("proof_file_id")),
            "duplicates": duplicates.get(order_id, []),
        }
    return result


def precheck_badge(info: "Mapping[str, Any] | None") -> str:
    """Ringkasan satu baris untuk daftar antrean verifikasi."""

    if not info:
        return ""
    parts: "list[str]" = []
    if not info.get("has_proof"):
        parts.append("⚠️ tanpa foto bukti")
    elif not info.get("recorded"):
        parts.append("💵 nominal diterima belum dicatat")
    if info.get("recorded"):
        diff = int(info.get("diff") or 0)
        if diff < 0:
            parts.append(f"⚠️ kurang {format_rupiah(-diff)}")
        elif diff > 0:
            parts.append(f"ℹ️ lebih {format_rupiah(diff)}")
    if info.get("duplicates"):
        parts.append(f"⚠️ bukti dipakai {len(info['duplicates'])} pesanan lain")
    return " · ".join(parts)


def precheck_lines(
    info: "Mapping[str, Any] | None", limit: int = 3
) -> "list[str]":
    """Rincian pra-verifikasi untuk layar detail pesanan admin."""

    if not info:
        return []
    lines = ["🔍 <b>Pra-verifikasi bukti</b>"]
    if info.get("state") == "missing":
        lines.append("  • Belum ada bukti pembayaran yang tercatat.")
        return lines

    expected = format_rupiah(info.get("expected"))
    amount = (
        format_rupiah(info.get("amount")) if info.get("amount") is not None else "-"
    )
    if not info.get("has_proof"):
        lines.append(
            "  • ⚠️ Tidak ada foto bukti — pembeli hanya menekan “sudah bayar”."
        )
    if not info.get("recorded"):
        lines.append(
            f"  • 💵 Nominal dari mutasi belum dicatat (tagihan {expected}). "
            "Tekan <b>Catat Nominal Diterima</b> agar selisih diperiksa."
        )
    else:
        diff = int(info.get("diff") or 0)
        if diff == 0:
            lines.append(f"  • ✅ Nominal diterima {amount} sesuai tagihan {expected}.")
        elif diff < 0:
            lines.append(
                f"  • ⚠️ Nominal diterima {amount} — <b>kurang "
                f"{format_rupiah(-diff)}</b> dari tagihan {expected}."
            )
        else:
            lines.append(
                f"  • ℹ️ Nominal diterima {amount} — lebih {format_rupiah(diff)} "
                f"dari tagihan {expected}."
            )

    for item in (info.get("duplicates") or [])[:limit]:
        kind = "Nokos" if item.get("kind") == "nokos" else "SMM"
        lines.append(
            "  • ⚠️ Foto bukti yang sama sudah dipakai di "
            f"<code>{esc(item.get('invoice'))}</code> ({kind}, "
            f"{esc(item.get('status'))}) — cocokkan mutasi sebelum menyetujui."
        )
    if len(info.get("duplicates") or []) > limit:
        lines.append("  • … dan bukti lain di pesanan berbeda.")
    return lines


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
                int(order.get("pay_amount") or order["total_price"]),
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

    await userbot_service.notify_owner(db, "paid", order)
    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "✅ <b>Pembayaran Diverifikasi</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Layanan: {esc(order['service_name'])}\n"
            f"Total: <b>{format_rupiah(order['total_price'])}</b>\n\n"
            "Pesanan kamu sedang diproses. "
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

    # Confetti hanya setelah status paid tersimpan (di atas) dan idempoten
    # per pesanan, jadi retry/webhook tidak memunculkannya dua kali.
    try:
        settings = await db.get_settings()
        await animations.paid_celebration(
            bot,
            db,
            order["user_telegram_id"],
            settings,
            kind="smm",
            order_id=order_id,
            invoice=str(order["invoice"]),
        )
    except Exception:  # noqa: BLE001 - animasi tidak boleh menggagalkan order
        logger.debug("Animasi pembayaran lunas gagal.", exc_info=True)

    await _issue_receipt_safe(bot, db, order_id)

    ok, message = await submit_to_provider(bot, db, order_id)
    if not ok:
        await notify.notify_admins(
            bot,
            "⚠️ <b>Pembayaran terverifikasi, tetapi pengiriman pesanan gagal</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Alasan: {esc(message)}\n\n"
            "Buka Menu Admin → Daftar Pesanan untuk mencoba kirim ulang.",
        )
    return True, message


async def pay_with_balance(
    bot: Bot, db: Database, order_id: int, telegram_id: int
) -> "tuple[bool, str]":
    """Bayar invoice memakai saldo. Saldo dipotong dalam transaksi yang sama
    dengan penandaan lunas, jadi saldo tidak bisa terpotong dua kali."""

    now = utc_iso()
    invoice = ""
    total = 0
    lang = "id"
    async with db.transaction() as conn:
        cursor = await conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,))
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            return False, "Pesanan tidak ditemukan."
        order = dict(row)
        if int(order["user_telegram_id"]) != int(telegram_id):
            return False, "Pesanan ini bukan milikmu."
        if order["payment_status"] == "paid":
            return False, "Pesanan ini sudah dibayar."
        if order["payment_status"] not in (
            "pending_payment",
            "rejected",
            "resend_requested",
            "awaiting_verification",
        ):
            return False, (
                "Status pembayaran: "
                f"{payment_label(order['payment_status'])}. Saldo tidak bisa dipakai."
            )
        deadline = str(order.get("payment_deadline") or "")
        if deadline and deadline < now:
            return False, "Waktu pembayaran sudah lewat. Buat pesanan baru."

        invoice = str(order["invoice"])
        # Aturan sama dengan nokos: saldo hanya memotong harga belanja.
        # Kode unik hanyalah penanda transfer bank, bukan bagian tagihan saldo.
        total = int(order.get("total_price") or 0)
        if total <= 0:
            return False, "Nominal pesanan tidak valid."

        cursor = await conn.execute(
            "SELECT COALESCE(balance, 0), COALESCE(lang, 'id') FROM users "
            "WHERE telegram_id = ?",
            (int(telegram_id),),
        )
        account = await cursor.fetchone()
        await cursor.close()
        if account is None:
            return False, "Pengguna tidak ditemukan."
        balance = int(account[0] or 0)
        lang = i18n.normalize(account[1])
        if balance < total:
            return False, i18n.t(
                lang,
                "saldo_not_enough",
                balance=format_rupiah(balance),
                total=format_rupiah(total),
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
            "INSERT INTO balance_logs(telegram_id, amount, note, admin_id, created_at, "
            "ref, kind) VALUES (?, ?, ?, NULL, ?, ?, 'order')",
            (
                int(telegram_id),
                -total,
                f"Bayar invoice {invoice}",
                now,
                f"order:{int(order_id)}",
            ),
        )

        cursor = await conn.execute(
            "UPDATE orders SET payment_status = 'paid', order_status = 'queued', "
            "paid_at = ?, updated_at = ?, admin_note = NULL "
            "WHERE id = ? AND payment_status IN "
            "('pending_payment','rejected','resend_requested','awaiting_verification')",
            (now, now, order_id),
        )
        if cursor.rowcount != 1:
            await cursor.close()
            raise RuntimeError("Status pesanan berubah saat diproses.")
        await cursor.close()

        await conn.execute(
            "UPDATE payments SET status = 'verified', reviewed_at = ?, reviewed_by = ? "
            "WHERE order_id = ? AND status = 'waiting'",
            (now, int(telegram_id), order_id),
        )
        await conn.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) "
            "VALUES(?, ?, ?, ?)",
            (int(telegram_id), "payment_saldo", f"{invoice} total={total}", now),
        )
        await history.record(
            conn,
            "smm",
            order,
            "paid",
            "queued",
            actor_id=int(telegram_id),
            note="Dibayar dengan saldo",
        )

    new_balance = balance - total
    await userbot_service.notify_owner(db, "paid", order)
    try:
        await notify.notify_user(
            bot,
            int(telegram_id),
            i18n.t(
                lang,
                "saldo_paid",
                invoice=esc(invoice),
                total=format_rupiah(total),
                balance=format_rupiah(new_balance),
            ),
        )
    except Exception:  # noqa: BLE001 - notifikasi opsional
        logger.warning("Gagal mengirim bukti bayar saldo.", exc_info=True)
    await channel.notify(
        bot,
        db,
        "payments",
        "💰 <b>Pembayaran dengan Saldo</b>\n\n"
        f"Invoice: <code>{esc(invoice)}</code>\n"
        f"Total: <b>{format_rupiah(total)}</b>",
        event_key=f"chan:paid:{invoice}",
    )
    await _issue_receipt_safe(bot, db, order_id)
    ok, message = await submit_to_provider(bot, db, order_id)
    if not ok:
        await notify.notify_admins(
            bot,
            "⚠️ <b>Pembayaran saldo diterima, tetapi pengiriman gagal</b>\n\n"
            f"Invoice: <code>{esc(invoice)}</code>\n"
            f"Alasan: {esc(message)}",
        )
    return True, i18n.t(lang, "saldo_ok")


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
    try:
        await animations.failed(
            bot, order["user_telegram_id"], await db.get_settings()
        )
    except Exception:  # noqa: BLE001 - animasi tidak boleh menggagalkan alur
        logger.debug("Animasi pembayaran ditolak gagal.", exc_info=True)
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
    await userbot_service.notify_owner(db, "failed", order, str(reason))
    await notify.notify_user(
        bot,
        order["user_telegram_id"],
        (
            "⚠️ <b>Pesanan Belum Terkirim</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            "Pembayaranmu sudah kami terima, tetapi pesanan gagal dikirim. "
            "Admin akan menindaklanjuti pesanan ini secara manual.\n"
            f"Progress: {order_progress('paid', 'submission_failed')}"
        ),
    )
    await channel.notify(
        bot,
        db,
        "orders",
        "⚠️ <b>Pesanan Gagal Dikirim</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        "Pembayaran sudah diterima; admin akan menindaklanjuti secara manual.",
        event_key=f"chan:submitfail:{order['invoice']}",
    )
    return False, f"Gagal mengirim pesanan: {reason}"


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
            "Pesanan diterima setelah status sempat dipulihkan.",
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
            "⚠️ <b>Pesanan Diterima Setelah Dipulihkan</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"ID Pesanan: <code>{esc(result['order_id'])}</code>\n"
            f"Status: {order_label(status)}\n\n"
            "JANGAN kirim ulang pesanan ini: pesanan sudah diterima, "
            "jadi pengiriman kedua akan membuat pesanan dobel.",
        )
        return True

    await notify.notify_admins(
        bot,
        "⚠️ <b>Hasil Datang Terlambat</b>\n\n"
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
            return False, "Pesanan tidak dalam status yang bisa dikirim."

    order = await db.fetchone("SELECT * FROM orders WHERE id = ?", (order_id,))
    if order is None:
        return False, "Pesanan tidak ditemukan."

    provider = await db.fetchone(
        "SELECT * FROM providers WHERE id = ?", (order["provider_id"],)
    )
    if not provider:
        return await _mark_submission_failed(bot, db, order, "API SMM tidak ditemukan.")

    adapter = get_adapter(provider)
    try:
        result = await adapter.create_order(
            order["provider_service_id"],
            order["target"],
            int(order["quantity"]),
            reff_id=str(order["invoice"]),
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
            f"ID Pesanan: <code>{esc(result['order_id'])}</code>\n"
            f"Status: {order_label(status)}\n"
            f"Progress: {order_progress('paid', status)}\n\n"
            "Pantau progres melalui menu Cek Pesanan."
        ),
    )
    if not late_recovered:
        await notify.notify_admins(
            bot,
            "✅ <b>Pesanan berhasil dikirim</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Sumber: {esc(provider['name'])}\n"
            f"ID Pesanan: <code>{esc(result['order_id'])}</code>\n"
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
    return True, "Pesanan berhasil dikirim."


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
        "Proses berhenti saat mengirim pesanan sehingga status tidak pasti. "
        "Periksa dashboard sistem sebelum kirim ulang."
    ),
    status_label="Gagal Dikirim",
    details=lambda order: [
        f"Layanan: {esc(order['service_name'])}",
        f"Target: {esc(order['target'])}",
    ],
    instructions=(
        "Proses bot berhenti saat mengirim pesanan ini, jadi statusnya tidak "
        "pasti. Periksa dashboard sistem dulu: bila pesanan SUDAH ada di sana, "
        "buka Menu Admin → Daftar Pesanan lalu tekan Isi ID Pesanan supaya "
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

    Dipakai admin setelah memeriksa dashboard provider pada pesanan hasil
    pemulihan. Status dipindah ke ``pending`` supaya tombol Kirim Ulang hilang,
    sehingga pesanan yang sudah diterima provider tidak terkirim dua kali.
    Status sebenarnya diambil berikutnya lewat Sinkron Status.
    """

    value = str(provider_order_id or "").strip()
    if not value or len(value) > 64 or any(ch.isspace() for ch in value):
        return (
            False,
            "ID pesanan tidak valid. Kirim satu ID tanpa spasi, "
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
            "ID pesanan diisi admin setelah pemeriksaan manual.",
            utc_iso(),
            utc_iso(),
            order_id,
        ),
    )
    if claimed != 1:
        return False, (
            "Pesanan ini sudah punya ID pesanan atau statusnya bukan "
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
        return False, "Pesanan belum diteruskan."
    if order["order_status"] in FINAL_ORDER_STATUSES:
        return True, f"Status akhir: {order_label(order['order_status'])}."

    provider = await db.fetchone(
        "SELECT * FROM providers WHERE id = ?", (order["provider_id"],)
    )
    if not provider:
        return False, "API SMM tidak ditemukan."

    adapter = get_adapter(provider)
    try:
        result = await adapter.order_status(str(order["provider_order_id"]))
    except ProviderError as exc:
        return False, f"Gagal cek status: {exc}"

    new_status = result["status"]
    details = []
    if result.get("start_count") is not None:
        details.append(f"Start: {result['start_count']}")
    if result.get("remains") is not None:
        details.append(f"Sisa: {result['remains']}")
    sn = str(result.get("sn") or "").strip()
    if sn:
        details.append(f"SN: {sn}")
        if sn != str(order.get("provider_sn") or ""):
            await db.execute(
                "UPDATE orders SET provider_sn = ?, updated_at = ? WHERE id = ?",
                (sn, utc_iso(), order_id),
            )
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
        try:
            status_settings = await db.get_settings()
            if new_status == "completed":
                await animations.done_celebration(
                    bot,
                    db,
                    order["user_telegram_id"],
                    status_settings,
                    kind="smm",
                    order_id=order_id,
                    invoice=str(order["invoice"]),
                )
            elif new_status in {"pending", "processing"}:
                await animations.processing(
                    bot, order["user_telegram_id"], status_settings
                )
            elif new_status in {"failed", "canceled"}:
                await animations.failed(
                    bot, order["user_telegram_id"], status_settings
                )
        except Exception:  # noqa: BLE001 - animasi tidak boleh menggagalkan alur
            logger.debug("Animasi status pesanan gagal.", exc_info=True)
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
        if new_status in {"failed", "canceled"}:
            await refund_balance(bot, db, order_id, None, "Pesanan gagal di provider")
        if new_status == "completed":
            try:
                await receipts.issue(bot, db, "smm", order_id)
            except Exception:  # noqa: BLE001 - struk tidak boleh menghentikan bot
                logger.exception("Gagal membuat struk %s", order["invoice"])

    return True, f"Status provider: {order_label(new_status)}" + (f" ({note})" if note else "")


# ------------------------------------------------------------------ refund
async def paid_with_balance(db: Database, order_id: int) -> bool:
    """True bila pesanan ini pernah dibayar memakai saldo."""

    row = await db.fetchone("SELECT invoice FROM orders WHERE id = ?", (int(order_id),))
    if row is None:
        return False
    count = int(
        await db.scalar(
            "SELECT COUNT(*) FROM balance_logs WHERE amount < 0 "
            "AND (ref = ? OR (ref IS NULL AND note = ?))",
            (f"order:{int(order_id)}", f"Bayar invoice {row['invoice']}"),
            default=0,
        )
        or 0
    )
    return count > 0


async def refund_balance(
    bot: Bot,
    db: Database,
    order_id: int,
    admin_id: "int | None" = None,
    reason: str = "",
) -> "tuple[bool, str]":
    """Kembalikan saldo pesanan yang dibayar dengan saldo (tepat sekali).

    Kunci idempoten ``refund:order:<id>`` membuat pengembalian tidak pernah
    tercatat dua kali, termasuk saat dibatalkan admin dan job status bersamaan.
    Pesanan yang sudah selesai tidak pernah dikembalikan otomatis.
    """

    from services import wallet

    row = await db.fetchone("SELECT * FROM orders WHERE id = ?", (int(order_id),))
    if row is None:
        return False, "Pesanan tidak ditemukan."
    order = dict(row)
    if str(order["order_status"]) == "completed":
        return False, "Pesanan sudah selesai; saldo tidak dikembalikan otomatis."
    telegram_id = int(order["user_telegram_id"])
    charged = int(
        await db.scalar(
            "SELECT COALESCE(SUM(-amount), 0) FROM balance_logs "
            "WHERE telegram_id = ? AND kind = 'order' AND amount < 0 "
            "AND (ref = ? OR (ref IS NULL AND note = ?))",
            (
                telegram_id,
                f"order:{int(order_id)}",
                f"Bayar invoice {order['invoice']}",
            ),
            default=0,
        )
        or 0
    )
    if charged <= 0:
        return False, "Pesanan ini tidak dibayar dengan saldo."

    note = f"Pengembalian saldo pesanan {order['invoice']}"
    if reason:
        note += f" ({reason})"
    try:
        balance = await wallet.add(
            db,
            telegram_id,
            charged,
            note=note,
            admin_id=admin_id,
            ref=f"refund:order:{int(order_id)}",
            kind="refund",
        )
    except ValueError:
        return False, "Saldo pesanan ini sudah dikembalikan sebelumnya."

    await db.audit(admin_id or 0, "balance_refund", f"{order['invoice']} {charged}")
    if bot is not None:
        await notify.notify_user(
            bot,
            telegram_id,
            "💸 <b>Saldo Dikembalikan</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Nominal: <b>{format_rupiah(charged)}</b>\n"
            f"Saldo sekarang: <b>{format_rupiah(balance)}</b>"
            + (f"\nAlasan: {esc(reason)}" if reason else ""),
        )
        await channel.notify(
            bot,
            db,
            "payments",
            "💸 <b>Pengembalian Saldo</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Nominal: <b>{format_rupiah(charged)}</b>",
            event_key=f"chan:refund:{int(order_id)}",
        )
    return True, f"Saldo {format_rupiah(charged)} dikembalikan."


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
    if str(order["payment_status"]) == "paid":
        await refund_balance(bot, db, order_id, admin_id, "Pesanan dibatalkan")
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
    if status == "failed":
        await userbot_service.notify_owner(db, "failed", order, "Status diubah admin")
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
    if status in {"canceled", "failed"} and str(order["payment_status"]) == "paid":
        await refund_balance(
            bot, db, order_id, admin_id, f"Status diubah ke {order_label(status)}"
        )
    return True, f"Status diubah menjadi {order_label(status)}."


# ------------------------------------------------------------------- expiry
async def expire_overdue_invoices(bot: Bot, db: Database) -> int:
    rows = await db.fetchall(
        "SELECT id, invoice, user_telegram_id FROM orders "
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
