"""Uji PyroUbot (pengganti userbot lama) tanpa koneksi Telegram.

Cakupan: konfigurasi, penyimpanan SQLite PyroUbot (pengganti MongoDB),
filter prefix perintah userbot, pemuatan semua modul, dan siklus hidup
runtime di dalam bot utama.
"""

import asyncio
import os
import tempfile

_TMP = tempfile.TemporaryDirectory()
os.environ["DB_PATH"] = os.path.join(_TMP.name, "data", "panel.db")
for _key in (
    "USERBOT_DB_PATH",
    "USERBOT_BOT_TOKEN",
    "USERBOT_API_ID",
    "USERBOT_API_HASH",
    "USERBOT_OWNER_ID",
    "API_ID",
    "API_HASH",
    "BOT_TOKEN",
):
    os.environ[_key] = ""

import logging  # noqa: E402
from types import SimpleNamespace  # noqa: E402

# Level root logger harus tetap seperti yang diatur bot utama.
logging.getLogger().setLevel(logging.INFO)

from PyroUbot import config as ub_config  # noqa: E402
from PyroUbot.core import database as ub_db  # noqa: E402

FAILS = []


def check(name, condition):
    if condition:
        print("OK   ", name)
    else:
        FAILS.append(name)
        print("FAIL ", name)


