"""Notifikasi ke pelanggan dan admin (selalu aman dari error Telegram)."""

from __future__ import annotations

import asyncio
import html
import logging
from typing import Any

from telegram import Bot, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError

from config import ADMIN_IDS
from services import chatlog
from utils.helpers import clip_html_text
from utils.throttle import wait_turn

logger = logging.getLogger(__name__)

# Batas aman di bawah 4096 karakter; tag HTML ikut dihitung oleh clip_html_text.
MAX_NOTIFY_CHARS = 4000

# Broadcast: jeda kecil per pesan + jeda lebih panjang tiap beberapa pesan.
BROADCAST_DELAY = 0.06
BROADCAST_BATCH_SIZE = 20
BROADCAST_BATCH_PAUSE = 1.0
PROGRESS_EVERY = 25

# Pesan yang ditolak Telegram karena tag/entity HTML tidak valid.
_PARSE_ERROR_HINTS = (
    "can't parse entities",
    "can't find end tag",
    "unsupported start tag",
    "unmatched end tag",
    "unexpected end tag",
)


def _parse_error(exc: BadRequest) -> bool:
    message = str(exc).lower()
    return any(hint in message for hint in _PARSE_ERROR_HINTS)


def clean_targets(telegram_ids: "list[int] | None") -> "list[int]":
    """Buang ID kosong/tidak valid & duplikat dari daftar tujuan broadcast."""

    seen: "set[int]" = set()
    targets: "list[int]" = []
    for value in telegram_ids or []:
        try:
            chat_id = int(value)
        except (TypeError, ValueError):
            continue
        if chat_id <= 0 or chat_id in seen:
            continue
        seen.add(chat_id)
        targets.append(chat_id)
    return targets


async def _deliver(
    bot: Bot,
    chat_id: "int | str",
    text: str,
    kb: "InlineKeyboardMarkup | None",
) -> None:
    """Kirim satu pesan HTML lalu catat ke riwayat chat."""

    await wait_turn(chat_id)
    message = await bot.send_message(
        chat_id=chat_id,
        text=text,
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )
    await chatlog.record_out(
        chat_id, "notif", text, getattr(message, "message_id", None)
    )


async def send(
    bot: Bot,
    chat_id: "int | str | None",
    text: str,
    kb: "InlineKeyboardMarkup | None" = None,
) -> bool:
    if not chat_id:
        return False
    if len(text) > MAX_NOTIFY_CHARS:
        # Dipotong setelah escape agar tag/entity HTML tidak terbelah.
        text = clip_html_text(text, MAX_NOTIFY_CHARS)
    try:
        await _deliver(bot, chat_id, text, kb)
        return True
    except Forbidden:
        logger.warning("Penerima %s memblokir bot.", chat_id)
    except TelegramError as exc:
        logger.warning("Gagal kirim pesan ke %s: %s", chat_id, exc)
    return False


async def notify_admins(
    bot: Bot, text: str, kb: "InlineKeyboardMarkup | None" = None
) -> int:
    sent = 0
    for admin_id in ADMIN_IDS:
        if await send(bot, admin_id, text, kb):
            sent += 1
    return sent


async def notify_user(
    bot: Bot,
    telegram_id: "int | None",
    text: str,
    kb: "InlineKeyboardMarkup | None" = None,
) -> bool:
    return await send(bot, telegram_id, text, kb)


async def _broadcast_one(bot: Bot, chat_id: int, text: str) -> str:
    """Kirim satu pesan broadcast; kembalikan ``ok``/``plain``/``failed``.

    Telegram menolak seluruh pesan bila HTML tidak valid (mis. teks berisi
    ``<3``). Untuk broadcast, pesan seperti itu dikirim ulang sebagai teks
    biasa yang sudah di-escape supaya pengguna tetap menerimanya.
    """

    try:
        await _deliver(bot, chat_id, text, None)
        return "ok"
    except Forbidden:
        logger.warning("Penerima %s memblokir bot.", chat_id)
    except RetryAfter as exc:
        delay = min(float(getattr(exc, "retry_after", 1) or 1), 30.0)
        logger.warning(
            "Telegram membatasi pengiriman ke %s; menunggu %.0f detik.",
            chat_id,
            delay,
        )
        await asyncio.sleep(delay)
        try:
            await _deliver(bot, chat_id, text, None)
            return "ok"
        except TelegramError as retry_exc:
            logger.warning("Gagal kirim ulang broadcast ke %s: %s", chat_id, retry_exc)
    except BadRequest as exc:
        if _parse_error(exc):
            try:
                await _deliver(bot, chat_id, html.escape(text), None)
                return "plain"
            except TelegramError as plain_exc:
                logger.warning(
                    "Gagal kirim teks biasa broadcast ke %s: %s", chat_id, plain_exc
                )
        else:
            logger.warning("Gagal kirim broadcast ke %s: %s", chat_id, exc)
    except TelegramError as exc:
        logger.warning("Gagal kirim broadcast ke %s: %s", chat_id, exc)
    return "failed"


async def broadcast(
    bot: Bot,
    telegram_ids: "list[int]",
    text: str,
    on_progress: "Any | None" = None,
) -> "tuple[int, int, int]":
    """Kirim pesan massal dengan jeda anti-flood.

    Mengembalikan ``(terkirim, gagal, teks_biasa)``. ``teks_biasa`` adalah
    bagian dari ``terkirim`` yang harus dikirim tanpa HTML karena tag/entity
    pesan ditolak Telegram. ``on_progress(done, total, ok, failed)`` dipanggil
    berkala agar panel admin bisa menampilkan progres.
    """

    targets = clean_targets(telegram_ids)
    total = len(targets)
    ok = 0
    failed = 0
    plain = 0
    for index, chat_id in enumerate(targets, start=1):
        status = await _broadcast_one(bot, chat_id, text)
        if status == "failed":
            failed += 1
        else:
            ok += 1
            if status == "plain":
                plain += 1
        if on_progress is not None and (index % PROGRESS_EVERY == 0 or index == total):
            try:
                await on_progress(index, total, ok, failed)
            except Exception:  # noqa: BLE001 - progres tidak boleh menghentikan broadcast
                logger.debug("Callback progres broadcast gagal.", exc_info=True)
        if index % BROADCAST_BATCH_SIZE == 0:
            await asyncio.sleep(BROADCAST_BATCH_PAUSE)
        else:
            await asyncio.sleep(BROADCAST_DELAY)
    return ok, failed, plain
