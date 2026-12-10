"""Pemrosesan webhook Atlantic: prabayar, pascabayar, deposit, transfer.

Setiap jenis webhook punya event dan struktur payload sendiri, jadi parsing
dipisah per jenis. Signature sudah divalidasi pemanggil (``webhook.py``) dengan
``md5(username)``; modul ini tidak pernah mempercayai payload tanpa itu.

Aturan penting:

* ``processing`` tidak pernah dianggap lunas.
* Status final tidak bisa dimundurkan oleh webhook yang datang terlambat.
* Deposit ``success`` tetap dikonfirmasi lewat ``POST /deposit/status`` sebelum
  pesanan dilunasi, karena API adalah sumber kebenaran status pembayaran.
* Event yang sama (jenis + event + ID + status) hanya dicatat sekali lewat
  ``fingerprint`` unik. Event status berikutnya tetap diterima.
* Notifikasi memakai klaim idempoten agar tidak terkirim dua kali.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping

from database import Database
from services import atlantic
from utils.helpers import esc, format_rupiah, utc_iso

logger = logging.getLogger(__name__)

# Event resmi per jenis webhook.
EVENTS = {
    "prabayar": ("transaksi",),
    "pascabayar": ("transaksi.pascabayar",),
    "deposit": ("deposit", "deposit.fast"),
    "transfer": ("transfer",),
}
KIND_LABELS = {
    "prabayar": "Prabayar",
    "pascabayar": "Pascabayar",
    "deposit": "Deposit",
    "transfer": "Transfer",
}
# Kode hasil pemrosesan pada kolom ``processed``.
PROCESSED_PENDING = 0
PROCESSED_OK = 1
PROCESSED_DUPLICATE = 2
PROCESSED_UNMATCHED = 3
PROCESSED_ERROR = 4
PROCESSED_LABELS = {
    0: "Menunggu",
    1: "Berhasil",
    2: "Duplikat",
    3: "Tidak cocok",
    4: "Gagal",
}
FINAL_STATUSES = {"success", "failed", "expired", "cancel", "cancelled", "canceled"}
KNOWN_STATUSES = {"pending", "processing", "success", "failed", "expired", "cancel", "cancelled", "canceled"}


class WebhookError(Exception):
    """Payload webhook tidak valid; pesan aman ditampilkan ke admin."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def parse_payload(kind: str, payload: Mapping[str, Any]) -> "dict[str, Any]":
    """Validasi event & field wajib sesuai jenis webhook."""

    if kind not in EVENTS:
        raise WebhookError("kind_invalid", "Jenis webhook tidak dikenal.")
    if not isinstance(payload, Mapping):
        raise WebhookError("payload_invalid", "Payload bukan objek JSON.")
    event = str(payload.get("event") or "").strip()
    if event not in EVENTS[kind]:
        raise WebhookError(
            "event_invalid",
            f"Event '{event or '-'}' tidak dikenal untuk webhook "
            f"{KIND_LABELS[kind]}.",
        )
    data = payload.get("data")
    if not isinstance(data, Mapping):
        raise WebhookError("payload_invalid", "Field data wajib berupa objek.")
    atlantic_id = str(data.get("id") or "").strip()
    reff_id = str(data.get("reff_id") or "").strip()
    if not atlantic_id or not reff_id:
        raise WebhookError("payload_invalid", "Field id dan reff_id wajib diisi.")
    status = str(data.get("status") or payload.get("status") or "").strip().lower()
    if not status:
        raise WebhookError("payload_invalid", "Field status wajib diisi.")
    if status not in KNOWN_STATUSES:
        # Status baru dari Atlantic tetap dicatat, tetapi tidak pernah dianggap
        # success. Pemrosesan memperlakukannya seperti processing.
        logger.info("Status webhook Atlantic belum dikenal: %s", status)
    return {
        "kind": kind,
        "event": event,
        "atlantic_id": atlantic_id,
        "reff_id": reff_id,
        "status": status,
        "data": dict(data),
        "fingerprint": f"{kind}:{event}:{atlantic_id}:{status}",
    }


