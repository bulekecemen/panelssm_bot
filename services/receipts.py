"""Struk pembelian otomatis (gambar PNG) + pengiriman idempoten.

Aturan:
- Struk hanya dibuat untuk pesanan yang pembayarannya sudah ``paid`` dan
  status pesanannya sudah ``completed`` (atau ``partial``).
- Satu transaksi hanya punya satu baris ``receipts`` (UNIQUE order_kind+order_id)
  sehingga nomor struk tidak pernah ganda meski fungsi ini dipanggil berkali-kali.
- Pengiriman ke pembeli dan ke channel diklaim lewat UPDATE bersyarat
  (``pending``/``failed`` -> ``sending``) supaya dua proses tidak mengirim
  gambar yang sama dua kali.
"""

from __future__ import annotations

import asyncio
import logging
from io import BytesIO
from typing import Any, Mapping

import aiosqlite
from telegram.constants import ParseMode
from telegram.error import Forbidden, TelegramError

from config import TIMEZONE
from database import Database
from services import channel, notify as notify_service
from utils.helpers import (
    clip_html_text,
    esc,
    fmt_dt,
    format_price,
    format_rupiah,
    now_utc,
    utc_iso,
)

try:  # Pillow opsional agar bot tetap jalan bila belum terpasang.
    from PIL import Image, ImageDraw, ImageFont

    PILLOW_AVAILABLE = True
except Exception:  # noqa: BLE001 - ImportError / library rusak
    PILLOW_AVAILABLE = False

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 8
STALE_SENDING_MINUTES = 15

PALETTE = {
    "bg": "#F4F1EA",
    "bg_dot": "#E7E0D2",
    "card": "#FFFFFF",
    "ink": "#101828",
    "muted": "#667085",
    "line": "#E4E7EC",
    "green": "#0B3B2E",
    "green_soft": "#E7F6EE",
    "green_text": "#067647",
    "accent": "#12B76A",
    "gold_soft": "#FEF0C7",
    "gold_text": "#B54708",
    "red_soft": "#FEE4E2",
    "red_text": "#B42318",
}


class ReceiptError(RuntimeError):
    """Gagal membuat gambar struk."""


# --------------------------------------------------------------- angka & teks
def receipt_number(kind: str, order_id: int, created_at: Any = None) -> str:
    """Nomor struk unik: RCPT-YYYYMMDD-S0007 / N0007."""

    stamp = (fmt_dt(created_at, "%Y%m%d") if created_at else "") or now_utc().strftime(
        "%Y%m%d"
    )
    prefix = "N" if kind == "nokos" else "S"
    return f"RCPT-{stamp}-{prefix}{int(order_id):04d}"


def _qty(value: Any) -> str:
    try:
        return f"{int(value):,}".replace(",", ".")
    except (TypeError, ValueError):
        return str(value or "-")


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def _wrap(font, text: Any, max_width: int) -> "list[str]":
    value = " ".join(str(text or "-").split())
    words = value.split(" ")
    lines: "list[str]" = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if not current or font.getlength(trial) <= max_width:
            current = trial
        else:
            lines.append(current)
            current = word
    lines.append(current or "-")
    # Kata yang sangat panjang (mis. URL) dipotong paksa.
    result: "list[str]" = []
    for line in lines:
        while font.getlength(line) > max_width and len(line) > 1:
            cut = len(line)
            while cut > 1 and font.getlength(line[:cut]) > max_width:
                cut -= 1
            result.append(line[:cut])
            line = line[cut:]
        result.append(line)
    return result


def _dashed(draw, y: int, x1: int, x2: int, color: str = PALETTE["line"]) -> None:
    dash, gap, x = 12, 10, x1
    while x < x2:
        draw.line([(x, y), (min(x + dash, x2), y)], fill=color, width=2)
        x += dash + gap


