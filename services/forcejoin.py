"""Syarat bergabung ke Channel Store & Channel Testimoni.

Pengaturan dibaca dari tabel ``settings`` (Menu Admin → Pengaturan Bot) dengan
cadangan dari environment. Pemeriksaan memakai Telegram Bot API setiap kali
diminta, jadi pengguna yang keluar dari channel langsung kehilangan akses.

Aturan aman: kegagalan memeriksa TIDAK pernah membuka akses.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any, Mapping

from telegram.constants import ChatMemberStatus

from config import (
    STORE_CHANNEL_ID,
    STORE_CHANNEL_URL,
    TESTIMONI_CHANNEL_ID,
    TESTIMONI_CHANNEL_URL,
    is_admin,
)

logger = logging.getLogger(__name__)

ENABLED_KEY = "force_join_enabled"

# Cache singkat untuk hasil "sudah bergabung" saja.
# Hasil "belum bergabung" dan error tidak disimpan, jadi user yang baru join
# atau baru keluar langsung terlihat statusnya.
JOIN_CACHE_SECONDS = 30
_JOIN_CACHE: "dict[tuple[str, int], float]" = {}
_JOIN_CACHE_MAX = 5000

# Status yang dianggap sudah bergabung. LEFT dan KICKED (BANNED) tidak.
JOINED_STATUSES = frozenset(
    {
        ChatMemberStatus.MEMBER,
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.OWNER,
    }
)

_USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,31}$")

# (kunci, label, emoji, kolom ID, kolom URL, cadangan ID, cadangan URL)
CHANNELS: "tuple[tuple[str, str, str, str, str, str, str], ...]" = (
    (
        "store",
        "Channel Store",
        "📢",
        "store_channel_id",
        "store_channel_url",
        STORE_CHANNEL_ID,
        STORE_CHANNEL_URL,
    ),
    (
        "testimoni",
        "Channel Testimoni",
        "⭐",
        "testimoni_channel_id",
        "testimoni_channel_url",
        TESTIMONI_CHANNEL_ID,
        TESTIMONI_CHANNEL_URL,
    ),
)


def parse_chat_id(raw: Any) -> "str | None":
    """Ubah input admin menjadi ID/username channel, atau ``None`` bila salah.

    Menerima ``-100…``, ``@namachannel``, atau ``t.me/namachannel``.
    """

    value = str(raw or "").strip()
    if not value:
        return None
    value = value.replace("https://", "").replace("http://", "").strip()
    if value.startswith("t.me/"):
        value = value[len("t.me/") :]
    value = value.split("?", 1)[0].strip().strip("/")
    if not value:
        return None
    if value.lstrip("-").isdigit():
        number = int(value)
        return str(number) if number < 0 else None
    username = value.lstrip("@")
    if _USERNAME_RE.match(username):
        return f"@{username}"
    return None


def parse_channel_url(raw: Any) -> "str | None":
    """URL tombol bergabung; harus ``https://t.me/…`` atau ``https://telegram.me/…``."""

    value = str(raw or "").strip()
    if not value:
        return None
    if value.startswith("@"):
        value = f"https://t.me/{value[1:]}"
    if any(char.isspace() for char in value):
        return None
    lowered = value.lower()
    if not lowered.startswith(("https://t.me/", "https://telegram.me/")):
        return None
    if len(value) > 200:
        return None
    return value


def is_enabled(settings: Mapping[str, Any]) -> bool:
    return str(settings.get(ENABLED_KEY) or "0").strip() == "1"


def channels(settings: Mapping[str, Any]) -> "list[dict[str, str]]":
    """Daftar channel yang wajib diikuti; channel tanpa ID dilewati."""

    result: "list[dict[str, str]]" = []
    for key, label, emoji, id_key, url_key, env_id, env_url in CHANNELS:
        chat_id = parse_chat_id(settings.get(id_key)) or parse_chat_id(env_id)
        if not chat_id:
            continue
        url = (
            parse_channel_url(settings.get(url_key))
            or parse_channel_url(env_url)
            or (f"https://t.me/{chat_id[1:]}" if chat_id.startswith("@") else "")
        )
        result.append(
            {
                "key": key,
                "label": label,
                "emoji": emoji,
                "chat_id": chat_id,
                "url": url,
            }
        )
    return result


def is_ready(settings: Mapping[str, Any]) -> bool:
    """True bila syarat bergabung aktif dan minimal satu channel terisi."""

    return is_enabled(settings) and bool(channels(settings))


def is_required_for(settings: Mapping[str, Any], user_id: int) -> bool:
    """True bila pengguna ini wajib bergabung.

    Admin dan owner (``ADMIN_IDS``) tidak pernah diwajibkan, jadi pemilik bot
    tetap bisa mengelola bot walau belum bergabung ke channel.
    """

    if is_admin(user_id):
        return False
    return is_ready(settings)


def _cache_already_joined(chat_id: str, user_id: int) -> bool:
    key = (str(chat_id), int(user_id))
    stamp = _JOIN_CACHE.get(key)
    if stamp is None:
        return False
    if time.monotonic() - stamp > JOIN_CACHE_SECONDS:
        _JOIN_CACHE.pop(key, None)
        return False
    return True


def _cache_mark_joined(chat_id: str, user_id: int) -> None:
    if len(_JOIN_CACHE) >= _JOIN_CACHE_MAX:
        _JOIN_CACHE.clear()
    _JOIN_CACHE[(str(chat_id), int(user_id))] = time.monotonic()


async def is_joined(
    bot: Any, chat_id: str, user_id: int, use_cache: bool = True
) -> "tuple[bool, str | None]":
    """``(sudah bergabung, pesan error)``. Error = jangan beri akses.

    Hasil positif disimpan paling lama ``JOIN_CACHE_SECONDS`` detik agar tombol
    menu tidak memanggil Telegram berulang kali. Hasil negatif selalu baru.
    """

    if use_cache and _cache_already_joined(chat_id, user_id):
        return True, None
    try:
        member = await bot.get_chat_member(chat_id=chat_id, user_id=int(user_id))
    except Exception as exc:  # noqa: BLE001 - jaringan/izin/ID salah
        logger.info("Gagal memeriksa anggota %s: %s", chat_id, exc)
        return False, str(exc)[:200]
    status = getattr(member, "status", None)
    joined = status in JOINED_STATUSES
    if use_cache and joined:
        _cache_mark_joined(chat_id, user_id)
    return joined, None


async def check(
    bot: Any, settings: Mapping[str, Any], user_id: int, use_cache: bool = True
) -> "dict[str, Any]":
    """Periksa semua channel wajib.

    Hasil: ``{"required": bool, "joined": bool, "missing": [dict],
    "errors": [str]}``. ``joined`` hanya True bila semua channel valid.
    """

    required = is_required_for(settings, user_id)
    result: "dict[str, Any]" = {
        "required": required,
        "joined": True,
        "missing": [],
        "errors": [],
        "admin": is_admin(user_id),
        "enabled": is_enabled(settings),
        "has_channel": bool(channels(settings)),
    }
    if not required:
        return result

    for item in channels(settings):
        ok, error = await is_joined(
            bot, item["chat_id"], user_id, use_cache=use_cache
        )
        if ok:
            continue
        result["joined"] = False
        result["missing"].append(item)
        if error:
            result["errors"].append(f"{item['label']}: {error}")
    return result
