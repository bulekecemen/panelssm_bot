"""Channel Telegram untuk struk & notifikasi toko.

Semua pengaturan dibaca dari tabel ``settings`` sehingga admin bisa mengganti
channel kapan saja tanpa mengubah source code. Bot hanya mengirim setelah
memeriksa bahwa dirinya admin channel dan boleh mengirim pesan.
"""

from __future__ import annotations

import logging
import re
from io import BytesIO
from typing import Any, Mapping

from telegram.constants import ParseMode
from telegram.error import TelegramError

from config import CHANNEL_ID
from database import Database
from utils.helpers import clip_html_text, esc, fmt_dt, utc_iso

logger = logging.getLogger(__name__)

CHANNEL_KEY = "channel_id"
CAPTION_KEY = "channel_caption"
GROUP_SETTINGS = {
    "receipts": "channel_receipts_enabled",
    "orders": "channel_orders_enabled",
    "payments": "channel_payments_enabled",
}
GROUP_LABELS = {
    "receipts": "Kirim struk ke channel",
    "orders": "Notifikasi pesanan",
    "payments": "Notifikasi pembayaran",
}

DEFAULT_CAPTION = (
    "🧾 <b>STRUK PEMBELIAN</b>\n"
    "No. Struk: <code>{receipt_no}</code>\n"
    "Invoice: <code>{invoice}</code>\n"
    "ID Pesanan: {order_id}\n"
    "Pembeli: {buyer}\n"
    "Layanan: {service}\n"
    "Jumlah: {qty}\n"
    "Total: <b>{total}</b>\n"
    "Metode: {method}\n"
    "Status: ✅ LUNAS\n"
    "Waktu: {date}"
)

# Caption bawaan versi lama: bila admin belum pernah menggantinya, caption
# otomatis memakai format baru yang memuat pembeli, jumlah, dan metode.
LEGACY_CAPTIONS = (
    "🧾 <b>STRUK PEMBELIAN</b>\n"
    "No. Struk: <code>{receipt_no}</code>\n"
    "Invoice: <code>{invoice}</code>\n"
    "Layanan: {service}\n"
    "Total: <b>{total}</b>\n"
    "Status: ✅ Selesai\n"
    "Tanggal: {date}",
)

MAX_CAPTION = 1000
_USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,31}$")


class ChannelError(RuntimeError):
    """Kesalahan saat menghubungi/memeriksa channel Telegram."""


# ------------------------------------------------------------------ pengaturan
def parse_ref(text: "str | None") -> "str | None":
    """Ubah input admin menjadi referensi channel yang valid.

    Menerima ``@namachannel``, ``t.me/namachannel``, URL penuh, atau ID
    numerik ``-100…``. Mengembalikan ``None`` bila bentuknya tidak valid.
    """

    value = str(text or "").strip()
    if not value:
        return None
    value = value.replace("https://", "").replace("http://", "").strip()
    if value.startswith("t.me/"):
        value = value[len("t.me/") :]
    value = value.split("?", 1)[0].strip("/")
    if not value:
        return None
    if value.lstrip("-").isdigit():
        number = int(value)
        return str(number) if number < 0 else None
    username = value.lstrip("@")
    if _USERNAME_RE.match(username):
        return f"@{username}"
    return None


def channel_ref(settings: Mapping[str, Any]) -> str:
    """Channel aktif: pengaturan panel admin, lalu cadangan CHANNEL_ID env."""

    ref = str(settings.get(CHANNEL_KEY) or "").strip()
    if ref:
        return ref
    return parse_ref(CHANNEL_ID) or ""


def group_enabled(settings: Mapping[str, Any], group: str) -> bool:
    key = GROUP_SETTINGS.get(group)
    if key is None:
        return False
    return str(settings.get(key) or "0").strip() == "1"


def is_ready(settings: Mapping[str, Any]) -> bool:
    return bool(channel_ref(settings))


def caption_template(settings: Mapping[str, Any]) -> str:
    template = str(settings.get(CAPTION_KEY) or "").strip()
    if not template or template in LEGACY_CAPTIONS:
        return DEFAULT_CAPTION
    return template


def render_caption(settings: Mapping[str, Any], values: Mapping[str, Any]) -> str:
    """Isi placeholder caption dengan nilai yang sudah di-escape."""

    template = caption_template(settings)
    safe = {key: esc(value) for key, value in values.items()}
    try:
        text = template.format_map(_SafeDict(safe))
    except (ValueError, KeyError):
        text = DEFAULT_CAPTION.format_map(_SafeDict(safe))
    return clip_html_text(text, MAX_CAPTION)


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:  # placeholder tak dikenal dibiarkan
        return "{" + key + "}"


def _target(ref: str) -> "int | str":
    raw = str(ref).strip()
    if raw.lstrip("-").isdigit():
        return int(raw)
    return raw


# --------------------------------------------------------------- pemeriksaan
async def resolve_chat(bot, ref: str):
    try:
        return await bot.get_chat(_target(ref))
    except TelegramError as exc:
        raise ChannelError(_human_error(exc)) from exc