# ---------------------------------------------------------------- gambar PNG
def build_receipt_png(data: Mapping[str, Any]) -> bytes:
    """Gambar struk Canva-inspired (minimalis, kartu putih, header hijau)."""

    if not PILLOW_AVAILABLE:
        raise ReceiptError(
            "Pillow belum terpasang. Jalankan: pip install pillow"
        )

    width = 900
    card_x, card_w = 44, 812
    inner_x = card_x + 44
    inner_right = card_x + card_w - 44
    header_h = 148

    label_font = _font(21)
    value_font = _font(24)
    title_font = _font(31)
    chip_font = _font(18)
    value_width = inner_right - inner_x - 210

    rows = list(data["rows"])
    layout: "list[tuple[str, list[str], int]]" = []
    rows_height = 0
    for label, value in rows:
        lines = _wrap(value_font, value, value_width)
        row_height = max(34, len(lines) * 31)
        layout.append((str(label), lines, row_height))
        rows_height += row_height + 12

    card_top = 40
    # Tinggi kartu dihitung persis dari alur gambar di bawah supaya sudut
    # membulat di bagian bawah tidak tertutup latar belakang.
    card_bottom = card_top + header_h + 122 + rows_height + 242 + 40
    total_h = card_bottom + 44
    image = Image.new("RGB", (width, total_h), PALETTE["bg"])
    draw = ImageDraw.Draw(image)

    # Dekorasi lembut di latar belakang.
    draw.ellipse([-120, -160, 260, 220], fill=PALETTE["bg_dot"])
    draw.ellipse([width - 210, total_h - 260, width + 90, total_h + 40], fill=PALETTE["bg_dot"])
    draw.ellipse([width - 150, 90, width - 40, 200], outline=PALETTE["accent"], width=3)

    # Kartu putih dengan bayangan tipis.
    draw.rounded_rectangle(
        [card_x + 4, card_top + 10, card_x + card_w + 4, card_bottom + 6],
        radius=38,
        fill=PALETTE["bg_dot"],
    )
    draw.rounded_rectangle(
        [card_x, card_top, card_x + card_w, card_bottom],
        radius=38,
        fill=PALETTE["card"],
    )

    # Header hijau.
    draw.rounded_rectangle(
        [card_x, card_top, card_x + card_w, card_top + header_h],
        radius=38,
        fill=PALETTE["green"],
    )
    draw.rectangle(
        [card_x, card_top + header_h - 38, card_x + card_w, card_top + header_h],
        fill=PALETTE["green"],
    )

    # Logo huruf P + nama toko.
    draw.rounded_rectangle(
        [inner_x, card_top + 40, inner_x + 68, card_top + 108],
        radius=18,
        fill=PALETTE["accent"],
    )
    draw.text(
        (inner_x + 34, card_top + 72),
        "P",
        font=_font(42),
        fill="#FFFFFF",
        anchor="mm",
    )
    brand_x = inner_x + 88
    draw.text(
        (brand_x, card_top + 48),
        "PENELSSMSTORE",
        font=_font(31),
        fill="#FFFFFF",
        anchor="la",
        stroke_width=1,
        stroke_fill="#FFFFFF",
    )
    draw.text(
        (brand_x, card_top + 88),
        "SMM PANEL  |  STRUK DIGITAL",
        font=_font(17),
        fill="#A7D9C4",
        anchor="la",
    )

    # Judul + chip status.
    y = card_top + header_h + 34
    draw.text(
        (inner_x, y),
        "STRUK PEMBELIAN",
        font=title_font,
        fill=PALETTE["ink"],
        anchor="la",
        stroke_width=1,
        stroke_fill=PALETTE["ink"],
    )
    chip_text = str(data.get("chip") or "SELESAI").upper()
    chip_bg = PALETTE["green_soft"]
    chip_fg = PALETTE["green_text"]
    if data.get("chip_tone") == "gold":
        chip_bg, chip_fg = PALETTE["gold_soft"], PALETTE["gold_text"]
    elif data.get("chip_tone") == "red":
        chip_bg, chip_fg = PALETTE["red_soft"], PALETTE["red_text"]
    chip_w = int(chip_font.getlength(chip_text)) + 44
    draw.rounded_rectangle(
        [inner_right - chip_w, y + 2, inner_right, y + 40],
        radius=19,
        fill=chip_bg,
    )
    draw.text(
        (inner_right - chip_w / 2, y + 21),
        chip_text,
        font=chip_font,
        fill=chip_fg,
        anchor="mm",
    )

    y += 62
    _dashed(draw, y, inner_x, inner_right)
    y += 26

    # Baris informasi.
    for label, lines, row_height in layout:
        draw.text((inner_x, y), label, font=label_font, fill=PALETTE["muted"], anchor="la")
        line_y = y
        for line in lines:
            draw.text(
                (inner_right, line_y),
                line,
                font=value_font,
                fill=PALETTE["ink"],
                anchor="ra",
            )
            line_y += 31
        y += row_height + 12

    # Kotak total.
    y += 8
    box_h = 112
    draw.rounded_rectangle(
        [inner_x, y, inner_right, y + box_h], radius=24, fill=PALETTE["green"]
    )
    draw.text(
        (inner_x + 30, y + 30),
        "TOTAL PEMBAYARAN",
        font=_font(18),
        fill="#B9E3CE",
        anchor="la",
    )
    draw.text(
        (inner_x + 30, y + 56),
        "Pembayaran terverifikasi",
        font=_font(17),
        fill="#8CC7AC",
        anchor="la",
    )
    amount = str(data.get("total") or "-")
    amount_font = _font(40)
    while amount_font.getlength(amount) > (inner_right - inner_x) / 2 - 40:
        size = getattr(amount_font, "size", 40)
        if size <= 20:
            break
        amount_font = _font(size - 4)
    draw.text(
        (inner_right - 30, y + box_h / 2),
        amount,
        font=amount_font,
        fill="#FFFFFF",
        anchor="rm",
        stroke_width=1,
        stroke_fill="#FFFFFF",
    )

    # Catatan + footer.
    y += box_h + 34
    _dashed(draw, y, inner_x, inner_right)
    y += 26
    note = str(data.get("note") or "Pesanan selesai dan pembayaran telah diverifikasi.")
    draw.text((inner_x, y), note, font=_font(21), fill=PALETTE["ink"], anchor="la")
    y += 34
    draw.text(
        (inner_x, y),
        "Terima kasih telah berbelanja di PENELSSMSTORE",
        font=_font(19),
        fill=PALETTE["muted"],
        anchor="la",
    )
    y += 28
    draw.text(
        (inner_x, y),
        "Struk ini dibuat otomatis oleh bot. Simpan sebagai bukti pembelian.",
        font=_font(17),
        fill=PALETTE["muted"],
        anchor="la",
    )

    image = image.crop((0, 0, width, card_bottom + 44))
    draw = ImageDraw.Draw(image)
    draw.text(
        (width / 2, card_bottom + 22),
        "PENELSSMSTORE  |  Struk Pembelian Digital",
        font=_font(17),
        fill=PALETTE["muted"],
        anchor="mm",
    )

    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


