"""Helper umum: format uang, waktu, pagination, dan render pesan."""

from __future__ import annotations

import html
import logging
import math
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Iterable, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from telegram import InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.error import BadRequest

from config import TIMEZONE

logger = logging.getLogger(__name__)

try:
    LOCAL_TZ = ZoneInfo(TIMEZONE)
except ZoneInfoNotFoundError:  # mis. Termux tanpa paket tzdata
    LOCAL_TZ = timezone.utc
    logger.warning("Timezone %s tidak ditemukan, memakai UTC.", TIMEZONE)

MAX_MESSAGE = 3800


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def utc_iso(value: "datetime | None" = None) -> str:
    dt = value or now_utc()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def parse_dt(value: Any) -> "datetime | None":
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value))
        except (TypeError, ValueError):
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def local_dt(value: Any) -> "datetime | None":
    dt = parse_dt(value)
    return dt.astimezone(LOCAL_TZ) if dt else None


def fmt_dt(value: Any, fmt: str = "%d/%m/%Y %H:%M") -> str:
    dt = local_dt(value)
    return dt.strftime(fmt) if dt else "-"


def to_decimal(value: Any, default: str = "0") -> Decimal:
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        try:
            return Decimal(default)
        except InvalidOperation:  # pragma: no cover - default selalu valid
            return Decimal("0")


def format_rupiah(value: Any) -> str:
    """Rp 12.500 (dibulatkan ke rupiah, tanpa pembulatan merugikan)."""

    amount = to_decimal(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    sign = "-" if amount < 0 else ""
    return f"{sign}Rp {abs(int(amount)):,}".replace(",", ".")


def format_price(value: Any) -> str:
    """Harga boleh punya 2 desimal (Rp 1.250,50)."""

    amount = to_decimal(value)
    if amount == amount.to_integral_value():
        return format_rupiah(amount)
    text = f"{amount:,.2f}"
    text = text.replace(",", "_").replace(".", ",").replace("_", ".")
    return f"Rp {text}"


def esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def clip(value: Any, limit: int = 300) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def clip_html(value: Any, limit: int = 300) -> str:
    """Potong SETELAH escape agar tag HTML tidak terbelah."""

    return clip(esc(value), limit)


def paginate(
    items: Sequence[Any], page: int, per_page: int
) -> "tuple[list[Any], int, int, int]":
    """Kembalikan (halaman_items, page_aman, total_halaman, total_item)."""

    total = len(items)
    pages = max(1, math.ceil(total / per_page)) if total else 1
    page = max(0, min(int(page), pages - 1))
    start = page * per_page
    return list(items[start : start + per_page]), page, pages, total


def chunked(items: Iterable[Any], size: int) -> list[list[Any]]:
    data = list(items)
    return [data[i : i + size] for i in range(0, len(data), size)]


async def render(
    query,
    text: str,
    kb: "InlineKeyboardMarkup | None" = None,
    parse_mode: str = ParseMode.HTML,
) -> None:
    """Edit pesan callback; jika tidak bisa (mis. pesan foto) kirim pesan baru."""

    if len(text) > MAX_MESSAGE:
        text = text[: MAX_MESSAGE - 1] + "…"

    # Pesan lama bisa tidak tersedia (lebih dari 48 jam / dihapus).
    if query.message is None:
        user = getattr(query, "from_user", None)
        if user is not None:
            await query.bot.send_message(
                chat_id=user.id,
                text=text,
                reply_markup=kb,
                parse_mode=parse_mode,
                disable_web_page_preview=True,
            )
        return

    try:
        await query.edit_message_text(
            text,
            reply_markup=kb,
            parse_mode=parse_mode,
            disable_web_page_preview=True,
        )
        return
    except BadRequest as exc:
        message = str(exc).lower()
        if "not modified" in message:
            return
        logger.debug("Edit pesan gagal (%s), kirim pesan baru.", exc)

    try:
        await query.message.delete()
    except Exception:  # noqa: BLE001 - pesan lama boleh gagal dihapus
        pass
    await query.message.chat.send_message(
        text,
        reply_markup=kb,
        parse_mode=parse_mode,
        disable_web_page_preview=True,
    )


async def safe_answer(query, text: str = "", show_alert: bool = False) -> None:
    try:
        await query.answer(text=text, show_alert=show_alert)
    except Exception:  # noqa: BLE001 - callback lama bisa kedaluwarsa
        pass
