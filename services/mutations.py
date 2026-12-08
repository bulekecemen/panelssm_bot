"""Transfer bank pribadi: kode unik nominal + pencocokan mutasi rekening.

Alur inti:

1. Setiap order yang menunggu pembayaran mendapat kode unik (100-999) yang
   hanya dipakai satu order aktif, sehingga nominal ``total + kode`` unik.
2. Mutasi rekening datang dari salah satu sumber (CSV yang diunggah admin,
   webhook aggregator, atau SMS yang diteruskan ke bot).
3. ``match_mutation`` hanya melunasi order bila nominalnya **persis** sama,
   waktunya di dalam jendela pembayaran, dan mutasi belum pernah dipakai.
4. Mutasi yang tidak cocok tetap disimpan sebagai ``unmatched`` supaya admin
   bisa mencocokkan manual lewat ``/cocokkan``.

Screenshot bukti transfer hanya pelengkap; status lunas selalu berasal dari
data mutasi.
"""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import random
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

from config import (
    BANK_ACCOUNT_HOLDER,
    BANK_ACCOUNT_NUMBER,
    BANK_NAME,
    MUTATION_PROVIDER,
    PAYMENT_EXPIRE_MINUTES,
    UNIQUE_CODE_MAX,
    UNIQUE_CODE_MIN,
)
from utils.helpers import LOCAL_TZ, esc, fmt_dt, format_rupiah, now_utc, parse_dt, utc_iso

logger = logging.getLogger(__name__)

SOURCES = ("csv_import", "webhook_aggregator", "sms_forwarder")
# Transfer yang dikirim tepat sebelum batas waktu masih boleh masuk.
LATE_TOLERANCE = timedelta(minutes=5)
ACTIVE_PAYMENT_STATUSES = ("pending_payment", "awaiting_verification")
MUTATION_STATUSES = ("terpakai", "unmatched", "manual_review", "ditolak")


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
        "provider": str(settings.get("mutation_provider") or MUTATION_PROVIDER).strip().lower(),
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


def _rp(value: Any) -> str:
    """Format nominal ringkas: Rp30.147."""

    return format_rupiah(value).replace("Rp ", "Rp")


def bank_label(settings: Mapping[str, Any]) -> str:
    return f"Transfer Bank — {bank_config(settings)['bank_name']}"


def payment_label_for_order(
    order: Mapping[str, Any], settings: Mapping[str, Any]
) -> str:
    """Label metode yang muncul di notifikasi dan struk."""

    if str(order.get("payment_method") or "") == "qris":
        amount = order.get("pay_amount") or order.get("total_price")
        return f"QRIS Dinamis — {_rp(amount)}"
    return bank_label(settings)


def payment_card_text(
    order: Mapping[str, Any], settings: Mapping[str, Any], *, kind: str = "smm"
) -> str:
    """Kartu pembayaran: rekening + total + kode unik + nominal persis."""

    cfg = bank_config(settings)
    pay_amount = int(order.get("pay_amount") or order.get("total_price") or 0)
    code = order.get("unique_code")
    title = "🛒 <b>Pembayaran Nokos</b>" if kind == "nokos" else "💳 <b>Pembayaran Invoice</b>"
    lines = [
        title,
        "",
        f"Invoice: <code>{esc(order['invoice'])}</code>",
    ]
    if kind == "nokos":
        lines.append(f"Produk: {esc(order.get('product_text') or '-')} — {esc(order.get('country_text') or '-')}")
    else:
        lines.append(f"Layanan: {esc(order.get('service_name') or '-')}")
    lines.extend(
        [
            f"Total Belanja: {_rp(order.get('total_price'))}",
            f"Kode Unik: <b>+{int(code) if code else 0}</b>",
            f"<b>Nominal Transfer: {_rp(pay_amount)}</b>",
            "",
            "🏦 <b>Transfer ke rekening</b>",
            f"Bank: <b>{esc(cfg['bank_name'])}</b>",
            f"No. Rekening: <code>{esc(cfg['account_number'] or 'BELUM DIATUR')}</code>",
            f"Atas Nama: <b>{esc(cfg['account_holder'] or 'BELUM DIATUR')}</b>",
            "",
            f"Batas Bayar: {fmt_dt(order.get('payment_deadline'))}",
            "",
            "Transfer <b>persis</b> sesuai nominal termasuk 3 digit terakhir. "
            "Jangan dibulatkan. Biaya transfer/admin bank ditanggung pembeli "
            "agar nominal yang masuk tetap sama.",
            "",
            "Setelah transfer, tekan <b>Saya sudah transfer</b>. Bot mencocokkan "
            "mutasi rekening secara otomatis; nominal yang tidak cocok tidak "
            "akan diproses.",
        ]
    )
    return "\n".join(lines)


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