# --------------------------------------------------------------- data struk
async def _load_order(
    db: Database, kind: str, order_id: int
) -> "Mapping[str, Any] | None":
    if kind == "nokos":
        return await db.fetchone(
            "SELECT * FROM nokos_orders WHERE id = ?", (int(order_id),)
        )
    return await db.fetchone(
        "SELECT o.*, c.name AS category_name FROM orders o "
        "LEFT JOIN services s ON s.id = o.service_id "
        "LEFT JOIN categories c ON c.id = s.category_id WHERE o.id = ?",
        (int(order_id),),
    )


async def _method_label(db: Database, kind: str, order: Mapping[str, Any]) -> str:
    if kind == "nokos":
        return str(order.get("method_label") or "Transfer Manual")
    row = await db.fetchone(
        "SELECT method_label FROM payments WHERE order_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (int(order["id"]),),
    )
    if row and row.get("method_label"):
        return str(row["method_label"])
    return "Transfer Manual"


async def _buyer_name(db: Database, telegram_id: Any) -> str:
    row = await db.fetchone(
        "SELECT full_name, username FROM users WHERE telegram_id = ?",
        (int(telegram_id),),
    )
    if not row:
        return f"ID {telegram_id}"
    name = str(row.get("full_name") or "").strip()
    username = str(row.get("username") or "").strip()
    if name and username:
        return f"{name} (@{username})"
    return name or (f"@{username}" if username else f"ID {telegram_id}")


