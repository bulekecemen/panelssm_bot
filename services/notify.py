"""Notifikasi ke pelanggan dan admin (selalu aman dari error Telegram)."""

from __future__ import annotations

import logging

from telegram import Bot, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.error import Forbidden, TelegramError

from config import ADMIN_IDS
from services import chatlog
from utils.helpers import clip_html_text
from utils.throttle import wait_turn

logger = logging.getLogger(__name__)

# Batas aman di bawah 4096 karakter; tag HTML ikut dihitung oleh clip_html_text.
MAX_NOTIFY_CHARS = 4000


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
    await wait_turn(chat_id)
    try:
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


async def broadcast(
    bot: Bot, telegram_ids: "list[int]", text: str
) -> "tuple[int, int]":
    """Kirim pesan massal dengan jeda agar tidak kena flood limit."""

    import asyncio

    ok = 0
    failed = 0
    for index, chat_id in enumerate(telegram_ids, start=1):
        if await send(bot, chat_id, text):
            ok += 1
        else:
            failed += 1
        if index % 20 == 0:
            await asyncio.sleep(1.0)
        else:
            await asyncio.sleep(0.06)
    return ok, failed