# ---------------------------------------------------------------- nominal & waktu
_AMOUNT_RE = re.compile(r"(?:rp|idr)?\s*([\d][\d.,]*)\s*(?:,-|rb|ribu)?", re.IGNORECASE)


def parse_amount(raw: Any) -> "int | None":
    """Baca nominal rupiah penuh: 'Rp30.147', '30.147,00', '30147', 30147."""

    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float):
        return int(round(raw))
    text = str(raw).strip()
    if not text:
        return None
    negative = text.startswith("-") or text.strip().startswith("(")
    match = _AMOUNT_RE.search(text.replace("IDR", "").replace("Rp", ""))
    if not match:
        return None
    digits = match.group(1).strip()
    if not digits:
        return None
    if "," in digits:
        whole, _, fraction = digits.rpartition(",")
        if len(fraction) in (1, 2) and digits.count(",") == 1:
            try:
                value = int(round(float(whole.replace(".", "") + "." + fraction)))
            except (TypeError, ValueError):
                return None
            return -value if negative else value
        digits = digits.replace(",", "")
    digits = digits.replace(".", "")
    try:
        value = int(float(digits))
    except (TypeError, ValueError):
        return None
    return -value if negative else value


_DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%d-%m-%Y",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d",
    "%d %b %Y %H:%M:%S",
    "%d %b %Y %H:%M",
)


def parse_mutation_datetime(raw: Any) -> "datetime | None":
    """Tanggal mutasi (jam lokal bank) -> datetime UTC."""

    if raw is None:
        return None
    if isinstance(raw, datetime):
        dt = raw
    elif isinstance(raw, (int, float)) and not isinstance(raw, bool):
        value = float(raw)
        if value > 1e11:  # milidetik
            value /= 1000
        dt = datetime.fromtimestamp(value, tz=timezone.utc)
    else:
        text = " ".join(str(raw).strip().split())
        if not text:
            return None
        dt = None
        for pattern in _DATE_FORMATS:
            try:
                dt = datetime.strptime(text, pattern)
                break
            except ValueError:
                continue
        if dt is None:
            try:
                dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=LOCAL_TZ)
    return dt.astimezone(timezone.utc)


# ------------------------------------------------------------------- parser CSV
def _csv_delimiter(text: str) -> str:
    sample = text[:2000]
    counts = {";": sample.count(";"), ",": sample.count(","), "\t": sample.count("\t")}
    return max(counts, key=counts.get) if max(counts.values()) else ","


def _column(header: "list[str]", *names: str) -> "int | None":
    for index, value in enumerate(header):
        normalized = re.sub(r"[^a-z0-9 ]", "", value.strip().lower())
        for name in names:
            if normalized == name or normalized.startswith(name):
                return index
    return None


def parse_mutation_csv(text: str, source: str = "csv_import") -> "list[dict[str, Any]]":
    """Parse export mutasi (CSV/TSV) dari mobile banking.

    Mendukung file ber-header umum (Tanggal/Date, Nominal/Kredit/Amount,
    Keterangan/Description) maupun file tanpa header dengan urutan
    tanggal, nominal, keterangan.
    """

    content = str(text or "").replace("\ufeff", "").strip()
    if not content:
        return []
    delimiter = _csv_delimiter(content)
    rows = [row for row in csv.reader(io.StringIO(content), delimiter=delimiter) if row]
    if not rows:
        return []

    header = [cell.strip().lower() for cell in rows[0]]
    date_idx = _column(header, "tanggal", "date", "waktu", "transaction date")
    amount_idx = _column(header, "nominal", "amount", "kredit", "credit", "jumlah", "mutasi")
    note_idx = _column(header, "keterangan", "description", "note", "berita", "remark", "uraian")
    dest_idx = _column(header, "rekening tujuan", "destination", "to", "account")
    body = rows[1:] if date_idx is not None and amount_idx is not None else rows
    if date_idx is None or amount_idx is None:
        date_idx, amount_idx, note_idx = 0, 1, 2
    if note_idx is None:
        note_idx = -1

    results: "list[dict[str, Any]]" = []
    for row in body:
        if len(row) <= amount_idx or len(row) <= date_idx:
            continue
        mutated_at = parse_mutation_datetime(row[date_idx])
        amount = parse_amount(row[amount_idx])
        if mutated_at is None or amount is None or amount <= 0:
            continue
        note = row[note_idx].strip()[:400] if 0 <= note_idx < len(row) else ""
        destination = (
            row[dest_idx].strip()[:60]
            if dest_idx is not None and 0 <= dest_idx < len(row)
            else ""
        )
        results.append(
            {
                "source": source,
                "mutated_at": utc_iso(mutated_at),
                "amount": int(amount),
                "destination": destination,
                "note": note,
                "raw_payload": delimiter.join(row)[:2000],
            }
        )
    return results