def _status_text(kind: str, order: Mapping[str, Any]) -> "tuple[str, str]":
    status = str(order.get("order_status") or "")
    if status == "completed":
        return "SELESAI", "green"
    if status == "partial":
        return "SEBAGIAN SELESAI", "gold"
    return "DIPROSES", "gold"


async def _build_data(
    db: Database,
    kind: str,
    order: Mapping[str, Any],
    receipt_no: str,
) -> "dict[str, Any]":
    buyer = await _buyer_name(db, order.get("user_telegram_id"))
    method = await _method_label(db, kind, order)
    chip, tone = _status_text(kind, order)
    if kind == "nokos":
        service = str(order.get("product_text") or "-")
        category = str(order.get("country_text") or "-")
        target = str(order.get("phone") or order.get("country_text") or "-")
        quantity = "1 nomor"
        unit = format_rupiah(order.get("total_price"))
    else:
        service = str(order.get("service_name") or "-")
        category = str(order.get("category_name") or "-")
        target = str(order.get("target") or "-")
        quantity = _qty(order.get("quantity"))
        unit = f"{format_price(order.get('unit_price'))} / 1.000"
    rows = [
        ("No. Struk", receipt_no),
        ("Nomor Transaksi", str(order.get("invoice") or "-")),
        ("ID Pesanan", f"#{order.get('id')}"),
        ("Nama Pembeli", buyer),
        ("Nama Layanan", service),
        ("Kategori Layanan", category),
        ("Target / Nomor Tujuan", target),
        ("Jumlah Pesanan", quantity),
        ("Harga Satuan", unit),
        ("Metode Pembayaran", method),
        ("Status Pembayaran", "Lunas (Terverifikasi)"),
        ("Status Pesanan", "Selesai" if chip == "SELESAI" else chip.title()),
        (
            "Tanggal & Waktu",
            f"{fmt_dt(order.get('created_at'), '%d/%m/%Y %H:%M')} ({TIMEZONE})",
        ),
    ]
    return {
        "rows": rows,
        "total": format_rupiah(order.get("total_price")),
        "chip": chip,
        "chip_tone": tone,
        "note": (
            "Pembayaran terverifikasi dan pesanan telah diselesaikan."
            if chip == "SELESAI"
            else "Pembayaran terverifikasi; sebagian pesanan sudah diproses."
        ),
        "invoice": str(order.get("invoice") or "-"),
        "receipt_no": receipt_no,
        "buyer": buyer,
        "service": service,
        "date": fmt_dt(order.get("created_at")),
    }


def _buyer_caption(data: Mapping[str, Any]) -> str:
    return (
        "🧾 <b>Struk Pembelian</b>\n\n"
        f"No. Struk: <code>{esc(data['receipt_no'])}</code>\n"
        f"Invoice: <code>{esc(data['invoice'])}</code>\n"
        f"Total: <b>{esc(data['total'])}</b>\n"
        "Status: ✅ Selesai\n\n"
        "Terima kasih telah berbelanja di PENELSSMSTORE."
    )


