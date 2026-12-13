"""Banner 16:9 per layanan.

Banner dibuat otomatis dari nama layanan, kategori, harga, dan deskripsi.
Hasilnya disimpan sebagai PNG di ``data/banners`` supaya satu layanan hanya
digambar sekali. Bila Pillow tidak tersedia, pemanggil tetap menampilkan layar
teks biasa (fungsi mengembalikan ``None``).
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any, Mapping

from config import BASE_DIR
from services import pricing, receipts
from utils.helpers import format_price

logger = logging.getLogger(__name__)

BANNER_DIR = Path(BASE_DIR) / "data" / "banners"
WIDTH, HEIGHT = 1280, 720

# Warna dasar banner.
_BG_TOP = (10, 16, 32)
_BG_BOTTOM = (24, 38, 66)
_ACCENT = (255, 196, 61)
_WHITE = (245, 248, 255)
_MUTED = (168, 182, 208)


def _wrap(draw, font, text: str, max_width: int, limit: int = 3) -> "list[str]":
    words = str(text or "").split()
    lines: "list[str]" = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if not current or draw.textlength(trial, font=font) <= max_width:
            current = trial
            continue
        lines.append(current)
        current = word
        if len(lines) >= limit:
            break
    if current and len(lines) < limit:
        lines.append(current)
    return lines


def _cache_path(service: Mapping[str, Any], settings: Mapping[str, Any]) -> Path:
    raw = "|".join(
        str(part or "")
        for part in (
            service.get("id"),
            service.get("name"),
            service.get("category_name"),
            service.get("provider_rate"),
            service.get("manual_price"),
            service.get("avg_time"),
            settings.get("markup_percent"),
            settings.get("markup_fixed"),
        )
    )
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
    return BANNER_DIR / f"svc_{service.get('id') or 'x'}_{digest}.png"


def service_banner(
    service: Mapping[str, Any], settings: Mapping[str, Any]
) -> "Path | None":
    """Buat (atau pakai ulang) banner layanan; ``None`` bila tidak bisa."""

    try:
        if not receipts.ensure_pillow():
            return None
        from PIL import Image, ImageDraw  # noqa: PLC0415 - Pillow opsional

        path = _cache_path(service, settings)
        if path.exists() and path.stat().st_size > 0:
            return path
        BANNER_DIR.mkdir(parents=True, exist_ok=True)

        image = Image.new("RGB", (WIDTH, HEIGHT), _BG_TOP)
        draw = ImageDraw.Draw(image)
        for y in range(HEIGHT):
            ratio = y / max(1, HEIGHT - 1)
            color = tuple(
                int(_BG_TOP[i] + (_BG_BOTTOM[i] - _BG_TOP[i]) * ratio)
                for i in range(3)
            )
            draw.line([(0, y), (WIDTH, y)], fill=color)

        # Aksen dekoratif: garis atas dan lingkaran tipis di kanan.
        draw.rectangle([0, 0, WIDTH, 8], fill=_ACCENT)
        draw.ellipse([WIDTH - 320, -140, WIDTH + 120, 300], outline=(50, 72, 116), width=3)
        draw.ellipse([WIDTH - 220, 360, WIDTH + 60, 640], outline=(42, 62, 100), width=2)

        store = str(settings.get("bot_name") or "PENELSSMSTORE").strip()
        category = str(service.get("category_name") or "LAYANAN").strip().upper()
        draw.text((70, 60), store.upper(), font=receipts._font(26, bold=True), fill=_ACCENT)
        draw.text((70, 104), "LAYANAN SMM", font=receipts._font(20), fill=_MUTED)
        draw.rounded_rectangle([70, 156, 70 + 22 + len(category) * 13, 206], radius=10, fill=(34, 48, 78))
        draw.text((86, 170), category[:38], font=receipts._font(20, bold=True), fill=_WHITE)

        name_lines = _wrap(draw, receipts._font(52, bold=True), service.get("name"), WIDTH - 140)
        y = 240
        for line in name_lines:
            draw.text((70, y), line, font=receipts._font(52, bold=True), fill=_WHITE)
            y += 64

        unit = format_price(pricing.service_unit_price(service, settings))
        draw.text((70, 470), "HARGA / 1.000", font=receipts._font(22), fill=_MUTED)
        draw.text((70, 500), unit, font=receipts._font(58, bold=True), fill=_ACCENT)

        info = (
            f"Min {int(service.get('min_order') or 1):,}  |  "
            f"Max {int(service.get('max_order') or 0):,}  |  "
            f"Estimasi {str(service.get('avg_time') or '-')}"
        ).replace(",", ".")
        draw.text((70, 610), info, font=receipts._font(24), fill=_WHITE)

        description = str(service.get("description") or "").strip()
        if description:
            desc_lines = _wrap(draw, receipts._font(22), description, 500, limit=3)
            dy = 470
            for line in desc_lines:
                draw.text((700, dy), line, font=receipts._font(22), fill=_MUTED)
                dy += 32

        draw.text(
            (WIDTH - 250, HEIGHT - 50),
            "Pesan langsung di bot",
            font=receipts._font(20, bold=True),
            fill=_ACCENT,
        )
        image.save(path, format="PNG", optimize=True)
        return path
    except Exception:  # noqa: BLE001 - banner tidak boleh menggagalkan menu
        logger.warning("Banner layanan gagal dibuat.", exc_info=True)
        return None


__all__ = ["service_banner"]