async def check_rights(bot, ref: str) -> "dict[str, Any]":
    """Cek apakah bot bisa mengirim pesan ke channel tersebut."""

    chat = await resolve_chat(bot, ref)
    bot_id = getattr(bot, "id", None)
    if not bot_id:
        raise ChannelError("ID bot tidak terbaca dari token.")
    try:
        member = await bot.get_chat_member(chat_id=chat.id, user_id=bot_id)
    except TelegramError as exc:
        raise ChannelError(_human_error(exc)) from exc

    status = str(getattr(member, "status", "") or "").lower()
    can_post = getattr(member, "can_post_messages", None)
    is_admin = status in ("administrator", "creator")
    allowed = is_admin and can_post is not False
    if not is_admin:
        detail = (
            "Bot belum menjadi admin channel. Jadikan bot admin lalu beri izin "
            "“Post Messages”."
        )
    elif can_post is False:
        detail = (
            "Bot admin channel tetapi izin “Post Messages” dimatikan. "
            "Aktifkan izin tersebut di pengaturan admin channel."
        )
    else:
        detail = "Bot admin channel dan boleh mengirim pesan."
    return {
        "ok": allowed,
        "chat_id": getattr(chat, "id", None),
        "title": str(getattr(chat, "title", "") or getattr(chat, "username", "") or ref),
        "username": str(getattr(chat, "username", "") or ""),
        "type": str(getattr(chat, "type", "") or ""),
        "status": status or "unknown",
        "can_post": can_post is not False,
        "detail": detail,
    }


def _human_error(exc: Exception) -> str:
    text = str(exc).strip()
    lowered = text.lower()
    if "chat not found" in lowered:
        return (
            "Channel tidak ditemukan. Periksa username/ID, dan pastikan bot sudah "
            "pernah ditambahkan ke channel tersebut."
        )
    if "not enough rights" in lowered or "not enough rights to send" in lowered:
        return "Bot tidak punya izin mengirim pesan di channel ini."
    if "bot is not a member" in lowered:
        return "Bot belum menjadi anggota channel. Tambahkan bot sebagai admin."
    return text or "Gagal menghubungi channel."


# -------------------------------------------------------------------- kirim
async def send_text(
    bot,
    db: Database,
    text: str,
    event_key: "str | None" = None,
) -> bool:
    """Kirim satu pesan HTML ke channel. False bila channel belum diatur."""

    settings = await db.get_settings()
    ref = channel_ref(settings)
    if not ref:
        return False
    if event_key and not await db.claim_event(event_key):
        logger.info("Notifikasi channel dilewati (sudah pernah dikirim): %s", event_key)
        return True
    try:
        await bot.send_message(
            chat_id=_target(ref),
            text=clip_html_text(text, 4000),
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
        return True
    except TelegramError as exc:
        logger.warning("Gagal mengirim pesan ke channel %s: %s", ref, exc)
        if event_key:
            # Kirim gagal: lepas klaim supaya job/aksi berikutnya bisa retry.
            await db.release_event(event_key)
        await db.audit(None, "channel_send_failed", f"{ref}: {str(exc)[:200]}")
        return False


async def notify(
    bot,
    db: Database,
    group: str,
    text: str,
    event_key: "str | None" = None,
) -> bool:
    """Kirim notifikasi ke channel bila grupnya diaktifkan admin."""

    settings = await db.get_settings()
    if not group_enabled(settings, group) or not is_ready(settings):
        return False
    return await send_text(bot, db, text, event_key=event_key)


async def send_receipt_photo(
    bot,
    db: Database,
    png: bytes,
    caption: str,
) -> "tuple[bool, str, int | None, str]":
    """Kirim gambar struk ke channel.

    Mengembalikan ``(berhasil, chat_id, message_id, pesan_error)``.
    """

    settings = await db.get_settings()
    ref = channel_ref(settings)
    if not ref:
        return False, "", None, "Channel belum diatur."
    try:
        message = await bot.send_photo(
            chat_id=_target(ref),
            photo=BytesIO(png),
            caption=clip_html_text(caption, MAX_CAPTION),
            parse_mode=ParseMode.HTML,
        )
    except TelegramError as exc:
        reason = _human_error(exc)
        logger.warning("Gagal mengirim struk ke channel %s: %s", ref, reason)
        return False, ref, None, reason
    message_id = getattr(message, "message_id", None)
    return True, ref, int(message_id) if message_id else None, ""


async def test_connection(bot, db: Database) -> "tuple[bool, str]":
    """Hasil pemeriksaan channel siap dipakai atau tidak (teks HTML)."""

    settings = await db.get_settings()
    ref = channel_ref(settings)
    if not ref:
        return False, (
            "📢 <b>Tes Channel Telegram</b>\n\n"
            "Channel belum diatur. Tekan <b>➕ Tambah/Ubah Channel</b> lalu kirim "
            "username (<code>@namachannel</code>) atau ID (<code>-100…</code>)."
        )
    try:
        info = await check_rights(bot, ref)
    except ChannelError as exc:
        return False, (
            "📢 <b>Tes Channel Telegram</b>\n\n"
            f"Channel: <code>{esc(ref)}</code>\n"
            f"❌ {esc(str(exc))}"
        )
    icon = "✅" if info["ok"] else "⚠️"
    lines = [
        "📢 <b>Tes Channel Telegram</b>",
        "",
        f"Channel: <b>{esc(info['title'])}</b>",
        f"Referensi: <code>{esc(ref)}</code>",
        f"ID: <code>{info['chat_id']}</code>",
        f"Status bot: <b>{esc(info['status'])}</b>",
        f"Izin kirim: <b>{'Ya' if info['can_post'] else 'Tidak'}</b>",
        "",
        f"{icon} {esc(info['detail'])}",
    ]
    return bool(info["ok"]), "\n".join(lines)


async def permission_text(bot, db: Database) -> "tuple[bool, str]":
    """Ringkasan status izin bot (dipakai tombol Cek Izin Bot)."""

    ok, text = await test_connection(bot, db)
    stamp = fmt_dt(utc_iso())
    return ok, text + f"\n\n🕒 Diperiksa: {stamp}"
