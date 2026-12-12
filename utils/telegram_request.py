"""Pengendali laju permintaan ke Telegram untuk SELURUH fitur bot.

Masalah yang diselesaikan: bot mengirim layar, notifikasi, dan struk dari
banyak jalur berbeda (handler, service, scheduler). Tanpa satu pengendali
terpusat, ketukan tombol beruntun bisa mengirim puluhan permintaan sekaligus
dan Telegram membalas HTTP 429 ``RetryAfter`` ("Flood control exceeded").

Modul ini membungkus lapisan HTTP python-telegram-bot, jadi semua metode
(``send_message``, ``edit_message_text``, ``send_photo``, ``answer_callback_query``,
dan seterusnya) otomatis ikut aturan yang sama:

* Jeda global: maksimal ``MAX_REQUESTS_PER_SECOND`` permintaan per detik.
* Jeda per chat: maksimal satu kiriman tiap ``CHAT_MIN_INTERVAL`` detik.
* Saat Telegram membalas 429, SEMUA permintaan ditahan sampai waktu yang
  diberikan Telegram lewat, lalu permintaan yang ditolak dicoba ulang
  sebanyak ``MAX_RETRIES`` kali. Tidak ada percobaan sebelum waktunya.
* Retry hanya untuk ``RetryAfter``. Error lain (pesan tidak berubah, pesan
  sudah dihapus, jaringan) tidak diulang di sini supaya tidak ada pesan ganda.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from telegram.error import RetryAfter
from telegram.request import HTTPXRequest

logger = logging.getLogger(__name__)

# Sedikit di bawah batas aman Telegram (~30 permintaan/detik secara global).
MAX_REQUESTS_PER_SECOND = 20.0
GLOBAL_INTERVAL = 1.0 / MAX_REQUESTS_PER_SECOND
# Jeda per chat hanya untuk mencegah ledakan kiriman. Layar menu sudah punya
# jeda sendiri di utils.throttle (1,05 detik), jadi nilai ini kecil supaya
# navigasi tidak terasa lambat.
CHAT_MIN_INTERVAL = 0.3
# Batas percobaan ulang untuk satu permintaan yang kena RetryAfter.
MAX_RETRIES = 2
# Tunggu lebih lama dari ini berarti bot sedang dibatasi berat. Permintaan
# dilempar ke pemanggil (yang sudah menangani error) daripada menahan handler
# sampai satu jam.
MAX_WAIT_SECONDS = 120.0

# Metode yang mengirim/mengubah pesan di satu chat dan perlu jeda per chat.
_CHAT_METHODS = frozenset(
    {
        "sendMessage",
        "sendPhoto",
        "sendDocument",
        "sendVideo",
        "sendAnimation",
        "sendAudio",
        "sendVoice",
        "sendMediaGroup",
        "sendLocation",
        "sendContact",
        "editMessageText",
        "editMessageCaption",
        "editMessageMedia",
        "editMessageReplyMarkup",
        "forwardMessage",
        "copyMessage",
    }
)


class _State:
    """Status pembatas untuk satu event loop."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.next_global = 0.0
        self.blocked_until = 0.0
        self.chat_until: "dict[str, float]" = {}
        self.chat_locks: "dict[str, asyncio.Lock]" = {}


_STATES: "dict[int, _State]" = {}


def _state() -> _State:
    loop_id = id(asyncio.get_running_loop())
    state = _STATES.get(loop_id)
    if state is None:
        state = _State()
        _STATES[loop_id] = state
    return state


def _method_name(url: str) -> str:
    return str(url).rstrip("/").rsplit("/", 1)[-1]


def _chat_key(request_data: Any) -> "str | None":
    params = getattr(request_data, "parameters", None)
    if not params:
        return None
    value = params.get("chat_id")
    if value is None:
        return None
    return str(value)


async def _wait_gate(state: _State) -> None:
    """Tunggu sampai larangan global dari Telegram berakhir."""

    while True:
        remaining = state.blocked_until - time.monotonic()
        if remaining <= 0:
            return
        await asyncio.sleep(min(remaining, 5.0))


async def pace(url: str, request_data: Any = None) -> None:
    """Tunggu giliran sebelum satu permintaan dikirim ke Telegram."""

    method = _method_name(url)
    chat = _chat_key(request_data) if method in _CHAT_METHODS else None
    state = _state()

    if chat is not None:
        # Satu antrean per chat: kiriman ke chat yang sama tidak bertumpuk.
        lock = state.chat_locks.get(chat)
        if lock is None:
            lock = asyncio.Lock()
            state.chat_locks[chat] = lock
        async with lock:
            await _pace_global(state)
            remaining = state.chat_until.get(chat, 0.0) - time.monotonic()
            if remaining > 0:
                await asyncio.sleep(remaining)
            state.chat_until[chat] = time.monotonic() + CHAT_MIN_INTERVAL
        return

    await _pace_global(state)


async def _pace_global(state: _State) -> None:
    async with state.lock:
        now = time.monotonic()
        start = max(now, state.next_global, state.blocked_until)
        state.next_global = start + GLOBAL_INTERVAL
        delay = start - now
    if delay > 0:
        await asyncio.sleep(delay)
    await _wait_gate(state)


def block_for(seconds: float) -> None:
    """Tahan semua permintaan selama ``seconds`` (dari Telegram)."""

    if seconds <= 0:
        return
    state = _state()
    state.blocked_until = max(state.blocked_until, time.monotonic() + seconds)


def blocked_seconds() -> float:
    """Sisa waktu larangan global (0 bila tidak diblokir)."""

    state = _state()
    return max(0.0, state.blocked_until - time.monotonic())


class ThrottledRequest(HTTPXRequest):
    """``HTTPXRequest`` dengan pengendali laju dan penanganan ``RetryAfter``."""

    async def do_request(  # type: ignore[override]
        self, url: str, method: str, request_data: Any = None, **kwargs: Any
    ) -> "tuple[int, bytes]":
        method_name = _method_name(url)
        chat = _chat_key(request_data)
        attempt = 0
        await pace(url, request_data)

        while True:
            try:
                return await super().do_request(
                    url=url, method=method, request_data=request_data, **kwargs
                )
            except RetryAfter as exc:
                wait = max(0.0, float(exc.retry_after.total_seconds()))
                attempt += 1
                block_for(wait)
                logger.warning(
                    "Telegram membatasi laju (%s, chat %s): tunggu %.0f detik "
                    "(percobaan %s/%s).",
                    method_name,
                    chat or "-",
                    wait,
                    attempt,
                    MAX_RETRIES,
                )
                if attempt > MAX_RETRIES or wait > MAX_WAIT_SECONDS:
                    raise
                await _wait_gate(_state())
                await pace(url, request_data)


__all__ = [
    "CHAT_MIN_INTERVAL",
    "MAX_REQUESTS_PER_SECOND",
    "ThrottledRequest",
    "block_for",
    "blocked_seconds",
    "pace",
]