# --------------------------------------------------------------- pembuatan
async def issue(
    bot,
    db: Database,
    kind: str,
    order_id: int,
    notify: bool = True,
) -> "dict[str, Any] | None":
    """Buat struk sekali (idempoten) lalu kirim ke pembeli & channel.

    ``notify=False`` hanya membuat baris ``receipts`` tanpa mengirim apa pun
    (dipakai untuk membuat struk transaksi lama). Status pengiriman disimpan
    sebagai ``skipped`` supaya job retry tidak mengirimnya menyusul; pembeli
    tetap bisa membukanya lewat menu riwayat.
    """

    order = await _load_order(db, kind, order_id)
    if order is None:
        return None
    if str(order.get("payment_status") or "") != "paid":
        return None
    if str(order.get("order_status") or "") != "completed":
        return None

    row = await db.fetchone(
        "SELECT * FROM receipts WHERE order_kind = ? AND order_id = ?",
        (kind, int(order_id)),
    )
    if row is None:
        receipt_no = receipt_number(kind, int(order_id), order.get("created_at"))
        buyer = await _buyer_name(db, order.get("user_telegram_id"))
        data = {
            "receipt_no": receipt_no,
            "invoice": str(order.get("invoice") or "-"),
            "buyer": buyer,
            "service": str(
                order.get("service_name") or order.get("product_text") or "-"
            ),
            "total": format_rupiah(order.get("total_price")),
            "date": fmt_dt(order.get("created_at")),
            "status": "Selesai",
        }
        settings = await db.get_settings()
        caption = channel.render_caption(settings, data)
        buyer_caption = _buyer_caption(
            {
                "receipt_no": receipt_no,
                "invoice": data["invoice"],
                "total": data["total"],
            }
        )
        now = utc_iso()
        initial_status = "pending" if notify else "skipped"
        initial_error = (
            None if notify else "Dibuat tanpa kirim otomatis (backfill)."
        )
        new_id: "int | None" = None
        try:
            async with db.transaction() as conn:
                cursor = await conn.execute(
                    "INSERT INTO receipts(receipt_no, order_kind, order_id, invoice, "
                    "user_telegram_id, total, caption, buyer_caption, buyer_status, "
                    "channel_status, last_error, created_at, updated_at) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        receipt_no,
                        kind,
                        int(order_id),
                        data["invoice"],
                        int(order.get("user_telegram_id") or 0),
                        int(order.get("total_price") or 0),
                        caption,
                        buyer_caption,
                        initial_status,
                        initial_status,
                        initial_error,
                        now,
                        now,
                    ),
                )
                new_id = int(cursor.lastrowid)
        except aiosqlite.IntegrityError:
            new_id = None
        if new_id is None:
            row = await db.fetchone(
                "SELECT * FROM receipts WHERE order_kind = ? AND order_id = ?",
                (kind, int(order_id)),
            )
        else:
            await db.audit(
                None,
                "receipt_created",
                f"{receipt_no} order={kind}:{order_id}",
            )
            row = await db.fetchone("SELECT * FROM receipts WHERE id = ?", (new_id,))
    if row is None:
        return None
    if notify:
        await deliver(bot, db, int(row["id"]))
    return await db.fetchone("SELECT * FROM receipts WHERE id = ?", (int(row["id"]),))


# ------------------------------------------------- struk transaksi lama
async def missing_orders(
    db: Database, kind: "str | None" = None, limit: int = 100
) -> "list[dict[str, Any]]":
    """Pesanan lunas & selesai yang belum punya baris ``receipts``."""

    kinds = [kind] if kind else ["smm", "nokos"]
    found: "list[dict[str, Any]]" = []
    for current in kinds:
        table = "nokos_orders" if current == "nokos" else "orders"
        rows = await db.fetchall(
            f"SELECT t.id, t.invoice, t.created_at FROM {table} t "
            "WHERE t.payment_status = 'paid' AND t.order_status = 'completed' "
            "AND NOT EXISTS (SELECT 1 FROM receipts r "
            "WHERE r.order_kind = ? AND r.order_id = t.id) "
            "ORDER BY t.created_at ASC, t.id ASC LIMIT ?",
            (current, int(limit)),
        )
        found.extend({"kind": current, **row} for row in rows)
    found.sort(key=lambda item: (str(item.get("created_at") or ""), int(item["id"])))
    return found[: int(limit)]


async def count_missing(db: Database, kind: "str | None" = None) -> int:
    """Jumlah transaksi lunas & selesai yang belum punya struk."""

    total = 0
    for current in [kind] if kind else ["smm", "nokos"]:
        table = "nokos_orders" if current == "nokos" else "orders"
        total += int(
            await db.scalar(
                f"SELECT COUNT(*) FROM {table} t "
                "WHERE t.payment_status = 'paid' AND t.order_status = 'completed' "
                "AND NOT EXISTS (SELECT 1 FROM receipts r "
                "WHERE r.order_kind = ? AND r.order_id = t.id)",
                (current,),
                default=0,
            )
        )
    return total


