"""Kirim rich message Telegram (tabel asli) lewat Bot API langsung.

``python-telegram-bot`` 21.6 belum punya rich message, karena fitur ini baru
ada di Bot API 10.1. Jadi modul ini memanggil HTTP Telegram sendiri dengan
token yang sudah dipakai bot. Bila Telegram menolak, pemanggil kembali ke
tampilan teks biasa.
"""

from __future__ import annotations

import json
import logging
import mimetypes
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_API_URL = "https://api.telegram.org/bot{token}/{method}"
_TIMEOUT = 15.0

# Nama field unggahan untuk banner lokal (dipanggil dari HTML: attach://...).
PHOTO_FIELD = "banner_file"


class RichMessageError(RuntimeError):
    """Rich message gagal dikirim."""


def _markup(reply_markup: Any) -> "Any | None":
    if reply_markup is None:
        return None
    to_dict = getattr(reply_markup, "to_dict", None)
    return to_dict() if callable(to_dict) else reply_markup


def _rich_message(html: str, media: Any) -> "dict[str, Any]":
    rich: "dict[str, Any]" = {"html": html}
    if media:
        rich["media"] = list(media)
    return rich


def _check(response: httpx.Response) -> Any:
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


async def edit(
    bot: Any,
    chat_id: int,
    message_id: int,
    html: str,
    reply_markup: Any = None,
    media: Any = None,
) -> Any:
    """Ganti rich message yang sudah ada di tempat (tanpa unggah file).

    Dipakai agar layar menu berganti tanpa kirim pesan baru lalu hapus yang
    lama. Banner harus berupa ``file_id`` atau URL; file lokal tidak bisa
    diedit, jadi pemanggil memakai jalur kirim baru.
    """

    rich = _rich_message(html, media)
    markup = _markup(reply_markup)
    payload: "dict[str, Any]" = {
        "chat_id": int(chat_id),
        "message_id": int(message_id),
        "rich_message": rich,
    }
    if markup is not None:
        payload["reply_markup"] = markup
    url = _API_URL.format(token=str(bot.token), method="editMessageText")

    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            response = await client.post(url, json=payload)
    except RichMessageError:
        raise
    except Exception as exc:  # noqa: BLE001 - jaringan/Telegram gagal
        raise RichMessageError(f"Tidak bisa menghubungi Telegram: {exc}") from exc

    return _check(response)


async def send(
    bot: Any,
    chat_id: int,
    html: str,
    reply_markup: Any = None,
    media: Any = None,
    photo: Any = None,
) -> Any:
    """Kirim rich message berisi HTML (boleh tabel) ke satu chat.

    ``media`` = daftar media untuk gambar di dalam HTML. ``photo`` = file lokal
    yang diunggah sekaligus, referensinya memakai ``attach://<PHOTO_FIELD>``.
    """

    rich = _rich_message(html, media)
    markup = _markup(reply_markup)
    url = _API_URL.format(token=str(bot.token), method="sendRichMessage")

    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            if photo is None:
                payload: "dict[str, Any]" = {
                    "chat_id": int(chat_id),
                    "rich_message": rich,
                }
                if markup is not None:
                    payload["reply_markup"] = markup
                response = await client.post(url, json=payload)
            else:
                form = {
                    "chat_id": str(int(chat_id)),
                    "rich_message": json.dumps(rich),
                }
                if markup is not None:
                    form["reply_markup"] = json.dumps(markup)
                path = Path(photo)
                mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
                with path.open("rb") as handle:
                    files = {PHOTO_FIELD: (path.name, handle, mime)}
                    response = await client.post(url, data=form, files=files)
    except RichMessageError:
        raise
    except Exception as exc:  # noqa: BLE001 - jaringan/Telegram gagal
        raise RichMessageError(f"Tidak bisa menghubungi Telegram: {exc}") from exc

    return _check(response)
