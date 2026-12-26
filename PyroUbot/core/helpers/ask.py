"""Pengganti ``Client.ask`` ala pyromod tanpa paket tambahan.

Dipakai modul pembuatan userbot (nomor, OTP, password 2FA), dukungan, dan
pembayaran untuk menunggu balasan pengguna pada chat tertentu.
"""

from __future__ import annotations

import asyncio
from typing import Any

from pyrogram import Client, filters

# Kunci: (objek klien, chat_id). Memakai objek klien (bukan id-nya) supaya
# tidak bentrok saat objek lama dibebaskan lalu alamat memorinya dipakai ulang.
_waiters: "dict[tuple[Any, int], asyncio.Future]" = {}


def resolve_ask(client: Any, message: Any) -> bool:
    """Selesaikan penantian chat ini dengan pesan masuk (True bila ada)."""

    chat = getattr(message, "chat", None)
    key = (client, int(getattr(chat, "id", 0) or 0))
    future = _waiters.get(key)
    if future is None or future.done():
        return False
    future.set_result(message)
    return True


async def _ask_filter(_, client, message):
    future = _waiters.get((client, int(message.chat.id)))
    return future is not None and not future.done()


async def _ask_handler(client, message):
    resolve_ask(client, message)


def install_ask() -> None:
    """Pasang ``Client.ask(chat_id, text, timeout=30, **kwargs)``."""

    async def ask(self, chat_id, text, timeout: float = 30, **kwargs):
        from pyrogram.handlers import MessageHandler

        key = (self, int(chat_id))
        existing = _waiters.get(key)
        if existing is not None and not existing.done():
            raise RuntimeError(
                "Masih ada pertanyaan yang menunggu jawaban di chat ini."
            )
        future = asyncio.get_running_loop().create_future()
        _waiters[key] = future
        try:
            # Group -2 berjalan sebelum handler perintah (group -1 / 0), jadi
            # balasan tidak ikut diproses sebagai perintah. Satu handler per
            # klien cukup; filternya hanya cocok bila ada penantian di chat itu.
            if not getattr(self, "_ask_handler_ready", False):
                self.add_handler(MessageHandler(_ask_handler, _ask_filter), -2)
                self._ask_handler_ready = True
            await self.send_message(chat_id, text, **kwargs)
            return await asyncio.wait_for(future, timeout=timeout)
        finally:
            _waiters.pop(key, None)

    Client.ask = ask