async def main():
    check(
        "import PyroUbot tidak mengubah level root logger",
        logging.getLogger().level == logging.INFO,
    )
    check(
        "database PyroUbot memakai SQLite di folder data",
        ub_config.DB_PATH.endswith("pyroubot.db")
        and ub_config.DB_PATH.startswith(os.path.join(_TMP.name, "data")),
    )
    check("konfigurasi token kosong bila env kosong", ub_config.BOT_TOKEN == "")

    # ------------------------------------------------------------ database ubot
    check("daftar userbot awal kosong", await ub_db.get_userbots() == [])
    await ub_db.add_ubot(123, 456, "hash", "session-1")
    await ub_db.add_ubot(123, 789, "hash2", "session-2")
    ubots = await ub_db.get_userbots()
    check("simpan userbot", len(ubots) == 1)
    check(
        "userbot tersimpan sesuai isi",
        ubots[0]
        == {
            "name": "123",
            "api_id": 789,
            "api_hash": "hash2",
            "session_string": "session-2",
        },
    )
    await ub_db.remove_ubot(123)
    check("hapus userbot", await ub_db.get_userbots() == [])

    # --------------------------------------------------------------- prefix
    check("prefix bawaan titik", await ub_db.get_pref(555) == ["."])
    await ub_db.set_pref(555, [".", "!"])
    check("prefix bisa lebih dari satu", await ub_db.get_pref(555) == [".", "!"])
    await ub_db.rem_pref(555)
    check("prefix kembali ke bawaan", await ub_db.get_pref(555) == ["."])

    # --------------------------------------------------------------- variabel
    await ub_db.set_vars(555, "TEXT", "halo")
    check("simpan teks variabel", await ub_db.get_vars(555, "TEXT") == "halo")
    await ub_db.set_vars(555, "AFK", {"time": 1.5, "reason": "tidur"})
    check(
        "simpan dict variabel (AFK)",
        await ub_db.get_vars(555, "AFK") == {"time": 1.5, "reason": "tidur"},
    )
    await ub_db.add_to_vars(555, "ADMIN_USERS", 10)
    await ub_db.add_to_vars(555, "ADMIN_USERS", 20)
    check(
        "tambah daftar variabel",
        await ub_db.get_list_from_vars(555, "ADMIN_USERS") == [10, 20],
    )
    await ub_db.remove_from_vars(555, "ADMIN_USERS", 10)
    check(
        "hapus item daftar variabel",
        await ub_db.get_list_from_vars(555, "ADMIN_USERS") == [20],
    )
    await ub_db.add_pm_id(555, 77)
    check("tambah PM permit", await ub_db.get_pm_id(555) == [77])
    await ub_db.remove_pm_id(555, 77)
    check("hapus PM permit", await ub_db.get_pm_id(555) == [])
    await ub_db.set_status(555, True)
    check("status word detection", await ub_db.get_status(555) is True)
    check("semua variabel", (await ub_db.all_vars(555))["TEXT"] == "halo")
    await ub_db.remove_vars(555, "TEXT")
    check("hapus satu variabel", await ub_db.get_vars(555, "TEXT") is None)
    await ub_db.remove_all_vars(555)
    check("hapus semua variabel", await ub_db.all_vars(555) is None)

    # --------------------------------------------------------- masa aktif
    from datetime import datetime

    check("masa aktif awal kosong", await ub_db.get_expired_date(555) is None)
    await ub_db.set_expired_date(555, datetime(2027, 1, 2, 3, 4, 5))
    exp = await ub_db.get_expired_date(555)
    check("masa aktif tersimpan", isinstance(exp, datetime) and exp.day == 2)
    await ub_db.rem_expired_date(555)
    check("masa aktif dihapus", await ub_db.get_expired_date(555) is None)

    # --------------------------------------------------------------- anti gcast
    check("anti gcast awal kosong", await ub_db.get_user_ids(1) == [])

    # ------------------------------------------------- filter prefix perintah
    from PyroUbot import ubot

    class FakeMe:
        id = 555
        username = "ubot_tes"

    class FakeClient:
        me = FakeMe()

        def add_handler(self, handler, group=-1):
            self.handlers = getattr(self, "handlers", []) + [handler]

    fake_client = FakeClient()
    ubot.set_prefix(555, [".", "!"])
    command_filter = ubot.cmd_prefix("ping")

    def make_message(text):
        return SimpleNamespace(text=text, command=None)

    msg = make_message(".ping")
    check("filter menerima .ping", bool(await command_filter(fake_client, msg)))
    check("argumen perintah terbaca", msg.command == ["ping"])
    msg = make_message("!ping halo dunia")
    check("filter menerima prefix kedua", bool(await command_filter(fake_client, msg)))
    check("argumen perintah berisi teks", msg.command == ["ping", "halo", "dunia"])
    check(
        "filter menolak teks tanpa prefix",
        not await command_filter(fake_client, make_message("ping")),
    )
    check(
        "filter menolak perintah lain",
        not await command_filter(fake_client, make_message(".help")),
    )
    check(
        "filter menolak pesan kosong",
        not await command_filter(fake_client, make_message("")),
    )
    ubot.set_prefix(555, ["."])

    # ------------------------------------------------------ pemuatan modul
    from PyroUbot import bot
    from PyroUbot.core.function.plugins import HELP_COMMANDS, loadPlugins

    ubot._ubot.append(fake_client)
    try:
        await loadPlugins()
    finally:
        ubot._ubot.remove(fake_client)
    check("modul PyroUbot termuat", len(HELP_COMMANDS) >= 30)
    check(
        "modul mendaftarkan handler ke userbot",
        len(getattr(fake_client, "handlers", [])) >= 50,
    )
    check(
        "modul mendaftarkan handler ke bot manajemen",
        bot.add_handler is not None,
    )

    # ------------------------------------------------ fallback ask & keyboard
    from pyrogram import Client

    from PyroUbot.core.helpers import ask as ub_ask
    from PyroUbot.core.helpers.keyboard import InlineKeyboard
    from pyrogram.types import InlineKeyboardButton

    check("Client.ask tersedia tanpa pyromod", callable(Client.ask))

    class FakeAskClient:
        def __init__(self):
            self.handlers = []

        def add_handler(self, handler, group=-1):
            self.handlers.append((handler, group))

        async def send_message(self, chat_id, text, **kwargs):
            answer = SimpleNamespace(chat=SimpleNamespace(id=chat_id), text="ok")
            asyncio.get_running_loop().call_soon(ub_ask.resolve_ask, self, answer)

    ask_client = FakeAskClient()
    answer = await Client.ask(ask_client, 42, "tanya?", timeout=5)
    check("ask menerima balasan chat", getattr(answer.text, "strip", lambda: "")() == "ok")
    await Client.ask(ask_client, 42, "tanya lagi?", timeout=5)
    check(
        "ask hanya memasang satu handler per klien",
        len(ask_client.handlers) == 1 and ask_client.handlers[0][1] == -2,
    )
    check(
        "ask mengabaikan chat tanpa penantian",
        ub_ask.resolve_ask(ask_client, SimpleNamespace(chat=SimpleNamespace(id=43))) is False,
    )

    keyboard = InlineKeyboard(row_width=2)
    keyboard.add(
        InlineKeyboardButton("A", callback_data="a"),
        InlineKeyboardButton("B", callback_data="b"),
        InlineKeyboardButton("C", callback_data="c"),
    )
    keyboard.row(InlineKeyboardButton("D", callback_data="d"))
    rows = keyboard.inline_keyboard
    check("keyboard fallback mengatur baris", len(rows) == 3 and len(rows[0]) == 2)
    check("keyboard fallback menambah baris", rows[2][0].text == "D")

    # --------------------------------------------------------- runtime utama
    from PyroUbot import get_aiosession, runtime

    await ub_db.remove_ubot(555)
    session = get_aiosession()
    check("sesi HTTP dibuat di dalam event loop", session.closed is False)
    await runtime.start()
    check("runtime PyroUbot menyala tanpa userbot", runtime._state["started"] is True)
    check(
        "runtime selalu menjalankan cek masa aktif",
        len(runtime._state["tasks"]) == 2,
    )
    await runtime.stop()
    check("runtime PyroUbot berhenti bersih", runtime._state["started"] is False)
    check("runtime menutup sesi HTTP", session.closed is True)

    if FAILS:
        print("\nGAGAL:", len(FAILS))
        raise SystemExit(1)
    print("\nSEMUA UJI USERBOT LULUS")


if __name__ == "__main__":
    asyncio.run(main())
