"""Struk pembelian otomatis (gambar PNG) + pengiriman idempoten.

Aturan:
- Struk dibuat untuk pesanan yang pembayarannya sudah ``paid`` (status pesanan
  boleh masih diproses), tetapi tidak untuk pesanan batal/gagal/kedaluwarsa.
- Satu transaksi hanya punya satu baris ``receipts`` (UNIQUE order_kind+order_id)
  sehingga nomor struk tidak pernah ganda meski fungsi ini dipanggil berkali-kali.
- Pengiriman ke pembeli dan ke channel diklaim lewat UPDATE bersyarat
  (``pending``/``failed`` -> ``sending``) supaya dua proses tidak mengirim
  gambar yang sama dua kali.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import os
import re
import shutil
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from typing import Any, Mapping

import aiosqlite
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.error import Forbidden, TelegramError

from config import ACCENT_COLOR, BASE_DIR, RECEIPT_FONT, RECEIPT_WATERMARK, STORE_NAME
from keyboards.menus import colorize
from database import Database
from services import channel, notify as notify_service
from utils.helpers import (
    clip_html_text,
    esc,
    fmt_dt,
    format_rupiah,
    now_utc,
    utc_iso,
)

logger = logging.getLogger(__name__)

# Pillow dimuat lewat fungsi supaya bisa dicoba ulang setelah dipasang otomatis.
Image = ImageDraw = ImageFont = None  # type: ignore[assignment]
PILLOW_AVAILABLE = False
PILLOW_PACKAGE = "pillow==11.3.0"

# Alasan terakhir Pillow gagal dipasang/diimpor, dipakai di log & alert admin.
PILLOW_LAST_ERROR = ""


def is_termux() -> bool:
    """True bila bot berjalan di Termux (Android)."""

    if "com.termux" in str(os.environ.get("PREFIX") or ""):
        return True
    return Path("/data/data/com.termux/files/usr").is_dir()


def _termux_site_packages() -> "list[str]":
    """Folder site-packages Python milik Termux (tempat ``python-pillow``)."""

    prefix = Path(os.environ.get("PREFIX") or "/data/data/com.termux/files/usr")
    return [
        str(path) for path in sorted((prefix / "lib").glob("python3.*/site-packages"))
    ]


def _drop_pillow_modules() -> None:
    """Buang modul PIL dari cache supaya percobaan impor berikutnya bersih."""

    for name in [
        key for key in list(sys.modules) if key == "PIL" or key.startswith("PIL.")
    ]:
        sys.modules.pop(name, None)


def load_pillow() -> bool:
    """Muat Pillow; True bila gambar struk bisa dibuat."""

    global Image, ImageDraw, ImageFont, PILLOW_AVAILABLE

    def _import() -> bool:
        global Image, ImageDraw, ImageFont
        try:
            from PIL import Image as _Image
            from PIL import ImageDraw as _ImageDraw
            from PIL import ImageFont as _ImageFont
        except Exception:  # noqa: BLE001 - ImportError / library rusak
            return False
        Image = _Image  # type: ignore[assignment]
        ImageDraw = _ImageDraw  # type: ignore[assignment]
        ImageFont = _ImageFont  # type: ignore[assignment]
        return True

    if _import():
        PILLOW_AVAILABLE = True
        return True

    # Termux: Pillow dari ``pkg install python-pillow`` masuk ke site-packages
    # Termux, sedangkan bot bisa berjalan di venv yang tidak mewarisinya.
    if is_termux():
        added = False
        for path in _termux_site_packages():
            if path not in sys.path:
                sys.path.append(path)
                added = True
        if added:
            _drop_pillow_modules()
            if _import():
                logger.info("Pillow dipakai dari paket Termux (site-packages).")
                PILLOW_AVAILABLE = True
                return True

    if PILLOW_AVAILABLE:
        logger.warning("Pillow tidak bisa dimuat lagi; struk sementara memakai teks.")
    Image = ImageDraw = ImageFont = None  # type: ignore[assignment]
    PILLOW_AVAILABLE = False
    return False


PILLOW_AVAILABLE = load_pillow()

MAX_ATTEMPTS = 8
STALE_SENDING_MINUTES = 15

# Palet struk: kertas putih bersih, aksen ungu, badge LUNAS hijau.
PALETTE = {
    "paper": "#FFFFFF",
    "ink": "#101828",
    "muted": "#667085",
    "line": "#E4E7EC",
    "green": "#34D399",
    "green_text": "#064E3B",
    "purple": "#7C5CFC",
}

_ACCENT_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

# Pesan Telegram yang berarti pembeli belum pernah memulai percakapan dengan
# bot: struk disimpan di antrean dan dikirim saat pembeli menekan /start.
_NOT_STARTED_HINTS = (
    "can't initiate conversation",
    "can not initiate conversation",
    "chat not found",
    "bot can't initiate",
)

_FONT_CACHE: "dict[tuple[str, int], Any]" = {}


class ReceiptError(RuntimeError):
    """Gagal membuat gambar struk."""


def install_hint() -> str:
    """Perintah pemasangan Pillow yang sesuai dengan sistem yang dipakai."""

    if is_termux():
        return "pkg update -y && pkg install -y python-pillow ttf-dejavu"
    return "pip install -r requirements.txt"


def _install_commands() -> "list[list[str]]":
    """Perintah pemasangan Pillow, dicoba berurutan sampai satu berhasil."""

    if is_termux():
        # Di Termux tidak ada wheel Android di PyPI sehingga ``pip install
        # pillow`` hanya berakhir gagal kompilasi (jpeg/zlib tidak ketemu)
        # setelah menunggu lama. Paket bawaan Termux sudah siap pakai,
        # termasuk font DejaVu, jadi pip tidak dicoba sama sekali di sini.
        manager = shutil.which("pkg") or shutil.which("apt") or "pkg"
        return [[manager, "install", "-y", "python-pillow", "ttf-dejavu"]]

    commands: "list[list[str]]" = [
        [sys.executable, "-m", "pip", "install", "--no-cache-dir", PILLOW_PACKAGE]
    ]
    # Versi terbaru dipakai bila versi pin tidak punya berkas untuk platform ini.
    commands.append(
        [sys.executable, "-m", "pip", "install", "--no-cache-dir", "--upgrade", "pillow"]
    )
    return commands


def ensure_pillow(auto_install: bool = True) -> bool:
    """Pastikan Pillow siap dipakai untuk struk gambar.

    Di hosting (mis. Pterodactyl) folder ``deps`` bisa dibuat sebelum fitur
    struk ada sehingga ``pillow`` di ``requirements.txt`` tidak pernah ikut
    terpasang. Di Termux, ``pip install pillow`` gagal karena harus kompilasi,
    jadi paket ``python-pillow`` dari repo Termux yang dipakai. Pillow dicoba
    dipasang di sini supaya struk kembali dikirim sebagai gambar, bukan teks.
    """

    global PILLOW_LAST_ERROR

    if PILLOW_AVAILABLE or load_pillow():
        PILLOW_LAST_ERROR = ""
        return True
    PILLOW_LAST_ERROR = f"Pillow belum terpasang. Jalankan: {install_hint()}"
    logger.warning(
        "Pillow belum terpasang: struk akan dikirim sebagai teks sampai "
        "Pillow tersedia. Jalankan: %s",
        install_hint(),
    )
    if not auto_install:
        return False
    if is_termux():
        logger.info("Termux terdeteksi: Pillow dipasang lewat paket Termux.")
    for command in _install_commands():
        printable = " ".join(command[1:])
        logger.info("Mencoba memasang Pillow: %s", printable)
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
        except Exception as exc:  # noqa: BLE001 - perintah tidak ada / timeout
            PILLOW_LAST_ERROR = f"{printable}: {exc}"
            logger.error("Pemasangan otomatis Pillow gagal: %s", exc)
            continue
        if result.returncode != 0:
            lines = (result.stderr or result.stdout or "").strip().splitlines()
            reason = lines[-1] if lines else "tanpa pesan"
            PILLOW_LAST_ERROR = f"{printable}: {reason}"
            logger.error(
                "Perintah pemasangan Pillow gagal (exit %s): %s",
                result.returncode,
                reason,
            )
            continue
        importlib.invalidate_caches()
        _drop_pillow_modules()
        if load_pillow():
            PILLOW_LAST_ERROR = ""
            logger.info("Pillow berhasil dipasang: struk gambar aktif.")
            return True
        PILLOW_LAST_ERROR = f"{printable}: terpasang tetapi gagal diimpor"
        logger.error("Pillow sudah dipasang tetapi tetap gagal diimpor.")
    logger.error(
        "Struk akan dikirim sebagai teks: Pillow tidak tersedia. Jalankan: %s "
        "lalu restart bot.%s",
        install_hint(),
        " Bila paket Termux sudah terpasang tetapi impor tetap gagal, jalankan: "
        "pkg install --reinstall python-pillow"
        if is_termux()
        else "",
    )
    return False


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


_BOLD_FONT_FILES = (
    "DejaVuSans-Bold.ttf",
    "LiberationSans-Bold.ttf",
    "Roboto-Bold.ttf",
    "NotoSans-Bold.ttf",
)
_REGULAR_FONT_FILES = (
    "DejaVuSans.ttf",
    "LiberationSans-Regular.ttf",
    "Roboto-Regular.ttf",
    "NotoSans-Regular.ttf",
    "DroidSans.ttf",
)


def _font_dirs() -> "list[Path]":
    """Folder font yang dicari: Termux ($PREFIX), Linux, lalu Android."""

    dirs: "list[Path]" = []
    prefix = str(os.environ.get("PREFIX") or "").strip()
    if prefix:  # Termux: ttf-dejavu memasang font di $PREFIX/share/fonts/TTF
        dirs.extend([Path(prefix) / "share" / "fonts" / "TTF", Path(prefix) / "share" / "fonts"])
    dirs.extend(
        [
            Path("/usr/share/fonts/truetype/dejavu"),
            Path("/usr/share/fonts/truetype/liberation"),
            Path("/usr/share/fonts"),
            Path("/system/fonts"),
            Path("/Library/Fonts"),
        ]
    )
    return dirs


def _font_candidates(bold: bool) -> "list[str]":
    """Daftar kandidat file font: RECEIPT_FONT lalu font sistem."""

    names: "list[str]" = []
    font = str(RECEIPT_FONT or "").strip()
    if font:
        path = Path(font).expanduser()
        if not path.is_absolute():
            path = BASE_DIR / path
        if bold:
            names.append(str(path).replace(".ttf", "-Bold.ttf"))
        names.append(str(path))
    filenames = (_BOLD_FONT_FILES if bold else ()) + _REGULAR_FONT_FILES
    for folder in _font_dirs():
        names.extend(str(folder / filename) for filename in filenames)
    return names


def _font(size: int, bold: bool = False):
    key = ("bold" if bold else "regular", int(size))
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached
    chosen = None
    for candidate in _font_candidates(bold):
        try:
            chosen = ImageFont.truetype(candidate, int(size))
            break
        except Exception:  # noqa: BLE001 - font berikutnya dicoba
            continue
    if chosen is None:
        try:
            chosen = ImageFont.load_default(size=int(size))
        except TypeError:  # Pillow < 10.1
            chosen = ImageFont.load_default()
    _FONT_CACHE[key] = chosen
    return chosen


def _fit_font(text: str, max_width: int, start: int, minimum: int, bold: bool = False):
    """Perkecil ukuran font sampai teks muat dalam lebar tertentu."""

    size = int(start)
    while size > minimum:
        font = _font(size, bold=bold)
        if font.getlength(str(text)) <= max_width:
            return font
        size -= 2
    return _font(minimum, bold=bold)


def _accent() -> str:
    value = str(ACCENT_COLOR or "").strip()
    return value if _ACCENT_RE.match(value) else PALETTE["purple"]


def _rp(value: Any) -> str:
    """Harga Rupiah tanpa spasi setelah Rp: Rp15.000."""

    return format_rupiah(value).replace("Rp ", "Rp")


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


# Watermark anti-curi: teks diagonal tipis di belakang seluruh isi struk.
WATERMARK_INK = (15, 23, 42, 34)
WATERMARK_ANGLE = 30


def _text(draw, xy, text, font, fill, anchor: str = "la") -> None:
    """Tulis teks dengan anchor; aman untuk font bitmap Pillow lama.

    ``anchor`` hanya didukung font TrueType/OpenType. Bila font bitmap dipakai
    (Pillow lama tanpa file font sistem), posisi dihitung manual dari ukuran
    teks supaya pembuatan struk tidak gagal dan hasilnya tetap rapi.
    """

    writer = draw.text
    try:
        writer(xy, text, font=font, fill=fill, anchor=anchor)
        return
    except (TypeError, ValueError):
        pass
    try:
        bbox = draw.textbbox((0, 0), text, font=font)
    except Exception:  # noqa: BLE001 - Pillow sangat lama
        bbox = (0, 0, 0, 0)
    width = bbox[2] - bbox[0]
    height = bbox[3] - bbox[1]
    label = str(anchor or "la")
    horizontal = label[0]
    vertical = label[1] if len(label) > 1 else "a"
    x = float(xy[0])
    y = float(xy[1])
    if horizontal == "m":
        x -= width / 2
    elif horizontal == "r":
        x -= width
    if vertical == "m":
        y -= height / 2
    writer((x - bbox[0], y - bbox[1]), text, font=font, fill=fill)


# ---------------------------------------------------------------- gambar PNG
def _watermark_layer(width: int, height: int):
    """Layer RGBA berisi ``RECEIPT_WATERMARK`` diagonal yang sangat tipis.

    Teks diulang memenuhi gambar lalu diputar 30 derajat. Lapisan ini ditempel
    ke kertas **sebelum** isi struk digambar, jadi tulisan pesanan tetap tajam
    dan watermark hanya tampak sebagai bayangan abu-abu di area kosong.
    """

    text = " ".join(str(RECEIPT_WATERMARK or "").split())
    if not text:
        return Image.new("RGBA", (width, height), (0, 0, 0, 0))

    span = int((width**2 + height**2) ** 0.5) + 8
    layer = Image.new("RGBA", (span, span), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    font = _font(max(28, width // 14), bold=True)
    step_x = max(1, int(font.getlength(text))) + 110
    step_y = 140
    for row, y in enumerate(range(0, span, step_y)):
        offset = -(step_x // 2) if row % 2 else 0
        for x in range(offset, span, step_x):
            _text(draw, (x, y), text, font, WATERMARK_INK, anchor="la")

    resample = getattr(Image, "Resampling", Image).BICUBIC
    layer = layer.rotate(WATERMARK_ANGLE, resample=resample)
    left = (span - width) // 2
    top = (span - height) // 2
    return layer.crop((left, top, left + width, top + height))


def _apply_watermark(image) -> None:
    """Tempel watermark di belakang isi struk (sebelum teks digambar)."""

    layer = _watermark_layer(*image.size)
    if layer.getchannel("A").getextrema()[1] == 0:
        return
    image.paste(layer, (0, 0), layer)


def build_receipt_png(data: Mapping[str, Any]) -> bytes:
    """Gambar struk kasir modern di atas kertas putih (gaya Canva).

    Semua teks berasal dari data pesanan di database: nama toko, nomor struk,
    tanggal konfirmasi, pembeli, rincian item, total, metode, dan status.
    Ukuran lebar 760 px dengan tinggi mengikuti isi (potret).
    """

    if not PILLOW_AVAILABLE and not load_pillow():
        raise ReceiptError(
            "Pillow belum terpasang sehingga gambar struk tidak bisa dibuat. "
            "Jalankan: pip install -r requirements.txt"
        )

    width = 760
    margin = 52
    inner = width - margin * 2
    accent = _accent()

    store = str(data.get("store_name") or STORE_NAME or "PENELSSMSTORE").strip()
    subtitle = str(data.get("store_subtitle") or "Toko Layanan Digital")

    f_brand = _fit_font(store.upper(), inner - 82, 30, 18, bold=True)
    f_sub = _font(15)
    f_label = _font(14)
    f_value = _font(16, bold=True)
    f_meta = _font(16)
    f_section = _font(13, bold=True)
    f_item = _font(19, bold=True)
    f_small = _font(14)
    f_total_label = _font(17, bold=True)
    f_total = _fit_font(str(data.get("total") or "-"), int(inner * 0.55), 36, 20, bold=True)
    f_chip = _font(13, bold=True)
    f_foot = _font(12)
    f_foot_bold = _font(13, bold=True)

    items = list(data.get("items") or [])
    if not items:  # kompatibilitas format lama: daftar (label, nilai)
        for label, value in data.get("rows") or []:
            items.append({"name": str(label), "detail": "", "amount": str(value)})

    meta: "list[tuple[str, str]]" = [
        ("No. Struk", str(data.get("receipt_no") or "-")),
        ("Tanggal", str(data.get("date") or "-")),
        ("Pembeli", str(data.get("buyer") or "-")),
    ]
    if data.get("wa"):
        meta.append(("No. WA", str(data["wa"])))

    meta_layout: "list[tuple[str, list[str], int]]" = []
    meta_h = 0
    for label, value in meta:
        lines = _wrap(f_meta, value, inner - 170)
        row_h = max(30, len(lines) * 22 + 8)
        meta_layout.append((label, lines, row_h))
        meta_h += row_h

    item_layout: "list[tuple[list[str], list[str], str, int]]" = []
    items_h = 0
    for item in items:
        name_lines = _wrap(f_item, item.get("name") or "-", inner - 170)
        detail = str(item.get("detail") or "")
        detail_lines = _wrap(f_small, detail, inner - 170) if detail else []
        row_h = len(name_lines) * 26 + len(detail_lines) * 20 + 18
        item_layout.append(
            (name_lines, detail_lines, str(item.get("amount") or ""), row_h)
        )
        items_h += row_h

    header_h = 72
    content_h = (
        header_h
        + 22 + 2 + 20
        + meta_h
        + 20 + 26 + 10
        + items_h
        + 16 + 2 + 22
        + 62
        + 14 + 2 + 22
        + 58
        + 34
        + 24 + 50 + 18 + 44
    )
    total_h = max(52 + content_h + 44, 920)
    image = Image.new("RGB", (width, total_h), PALETTE["paper"])
    _apply_watermark(image)
    draw = ImageDraw.Draw(image)

    y = 52
    # ---------------------------------------------------------------- header
    logo = 56
    draw.rounded_rectangle(
        [margin, y, margin + logo, y + logo], radius=16, fill=accent
    )
    initial = next((ch for ch in store if ch.isalnum()), "P").upper()
    _text(draw, 
        (margin + logo / 2, y + logo / 2),
        initial,
        font=_font(26, bold=True),
        fill="#FFFFFF",
        anchor="mm",
    )
    _text(draw, (margin + logo + 18, y + 6), store.upper(), font=f_brand, fill=PALETTE["ink"], anchor="la")
    _text(draw, 
        (margin + logo + 18, y + 46),
        subtitle,
        font=f_sub,
        fill=PALETTE["muted"],
        anchor="la",
    )
    y += header_h

    # ------------------------------------------------------------ garis atas
    y += 22
    _dashed(draw, y, margin, width - margin, PALETTE["line"])
    y += 22

    # -------------------------------------------------------------- metadata
    for label, lines, row_h in meta_layout:
        _text(draw, (margin, y + 6), label, font=f_label, fill=PALETTE["muted"], anchor="la")
        line_y = y + 3
        for line in lines:
            _text(draw, 
                (width - margin, line_y),
                line,
                font=f_meta,
                fill=PALETTE["ink"],
                anchor="ra",
            )
            line_y += 22
        y += row_h

    # ------------------------------------------------------ rincian pesanan
    y += 20
    _text(draw, (margin, y), "RINCIAN PESANAN", font=f_section, fill=accent, anchor="la")
    y += 26 + 10

    for name_lines, detail_lines, amount, row_h in item_layout:
        line_y = y
        for line in name_lines:
            _text(draw, 
                (margin, line_y), line, font=f_item, fill=PALETTE["ink"], anchor="la"
            )
            line_y += 26
        for line in detail_lines:
            _text(draw, 
                (margin, line_y), line, font=f_small, fill=PALETTE["muted"], anchor="la"
            )
            line_y += 20
        _text(draw, 
            (width - margin, y),
            amount,
            font=f_value,
            fill=PALETTE["ink"],
            anchor="ra",
        )
        y += row_h

    # ------------------------------------------------------------------ total
    y += 16
    _dashed(draw, y, margin, width - margin, PALETTE["line"])
    y += 22
    _text(draw, (margin, y + 12), "TOTAL", font=f_total_label, fill=PALETTE["muted"], anchor="la")
    _text(draw, 
        (width - margin, y),
        str(data.get("total") or "-"),
        font=f_total,
        fill=accent,
        anchor="ra",
    )
    y += 62

    # -------------------------------------------------------------- pembayaran
    y += 14
    _dashed(draw, y, margin, width - margin, PALETTE["line"])
    y += 22
    _text(draw, (margin, y + 2), "Pembayaran", font=f_label, fill=PALETTE["muted"], anchor="la")
    _text(draw, 
        (margin, y + 22),
        str(data.get("method") or "Transfer Manual"),
        font=f_value,
        fill=PALETTE["ink"],
        anchor="la",
    )
    badge_text = "LUNAS"
    badge_w = int(f_chip.getlength(badge_text)) + 38
    draw.rounded_rectangle(
        [width - margin - badge_w, y + 8, width - margin, y + 42],
        radius=17,
        fill=PALETTE["green"],
    )
    _text(draw, 
        (width - margin - badge_w / 2, y + 25),
        badge_text,
        font=f_chip,
        fill=PALETTE["green_text"],
        anchor="mm",
    )
    y += 58

    # ------------------------------------------------------------ ID pesanan
    _text(draw, (margin, y + 8), "ID Pesanan", font=f_label, fill=PALETTE["muted"], anchor="la")
    _text(draw, 
        (width - margin, y + 5),
        str(data.get("order_id") or "-"),
        font=f_value,
        fill=PALETTE["ink"],
        anchor="ra",
    )
    y += 34

    # ------------------------------------------------- barcode dekoratif/footer
    # Barcode & footer ditempel di dasar kertas agar hasilnya rapi seperti struk.
    y = total_h - 84 - 18 - 50
    seed = str(data.get("receipt_no") or data.get("invoice") or "struk")
    checksum = sum((index + 1) * ord(ch) for index, ch in enumerate(seed))
    x = margin
    index = 0
    while x < width - margin:
        bar_h = 18 + ((checksum + index * 37) % 30)
        bar_w = 1 + ((checksum + index * 11) % 3)
        draw.rectangle(
            [x, y + (50 - bar_h), min(x + bar_w, width - margin), y + 50],
            fill=PALETTE["ink"],
        )
        x += bar_w + 3
        index += 1
    y += 50 + 18

    _text(draw, 
        (width / 2, y),
        "Terima kasih telah berbelanja!",
        font=f_foot_bold,
        fill=PALETTE["ink"],
        anchor="ma",
    )
    _text(draw, 
        (width / 2, y + 22),
        "Pesanan diproses otomatis setelah pembayaran terkonfirmasi",
        font=f_foot,
        fill=PALETTE["muted"],
        anchor="ma",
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
        return str(order.get("method_label") or "Transfer Bank")
    row = await db.fetchone(
        "SELECT method_label FROM payments WHERE order_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (int(order["id"]),),
    )
    if row and row.get("method_label"):
        return str(row["method_label"])
    return "Transfer Bank"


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


def _order_date(order: Mapping[str, Any]) -> str:
    """Tanggal konfirmasi pembayaran (atau tanggal pesanan bila belum ada)."""

    return fmt_dt(order.get("paid_at") or order.get("created_at"), "%d/%m/%Y %H:%M")


async def _build_data(
    db: Database,
    kind: str,
    order: Mapping[str, Any],
    receipt_no: str,
) -> "dict[str, Any]":
    buyer = await _buyer_name(db, order.get("user_telegram_id"))
    method = await _method_label(db, kind, order)
    settings = await db.get_settings()
    store = str(settings.get("bot_name") or STORE_NAME or "PENELSSMSTORE").strip()
    total = _rp(order.get("total_price"))
    if kind == "nokos":
        service = str(order.get("product_text") or "-")
        quantity = "1 nomor"
        items = [
            {
                "name": service,
                "detail": f"1 nomor - {order.get('country_text') or '-'}",
                "amount": total,
            }
        ]
    else:
        service = str(order.get("service_name") or "-")
        quantity = f"{_qty(order.get('quantity'))} pcs"
        items = [
            {
                "name": service,
                "detail": f"{_qty(order.get('quantity'))} x {_rp(order.get('unit_price'))} / 1.000",
                "amount": total,
            }
        ]
    order_status = str(order.get("order_status") or "")
    note = (
        "Pesanan telah selesai diproses."
        if order_status in ("completed", "partial")
        else "Pesanan sedang diproses otomatis."
    )
    return {
        "store_name": store,
        "store_subtitle": "Toko Layanan Digital",
        "receipt_no": receipt_no,
        "invoice": str(order.get("invoice") or "-"),
        "order_id": f"#{order.get('id')}",
        "buyer": buyer,
        # Kolom No. WA hanya tampil bila datanya benar-benar tersedia.
        "wa": str(order.get("buyer_wa") or ""),
        "service": service,
        "qty": quantity,
        "items": items,
        "method": method,
        "status": "LUNAS",
        "total": total,
        "date": _order_date(order),
        "note": note,
    }


def buyer_keyboard(invoice: str, order_id: Any) -> InlineKeyboardMarkup:
    """Tombol struk: lihat pesanan, salin ID invoice, kembali ke menu."""

    rows: "list[list[InlineKeyboardButton]]" = [
        [
            InlineKeyboardButton(
                "🧾 Lihat Pesanan", callback_data=f"od:{int(order_id)}"
            )
        ],
        # Bot API 7.11+: tombol menyalin teks. PTB 21.6 belum punya parameter
        # khusus, jadi dikirim lewat api_kwargs.
        [InlineKeyboardButton("📋 Salin ID", api_kwargs={"copy_text": {"text": invoice}})],
        [InlineKeyboardButton("🏠 Menu", callback_data="m:home")],
    ]
    return InlineKeyboardMarkup(colorize(rows))


def _buyer_caption(data: Mapping[str, Any]) -> str:
    return (
        "🧾 <b>Struk Pembelian</b>\n\n"
        f"Layanan: {esc(data['service'])}\n"
        f"Total: <b>{esc(data['total'])}</b>\n"
        "Status: ✅ <b>LUNAS</b>\n\n"
        f"No. Struk: <code>{esc(data['receipt_no'])}</code>\n"
        "Pesanan diproses otomatis setelah pembayaran terkonfirmasi."
    )


def render_text_receipt(data: Mapping[str, Any]) -> str:
    """Struk teks monospace sebagai cadangan bila gambar gagal dibuat."""

    width = 38
    lines = [
        str(data.get("store_name") or STORE_NAME or "PENELSSMSTORE").upper(),
        "Toko Layanan Digital",
        "=" * width,
        f"{'No. Struk':<12}: {data['receipt_no']}",
        f"{'Tanggal':<12}: {data['date']}",
        f"{'Pembeli':<12}: {data['buyer']}",
        f"{'ID Pesanan':<12}: {data['order_id']}",
        "-" * width,
        "RINCIAN PESANAN",
    ]
    for item in data.get("items") or []:
        lines.append(str(item.get("name") or "-"))
        if item.get("detail"):
            lines.append(f"  {item['detail']}")
        lines.append(f"{str(item.get('amount') or ''):>{width}}")
    lines.extend(
        [
            "-" * width,
            f"{'TOTAL':<20}{data['total']:>{width - 20}}",
            "-" * width,
            f"{'Pembayaran':<12}: {data['method']}",
            f"{'Status':<12}: LUNAS",
            "-" * width,
            "Terima kasih telah berbelanja!",
            "Pesanan diproses otomatis setelah",
            "pembayaran terkonfirmasi.",
        ]
    )
    return "<pre>" + esc("\n".join(lines)) + "</pre>"


# --------------------------------------------------------------- pembuatan
async def issue(
    bot,
    db: Database,
    kind: str,
    order_id: int,
    notify: bool = True,
) -> "dict[str, Any] | None":
    """Buat struk sekali (idempoten) lalu kirim ke pembeli & channel.

    Dipanggil begitu pembayaran lunas dan dicek ulang saat pesanan selesai;
    baris ``receipts`` yang sudah ada tidak pernah dibuat dua kali.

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
    # Struk dibuat begitu pembayaran lunas (status pesanan boleh masih queued /
    # diproses) dan tidak dibuat untuk pesanan yang batal/gagal.
    if str(order.get("order_status") or "") in (
        "canceled",
        "failed",
        "expired",
        "payment_expired",
        "payment_rejected",
    ):
        return None

    row = await db.fetchone(
        "SELECT * FROM receipts WHERE order_kind = ? AND order_id = ?",
        (kind, int(order_id)),
    )
    if row is None:
        receipt_no = receipt_number(kind, int(order_id), order.get("created_at"))
        data = await _build_data(db, kind, order, receipt_no)
        settings = await db.get_settings()
        caption = channel.render_caption(settings, data)
        buyer_caption = _buyer_caption(data)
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


