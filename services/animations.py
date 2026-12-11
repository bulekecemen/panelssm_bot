"""Animasi Telegram: GIF, animated sticker, dan confetti.

Semua media diatur admin dari Menu Admin → Pengaturan Bot → 🎬 Animasi
(atau lewat environment ``ANIM_<EVENT>_<JENIS>``). Tidak ada ``file_id`` yang
ditanam di kode: selama admin belum mengisi media, fungsi di sini tidak
mengirim apa pun.

Aturan penting:
- ``file_id`` hasil kiriman pertama diingat per proses supaya GIF/sticker yang
  sama tidak diunggah ulang.
- Setiap chat punya jeda minimum dan jeda per jenis animasi, jadi animasi
  tidak pernah membanjiri percakapan.
- Semua kegagalan Telegram hanya dicatat di log; alur pembayaran/pesanan tidak
  pernah dibatalkan karena animasi.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Mapping

from telegram.constants import ParseMode

from config import ANIMATION_FALLBACKS, ANIMATIONS_COOLDOWN, ANIMATIONS_ENABLED

logger = logging.getLogger(__name__)

# Event GIF yang didukung.
GIF_EVENTS = (
    "welcome",
    "loading",
    "catalog",
    "processing",
    "verifying",
    "success",
    "failed",
    "celebration",
)
# Event sticker yang didukung (sesuai daftar fitur).
STICKER_EVENTS = (
    "welcome",
    "loading",
    "processing",
    "success",
    "failed",
    "celebration",
)

# file_id hasil kiriman, dikunci per (event, jenis, sumber) supaya media yang
# diganti admin tidak memakai file_id lama.
_FILE_IDS: "dict[tuple[str, str, str], str]" = {}
# Waktu kirim terakhir: ("chat", id) untuk jeda umum, (chat, event) per event.
_LAST_SENT: "dict[tuple[Any, ...], float]" = {}
_LOCK = asyncio.Lock()

# Jeda minimum antar sticker di satu chat (detik).
STICKER_GAP_SECONDS = 4.0


def is_enabled(settings: "Mapping[str, Any] | None" = None) -> bool:
    raw = str((settings or {}).get("animations_enabled", "")).strip()
    if not raw:
        return ANIMATIONS_ENABLED
    return raw not in ("0", "false", "off", "no")


def _cooldown(settings: "Mapping[str, Any] | None") -> float:
    raw = str((settings or {}).get("animations_cooldown_seconds", "")).strip()
    try:
        value = float(raw) if raw else float(ANIMATIONS_COOLDOWN)
    except (TypeError, ValueError):
        value = float(ANIMATIONS_COOLDOWN)
    return max(3.0, min(value, 300.0))


def media_id(
    event: str, kind: str, settings: "Mapping[str, Any] | None" = None
) -> str:
    """Media yang dikonfigurasi untuk satu event: setting DB lalu environment."""

    value = str((settings or {}).get(f"anim_{event}_{kind}") or "").strip()
    if value:
        return value
    return str(ANIMATION_FALLBACKS.get(f"{event}:{kind}") or "").strip()


def _allowed(chat_id: int, event: str, settings: "Mapping[str, Any] | None") -> bool:
    """Cek & catat jeda kirim. False = jangan kirim sekarang (anti spam).

    Jeda dihitung per event, bukan per chat: animasi sambutan dan animasi
    loading menu boleh muncul berurutan saat pengguna membuka bot. Event yang
    sama tetap dibatasi ``animations_cooldown_seconds`` supaya tidak berulang.
    """

    now = time.monotonic()
    if now - _LAST_SENT.get((chat_id, event), 0.0) < _cooldown(settings):
        return False
    _LAST_SENT[(chat_id, event)] = now
    return True


def _remember(event: str, kind: str, source: str, file_id: "str | None") -> None:
    if file_id:
        _FILE_IDS[(event, kind, source)] = str(file_id)


async def play_gif(
    bot,
    chat_id: "int | None",
    event: str,
    settings: "Mapping[str, Any] | None" = None,
    caption: "str | None" = None,
) -> bool:
    """Kirim GIF satu event. True bila terkirim."""

    if not chat_id or event not in GIF_EVENTS or not is_enabled(settings):
        return False
    source = media_id(event, "gif", settings)
    if not source:
        return False
    async with _LOCK:
        if not _allowed(int(chat_id), event, settings):
            return False
        cached = _FILE_IDS.get((event, "gif", source))
    for attempt in (cached, source) if cached else (source,):
        try:
            message = await bot.send_animation(
                chat_id=int(chat_id),
                animation=attempt,
                caption=caption or None,
                parse_mode=ParseMode.HTML if caption else None,
            )
        except Exception as exc:  # noqa: BLE001 - animasi tidak boleh memblokir alur
            logger.info("GIF %s gagal dikirim ke %s: %s", event, chat_id, exc)
            continue
        animation = getattr(message, "animation", None)
        _remember(event, "gif", source, getattr(animation, "file_id", None))
        return True
    return False


async def play_sticker(
    bot,
    chat_id: "int | None",
    event: str,
    settings: "Mapping[str, Any] | None" = None,
) -> bool:
    """Kirim animated sticker satu event. True bila terkirim."""

    if not chat_id or event not in STICKER_EVENTS or not is_enabled(settings):
        return False
    source = media_id(event, "sticker", settings)
    if not source:
        return False
    async with _LOCK:
        now = time.monotonic()
        chat_key = int(chat_id)
        if now - _LAST_SENT.get((chat_key, "sticker"), 0.0) < STICKER_GAP_SECONDS:
            return False
        if now - _LAST_SENT.get((chat_key, f"{event}:sticker"), 0.0) < _cooldown(
            settings
        ):
            return False
        _LAST_SENT[(chat_key, "sticker")] = now
        _LAST_SENT[(chat_key, f"{event}:sticker")] = now
        _LAST_SENT[("chat", chat_key)] = now
        cached = _FILE_IDS.get((event, "sticker", source))
    for attempt in (cached, source) if cached else (source,):
        try:
            message = await bot.send_sticker(
                chat_id=int(chat_id), sticker=attempt
            )
        except Exception as exc:  # noqa: BLE001 - animasi tidak boleh memblokir alur
            logger.info("Sticker %s gagal dikirim ke %s: %s", event, chat_id, exc)
            continue
        sticker = getattr(message, "sticker", None)
        _remember(event, "sticker", source, getattr(sticker, "file_id", None))
        return True
    return False


async def play(
    bot,
    chat_id: "int | None",
    event: str,
    settings: "Mapping[str, Any] | None" = None,
    caption: "str | None" = None,
) -> bool:
    """Kirim GIF lalu sticker untuk satu event (bila keduanya diatur)."""

    gif_sent = await play_gif(bot, chat_id, event, settings, caption=caption)
    await play_sticker(bot, chat_id, event, settings)
    return gif_sent


async def welcome(bot, chat_id: "int | None", settings=None) -> None:
    """Animasi /start. Bila media sambutan kosong, media loading dipakai."""

    if not chat_id:
        return
    has_welcome = media_id("welcome", "gif", settings) or media_id(
        "welcome", "sticker", settings
    )
    await play(bot, chat_id, "welcome" if has_welcome else "loading", settings)


async def loading(bot, chat_id: "int | None", settings=None) -> None:
    if chat_id:
        await play(bot, chat_id, "loading", settings)


async def catalog(bot, chat_id: "int | None", settings=None) -> None:
    if chat_id:
        await play_gif(bot, chat_id, "catalog", settings)


async def processing(bot, chat_id: "int | None", settings=None) -> None:
    if chat_id:
        await play(bot, chat_id, "processing", settings)


async def verifying(bot, chat_id: "int | None", settings=None) -> None:
    if chat_id:
        await play_gif(bot, chat_id, "verifying", settings)


async def success(bot, chat_id: "int | None", settings=None) -> None:
    if chat_id:
        await play(bot, chat_id, "success", settings)


async def failed(bot, chat_id: "int | None", settings=None) -> None:
    if chat_id:
        await play(bot, chat_id, "failed", settings)


async def celebrate(
    bot,
    db,
    chat_id: "int | None",
    settings: "Mapping[str, Any] | None",
    *,
    key: str,
    title: str,
    lines: "list[str]",
) -> bool:
    """Kirim confetti untuk keberhasilan yang SUDAH dikonfirmasi sistem.

    ``key`` membuat perayaan idempoten: event yang sama untuk pesanan yang sama
    hanya sekali, meski fungsi ini terpanggil ulang oleh retry/webhook.
    """

    if not chat_id or not is_enabled(settings):
        return False
    if not (
        media_id("celebration", "gif", settings)
        or media_id("success", "gif", settings)
    ):
        # Tanpa media, jangan klaim event: media bisa diisi admin nanti.
        return False
    if db is not None:
        try:
            if not await db.claim_event(f"anim:{key}"):
                return False
        except Exception:  # noqa: BLE001 - penjaga idempoten opsional
            logger.debug("Gagal mengklaim event animasi %s.", key, exc_info=True)
    text = "\n".join([f"🎉 <b>{title}</b>", *[str(line) for line in lines if line]])
    sent = await play_gif(bot, chat_id, "celebration", settings, caption=text)
    if not sent:
        # Bila GIF confetti belum diatur, GIF sukses dipakai sebagai cadangan
        # agar momen keberhasilan tetap punya animasi.
        sent = await play_gif(bot, chat_id, "success", settings, caption=text)
    if not sent:
        # Tanpa media apa pun, jangan kirim pesan tambahan: notifikasi
        # keberhasilan yang sudah ada tetap menjadi pesan utama.
        return False
    if not await play_sticker(bot, chat_id, "celebration", settings):
        await play_sticker(bot, chat_id, "success", settings)
    return True


async def paid_celebration(
    bot,
    db,
    chat_id: "int | None",
    settings: "Mapping[str, Any] | None",
    *,
    kind: str,
    order_id: int,
    invoice: str,
) -> None:
    """Confetti setelah pembayaran benar-benar terverifikasi."""

    await celebrate(
        bot,
        db,
        chat_id,
        settings,
        key=f"paid:{kind}:{order_id}",
        title="PEMBELIAN BERHASIL!",
        lines=[
            "✨ Terima kasih telah berbelanja di toko kami.",
            "📦 Pesanan kamu berhasil diproses.",
            f"🧾 Invoice: {invoice}",
        ],
    )


async def order_celebration(
    bot,
    db,
    chat_id: "int | None",
    settings: "Mapping[str, Any] | None",
    *,
    kind: str,
    order_id: int,
    invoice: str,
) -> None:
    """Confetti setelah pesanan dibuat (tersimpan di database)."""

    await celebrate(
        bot,
        db,
        chat_id,
        settings,
        key=f"created:{kind}:{order_id}",
        title="PESANAN BERHASIL DIBUAT!",
        lines=[
            "✨ Pesanan sudah tercatat di sistem kami.",
            "💳 Selesaikan pembayaran agar pesanan diproses.",
            f"🧾 Invoice: {invoice}",
        ],
    )


async def done_celebration(
    bot,
    db,
    chat_id: "int | None",
    settings: "Mapping[str, Any] | None",
    *,
    kind: str,
    order_id: int,
    invoice: str,
) -> None:
    """Confetti setelah pesanan berstatus selesai."""

    await celebrate(
        bot,
        db,
        chat_id,
        settings,
        key=f"done:{kind}:{order_id}",
        title="PESANAN SELESAI!",
        lines=[
            "✨ Pesanan kamu sudah selesai diproses.",
            "🙏 Terima kasih sudah berbelanja di toko kami.",
            f"🧾 Invoice: {invoice}",
        ],
    )