def next_status(current: object, incoming: object) -> str:
    """Status baru yang tidak memundurkan transaksi yang sudah final."""

    now = str(incoming or "").strip().lower()
    old = str(current or "pending").strip().lower()
    if old in FINAL_STATUSES:
        # Success tidak boleh ditimpa failed/expired, dan status final pertama
        # dipertahankan agar webhook terlambat tidak mengubah hasil akhir.
        return old
    return now or old


def _amount(value: object) -> int:
    digits = "".join(ch for ch in str(value if value is not None else "") if ch.isdigit())
    return int(digits) if digits else 0


async def _mark(db: Database, log_id: int, processed: int, error: "str | None" = None) -> None:
    await db.execute(
        "UPDATE atlantic_webhooks SET processed = ?, error = ?, processed_at = ? "
        "WHERE id = ?",
        (processed, (error or "")[:500] or None, utc_iso(), int(log_id)),
    )


async def record(
    db: Database,
    parsed: "dict[str, Any] | None",
    raw: str,
    signature_ok: bool,
    error: "str | None" = None,
) -> "tuple[int, bool]":
    """Simpan event webhook; kembalikan ``(log_id, duplikat)``."""

    fingerprint = (
        parsed["fingerprint"] if parsed is not None else f"invalid:{utc_iso()}:{raw[:40]}"
    )
    inserted = (
        await db.execute(
            "INSERT OR IGNORE INTO atlantic_webhooks("
            "kind, event, fingerprint, atlantic_id, reff_id, status, signature_ok, "
            "processed, error, payload, created_at"
            ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                parsed["kind"] if parsed else "",
                parsed["event"] if parsed else "",
                fingerprint,
                parsed["atlantic_id"] if parsed else None,
                parsed["reff_id"] if parsed else None,
                parsed["status"] if parsed else None,
                1 if signature_ok else 0,
                PROCESSED_ERROR if (error or not signature_ok) else PROCESSED_PENDING,
                (error or "")[:500] or None,
                raw[:4000],
                utc_iso(),
            ),
        )
        == 1
    )
    row = await db.fetchone(
        "SELECT * FROM atlantic_webhooks WHERE fingerprint = ?", (fingerprint,)
    )
    if row is None:  # pragma: no cover - proteksi tambahan
        raise WebhookError("database_error", "Log webhook gagal disimpan.")
    return int(row["id"]), not inserted


async def _notify_customer(bot, db: Database, chat_id: int, key: str, text: str) -> None:
    """Kirim satu notifikasi; klaim idempoten mencegah pesan ganda."""

    if bot is None or not chat_id:
        return
    if not await db.claim_event(key):
        return
    try:
        await bot.send_message(int(chat_id), text, parse_mode="HTML")
    except Exception:  # noqa: BLE001 - notifikasi gagal bukan alasan rollback
        await db.release_event(key)
        logger.exception("Notifikasi webhook Atlantic gagal dikirim.")