async def backfill_missing(
    bot,
    db: Database,
    limit: int = 50,
    notify: bool = False,
) -> "dict[str, int]":
    """Buat struk untuk transaksi lama tanpa menduplikasi struk yang ada.

    Aman dijalankan berulang: ``issue()`` memeriksa ulang syarat lunas &
    selesai, dan ``UNIQUE(order_kind, order_id)`` menolak baris kedua. Bila
    ``notify=False`` (bawaan) struk hanya disimpan agar tidak mengirim foto
    lama ke pembeli/channel secara tiba-tiba.
    """

    rows = await missing_orders(db, limit=limit)
    result = {"scanned": len(rows), "created": 0, "skipped": 0, "failed": 0}
    for item in rows:
        try:
            receipt = await issue(
                bot, db, str(item["kind"]), int(item["id"]), notify=notify
            )
        except Exception:  # noqa: BLE001 - satu transaksi gagal, lanjut
            result["failed"] += 1
            logger.exception(
                "Backfill struk %s:%s gagal.", item["kind"], item["id"]
            )
            continue
        if receipt is None:
            result["skipped"] += 1
        else:
            result["created"] += 1
    result["remaining"] = await count_missing(db)
    if result["created"] or result["failed"]:
        await db.audit(
            None,
            "receipt_backfill",
            f"created={result['created']} skipped={result['skipped']} "
            f"failed={result['failed']} notify={int(bool(notify))} "
            f"remaining={result['remaining']}",
        )
    return result


# ----------------------------------------------------------------- pengiriman
def _claimable(status: Any) -> bool:
    return str(status or "") in ("pending", "failed")


async def _store_error(
    db: Database, receipt_id: int, column: str, message: str
) -> None:
    await db.execute(
        f"UPDATE receipts SET {column} = 'failed', last_error = ?, updated_at = ? "
        "WHERE id = ?",
        (str(message)[:400], utc_iso(), int(receipt_id)),
    )


async def _dead_letter_alert(
    bot, db: Database, receipt_id: int, receipt_no: str, target: str
) -> None:
    """Beri tahu admin jika struk gagal final (attempts >= MAX)."""

    try:
        row = await db.fetchone(
            "SELECT attempts FROM receipts WHERE id = ?", (int(receipt_id),)
        )
        attempts = int((row or {}).get("attempts") or 0)
        if attempts < MAX_ATTEMPTS:
            return
        key = f"receipt:deadletter:{int(receipt_id)}:{target}"
        if not await db.claim_event(key):
            return
        await notify_service.notify_admins(
            bot,
            "⚠️ <b>Struk gagal dikirim (final)</b>\n\n"
            f"No. Struk: <code>{receipt_no}</code>\n"
            f"Tujuan: {target}\n"
            f"Percobaan: {attempts}/{MAX_ATTEMPTS}\n\n"
            "Buka Panel Admin → Struk untuk retry manual.",
        )
    except Exception:  # noqa: BLE001
        logger.debug("Gagal mengirim dead-letter alert.", exc_info=True)


