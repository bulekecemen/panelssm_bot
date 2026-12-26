import asyncio
import logging
import os
import re

from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.handlers import CallbackQueryHandler, MessageHandler
from pyrogram.types import Message

try:
    from pytgcalls import PyTgCalls
    from pytgcalls import filters as fl
except Exception:  # noqa: BLE001 - panggilan suara opsional
    PyTgCalls = None
    fl = None

from aiohttp import ClientSession

from PyroUbot.config import *

# Jangan mengubah root logger: bot utama sudah mengatur level & handler log.
# Cukup tenangkan library yang berisik.
logger = logging.getLogger("PyroUbot")
logging.getLogger("pyrogram").setLevel(logging.WARNING)
logging.getLogger("pytgcalls").setLevel(logging.WARNING)

_aiosession = None


def get_aiosession() -> ClientSession:
    """ClientSession aiohttp yang dibuat di dalam event loop yang berjalan."""

    global _aiosession
    if _aiosession is None or _aiosession.closed:
        _aiosession = ClientSession()
    return _aiosession

class Bot(Client):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    def on_message(self, filters=None, group=-1):
        def decorator(func):
            self.add_handler(MessageHandler(func, filters), group)
            return func

        return decorator

    def on_callback_query(self, filters=None, group=-1):
        def decorator(func):
            self.add_handler(CallbackQueryHandler(func, filters), group)
            return func

        return decorator

    async def start(self):
        await super().start()

class Ubot(Client):
    __module__ = "pyrogram.client"
    _ubot = []
    _prefix = {}
    _get_my_id = []
    _translate = {}
    _get_my_peer = {}
    # Semua handler dari modul disimpan di sini supaya userbot yang login
    # setelah modul dimuat (atau setelah /restart) tetap mendapat handler.
    _handler_registry = []
    _handler_keys = set()

    def __init__(self, **kwargs):
        # Template pesan PyroUbot memakai tag HTML.
        kwargs.setdefault("parse_mode", ParseMode.HTML)
        super().__init__(**kwargs)
        # Klien placeholder (``ubot = Ubot(name="ubot")``) belum punya API,
        # jadi tidak perlu membuat PyTgCalls.
        self.call_py = (
            PyTgCalls(self) if PyTgCalls is not None and kwargs.get("api_id") else None
        )
        self._handlers_attached = 0

    @staticmethod
    def _callback_location(func):
        """Ambil lokasi fungsi asli di modul (lewati pembungkus _cmd.py)."""

        current = func
        for _ in range(6):
            code = getattr(current, "__code__", None)
            if code is None:
                break
            if not code.co_filename.endswith("_cmd.py"):
                return code.co_filename, code.co_firstlineno
            inner = None
            for cell in getattr(current, "__closure__", None) or ():
                try:
                    value = cell.cell_contents
                except ValueError:
                    continue
                if callable(value) and hasattr(value, "__code__"):
                    inner = value
                    break
            if inner is current:
                break
            current = inner or current
            if current is func:
                break
        code = getattr(current, "__code__", None)
        if code is not None:
            return code.co_filename, code.co_firstlineno
        return None, id(func)

    def on_message(self, filters=None, group=-1):
        def decorator(func):
            filename, line = Ubot._callback_location(func)
            key = (filename, line, group)
            # Modul bisa diimpor ulang; jangan daftarkan handler ganda.
            if key in Ubot._handler_keys:
                return func
            Ubot._handler_keys.add(key)
            Ubot._handler_registry.append((func, filters, group))
            for ub in self._ubot:
                ub.add_handler(MessageHandler(func, filters), group)
                ub._handlers_attached = len(Ubot._handler_registry)
            return func

        return decorator

    def _attach_handlers(self) -> None:
        """Pasang handler modul yang belum terpasang ke klien ini."""

        while self._handlers_attached < len(Ubot._handler_registry):
            func, filters, group = Ubot._handler_registry[self._handlers_attached]
            self.add_handler(MessageHandler(func, filters), group)
            self._handlers_attached += 1

    def set_prefix(self, user_id, prefix):
        self._prefix[user_id] = prefix
    
    async def get_prefix(self, user_id):
        return self._prefix.get(user_id, ["."])

    def cmd_prefix(self, cmd):
        command_re = re.compile(r"([\"'])(.*?)(?<!\\)\1|(\S+)")

        async def func(_, client, message):
            if message.text:
                text = message.text.strip().encode("utf-8").decode("utf-8")
                username = client.me.username or ""
                prefixes = await self.get_prefix(client.me.id)

                if not text:
                    return False

                for prefix in prefixes:
                    if not text.startswith(prefix):
                        continue

                    without_prefix = text[len(prefix):]

                    for command in cmd.split("|"):
                        if not re.match(
                            rf"^(?:{command}(?:@?{username})?)(?:\s|$)",
                            without_prefix,
                            flags=re.IGNORECASE | re.UNICODE,
                        ):
                            continue

                        without_command = re.sub(
                            rf"{command}(?:@?{username})?\s?",
                            "",
                            without_prefix,
                            count=1,
                            flags=re.IGNORECASE | re.UNICODE,
                        )
                        message.command = [command] + [
                            re.sub(r"\\([\"'])", r"\1", m.group(2) or m.group(3) or "")
                            for m in command_re.finditer(without_command)
                        ]

                        return True

                return False

        return filters.create(func)

    async def start(self):
        await super().start()
        if self.call_py is not None:
            try:
                # Panggilan suara opsional: jangan sampai userbot gagal
                # tersambung (atau menunggu lama) karena py-tgcalls.
                await asyncio.wait_for(self.call_py.start(), timeout=20)
            except Exception as exc:  # noqa: BLE001 - panggilan suara opsional
                logger.warning("Panggilan suara (py-tgcalls) gagal start: %s", exc)
        handler = await get_pref(self.me.id)
        if handler:
            self._prefix[self.me.id] = handler if isinstance(handler, list) else [str(handler)]
        else:
            self._prefix[self.me.id] = ["."]
        self._ubot.append(self)
        self._get_my_id.append(self.me.id)
        self._translate[self.me.id] = "id"
        self._attach_handlers()
        print(f"[INFO] - ({self.me.id}) - STARTED")


bot = Bot(
    name="bot",
    bot_token=BOT_TOKEN or "0:invalid",
    api_id=API_ID or 0,
    api_hash=API_HASH or "00000000000000000000000000000000",
    in_memory=True,
    parse_mode=ParseMode.HTML,
)

ubot = Ubot(name="ubot")

from PyroUbot.core.database import *
from PyroUbot.core.function import *
from PyroUbot.core.helpers import *