# ------------------------------------------------------------------- parser SMS
_SMS_IN_RE = re.compile(r"(masuk|kredit|credit|diterima|received|transfer)", re.IGNORECASE)


def parse_mutation_sms(text: str, source: str = "sms_forwarder") -> "list[dict[str, Any]]":
    """Parse SMS notifikasi debit/masuk bank yang diteruskan ke bot."""

    content = " ".join(str(text or "").split())
    if not content or not _SMS_IN_RE.search(content):
        return []
    amounts = [parse_amount(match) for match in re.findall(r"(?:Rp|IDR)\s*[\d][\d.,]*", content, re.IGNORECASE)]
    amounts = [amount for amount in amounts if amount and amount > 0]
    if not amounts:
        return []
    amount = max(amounts)
    date_match = re.search(r"(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}(?:\s+\d{1,2}:\d{2}(?::\d{2})?)?)", content)
    mutated_at = parse_mutation_datetime(date_match.group(1)) if date_match else now_utc()
    return [
        {
            "source": source,
            "mutated_at": utc_iso(mutated_at or now_utc()),
            "amount": int(amount),
            "note": content[:400],
            "raw_payload": content[:2000],
        }
    ]


# ----------------------------------------------------------------- parser webhook
def _flatten_webhook(payload: Any) -> "list[Mapping[str, Any]]":
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, Mapping)]
    if not isinstance(payload, Mapping):
        return []
    for key in ("mutations", "data", "items", "transactions"):
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, Mapping)]
        if isinstance(value, Mapping):
            nested = _flatten_webhook(value)
            if nested:
                return nested
    return [payload]


def parse_mutation_webhook(
    payload: Any, source: str = "webhook_aggregator"
) -> "list[dict[str, Any]]":
    """Parse payload aggregator mutasi (Moota dan sejenisnya)."""

    results: "list[dict[str, Any]]" = []
    for item in _flatten_webhook(payload):
        amount = parse_amount(
            item.get("amount")
            or item.get("nominal")
            or item.get("total")
            or item.get("credit")
            or item.get("value")
        )
        if amount is None or amount <= 0:
            continue
        mutated_at = parse_mutation_datetime(
            item.get("mutated_at")
            or item.get("date")
            or item.get("created_at")
            or item.get("transaction_date")
            or item.get("time")
        )
        note = str(
            item.get("note")
            or item.get("description")
            or item.get("keterangan")
            or item.get("remark")
            or ""
        )[:400]
        destination = str(
            item.get("destination")
            or item.get("account_number")
            or item.get("to")
            or ""
        )[:60]
        results.append(
            {
                "source": source,
                "mutated_at": utc_iso(mutated_at or now_utc()),
                "amount": int(amount),
                "destination": destination,
                "note": note,
                "raw_payload": str(dict(item))[:2000],
            }
        )
    return results