async def deliver(bot, db: Database, receipt_id: int) -> bool:
    """Kirim struk yang belum terkirim. Aman dipanggil berulang."""

    row = await db.fetchone("SELECT * FROM receipts WHERE id = ?", (int(receipt_id),))
    if row is None:
        return False
    kind = str(row["order_kind"])
    order = await _load_order(db, kind, int(row["order_id"]))
    if order is None:
        return False

    settings = await db.get_settings()
    data = await _build_data(db, kind, order, str(row["receipt_no"]))
    png: "bytes | None" = None
    need_buyer = _claimable(row["buyer_status"])
    need_channel = (
        _claimable(row["channel_status"])
        and channel.is_ready(settings)
        and channel.group_enabled(settings, "receipts")
    )
    if need_buyer or need_channel:
        png = None
        for attempt in range(3):
            try:
                png = build_receipt_png(data)
                break
            except Exception as exc:  # noqa: BLE001 - dicoba ulang
                logger.warning(
                    "Gagal membuat struk %s (percobaan %s): %s",
                    row["receipt_no"],
                    attempt + 1,
                    exc,
                )
                await asyncio.sleep(0.4 * (attempt + 1))
        if png is None:
            message = "Gagal membuat gambar struk (Pillow belum siap)."
            if need_buyer:
                await _store_error(db, int(row["id"]), "buyer_status", message)
            if need_channel:
                await _store_error(db, int(row["id"]), "channel_status", message)
            await db.execute(
                "UPDATE receipts SET attempts = attempts + 1, updated_at = ? "
                "WHERE id = ?",
                (utc_iso(), int(row["id"])),
            )
            await db.audit(None, "receipt_image_failed", str(row["receipt_no"]))
            if need_buyer:
                await _dead_letter_alert(
                    bot, db, int(row["id"]), str(row["receipt_no"]), "pembeli"
                )
            if need_channel:
                await _dead_letter_alert(
                    bot, db, int(row["id"]), str(row["receipt_no"]), "channel"
                )
            return False

    buyer_ok = str(row["buyer_status"]) == "sent"
    channel_ok = str(row["channel_status"]) in ("sent", "skipped")

    # ---------------------------------------------------------------- pembeli
    if need_buyer and int(row["attempts"] or 0) < MAX_ATTEMPTS:
        claimed = await db.execute(
            "UPDATE receipts SET buyer_status = 'sending', attempts = attempts + 1, "
            "updated_at = ? WHERE id = ? AND buyer_status IN ('pending', 'failed')",
            (utc_iso(), int(row["id"])),
        )
        if claimed == 1:
            buyer_caption = str(row.get("buyer_caption") or _buyer_caption(data))
            try:
                message = await bot.send_photo(
                    chat_id=int(row["user_telegram_id"]),
                    photo=BytesIO(png or b""),
                    filename=f"struk-{data['invoice']}.png",
                    caption=clip_html_text(buyer_caption, 1000),
                    parse_mode=ParseMode.HTML,
                )
                file_id = None
                photos = getattr(message, "photo", None)
                if photos:
                    file_id = photos[-1].file_id
                await db.execute(
                    "UPDATE receipts SET buyer_status = 'sent', buyer_sent_at = ?, "
                    "buyer_message_id = ?, file_id = COALESCE(?, file_id), "
                    "last_error = NULL, updated_at = ? WHERE id = ?",
                    (
                        utc_iso(),
                        getattr(message, "message_id", None),
                        file_id,
                        utc_iso(),
                        int(row["id"]),
                    ),
                )
                buyer_ok = True
            except Forbidden:
                await _store_error(
                    db, int(row["id"]), "buyer_status", "Pembeli memblokir bot."
                )
                await _dead_letter_alert(
                    bot, db, int(row["id"]), str(row["receipt_no"]), "pembeli"
                )
            except TelegramError as exc:
                await _store_error(db, int(row["id"]), "buyer_status", str(exc))
                await _dead_letter_alert(
                    bot, db, int(row["id"]), str(row["receipt_no"]), "pembeli"
                )
            except Exception as exc:  # noqa: BLE001
                logger.exception("Gagal kirim struk ke pembeli %s", row["receipt_no"])
                await _store_error(db, int(row["id"]), "buyer_status", str(exc))
                await _dead_letter_alert(
                    bot, db, int(row["id"]), str(row["receipt_no"]), "pembeli"
                )

    # ----------------------------------------------------------------- channel
    if need_channel and int(row["attempts"] or 0) < MAX_ATTEMPTS:
        claimed = await db.execute(
            "UPDATE receipts SET channel_status = 'sending', "
            "attempts = attempts + 1, updated_at = ? "
            "WHERE id = ? AND channel_status IN ('pending', 'failed')",
            (utc_iso(), int(row["id"])),
        )
        if claimed == 1:
            caption = str(row.get("caption") or "") or channel.render_caption(
                settings, data
            )
            ok, chat_id, message_id, error = await channel.send_receipt_photo(
                bot, db, png or b"", caption
            )
            if ok:
                await db.execute(
                    "UPDATE receipts SET channel_status = 'sent', channel_chat_id = ?, "
                    "channel_message_id = ?, channel_sent_at = ?, updated_at = ? "
                    "WHERE id = ?",
                    (chat_id, message_id, utc_iso(), utc_iso(), int(row["id"])),
                )
                channel_ok = True
            else:
                await _store_error(db, int(row["id"]), "channel_status", error)
                await _dead_letter_alert(
                    bot, db, int(row["id"]), str(row["receipt_no"]), "channel"
                )
    elif _claimable(row["channel_status"]) and not channel.is_ready(settings):
        await db.execute(
            "UPDATE receipts SET channel_status = 'skipped', updated_at = ? "
            "WHERE id = ? AND channel_status IN ('pending', 'failed')",
            (utc_iso(), int(row["id"])),
        )
        channel_ok = True
    elif _claimable(row["channel_status"]) and not channel.group_enabled(
        settings, "receipts"
    ):
        await db.execute(
            "UPDATE receipts SET channel_status = 'skipped', updated_at = ? "
            "WHERE id = ? AND channel_status IN ('pending', 'failed')",
            (utc_iso(), int(row["id"])),
        )
        channel_ok = True

    return buyer_ok and channel_ok


