"""Konfigurasi PyroUbot yang dibaca dari `.env` bot utama.

Nama variabel sengaja diberi awalan ``USERBOT_`` supaya tidak bentrok dengan
bot toko (``BOT_TOKEN``, ``API_ID``, ...). Bila variabel khusus userbot tidak
diisi, nilai lama panel (``USERBOT_API_ID``, ``USERBOT_API_HASH``,
``USERBOT_OWNER_ID``) tetap dipakai.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

_BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(_BASE_DIR / ".env")


def _int_env(name: str, default: int = 0) -> int:
    raw = str(os.getenv(name, "") or "").strip()
    try:
        return int(raw)
    except ValueError:
        return default


def _id_list(name: str, default: str = "") -> list:
    raw = str(os.getenv(name, default) or "")
    result = []
    for part in raw.replace(",", " ").split():
        try:
            result.append(int(part))
        except ValueError:
            continue
    return result


MAX_BOT = _int_env("USERBOT_MAX_BOT", 60)

API_ID = _int_env("USERBOT_API_ID", 0) or _int_env("API_ID", 0)

API_HASH = (os.getenv("USERBOT_API_HASH") or os.getenv("API_HASH") or "").strip()

# Token bot manajemen PyroUbot (BotFather). Harus bot terpisah dari bot toko.
BOT_TOKEN = (os.getenv("USERBOT_BOT_TOKEN") or "").strip()

OWNER_ID = _int_env("USERBOT_OWNER_ID", 0)

BLACKLIST_CHAT = _id_list(
    "USERBOT_BLACKLIST_CHAT",
    "-1002125842026 -1002053287763 -1002044997044 -1002022625433 -1002050846285",
)

RMBG_API = os.getenv("USERBOT_RMBG_API", "a6qxsmMJ3CsNo7HyxuKGsP1o")

# Penyimpanan PyroUbot memakai SQLite; MONGO_URL tidak dipakai lagi.
MONGO_URL = ""

LOGS_MAKER_UBOT = _int_env("USERBOT_LOGS_GROUP", 0)

DEVS = _id_list("USERBOT_DEVS", "")

if not OWNER_ID or not DEVS:
    try:
        from config import ADMIN_IDS as _PANEL_ADMINS
        from config import USERBOT_OWNER_ID as _PANEL_OWNER

        if not OWNER_ID:
            OWNER_ID = int(_PANEL_OWNER or (_PANEL_ADMINS[0] if _PANEL_ADMINS else 0))
    except Exception:  # noqa: BLE001 - PyroUbot tetap bisa jalan mandiri
        pass
if not DEVS:
    DEVS = [OWNER_ID] if OWNER_ID else []

_panel_db = str(os.getenv("DB_PATH", "") or "").strip()
if _panel_db:
    _data_dir = Path(_panel_db).expanduser().parent
else:
    _data_dir = _BASE_DIR / "data"

# Database khusus userbot, terpisah dari database toko.
DB_PATH = (os.getenv("USERBOT_DB_PATH") or "").strip() or str(_data_dir / "pyroubot.db")
