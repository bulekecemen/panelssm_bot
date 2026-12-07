"""Pembatas laju kirim pesan per chat Telegram.

Telegram membatasi sekitar satu pesan per detik per chat (dan puluhan pesan
per detik secara global). Bot ini mengirim layar baru setiap tombol ditekan,
jadi tanpa jeda ketukan beruntun bisa berujung HTTP 429 dan pesan hilang.

Kunci disimpan per event loop supaya aman ketika selfcheck menjalankan loop
baru, dan hanya menyimpan satu entri per chat.
"""

from __future__ import annotations

import asyncio
import logging
import time

logger = logging.getLogger(__name__)

# Sedikit di atas 1 detik agar tidak tepat di batas Telegram.
MIN_INTERVAL = 1.05
_MAX_KEYS = 2000
_STALE_AFTER = 300.0

_locks: "dict[tuple[int, str], asyncio.Lock]" = {}
_last_sent: "dict[tuple[int, str], float]" = {}


def _key(chat_id: "int | str") -> "tuple[int, str]":
    return (id(asyncio.get_running_loop()), str(chat_id))


async def wait_turn(chat_id: "int | str | None", min_interval: float = MIN_INTERVAL) -> None:
    """Tunggu sampai chat ini boleh menerima pesan berikutnya.

    Pemanggilan pertama tidak menunggu. Pemanggilan berikutnya untuk chat yang
    sama diberi jeda ``min_interval`` detik, dan antrean per chat diserialkan
    oleh ``asyncio.Lock`` sehingga dua handler tidak mengirim bersamaan.
    """

    if chat_id is None or min_interval <= 0:
        return

    key = _key(chat_id)
    lock = _locks.setdefault(key, asyncio.Lock())
    async with lock:
        remaining = min_interval - (time.monotonic() - _last_sent.get(key, 0.0))
        if remaining > 0:
            await asyncio.sleep(remaining)
        _last_sent[key] = time.monotonic()

    if len(_last_sent) > _MAX_KEYS:
        _prune()


def _prune() -> None:
    """Buang catatan chat yang sudah lama tidak mengirim pesan."""

    cutoff = time.monotonic() - _STALE_AFTER
    for key, stamp in list(_last_sent.items()):
        if stamp >= cutoff:
            continue
        lock = _locks.get(key)
        if lock is not None and lock.locked():
            continue
        _last_sent.pop(key, None)
        _locks.pop(key, None)