async def deliver_pending(bot, db: Database, limit: int = 3) -> int:
    """Coba ulang struk yang belum terkirim (mis. setelah bot restart)."""

    from datetime import timedelta

    stale = utc_iso(now_utc() - timedelta(minutes=STALE_SENDING_MINUTES))
    await db.execute(
        "UPDATE receipts SET buyer_status = 'failed', "
        "last_error = 'Pengiriman terhenti sebelum selesai.', updated_at = ? "
        "WHERE buyer_status = 'sending' AND updated_at < ?",
        (utc_iso(), stale),
    )
    await db.execute(
        "UPDATE receipts SET channel_status = 'failed', "
        "last_error = 'Pengiriman terhenti sebelum selesai.', updated_at = ? "
        "WHERE channel_status = 'sending' AND updated_at < ?",
        (utc_iso(), stale),
    )
    rows = await db.fetchall(
        "SELECT id FROM receipts WHERE attempts < ? AND ("
        "buyer_status IN ('pending', 'failed') OR "
        "channel_status IN ('pending', 'failed')) "
        "ORDER BY updated_at ASC LIMIT ?",
        (MAX_ATTEMPTS, int(limit)),
    )
    sent = 0
    for row in rows:
        try:
            if await deliver(bot, db, int(row["id"])):
                sent += 1
        except Exception:  # noqa: BLE001 - satu struk gagal, lanjut
            logger.exception("Pengiriman ulang struk %s gagal.", row["id"])
    return sent


async def resend_to_user(
    bot, db: Database, kind: str, order_id: int, chat_id: int
) -> "tuple[bool, str]":
    """Kirim ulang struk yang sudah ada ke chat tertentu (menu riwayat)."""

    row = await db.fetchone(
        "SELECT * FROM receipts WHERE order_kind = ? AND order_id = ?",
        (kind, int(order_id)),
    )
    if row is None:
        return False, "Struk belum tersedia. Struk dibuat setelah pesanan selesai."
    caption = clip_html_text(str(row.get("buyer_caption") or ""), 1000)
    try:
        if row.get("file_id"):
            await bot.send_photo(
                chat_id=chat_id,
                photo=str(row["file_id"]),
                caption=caption or None,
                parse_mode=ParseMode.HTML,
            )
            return True, "Struk dikirim ulang."
        order = await _load_order(db, kind, int(order_id))
        if order is None:
            return False, "Pesanan untuk struk ini tidak ditemukan."
        data = await _build_data(db, kind, order, str(row["receipt_no"]))
        png = build_receipt_png(data)
        await bot.send_photo(
            chat_id=chat_id,
            photo=BytesIO(png),
            filename=f"struk-{data['invoice']}.png",
            caption=caption or clip_html_text(_buyer_caption(data), 1000),
            parse_mode=ParseMode.HTML,
        )
        return True, "Struk dikirim ulang."
    except TelegramError as exc:
        return False, str(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Gagal mengirim ulang struk order %s", order_id)
        return False, str(exc)
