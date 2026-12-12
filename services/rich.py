"""Kirim rich message Telegram (tabel asli) lewat Bot API langsung.

``python-telegram-bot`` 21.6 belum punya rich message, karena fitur ini baru
ada di Bot API 10.1. Jadi modul ini memanggil HTTP Telegram sendiri dengan
token yang sudah dipakai bot. Bila Telegram menolak, pemanggil kembali ke
tampilan teks biasa.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping

import httpx

logger = logging.getLogger(__name__)

_API_URL = "https://api.telegram.org/bot{token}/{method}"
_TIMEOUT = 15.0


class RichMessageError(RuntimeError):
    """Rich message gagal dikirim atau diedit."""


def _markup(reply_markup: Any) -> "Any | None":
    if reply_markup is None:
        return None
    to_dict = getattr(reply_markup, "to_dict", None)
    return to_dict() if callable(to_dict) else reply_markup


async def _call(token: str, method: str, payload: Mapping[str, Any]) -> Any:
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            response = await client.post(
                _API_URL.format(token=token, method=method), json=payload
            )
    except Exception as exc:  # noqa: BLE001 - jaringan/Telegram gagal
        raise RichMessageError(f"Tidak bisa menghubungi Telegram: {exc}") from exc

    try:
        data = response.json()
    except ValueError as exc:
        raise RichMessageError(
            f"Balasan Telegram bukan JSON (HTTP {response.status_code})."
        ) from exc

    if not data.get("ok"):
        raise RichMessageError(
            str(data.get("description") or f"HTTP {response.status_code}")
        )
    return data.get("result")


async def send(
    bot: Any,
    chat_id: int,
    html: str,
    reply_markup: Any = None,
) -> Any:
    """Kirim rich message berisi HTML (boleh tabel) ke satu chat."""

    payload: "dict[str, Any]" = {
        "chat_id": int(chat_id),
        "rich_message": {"html": html},
    }
    markup = _markup(reply_markup)
    if markup is not None:
        payload["reply_markup"] = markup
    return await _call(str(bot.token), "sendRichMessage", payload)


async def edit(
    bot: Any,
    chat_id: int,
    message_id: int,
    html: str,
    reply_markup: Any = None,
) -> Any:
    """Ganti isi pesan lama menjadi rich message dengan HTML baru."""

    payload: "dict[str, Any]" = {
        "chat_id": int(chat_id),
        "message_id": int(message_id),
        "rich_message": {"html": html},
    }
    markup = _markup(reply_markup)
    if markup is not None:
        payload["reply_markup"] = markup
    return await _call(str(bot.token), "editMessageText", payload)