def _not_started_error(exc: Exception) -> bool:
    """True bila error berarti pembeli belum pernah memulai bot."""

    text = str(exc).lower()
    return any(hint in text for hint in _NOT_STARTED_HINTS)


async def _queue_buyer(db: Database, receipt_id: int, message: str) -> None:
    """Tahan struk di antrean sampai pembeli menekan /start."""

    await db.execute(
        "UPDATE receipts SET buyer_status = 'waiting', attempts = "
        "CASE WHEN attempts > 0 THEN attempts - 1 ELSE 0 END, "
        "last_error = ?, updated_at = ? WHERE id = ?",
        (f"Menunggu pembeli /start: {message}"[:400], utc_iso(), int(receipt_id)),
    )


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
            "Buka Menu Admin → Struk untuk retry manual.",
        )
    except Exception:  # noqa: BLE001
        logger.debug("Gagal mengirim dead-letter alert.", exc_info=True)


async def _image_failed_alert(
    bot, db: Database, receipt_no: str, reason: str
) -> None:
    """Beri tahu admin sekali sehari bila gambar struk tidak bisa dibuat."""

    try:
        key = f"receipt:image-alert:{now_utc().strftime('%Y%m%d')}"
        if not await db.claim_event(key):
            return
        await notify_service.notify_admins(
            bot,
            "⚠️ <b>Struk gambar gagal dibuat</b>\n\n"
            f"No. Struk: <code>{receipt_no}</code>\n"
            f"Penyebab: <code>{esc(reason or 'tanpa pesan')[:200]}</code>\n\n"
            "Struk sementara dikirim sebagai teks. Jalankan "
            f"<code>{esc(install_hint())}</code> lalu restart bot agar struk "
            "gambar aktif kembali. Di panel Pterodactyl cukup tekan "
            "<b>Reinstall Server</b>.",
        )
    except Exception:  # noqa: BLE001
        logger.debug("Gagal mengirim peringatan gambar struk.", exc_info=True)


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
        png_error = ""
        for attempt in range(3):
            try:
                png = build_receipt_png(data)
                break
            except Exception as exc:  # noqa: BLE001 - dicoba ulang
                png_error = str(exc) or exc.__class__.__name__
                logger.warning(
                    "Gagal membuat struk %s (percobaan %s): %s",
                    row["receipt_no"],
                    attempt + 1,
                    png_error,
                )
                await asyncio.sleep(0.4 * (attempt + 1))
        if png is None:
            # Jangan biarkan order lunas tanpa catatan: kirim struk teks, lalu
            # beri tahu admin sekali sehari supaya penyebabnya bisa diperbaiki.
            await db.audit(
                None,
                "receipt_image_failed",
                f"{row['receipt_no']}: {png_error[:200]}",
            )
            logger.warning(
                "Gambar struk %s gagal dibuat (%s); memakai struk teks.",
                row["receipt_no"],
                png_error or "tanpa pesan",
            )
            await _image_failed_alert(bot, db, str(row["receipt_no"]), png_error)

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
                if png:
                    message = await bot.send_photo(
                        chat_id=int(row["user_telegram_id"]),
                        photo=BytesIO(png),
                        filename=f"struk-{data['invoice']}.png",
                        caption=clip_html_text(buyer_caption, 1000),
                        parse_mode=ParseMode.HTML,
                        reply_markup=buyer_keyboard(
                            str(data["invoice"]), data["order_id"].lstrip("#")
                        ),
                    )
                else:
                    message = await bot.send_message(
                        chat_id=int(row["user_telegram_id"]),
                        text=clip_html_text(render_text_receipt(data), 3800),
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                        reply_markup=buyer_keyboard(
                            str(data["invoice"]), data["order_id"].lstrip("#")
                        ),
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
            except Forbidden as exc:
                if _not_started_error(exc):
                    await _queue_buyer(db, int(row["id"]), str(exc))
                    logger.info(
                        "Struk %s disimpan di antrean: pembeli belum memulai bot.",
                        row["receipt_no"],
                    )
                else:
                    await _store_error(
                        db, int(row["id"]), "buyer_status", "Pembeli memblokir bot."
                    )
                    await _dead_letter_alert(
                        bot, db, int(row["id"]), str(row["receipt_no"]), "pembeli"
                    )
            except TelegramError as exc:
                if _not_started_error(exc):
                    await _queue_buyer(db, int(row["id"]), str(exc))
                    logger.info(
                        "Struk %s disimpan di antrean: pembeli belum memulai bot.",
                        row["receipt_no"],
                    )
                else:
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
            if png:
                ok, chat_id, message_id, error = await channel.send_receipt_photo(
                    bot, db, png, caption
                )
            else:
                chat_id = channel.channel_ref(settings)
                message_id = None
                ok = await channel.send_text(
                    bot, db, caption + "\n\n" + render_text_receipt(data)
                )
                error = "" if ok else "Gagal mengirim struk teks ke channel."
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


async def deliver_waiting_for_user(
    bot, db: Database, telegram_id: int, limit: int = 5
) -> int:
    """Kirim struk yang tertahan karena pembeli belum memulai bot.

    Dipanggil dari handler ``/start``: antrean diubah kembali menjadi
    ``pending`` lalu ``deliver`` mengirim gambarnya seperti biasa.
    """

    rows = await db.fetchall(
        "SELECT id FROM receipts WHERE user_telegram_id = ? "
        "AND buyer_status = 'waiting' ORDER BY id ASC LIMIT ?",
        (int(telegram_id), int(limit)),
    )
    sent = 0
    for row in rows:
        await db.execute(
            "UPDATE receipts SET buyer_status = 'pending', updated_at = ? "
            "WHERE id = ? AND buyer_status = 'waiting'",
            (utc_iso(), int(row["id"])),
        )
        try:
            if await deliver(bot, db, int(row["id"])):
                sent += 1
        except Exception:  # noqa: BLE001 - satu struk gagal, lanjut
            logger.exception("Kirim struk antrean %s gagal.", row["id"])
    if rows:
        await db.audit(
            None,
            "receipt_queue_delivered",
            f"user={telegram_id} sent={sent}/{len(rows)}",
        )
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
        return False, "Struk belum tersedia. Struk dibuat setelah pembayaran lunas."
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
        if not PILLOW_AVAILABLE and not load_pillow():
            await bot.send_message(
                chat_id=chat_id,
                text=clip_html_text(render_text_receipt(data), 3800),
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )
            return True, "Struk dikirim sebagai teks (Pillow belum terpasang)."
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