# ------------------------------------------------------------------ penyimpanan
def _dedupe_key(item: Mapping[str, Any]) -> str:
    raw = "|".join(
        [
            str(item.get("source") or ""),
            str(item.get("mutated_at") or ""),
            str(item.get("amount") or ""),
            str(item.get("destination") or ""),
            str(item.get("note") or ""),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:48]


async def _insert_mutation(db, item: Mapping[str, Any]) -> "dict[str, Any] | None":
    key = _dedupe_key(item)
    async with db.transaction() as conn:
        cursor = await conn.execute(
            """
            INSERT INTO mutations(
                source, dedupe_key, mutated_at, amount, destination, note,
                raw_payload, status, created_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, 'unmatched', ?)
            ON CONFLICT(dedupe_key) DO NOTHING
            """,
            (
                str(item.get("source") or "csv_import"),
                key,
                str(item.get("mutated_at") or utc_iso()),
                int(item["amount"]),
                str(item.get("destination") or "")[:60],
                str(item.get("note") or "")[:400],
                str(item.get("raw_payload") or "")[:4000],
                utc_iso(),
            ),
        )
        inserted = cursor.rowcount == 1
        await cursor.close()
    if not inserted:
        return None
    return await db.fetchone("SELECT * FROM mutations WHERE dedupe_key = ?", (key,))


# -------------------------------------------------------------------- pencocokan
def _in_window(order: Mapping[str, Any], mutated_at: datetime) -> bool:
    created = parse_dt(order.get("created_at"))
    deadline = parse_dt(order.get("payment_deadline"))
    if created is None:
        return False
    start = created - timedelta(minutes=1)
    end = (deadline or created) + LATE_TOLERANCE
    return start <= mutated_at <= end


async def _candidates(db, amount: int) -> "list[dict[str, Any]]":
    rows = await db.fetchall(
        "SELECT * FROM orders WHERE pay_amount = ? "
        "AND payment_method IN ('transfer_bank', 'qris') "
        "ORDER BY created_at ASC LIMIT 20",
        (int(amount),),
    )
    for row in rows:
        row["_kind"] = "smm"
    nokos_rows = await db.fetchall(
        "SELECT * FROM nokos_orders WHERE pay_amount = ? "
        "AND payment_method IN ('transfer_bank', 'qris') "
        "ORDER BY created_at ASC LIMIT 20",
        (int(amount),),
    )
    for row in nokos_rows:
        row["_kind"] = "nokos"
    return rows + nokos_rows


async def _set_mutation_status(
    db, mutation_id: int, status: str, *, order_kind: str, order_id: int
) -> bool:
    changed = await db.execute(
        "UPDATE mutations SET status = ?, order_kind = ?, order_id = ?, matched_at = ? "
        "WHERE id = ? AND status <> 'terpakai'",
        (status, order_kind, int(order_id), utc_iso(), int(mutation_id)),
    )
    return changed == 1


async def mark_paid(bot, db, order: Mapping[str, Any], mutation: Mapping[str, Any]) -> bool:
    """Lunasi order dari mutasi yang cocok (idempoten per mutasi)."""

    kind = str(order.get("_kind") or "smm")
    if not await db.claim_event(f"mutation:{int(mutation['id'])}"):
        return False
    from services import nokos as nokos_service
    from services import orders as order_service

    settings = await db.get_settings()
    label = payment_label_for_order(order, settings)
    service = nokos_service if kind == "nokos" else order_service
    ok, message = await service.confirm_online_payment(
        bot, db, int(order["id"]), label, mutation_id=int(mutation["id"])
    )
    if not ok:
        await db.release_event(f"mutation:{int(mutation['id'])}")
        logger.warning(
            "Mutasi %s gagal melunasi order %s (%s): %s",
            mutation["id"],
            order.get("invoice"),
            kind,
            message,
        )
        return False
    await _set_mutation_status(
        db, int(mutation["id"]), "terpakai", order_kind=kind, order_id=int(order["id"])
    )
    return True


async def match_mutation(db, bot, mutation: Mapping[str, Any]) -> str:
    """Cocokkan satu mutasi ke order aktif. Mengembalikan status akhirnya."""

    amount = int(mutation.get("amount") or 0)
    mutated_at = parse_dt(mutation.get("mutated_at")) or now_utc()
    settings = await db.get_settings()
    configured_account = re.sub(r"\D", "", bank_config(settings)["account_number"])
    destination = re.sub(r"\D", "", str(mutation.get("destination") or ""))
    if destination and configured_account and destination != configured_account:
        await _set_mutation_status(
            db, int(mutation["id"]), "ditolak", order_kind="", order_id=0
        )
        await db.audit(
            None,
            "mutation_wrong_account",
            f"mutasi={mutation['id']} tujuan={mask_account(destination)}",
        )
        await _notify_admins(
            bot,
            "⚠️ <b>Mutasi ke Rekening Lain</b>\n\n"
            f"Nominal: {_rp(amount)}\n"
            f"Tujuan: {mask_account(destination)}\n"
            "Bukan rekening toko, jadi tidak dipakai untuk melunasi order.",
        )
        return "ditolak"
    candidates = await _candidates(db, amount)
    active = [
        row
        for row in candidates
        if str(row.get("payment_status")) in ACTIVE_PAYMENT_STATUSES
        and _in_window(row, mutated_at)
    ]
    if active:
        order = active[0]
        if len(active) > 1:
            logger.error(
                "Nominal %s cocok dengan %s order aktif; dipakai yang paling lama.",
                amount,
                len(active),
            )
        if await mark_paid(bot, db, order, mutation):
            return "terpakai"
        await _set_mutation_status(
            db, int(mutation["id"]), "manual_review", order_kind=str(order["_kind"]), order_id=int(order["id"])
        )
        await _notify_admins(
            bot,
            "⚠️ <b>Mutasi Cocok, Order Gagal Dilunasi</b>\n\n"
            f"Invoice: <code>{esc(order.get('invoice'))}</code>\n"
            f"Nominal: {_rp(amount)}\n"
            "Periksa detail order, lalu proses manual bila perlu.",
        )
        return "manual_review"

    # Mutasi yang datang setelah order kedaluwarsa tidak boleh diproses otomatis.
    stale = [
        row
        for row in candidates
        if str(row.get("payment_status")) == "expired" and _in_window(row, mutated_at)
    ]
    if stale:
        order = stale[0]
        now = utc_iso()
        table = "nokos_orders" if order["_kind"] == "nokos" else "orders"
        await db.execute(
            f"UPDATE {table} SET payment_status = 'manual_review', "
            "order_status = 'manual_review', updated_at = ? WHERE id = ? "
            "AND payment_status = 'expired'",
            (now, int(order["id"])),
        )
        await _set_mutation_status(
            db,
            int(mutation["id"]),
            "manual_review",
            order_kind=str(order["_kind"]),
            order_id=int(order["id"]),
        )
        await db.audit(
            None,
            "mutation_after_expiry",
            f"mutasi={mutation['id']} order={order.get('invoice')} amount={amount}",
        )
        await _notify_admins(
            bot,
            "⏰ <b>Pembayaran Setelah Kedaluwarsa</b>\n\n"
            f"Invoice: <code>{esc(order.get('invoice'))}</code>\n"
            f"Nominal: {format_rupiah(amount)}\n\n"
            "Order sudah kedaluwarsa, jadi tidak diproses otomatis. "
            "Putuskan manual: terima pembayaran, minta konfirmasi, atau catat "
            "pengembalian dana.",
        )
        return "manual_review"

    # Pembayaran ganda: order sudah lunas lalu ada mutasi lain dengan nominal sama.
    paid = [
        row
        for row in candidates
        if str(row.get("payment_status")) == "paid"
        and _in_window(row, mutated_at)
        and int(row.get("pay_amount") or 0) == amount
    ]
    if paid:
        order = paid[0]
        table = "nokos_orders" if order["_kind"] == "nokos" else "orders"
        await db.execute(
            f"UPDATE {table} SET duplicate_payment = duplicate_payment + 1, "
            "updated_at = ? WHERE id = ?",
            (utc_iso(), int(order["id"])),
        )
        await _set_mutation_status(
            db, int(mutation["id"]), "terpakai", order_kind=str(order["_kind"]), order_id=int(order["id"])
        )
        await db.audit(
            None,
            "mutation_duplicate",
            f"mutasi={mutation['id']} order={order.get('invoice')} amount={amount}",
        )
        await _notify_admins(
            bot,
            "🔁 <b>Pembayaran Ganda Terdeteksi</b>\n\n"
            f"Invoice: <code>{esc(order.get('invoice'))}</code>\n"
            f"Nominal kedua: {_rp(amount)}\n\n"
            "Layanan hanya diproses sekali. Catat kelebihan ini untuk "
            "pengembalian dana manual.",
        )
        return "duplikat"

    await _set_mutation_status(
        db, int(mutation["id"]), "unmatched", order_kind="", order_id=0
    )
    logger.info(
        "Mutasi %s (%s) tidak cocok dengan order aktif mana pun.",
        mutation["id"],
        format_rupiah(amount),
    )
    await _notify_admins(
        bot,
        "📥 <b>Mutasi Belum Cocok</b>\n\n"
        f"Nominal: {_rp(amount)}\n"
        f"Waktu: {fmt_dt(mutation.get('mutated_at'))}\n"
        f"Catatan: {esc(str(mutation.get('note') or '-')[:120])}\n\n"
        f"Cocokkan manual: <code>/cocokkan {int(mutation['id'])} &lt;id_order&gt;</code>",
    )
    return "unmatched"


async def ingest(db, bot, items: Iterable[Mapping[str, Any]], source: str = "") -> dict[str, int]:
    """Simpan & cocokkan sekumpulan mutasi; aman diulang (dedupe)."""

    summary = {"received": 0, "duplicate": 0, "matched": 0, "unmatched": 0, "manual_review": 0}
    for item in items:
        payload = dict(item)
        if source:
            payload["source"] = source
        summary["received"] += 1
        try:
            row = await _insert_mutation(db, payload)
            if row is None:
                summary["duplicate"] += 1
                continue
            status = await match_mutation(db, bot, row)
            if status == "terpakai":
                summary["matched"] += 1
            elif status == "unmatched":
                summary["unmatched"] += 1
            elif status in ("manual_review", "duplikat"):
                summary["manual_review"] += 1
        except Exception:  # noqa: BLE001 - satu baris gagal, lanjut sisanya
            logger.exception("Gagal memproses mutasi %s", payload)
    return summary


async def ingest_csv(db, bot, text: str) -> dict[str, int]:
    return await ingest(db, bot, parse_mutation_csv(text), "csv_import")


# ---------------------------------------------------------------------- manual
async def manual_match(
    db, bot, mutation_id: int, order_id: int, admin_id: "int | None" = None
) -> "tuple[bool, str]":
    """Admin mencocokkan mutasi ke order secara manual."""

    mutation = await db.fetchone("SELECT * FROM mutations WHERE id = ?", (int(mutation_id),))
    if mutation is None:
        return False, "Mutasi tidak ditemukan."
    if mutation["status"] == "terpakai":
        return False, "Mutasi ini sudah dipakai untuk order lain."
    order = await db.fetchone("SELECT * FROM orders WHERE id = ?", (int(order_id),))
    kind = "smm"
    if order is None:
        order = await db.fetchone(
            "SELECT * FROM nokos_orders WHERE id = ?", (int(order_id),)
        )
        kind = "nokos"
    if order is None:
        return False, "Order tidak ditemukan."

    order = dict(order)
    order["_kind"] = kind
    if str(order.get("payment_status")) in ACTIVE_PAYMENT_STATUSES:
        settings = await db.get_settings()
        from services import nokos as nokos_service
        from services import orders as order_service

        service = nokos_service if kind == "nokos" else order_service
        amount = int(order.get("pay_amount") or 0)
        if int(mutation["amount"]) != amount:
            return (
                False,
                f"Nominal mutasi {_rp(mutation['amount'])} tidak sama dengan "
                f"nominal order {_rp(amount)}. Periksa dulu sebelum memaksa lunas.",
            )
        ok, message = await service.confirm_online_payment(
            bot,
            db,
            int(order["id"]),
            payment_label_for_order(order, settings),
            mutation_id=int(mutation["id"]),
        )
        if not ok:
            return False, message
        await _set_mutation_status(
            db, int(mutation_id), "terpakai", order_kind=kind, order_id=int(order["id"])
        )
        await db.audit(
            admin_id,
            "mutation_manual_match",
            f"mutasi={mutation_id} order={order['invoice']} amount={mutation['amount']}",
        )
        return True, f"Mutasi dicocokkan ke <code>{esc(order['invoice'])}</code>."

    table = "nokos_orders" if kind == "nokos" else "orders"
    await db.execute(
        f"UPDATE {table} SET payment_status = 'manual_review', "
        "order_status = 'manual_review', updated_at = ? WHERE id = ?",
        (utc_iso(), int(order["id"])),
    )
    await _set_mutation_status(
        db, int(mutation_id), "manual_review", order_kind=kind, order_id=int(order["id"])
    )
    await db.audit(
        admin_id,
        "mutation_manual_review",
        f"mutasi={mutation_id} order={order['invoice']}",
    )
    return (
        True,
        f"Order <code>{esc(order['invoice'])}</code> ditandai manual review; "
        "pembayaran tidak diproses otomatis.",
    )


async def pending_mutations(db, limit: int = 10) -> "list[dict[str, Any]]":
    return await db.fetchall(
        "SELECT * FROM mutations WHERE status IN ('unmatched', 'manual_review') "
        "ORDER BY created_at DESC LIMIT ?",
        (int(limit),),
    )


async def count_pending(db) -> int:
    value = await db.scalar(
        "SELECT COUNT(*) FROM mutations WHERE status IN ('unmatched', 'manual_review')",
        default=0,
    )
    return int(value or 0)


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


async def _notify_admins(bot, text: str) -> None:
    try:
        from services import notify as notify_service

        await notify_service.notify_admins(bot, text)
    except Exception:  # noqa: BLE001 - notifikasi bukan alasan menggagalkan matcher
        logger.debug("Gagal mengirim notifikasi mutasi.", exc_info=True)