# ------------------------------------------------------------------ deposit
async def _process_deposit(
    db: Database, bot, settings: Mapping[str, Any], parsed: "dict[str, Any]"
) -> "tuple[int, str]":
    row = await db.fetchone(
        "SELECT * FROM atlantic_orders WHERE atlantic_id = ? OR reff_id = ? "
        "OR (reff_id IS NULL AND reference = ?) ORDER BY id DESC LIMIT 1",
        (parsed["atlantic_id"], parsed["reff_id"], parsed["reff_id"]),
    )
    if row is None:
        return PROCESSED_UNMATCHED, "Transaksi deposit tidak ditemukan di database."
    status = parsed["status"]
    if status == "processing" or status not in KNOWN_STATUSES:
        if str(row["status"]) == "pending" and (
            str(row.get("gateway_status") or "") != "processing"
        ):
            await db.execute(
                "UPDATE atlantic_orders SET gateway_status = 'processing', "
                "updated_at = ? WHERE id = ? AND status = 'pending'",
                (utc_iso(), int(row["id"])),
            )
            await atlantic.audit_status(db, row, "processing")
        return PROCESSED_OK, "Deposit masih diproses; saldo/pesanan belum diubah."
    if status == "success":
        # Konfirmasi ulang lewat API: webhook saja tidak cukup untuk melunasi.
        try:
            remote = await atlantic.fetch_order(settings, parsed["atlantic_id"])
        except atlantic.AtlanticError as exc:
            return PROCESSED_ERROR, f"Gagal konfirmasi status ke API: {exc.message}"
        remote_status = str(remote.get("status") or "").lower()
        if remote_status not in ("success", "paid"):
            await db.execute(
                "UPDATE atlantic_orders SET gateway_status = ?, updated_at = ? "
                "WHERE id = ? AND status = 'pending'",
                (remote_status or "pending", utc_iso(), int(row["id"])),
            )
            return PROCESSED_OK, (
                "Webhook success belum dikonfirmasi API; menunggu pengecekan berkala."
            )
        if bot is None:
            return PROCESSED_ERROR, (
                "Bot tidak aktif; pembayaran belum bisa diteruskan otomatis."
            )
        await atlantic.settle_paid(bot, db, row, remote)
        return PROCESSED_OK, "Deposit lunas dan pesanan diteruskan."
    # failed / expired / cancel: tutup transaksi bila belum lunas.
    new_status = next_status(row["status"], status)
    await db.execute(
        "UPDATE atlantic_orders SET gateway_status = ?, updated_at = ? WHERE id = ?",
        (status, utc_iso(), int(row["id"])),
    )
    if str(row["status"]) == "pending" and new_status in FINAL_STATUSES:
        await db.execute(
            "UPDATE atlantic_orders SET status = ? WHERE id = ? AND status = 'pending'",
            ("expired" if new_status in ("expired",) else "failed", int(row["id"])),
        )
        await atlantic.audit_status(db, row, status)
    table = "nokos_orders" if str(row["order_kind"]) == "nokos" else "orders"
    order = await db.fetchone(
        f"SELECT invoice, user_telegram_id FROM {table} WHERE id = ?",
        (int(row["order_id"]),),
    )
    if order is not None:
        await _notify_customer(
            bot,
            db,
            int(order["user_telegram_id"]),
            f"atl-wh:deposit:{parsed['atlantic_id']}:{status}",
            "❌ <b>Pembayaran tidak berhasil</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Status: {esc(atlantic.status_label(status))}\n\n"
            "Silakan buat pembayaran baru atau hubungi admin.",
        )
    return PROCESSED_OK, f"Deposit ditandai {status}."


