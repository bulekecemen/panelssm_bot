"""Menjalankan PyroUbot (bot manajemen + semua userbot) dari bot utama.

Fungsi :func:`start` dipanggil sekali saat bot utama mulai, dan :func:`stop`
saat bot berhenti. PyroUbot juga bisa dijalankan mandiri lewat
``python -m PyroUbot``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

logger = logging.getLogger(__name__)

_state = {
    "started": False,
    "bot_started": False,
    "bot_error": "",
    "tasks": [],
    "lock": None,
}


def _get_lock() -> asyncio.Lock:
    if _state["lock"] is None:
        _state["lock"] = asyncio.Lock()
    return _state["lock"]


async def _start_management_bot() -> None:
    """Mulai bot manajemen PyroUbot bila token dan API sudah diisi."""

    from PyroUbot import API_HASH, API_ID, BOT_TOKEN, bot

    if not (BOT_TOKEN and API_ID and API_HASH):
        _state["bot_error"] = (
            "USERBOT_BOT_TOKEN, USERBOT_API_ID, atau USERBOT_API_HASH belum diisi."
        )
        logger.warning(
            "Bot manajemen PyroUbot tidak dijalankan: isi USERBOT_BOT_TOKEN, "
            "USERBOT_API_ID, dan USERBOT_API_HASH di .env. Tanpa itu perintah "
            "/start dan inline help PyroUbot mati."
        )
        return
    try:
        await bot.start()
    except Exception as exc:  # noqa: BLE001 - bot toko tetap jalan
        _state["bot_error"] = f"Bot manajemen gagal start: {exc}"
        logger.warning("Bot manajemen PyroUbot gagal start: %s", exc)
        return
    _state["bot_error"] = ""
    _state["bot_started"] = True
    print(f"[PyroUbot] Bot manajemen aktif: @{bot.me.username}")


async def _start_saved_userbots() -> None:
    """Sambungkan semua userbot yang tersimpan di database PyroUbot."""

    from PyroUbot import Ubot
    from PyroUbot.core.database import get_userbots

    for item in await get_userbots():
        client = None
        try:
            client = Ubot(
                name=str(item["name"]),
                api_id=int(item["api_id"]),
                api_hash=str(item["api_hash"]),
                session_string=str(item["session_string"]),
                in_memory=True,
            )
            await asyncio.wait_for(client.start(), timeout=60)
        except Exception as exc:  # noqa: BLE001 - satu akun gagal tidak menghentikan yang lain
            logger.warning("Userbot %s gagal tersambung: %s", item.get("name"), exc)
            if client is not None:
                with contextlib.suppress(Exception):
                    await client.stop()


async def _run_safe(func, label: str) -> None:
    """Jalankan fungsi latar; error tidak boleh mematikan bot."""

    try:
        await func()
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001
        logger.exception("Tugas latar PyroUbot gagal: %s", label)


async def status() -> dict:
    """Ringkasan status PyroUbot untuk panel admin (tanpa koneksi jaringan)."""

    info = {
        "started": _state["started"],
        "bot_active": _state["bot_started"],
        "token_filled": False,
        "api_filled": False,
        "owner_id": 0,
        "bot_username": "",
        "bot_error": _state.get("bot_error", ""),
        "connected": 0,
        "saved": None,
    }
    try:
        from PyroUbot import API_HASH, API_ID, BOT_TOKEN, OWNER_ID, bot, ubot
    except Exception:  # noqa: BLE001 - PyroUbot gagal dimuat
        return info

    info.update(
        token_filled=bool(BOT_TOKEN),
        api_filled=bool(API_ID and API_HASH),
        owner_id=int(OWNER_ID or 0),
        connected=len(ubot._ubot),
    )
    if _state["bot_started"]:
        try:
            info["bot_username"] = bot.me.username or ""
        except Exception:  # noqa: BLE001
            info["bot_username"] = ""
    try:
        from PyroUbot.core.database import get_userbots

        info["saved"] = len(await get_userbots())
    except Exception:  # noqa: BLE001 - database belum siap
        info["saved"] = None
    return info


async def start() -> None:
    """Mulai PyroUbot di event loop yang sedang berjalan (sekali saja)."""

    async with _get_lock():
        if _state["started"]:
            return
        _state["started"] = True
        try:
            from PyroUbot import expiredUserbots, installPeer, loadPlugins

            await _start_management_bot()
            await _start_saved_userbots()
            try:
                await loadPlugins()
            except Exception:  # noqa: BLE001 - plugin gagal tidak boleh mematikan bot
                logger.exception("Gagal memuat modul PyroUbot.")

            _state["tasks"].append(
                asyncio.create_task(_run_safe(installPeer, "installPeer"))
            )
            # Selalu jalankan: userbot yang ditambah lewat bot manajemen setelah
            # start juga harus kena cek masa aktif.
            _state["tasks"].append(
                asyncio.create_task(_run_safe(expiredUserbots, "expiredUserbots"))
            )
        except asyncio.CancelledError:
            _state["started"] = False
            raise
        except Exception:  # noqa: BLE001 - bot toko tetap jalan tanpa userbot
            logger.exception("PyroUbot gagal dimuat.")
            _state["started"] = False


async def stop() -> None:
    """Hentikan tugas latar, userbot, bot manajemen, dan koneksi database."""

    async with _get_lock():
        for task in _state["tasks"]:
            task.cancel()
        for task in _state["tasks"]:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        _state["tasks"].clear()

        try:
            from PyroUbot import bot, get_aiosession, ubot
        except Exception:  # noqa: BLE001
            bot = None
            ubot = None
            get_aiosession = None

        if ubot is not None:
            for client in list(ubot._ubot):
                with contextlib.suppress(Exception):
                    await client.stop()
            ubot._ubot.clear()
            ubot._get_my_id.clear()
            ubot._prefix.clear()
            ubot._translate.clear()
            ubot._get_my_peer.clear()

        if _state["bot_started"] and bot is not None:
            with contextlib.suppress(Exception):
                await bot.stop()
            _state["bot_started"] = False

        if get_aiosession is not None:
            with contextlib.suppress(Exception):
                session = get_aiosession()
                if not session.closed:
                    await session.close()

        try:
            from PyroUbot.core.database import close_db

            await close_db()
        except Exception:  # noqa: BLE001
            logger.debug("Gagal menutup database PyroUbot.", exc_info=True)

        _state["started"] = False
