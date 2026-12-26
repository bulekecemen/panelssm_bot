import importlib
import logging
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from PyroUbot import bot, ubot
from PyroUbot.core.helpers import PY
from PyroUbot.modules import loadModule
from PyroUbot.core.database import *
from PyroUbot.config import OWNER_ID
from platform import python_version
from pyrogram import __version__
HELP_COMMANDS = {}

logger = logging.getLogger(__name__)


async def loadPlugins():
    modules = loadModule()
    for mod in modules:
        try:
            imported_module = importlib.import_module(f"PyroUbot.modules.{mod}")
        except Exception as exc:  # noqa: BLE001 - satu modul rusak tidak menghentikan yang lain
            logger.warning("Modul PyroUbot %s gagal dimuat: %s", mod, exc)
            continue
        module_name = getattr(imported_module, "__MODULE__", "").replace(" ", "_").lower()
        if module_name:
            HELP_COMMANDS[module_name] = imported_module
    try:
        username = bot.me.username
    except Exception:  # noqa: BLE001 - bot manajemen belum start
        username = "-"
    print(f"[🤖 @{username} 🤖] [💠 TELAH BERHASIL DIAKTIFKAN! 💠]")
    if not OWNER_ID:
        return
    try:
        await bot.send_message(OWNER_ID, 
       f"""                    
<b>🤖 {bot.me.mention} ʙᴇʀʜᴀsɪʟ ᴅɪᴀᴋᴛɪꜰᴋᴀɴ</b>

<b>📁 ᴍᴏᴅᴜʟᴇs: {len(HELP_COMMANDS)}</b>
<b>📘 ᴘʏᴛʜᴏɴ: {python_version()}</b>
<b>📙 ᴘʏʀᴏɢʀᴀᴍ: {__version__}</b>

<b>👤 ᴜsᴇʀʙᴏᴛ: {len(ubot._ubot)}</b>
""",
   reply_markup=InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🤖 ʟɪꜱᴛ ᴜꜱᴇʀʙᴏᴛ 🤖", callback_data="cek_ubot"),
                ],
            ]
        ),
        )
    except Exception as exc:  # noqa: BLE001 - bot manajemen belum start / owner belum chat bot
        logger.warning("Pesan aktivasi PyroUbot tidak terkirim: %s", exc)


@PY.CALLBACK("0_cls")
async def _(client, callback_query):
    await callback_query.message.delete()