# ------------------------------------------------------- prabayar/pascabayar
async def _process_prepaid(
    db: Database,
    bot,
    kind: str,
    parsed: "dict[str, Any]",
) -> "tuple[int, str]":
    data = parsed["data"]
    # Hanya pesanan yang benar-benar dikirim ke Atlantic (ID Atlantic tersimpan
    # di provider_order_id) yang boleh diubah. Mencocokkan invoice saja tidak
    # cukup karena invoice juga dipakai pesanan dari penyedia SMM lain.
    row = await db.fetchone(
        "SELECT * FROM orders WHERE provider_order_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (parsed["atlantic_id"],),
    )
    if row is None:
        return (
            PROCESSED_UNMATCHED,
            "Tidak ada pesanan dengan ID Atlantic itu; data tidak diubah.",
        )
    if str(row["invoice"]) != parsed["reff_id"]:
        return (
            PROCESSED_UNMATCHED,
            "reff_id tidak cocok dengan pesanan ber-ID Atlantic itu.",
        )
    if str(row["payment_status"]) != "paid":
        return PROCESSED_UNMATCHED, "Pesanan belum lunas; status tidak diubah."
    target = str(data.get("target") or "").strip()
    if target and str(row["target"]).strip() and target != str(row["target"]).strip():
        return PROCESSED_UNMATCHED, "Target pada webhook tidak sama dengan pesanan."
    price = _amount(data.get("price"))
    if price and int(row["total_price"]) != price:
        # Harga webhook bisa harga modal; jangan ubah status bila tidak sama.
        logger.warning(
            "Harga webhook %s (%s) beda dengan pesanan %s (%s).",
            kind,
            price,
            row["invoice"],
            row["total_price"],
        )
    status = parsed["status"]
    sn = str(data.get("sn") or "").strip()
    current = str(row["order_status"])
    new_order_status = current
    if status == "success":
        new_order_status = "completed"
    elif status == "processing":
        if current not in ("completed", "partial", "canceled", "failed"):
            new_order_status = "processing"
    elif status in ("failed", "expired", "cancel"):
        if current not in ("completed", "partial"):
            new_order_status = "failed"
    if new_order_status != current or (sn and sn != str(row.get("provider_sn") or "")):
        await db.execute(
            "UPDATE orders SET order_status = ?, provider_sn = COALESCE(?, provider_sn), "
            "updated_at = ? WHERE id = ?",
            (new_order_status, sn or None, utc_iso(), int(row["id"])),
        )
    if status == "success":
        await _notify_customer(
            bot,
            db,
            int(row["user_telegram_id"]),
            f"atl-wh:{kind}:{parsed['atlantic_id']}:success",
            "✅ <b>Pesanan Selesai</b>\n\n"
            f"Invoice: <code>{esc(row['invoice'])}</code>\n"
            f"Layanan: {esc(data.get('layanan') or row['service_name'])}\n"
            f"Tujuan: {esc(target or row['target'])}\n"
            + (f"SN: <code>{esc(sn)}</code>\n" if sn else "")
            + "\nTerima kasih sudah memesan.",
        )
    elif status in ("failed", "expired", "cancel"):
        await _notify_customer(
            bot,
            db,
            int(row["user_telegram_id"]),
            f"atl-wh:{kind}:{parsed['atlantic_id']}:{status}",
            "❌ <b>Pesanan Gagal</b>\n\n"
            f"Invoice: <code>{esc(row['invoice'])}</code>\n"
            f"Status: {esc(status)}\n\n"
            "Silakan hubungi admin untuk bantuan.",
        )
    return PROCESSED_OK, f"Pesanan diperbarui: {new_order_status}."


# ----------------------------------------------------------------- transfer
async def _process_transfer(
    db: Database, bot, parsed: "dict[str, Any]"
) -> "tuple[int, str]":
    data = parsed["data"]
    row = await db.fetchone(
        "SELECT * FROM atlantic_transfers WHERE atlantic_id = ? OR ref_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (parsed["atlantic_id"], parsed["reff_id"]),
    )
    if row is None:
        return PROCESSED_UNMATCHED, "Data transfer tidak ditemukan."
    status = next_status(row["status"], parsed["status"])
    await db.execute(
        "UPDATE atlantic_transfers SET status = ?, fee = COALESCE(?, fee), "
        "total = COALESCE(?, total), account_holder = COALESCE(?, account_holder), "
        "updated_at = ? WHERE id = ?",
        (
            status,
            _amount(data.get("fee")) or None,
            _amount(data.get("total")) or None,
            str(data.get("nama") or "").strip() or None,
            utc_iso(),
            int(row["id"]),
        ),
    )
    if status in FINAL_STATUSES and bot is not None:
        from services import notify

        if await db.claim_event(
            f"atl-wh:transfer:{parsed['atlantic_id']}:{status}"
        ):
            await notify.notify_admins(
                bot,
                "💸 <b>Status Transfer Atlantic</b>\n\n"
                f"Ref: <code>{esc(row['ref_id'])}</code>\n"
                f"Penerima: {esc(row['account_holder'] or '-')}\n"
                f"Nominal: {format_rupiah(row['amount'])}\n"
                f"Status: <b>{esc(status)}</b>",
            )
    return PROCESSED_OK, f"Transfer diperbarui: {status}."


async def process(
    db: Database,
    bot,
    kind: str,
    parsed: "dict[str, Any]",
) -> "tuple[int, str]":
    """Jalankan pemrosesan sesuai jenis webhook."""

    settings = await db.get_settings()
    if kind == "deposit":
        return await _process_deposit(db, bot, settings, parsed)
    if kind in ("prabayar", "pascabayar"):
        return await _process_prepaid(db, bot, kind, parsed)
    if kind == "transfer":
        return await _process_transfer(db, bot, parsed)
    return PROCESSED_UNMATCHED, "Jenis webhook tidak dikenal."


async def ingest(
    db: Database,
    bot,
    kind: str,
    payload: object,
    raw: str,
    signature_ok: bool,
) -> "tuple[int, int, str]":
    """Catat lalu proses satu webhook.

    Kembalian: ``(http_status, log_id, pesan)``.
    """

    if not signature_ok:
        log_id, _ = await record(
            db,
            None,
            raw,
            False,
            error="Signature tidak valid; payload tidak diproses.",
        )
        return 403, log_id, "Signature tidak valid."
    try:
        parsed = parse_payload(kind, payload if isinstance(payload, Mapping) else {})
    except WebhookError as exc:
        log_id, _ = await record(db, None, raw, True, error=exc.message)
        return 400, log_id, exc.message

    log_id, duplicate = await record(db, parsed, raw, True)
    log = await db.fetchone("SELECT * FROM atlantic_webhooks WHERE id = ?", (log_id,))
    if log is None:  # pragma: no cover
        return 500, log_id, "Log webhook hilang."
    if duplicate and int(log["processed"]) in (PROCESSED_OK, PROCESSED_DUPLICATE):
        await _mark(db, log_id, PROCESSED_DUPLICATE)
        return 200, log_id, "Webhook sudah diproses."

    try:
        processed, message = await process(db, bot, kind, parsed)
    except atlantic.AtlanticError as exc:
        await _mark(db, log_id, PROCESSED_ERROR, exc.message)
        return 500, log_id, exc.message
    except Exception as exc:  # noqa: BLE001 - simpan alasan, jangan mengaku sukses
        logger.exception("Pemrosesan webhook Atlantic gagal.")
        await _mark(db, log_id, PROCESSED_ERROR, str(exc))
        return 500, log_id, "Gagal memproses webhook."

    await _mark(db, log_id, processed, None if processed == PROCESSED_OK else message)
    if processed == PROCESSED_UNMATCHED:
        # Prabayar/pascabayar yang tidak cocok tidak akan pernah cocok bila
        # diulang, jadi balas 200 agar Atlantic berhenti mengirim ulang.
        if kind in ("prabayar", "pascabayar"):
            return 200, log_id, message
        return 404, log_id, message
    if processed == PROCESSED_ERROR:
        return 500, log_id, message
    return 200, log_id, message


async def retry(db: Database, bot, log_id: int) -> "tuple[int, str]":
    """Proses ulang log yang belum berhasil; aman dari pemrosesan ganda."""

    log = await db.fetchone("SELECT * FROM atlantic_webhooks WHERE id = ?", (log_id,))
    if log is None:
        return PROCESSED_ERROR, "Log webhook tidak ditemukan."
    if not int(log["signature_ok"]):
        return PROCESSED_ERROR, "Webhook dengan signature salah tidak boleh diproses."
    if int(log["processed"]) == PROCESSED_OK:
        return PROCESSED_OK, "Webhook ini sudah berhasil diproses."
    try:
        import json

        payload = json.loads(str(log["payload"] or "{}"))
    except ValueError:
        return PROCESSED_ERROR, "Payload tersimpan rusak."
    parsed = parse_payload(str(log["kind"]), payload)
    processed, message = await process(db, bot, str(log["kind"]), parsed)
    await _mark(db, log_id, processed, None if processed == PROCESSED_OK else message)
    return processed, message
