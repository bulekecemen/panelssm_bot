"""Helper umum: format uang, waktu, pagination, dan render pesan."""

from __future__ import annotations

import asyncio
import html
import logging
import math
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps
from types import SimpleNamespace
from typing import Any, Iterable, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from telegram import InlineKeyboardMarkup, InputMediaPhoto
from telegram.constants import ParseMode
from telegram.error import BadRequest, RetryAfter

from config import TIMEZONE
from utils.throttle import wait_turn

logger = logging.getLogger(__name__)

try:
    LOCAL_TZ = ZoneInfo(TIMEZONE)
except ZoneInfoNotFoundError:  # mis. Termux tanpa paket tzdata
    LOCAL_TZ = timezone.utc
    logger.warning("Timezone %s tidak ditemukan, memakai UTC.", TIMEZONE)

MAX_MESSAGE = 3800
# Batas caption foto Telegram adalah 1024 karakter (setelah tag HTML diproses).
MAX_CAPTION = 1000
# Lama tampil bawaan pesan sementara (detik). 0 = tidak dihapus otomatis.
DEFAULT_NOTICE_SECONDS = 45
MAX_CONTACT_LINKS = 6
CONTACT_LABEL_MAX = 24
CONTACT_URL_MAX = 300

_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")
_VOID_TAGS = {"br", "hr", "wbr"}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def utc_iso(value: "datetime | None" = None) -> str:
    dt = value or now_utc()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def parse_dt(value: Any) -> "datetime | None":
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value))
        except (TypeError, ValueError):
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def local_dt(value: Any) -> "datetime | None":
    dt = parse_dt(value)
    return dt.astimezone(LOCAL_TZ) if dt else None


def fmt_dt(value: Any, fmt: str = "%d/%m/%Y %H:%M") -> str:
    dt = local_dt(value)
    return dt.strftime(fmt) if dt else "-"


def fmt_deadline(*values: Any) -> str:
    """Batas waktu terdekat dari beberapa nilai (yang kosong dilewati)."""

    times = [dt for dt in (local_dt(value) for value in values) if dt is not None]
    return min(times).strftime("%d/%m/%Y %H:%M") if times else "-"


def to_decimal(value: Any, default: str = "0") -> Decimal:
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        try:
            return Decimal(default)
        except InvalidOperation:  # pragma: no cover - default selalu valid
            return Decimal("0")


def format_rupiah(value: Any) -> str:
    """Rp 12.500 (dibulatkan ke rupiah, tanpa pembulatan merugikan)."""

    amount = to_decimal(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    sign = "-" if amount < 0 else ""
    return f"{sign}Rp {abs(int(amount)):,}".replace(",", ".")


def format_price(value: Any) -> str:
    """Harga boleh punya 2 desimal (Rp 1.250,50)."""

    amount = to_decimal(value)
    if amount == amount.to_integral_value():
        return format_rupiah(amount)
    text = f"{amount:,.2f}"
    text = text.replace(",", "_").replace(".", ",").replace("_", ".")
    return f"Rp {text}"


def esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def clip(value: Any, limit: int = 300) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def clip_html(value: Any, limit: int = 300) -> str:
    """Potong SETELAH escape agar tag HTML tidak terbelah."""

    return clip(esc(value), limit)


def paginate(
    items: Sequence[Any], page: int, per_page: int
) -> "tuple[list[Any], int, int, int]":
    """Kembalikan (halaman_items, page_aman, total_halaman, total_item)."""

    total = len(items)
    pages = max(1, math.ceil(total / per_page)) if total else 1
    page = max(0, min(int(page), pages - 1))
    start = page * per_page
    return list(items[start : start + per_page]), page, pages, total


def chunked(items: Iterable[Any], size: int) -> list[list[Any]]:
    data = list(items)
    return [data[i : i + size] for i in range(0, len(data), size)]


def _tag_name(tag: str) -> str:
    return tag.strip("<>").lstrip("/").split(" ", 1)[0].lower()


def _cut_text(segment: str, room: int) -> str:
    """Potong potongan teks tanpa memotong entity HTML (&amp;) di tengah."""

    piece = segment[:room]
    amp = piece.rfind("&")
    if amp != -1 and ";" not in piece[amp:]:
        piece = piece[:amp]
    space = piece.rfind(" ")
    if space >= room // 2:
        piece = piece[:space]
    return piece.rstrip()


def clip_html_text(text: str, limit: int) -> str:
    """Potong teks ber-tag HTML tanpa memotong tag / menyisakan tag terbuka.

    Panjang dihitung dari karakter yang benar-benar tampil di Telegram (tag
    tidak dihitung), dan tag yang masih terbuka ditutup otomatis. Dipakai untuk
    caption foto yang batasnya 1024 karakter: bila menu panjang, banner tetap
    terkirim karena HTML-nya selalu valid.
    """

    if limit <= 0:
        return ""

    out: list[str] = []
    stack: list[str] = []
    visible = 0
    truncated = False
    pos = 0

    def add_text(segment: str) -> bool:
        """Tambahkan teks; kembalikan False bila batas sudah tercapai."""

        nonlocal visible, truncated
        room = limit - visible
        if room <= 0:
            truncated = True
            return False
        if len(segment) <= room:
            out.append(segment)
            visible += len(segment)
            return True
        piece = _cut_text(segment, room)
        out.append(piece)
        visible += len(piece)
        truncated = True
        return False

    for match in _TAG_RE.finditer(text):
        segment = text[pos : match.start()]
        pos = match.end()
        if segment and not add_text(segment):
            break
        tag = match.group(0)
        name = _tag_name(tag)
        out.append(tag)
        if name in _VOID_TAGS:
            continue
        if tag.startswith("</"):
            while stack:
                if stack.pop() == name:
                    break
        else:
            stack.append(name)
    else:
        tail = text[pos:]
        if tail:
            add_text(tail)

    result = "".join(out)
    if truncated:
        result = result.rstrip()
        if visible < limit:
            result += "…"
    for name in reversed(stack):
        result += f"</{name}>"
    return result


def plain_text(text: str) -> str:
    """Buang tag HTML dan ubah entity jadi teks biasa (caption cadangan)."""

    return html.unescape(_TAG_RE.sub("", text))


# Satu layar per chat: kiriman bersamaan untuk chat yang sama diantrikan agar
# tidak ada dua tampilan menu aktif pada satu waktu.
_SCREEN_LOCKS: "dict[int, asyncio.Lock]" = {}


def _screen_lock(chat_id: int) -> asyncio.Lock:
    lock = _SCREEN_LOCKS.get(chat_id)
    if lock is None:
        lock = asyncio.Lock()
        _SCREEN_LOCKS[chat_id] = lock
    return lock


def auto_delete_seconds(settings: Any, default: int = DEFAULT_NOTICE_SECONDS) -> int:
    """Lama tampil pesan sementara dari pengaturan (0 = matikan)."""

    raw = (settings or {}).get("notice_autodelete_seconds") if settings else None
    try:
        value = int(str(raw if raw not in (None, "") else default))
    except (TypeError, ValueError):
        return default
    return max(0, min(value, 3600))


async def _delete_later(bot, chat_id: int, message_id: int, seconds: float) -> None:
    """Hapus satu pesan setelah jeda; kegagalan hanya dicatat di log."""

    try:
        await asyncio.sleep(max(0.0, float(seconds)))
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:  # noqa: BLE001 - pesan bisa sudah dihapus / hak akses habis
        logger.debug(
            "Pesan sementara %s di chat %s tidak dapat dihapus.",
            message_id,
            chat_id,
            exc_info=True,
        )


async def send_temp(
    bot,
    chat_id: int,
    text: str,
    seconds: "float | int" = 0,
    kb: "InlineKeyboardMarkup | None" = None,
    parse_mode: str = ParseMode.HTML,
) -> Any:
    """Kirim pesan sementara yang dihapus otomatis setelah ``seconds`` detik."""

    message = await bot.send_message(
        chat_id=chat_id,
        text=text,
        reply_markup=kb,
        parse_mode=parse_mode,
        disable_web_page_preview=True,
    )
    if seconds and seconds > 0:
        asyncio.create_task(
            _delete_later(bot, int(chat_id), int(message.message_id), seconds)
        )
    return message


async def temp(
    update, context, text: str, kb: "InlineKeyboardMarkup | None" = None
) -> Any:
    """Balas dengan pesan sementara sesuai pengaturan auto hapus admin."""

    message = getattr(update, "effective_message", None)
    chat = getattr(message, "chat", None)
    user = getattr(update, "effective_user", None)
    chat_id = getattr(chat, "id", None) or getattr(user, "id", None)
    if not chat_id:
        return None
    seconds = DEFAULT_NOTICE_SECONDS
    db = None
    application = getattr(context, "application", None)
    if application is not None:
        db = application.bot_data.get("db")
    if db is not None:
        try:
            seconds = auto_delete_seconds(await db.get_settings())
        except Exception:  # noqa: BLE001 - pengaturan opsional
            seconds = DEFAULT_NOTICE_SECONDS
    try:
        return await send_temp(context.bot, int(chat_id), text, seconds, kb)
    except Exception:  # noqa: BLE001 - notifikasi tidak boleh menghentikan alur
        logger.debug("Gagal mengirim pesan sementara.", exc_info=True)
        return None


# Tampilan pesan loading: satu blok quote dengan bar kemajuan yang berputar.
LOADING_TITLE = "✉️ ᴮᵉᵉᵖ..! ᵒⁿᵉ ᵐᵉˢˢᵃᵍᵉˎˊ˗"
LOADING_SUBTITLE = "𝐍𝐨𝐰 𝐥𝐨𝐚𝐝𝐢𝐧𝐠. . .\n\n⋘ 𝑃𝑙𝑒𝑎𝑠𝑒 𝑤𝑎𝑖𝑡... ⋙"
LOADING_BARS: "tuple[tuple[int, str], ...]" = (
    (0, "□□□□□"),
    (20, "■□□□□"),
    (60, "■■■□□"),
    (80, "■■■■□"),
    (90, "■■■■□"),
    (100, "■■■■■"),
)
# Jeda antar langkah bar loading (detik).
LOADING_STEP_SECONDS = 0.35


def loading_text(step: int = 0) -> str:
    """Teks loading ber-quote untuk satu langkah bar kemajuan."""

    index = max(0, min(int(step), len(LOADING_BARS) - 1))
    percent, bar = LOADING_BARS[index]
    return (
        "<blockquote>"
        f"{LOADING_TITLE}\n\n{LOADING_SUBTITLE}\n\n{bar}{percent}%"
        "</blockquote>"
    )


LOADING_TEXT = loading_text()

# Lama minimal pesan loading tampil sebelum diganti menu (detik), supaya bar
# sempat terlihat dan tidak langsung terhapus.
LOADING_MIN_SECONDS = LOADING_STEP_SECONDS * 4

# Animasi bar loading yang sedang berjalan, per pesan (chat_id, message_id).
_LOADING_TASKS: "dict[tuple[int, int], asyncio.Task]" = {}
_LOADING_STARTED: "dict[tuple[int, int], float]" = {}


def _loading_key(message: Any) -> "tuple[int, int] | None":
    chat = getattr(message, "chat", None)
    chat_id = getattr(chat, "id", None)
    message_id = getattr(message, "message_id", None)
    if not chat_id or not message_id:
        return None
    return (int(chat_id), int(message_id))


async def _animate_loading(message: Any, key: "tuple[int, int]") -> None:
    """Putar bar loading sampai 100% atau sampai pesan diganti jadi menu."""

    try:
        for step in range(1, len(LOADING_BARS)):
            await asyncio.sleep(LOADING_STEP_SECONDS)
            await message.edit_text(
                loading_text(step),
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 - pesan bisa sudah diganti atau dihapus
        logger.debug("Animasi bar loading berhenti.", exc_info=True)
    finally:
        if _LOADING_TASKS.get(key) is asyncio.current_task():
            _LOADING_TASKS.pop(key, None)


def _start_loading_animation(message: Any) -> None:
    key = _loading_key(message)
    if key is None:
        return
    try:
        _LOADING_STARTED[key] = asyncio.get_running_loop().time()
        task = asyncio.create_task(_animate_loading(message, key))
    except RuntimeError:  # tidak ada event loop berjalan
        _LOADING_STARTED.pop(key, None)
        return
    _LOADING_TASKS[key] = task


async def wait_loading(placeholder: Any, minimum: "float | None" = None) -> None:
    """Tunggu sebentar agar bar loading sempat terlihat sebelum diganti menu.

    Tanpa jeda ini pesan loading bisa dihapus dalam beberapa milidetik saat
    data menu sudah siap cepat, sehingga animasinya tidak pernah terlihat.
    """

    key = _loading_key(placeholder)
    if key is None:
        return
    started = _LOADING_STARTED.get(key)
    if started is None:
        return
    target = LOADING_MIN_SECONDS if minimum is None else float(minimum)
    remaining = target - (asyncio.get_running_loop().time() - started)
    if remaining > 0:
        await asyncio.sleep(remaining)


async def stop_loading(placeholder: Any) -> None:
    """Hentikan animasi bar loading sebelum pesan diganti atau dihapus."""

    key = _loading_key(placeholder)
    if key is None:
        return
    _LOADING_STARTED.pop(key, None)
    task = _LOADING_TASKS.pop(key, None)
    if task is None or task.done():
        return
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def loading(update, text: "str | None" = None) -> Any:
    """Kirim pesan loading ber-quote, lalu putar bar kemajuannya.

    Kembalikan pesan itu agar bisa diubah menjadi menu akhir dengan
    :func:`finish_loading`. Bila gagal dikirim, kembalikan ``None`` dan menu
    akhir tetap bisa dirender seperti biasa.
    """

    message = getattr(update, "effective_message", None)
    if message is None:
        return None
    try:
        sent = await message.reply_text(
            LOADING_TEXT if text is None else text,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
    except Exception:  # noqa: BLE001 - pesan sementara hanya pemanis
        logger.debug("Gagal mengirim pesan sementara.", exc_info=True)
        return None
    _start_loading_animation(sent)
    return sent


async def finish_loading(
    placeholder: Any,
    text: str,
    kb: "InlineKeyboardMarkup | None" = None,
    parse_mode: str = ParseMode.HTML,
) -> bool:
    """Ubah pesan sementara menjadi menu akhir. True bila berhasil diedit.

    Bila edit gagal (pesan sudah dihapus atau tidak boleh diedit), pesan
    sementara dihapus supaya tidak tertinggal, lalu pemanggil mengirim menu
    akhir lewat jalur biasa.
    """

    if placeholder is None:
        return False
    await wait_loading(placeholder)
    await stop_loading(placeholder)
    try:
        await placeholder.edit_text(
            text,
            reply_markup=kb,
            parse_mode=parse_mode,
            disable_web_page_preview=True,
        )
        return True
    except Exception:  # noqa: BLE001 - pesan bisa hilang/terlalu lama
        logger.debug("Pesan sementara tidak bisa diedit.", exc_info=True)
    try:
        await placeholder.delete()
    except Exception:  # noqa: BLE001
        logger.debug("Pesan sementara tidak bisa dihapus.", exc_info=True)
    return False


async def render(
    query,
    text: str,
    kb: "InlineKeyboardMarkup | None" = None,
    parse_mode: str = ParseMode.HTML,
    photo: Any = None,
) -> None:
    """Kirim layar baru lalu hapus pesan lama supaya chat tetap bersih.

    ``photo`` boleh berupa file_id, URL, ``pathlib.Path``, atau file yang sudah
    dibuka. Bila foto gagal dikirim, layar tetap tampil sebagai teks. Layar
    untuk satu chat dikirim satu per satu sehingga hanya ada satu menu aktif.
    """

    message = getattr(query, "message", None)
    chat = getattr(message, "chat", None)
    user = getattr(query, "from_user", None)
    chat_id = getattr(chat, "id", None) or getattr(user, "id", None)
    if not chat_id:
        return
    async with _screen_lock(int(chat_id)):
        return await _render_locked(query, text, kb, parse_mode, photo)


# Pesan utama aktif per chat: satu tampilan menu per sesi pengguna.
_ACTIVE_MESSAGES: "dict[int, int]" = {}
# Riwayat pesan menu bot per chat. Dipakai untuk membersihkan menu lama yang
# tertinggal (mis. sisa kirim+hapus yang gagal) supaya chat hanya punya satu
# menu. Hanya pesan bot yang dicatat di sini.
_SCREEN_HISTORY: "dict[int, list[int]]" = {}
MAX_SCREEN_HISTORY = 8
# Penanda aman untuk "isi pesan sudah sama" (Telegram: message is not modified).
_UNCHANGED = object()


def active_message_id(chat_id: int) -> "int | None":
    """ID pesan menu yang sedang aktif di satu chat, bila sudah diketahui."""

    return _ACTIVE_MESSAGES.get(int(chat_id))


def remember_message(chat_id: int, message_id: Any) -> None:
    """Catat satu pesan sebagai pesan menu aktif untuk chat ini."""

    if not message_id:
        return
    cid, mid = int(chat_id), int(message_id)
    _ACTIVE_MESSAGES[cid] = mid
    history = _SCREEN_HISTORY.setdefault(cid, [])
    if mid in history:
        history.remove(mid)
    history.append(mid)
    del history[:-MAX_SCREEN_HISTORY]


async def prune_screens(bot, chat_id: int, keep_id: Any) -> None:
    """Hapus pesan menu lama di chat ini, sisakan ``keep_id`` saja.

    Tanpa langkah ini, menu lama bisa tertinggal di atas layar baru (mis. saat
    kirim+hapus gagal atau bot di-restart). Kegagalan hapus diabaikan: pesan
    yang lebih dari 48 jam memang tidak bisa dihapus bot.
    """

    if bot is None or not keep_id:
        return
    cid = int(chat_id)
    keep = int(keep_id)
    for mid in list(_SCREEN_HISTORY.get(cid) or []):
        if int(mid) == keep:
            continue
        try:
            await bot.delete_message(chat_id=cid, message_id=int(mid))
        except Exception:  # noqa: BLE001 - pesan bisa sudah hilang/kedaluwarsa
            logger.debug("Menu lama %s tidak bisa dihapus.", mid, exc_info=True)
    _SCREEN_HISTORY[cid] = [keep]


def forget_active_message(chat_id: int) -> None:
    """Lupakan pesan aktif (mis. pesan sudah dihapus pengguna)."""

    _ACTIVE_MESSAGES.pop(int(chat_id), None)


def _not_modified(exc: Exception) -> bool:
    return "not modified" in str(exc).lower()


def _no_text(exc: Exception) -> bool:
    text = str(exc).lower()
    return "no text" in text or "there is no text" in text


async def _edit_screen_at(
    bot,
    chat_id: int,
    message_id: int,
    text: str,
    kb: "InlineKeyboardMarkup | None",
    parse_mode: str,
    photo: Any,
) -> Any:
    """Edit satu pesan memakai metode sesuai jenis pesannya.

    Teks memakai ``edit_message_text``; pesan bergambar memakai
    ``edit_message_caption`` (bila muat) atau ``edit_message_media``.
    Kembalikan pesan hasil edit, ``_UNCHANGED`` bila isinya memang sudah sama,
    atau ``None`` bila pesan tidak bisa diedit.
    """

    if photo is not None:
        try:
            return await bot.edit_message_media(
                chat_id=chat_id,
                message_id=message_id,
                media=InputMediaPhoto(
                    media=photo,
                    caption=clip_html_text(text, MAX_CAPTION),
                    parse_mode=parse_mode,
                ),
                reply_markup=kb,
            )
        except BadRequest as exc:
            if _not_modified(exc):
                return _UNCHANGED
            logger.debug("Media layar tidak bisa diedit (%s).", exc)
            return None
        except Exception:  # noqa: BLE001 - edit gagal tidak boleh memblokir menu
            logger.debug("Edit media layar gagal.", exc_info=True)
            return None

    try:
        return await bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            reply_markup=kb,
            parse_mode=parse_mode,
            disable_web_page_preview=True,
        )
    except BadRequest as exc:
        if _not_modified(exc):
            return _UNCHANGED
        if not _no_text(exc):
            logger.info("Layar lama tidak bisa diedit (%s).", exc)
            return None
    except Exception:  # noqa: BLE001 - edit gagal tidak boleh memblokir menu
        logger.info("Edit layar gagal.", exc_info=True)
        return None

    # Pesan lama bergambar (banner/QRIS) dan layar berikutnya berupa teks:
    # ganti caption di pesan yang sama selama teksnya muat sebagai caption.
    if len(text) > MAX_CAPTION:
        return None
    try:
        return await bot.edit_message_caption(
            chat_id=chat_id,
            message_id=message_id,
            caption=text,
            reply_markup=kb,
            parse_mode=parse_mode,
        )
    except BadRequest as exc:
        if _not_modified(exc):
            return _UNCHANGED
        logger.info("Caption layar lama tidak bisa diedit (%s).", exc)
        return None
    except Exception:  # noqa: BLE001 - edit gagal tidak boleh memblokir menu
        logger.debug("Edit caption layar gagal.", exc_info=True)
        return None


async def _edit_active(
    bot,
    chat_id: int,
    pressed_id: int,
    text: str,
    kb: "InlineKeyboardMarkup | None",
    parse_mode: str,
    photo: Any,
) -> Any:
    """Perbarui pesan yang ditekan lebih dulu, lalu pesan utama cadangan.

    Urutan ini penting: perubahan harus tampak di pesan yang benar-benar
    ditekan pengguna, bukan di pesan lama di atasnya. Bila pesan yang ditekan
    tidak bisa diedit, pesan utama dicoba; bila keduanya gagal, pemanggil
    mengirim layar baru.
    """

    previous = _ACTIVE_MESSAGES.get(chat_id)
    edited = await _edit_screen_at(
        bot, chat_id, pressed_id, text, kb, parse_mode, photo
    )
    if edited is not None:
        remember_message(chat_id, pressed_id)
        await prune_screens(bot, chat_id, pressed_id)
        return edited

    if previous and previous != pressed_id:
        edited = await _edit_screen_at(
            bot, chat_id, previous, text, kb, parse_mode, photo
        )
        if edited is not None:
            remember_message(chat_id, previous)
            await prune_screens(bot, chat_id, previous)
            return edited
    _ACTIVE_MESSAGES.pop(chat_id, None)
    return None


async def _render_locked(
    query,
    text: str,
    kb: "InlineKeyboardMarkup | None",
    parse_mode: str,
    photo: Any,
) -> Any:
    if len(text) > MAX_MESSAGE:
        text = clip_html_text(text, MAX_MESSAGE)

    message = getattr(query, "message", None)
    chat = getattr(message, "chat", None)
    bot = getattr(query, "bot", None)
    if chat is not None and bot is not None and not hasattr(chat, "send_message"):
        # Objek chat tanpa metode kirim (mis. SimpleNamespace) memakai bot.
        chat = _ChatProxy(bot, int(getattr(chat, "id", 0) or 0))
    pressed_id = getattr(message, "message_id", None)
    chat_id = 0

    if bot is not None and pressed_id:
        chat_id = int(
            getattr(getattr(message, "chat", None), "id", None)
            or getattr(getattr(query, "from_user", None), "id", 0)
            or 0
        )
        if chat_id:
            edited = await _edit_active(
                bot, chat_id, int(pressed_id), text, kb, parse_mode, photo
            )
            if edited is _UNCHANGED:
                return message
            if edited is not None:
                return edited

    # Pesan lama bisa tidak tersedia (lebih dari 48 jam / dihapus).
    if chat is None:
        user = getattr(query, "from_user", None)
        if user is not None:
            await wait_turn(user.id)
            sent_message = await query.bot.send_message(
                chat_id=user.id,
                text=text,
                reply_markup=kb,
                parse_mode=parse_mode,
                disable_web_page_preview=True,
            )
            await _record_screen(user.id, text, sent_message)
            return sent_message
        return None

    sent = False
    sent_message = None
    if photo is not None:
        caption = clip_html_text(text, MAX_CAPTION)
        await wait_turn(chat.id)
        try:
            sent_message = await chat.send_photo(
                photo=photo,
                caption=caption,
                reply_markup=kb,
                parse_mode=parse_mode,
            )
            sent = True
        except Exception as exc:  # noqa: BLE001 - banner opsional
            logger.warning(
                "Gagal kirim banner dengan caption HTML (%s), coba caption teks biasa.",
                exc,
            )
            try:
                await wait_turn(chat.id)
                await chat.send_photo(
                    photo=photo,
                    caption=clip(plain_text(text), MAX_CAPTION),
                    reply_markup=kb,
                )
                sent = True
            except Exception as exc2:  # noqa: BLE001 - banner opsional
                logger.warning("Gagal kirim gambar layar (%s), memakai teks.", exc2)

    if not sent:
        await wait_turn(chat.id)
        try:
            sent_message = await chat.send_message(
                text,
                reply_markup=kb,
                parse_mode=parse_mode,
                disable_web_page_preview=True,
            )
        except RetryAfter as exc:
            # Pembatas laju global sudah menunggu. Bila Telegram minta waktu
            # lebih lama dari batas, layar dilewati supaya handler tidak
            # menggantung dan pengguna tidak menerima pesan error.
            logger.warning("Layar ditunda karena batas Telegram: %s", exc)
            return None
        except BadRequest as exc:
            logger.warning("Gagal kirim layar: %s", exc)
            return None

    await _record_screen(chat.id, text, sent_message)

    # Pesan lama dihapus setelah layar baru terkirim. Pesan menu sebelumnya
    # ikut dibersihkan supaya tidak ada menu ganda di atas layar baru.
    new_id = getattr(sent_message, "message_id", None)
    if bot is not None and sent_message is not None:
        await prune_screens(bot, int(chat.id), new_id)
    try:
        await message.delete()
    except Exception:  # noqa: BLE001 - pesan lama boleh gagal dihapus
        pass
    return sent_message


async def _record_screen(chat_id: int, text: str, message: Any) -> None:
    """Catat pesan layar bot ke riwayat chat (tanpa mengganggu pengiriman)."""

    message_id = getattr(message, "message_id", None)
    if message_id:
        remember_message(int(chat_id), int(message_id))
    try:
        from services import chatlog

        await chatlog.record_out(
            chat_id, "screen", plain_text(text), getattr(message, "message_id", None)
        )
    except Exception:  # noqa: BLE001 - pencatatan bersifat opsional
        logger.debug("Gagal mencatat layar bot ke riwayat chat.", exc_info=True)


class _ChatProxy:
    """``chat`` tiruan dengan ``send_message``/``send_photo`` lewat bot.

    Saat pesan lama tidak bisa diedit, ``_render_locked`` mengirim layar baru
    lewat ``chat.send_message``. Objek chat tiruan harus punya metode itu,
    kalau tidak alur teks (mis. nominal deposit) gagal dengan AttributeError.
    """

    def __init__(self, bot, chat_id: int) -> None:
        self._bot = bot
        self.id = int(chat_id)

    async def send_message(self, text: str, **kwargs: Any) -> Any:
        return await self._bot.send_message(chat_id=self.id, text=text, **kwargs)

    async def send_photo(self, photo: Any, **kwargs: Any) -> Any:
        return await self._bot.send_photo(chat_id=self.id, photo=photo, **kwargs)


class ScreenRef:
    """Pesan ringan agar :func:`render` bisa mengedit pesan tertentu.

    Dipakai saat layar tidak berasal dari callback Telegram (mis. animasi
    loading /start yang hanya menyimpan ``chat_id`` dan ``message_id``).
    """

    def __init__(self, bot, chat_id: int, message_id: int) -> None:
        self.bot = bot
        self.chat = _ChatProxy(bot, int(chat_id))
        self.message_id = int(message_id)
        self.text = None
        self.caption = None
        self.photo = None

    async def delete(self) -> None:
        try:
            await self.bot.delete_message(
                chat_id=self.chat.id, message_id=self.message_id
            )
        except Exception:  # noqa: BLE001 - pesan boleh sudah hilang
            logger.debug("Pesan layar lama tidak bisa dihapus.", exc_info=True)


async def render_to(
    bot,
    chat_id: int,
    message_id: int,
    text: str,
    kb: "InlineKeyboardMarkup | None" = None,
    photo: Any = None,
) -> Any:
    """Edit satu pesan tertentu menjadi layar baru (bukan callback)."""

    ref = ScreenRef(bot, int(chat_id), int(message_id))
    proxy = SimpleNamespace(
        bot=bot, message=ref, from_user=SimpleNamespace(id=int(chat_id))
    )
    return await render(proxy, text, kb, ParseMode.HTML, photo)


async def stage(query: Any, text: str) -> None:
    """Tampilkan status memuat bertahap di layar yang sama.

    Hanya hiasan: bila edit gagal (mis. pesan foto), aksi tetap berjalan dan
    layar akhir dirender oleh pemanggil.
    """

    if query is None:
        return
    # Pertahankan inline keyboard lama: edit tanpa reply_markup menghapus tombol.
    markup = getattr(getattr(query, "message", None), "reply_markup", None)
    try:
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
            reply_markup=markup,
        )
    except Exception:  # noqa: BLE001 - status memuat tidak boleh menggagalkan aksi
        logger.debug("Status memuat tidak bisa ditampilkan.", exc_info=True)


async def typing(update: Any) -> None:
    """Tampilkan indikator "sedang mengetik" sebelum layar yang butuh waktu."""

    try:
        # Layar tombol berubah langsung di pesan yang sama. Indikator
        # "mengetik" hanya berkedip di atas layar lalu hilang, jadi dilewati.
        if getattr(update, "callback_query", None) is not None:
            return
        chat = getattr(update, "effective_chat", None)
        get_bot = getattr(update, "get_bot", None)
        if chat is None or get_bot is None:
            return
        await get_bot().send_chat_action(chat_id=chat.id, action="typing")
    except Exception:  # noqa: BLE001 - indikator hanya pemanis
        logger.debug("Gagal mengirim chat action.", exc_info=True)


def remaining_seconds(deadline: Any) -> "int | None":
    """Sisa detik menuju batas waktu; negatif/None bila tidak diketahui."""

    parsed = parse_dt(deadline)
    if parsed is None:
        return None
    return int((parsed - now_utc()).total_seconds())


def format_remaining(seconds: int) -> str:
    """Format hitung mundur: ``07:45`` atau ``01:02:03`` bila lebih dari sejam."""

    seconds = max(0, int(seconds))
    minutes, secs = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def countdown_text(deadline: Any) -> str:
    """Baris hitung mundur pembayaran, kosong bila batas waktu tidak ada/lewat."""

    left = remaining_seconds(deadline)
    if left is None or left <= 0:
        return ""
    return f"⏳ Sisa waktu: <b>{format_remaining(left)}</b>"


def _contact_entry(line: str) -> "tuple[tuple[str, str] | None, str | None]":
    """Baca satu baris ``Label|URL``; kembalikan entri atau pesan kesalahan."""

    if "|" not in line:
        return None, (
            "Format harus Label|URL, contoh: "
            "WhatsApp|https://wa.me/628123456789."
        )
    label, url = (part.strip() for part in line.split("|", 1))
    if not label or len(label) > CONTACT_LABEL_MAX:
        return None, f"Label harus 1 - {CONTACT_LABEL_MAX} karakter."
    if len(url) > CONTACT_URL_MAX:
        return None, f"URL maksimal {CONTACT_URL_MAX} karakter."
    if any(char.isspace() for char in url):
        return None, "URL tidak boleh berisi spasi."
    if not url.lower().startswith(("http://", "https://")):
        return None, "URL harus dimulai dengan http:// atau https://."
    return (label, url), None


def read_contact_links(raw: Any) -> "list[tuple[str, str]]":
    """Entri kontak yang valid untuk tombol; baris rusak dilewati."""

    links: "list[tuple[str, str]]" = []
    for line in str(raw or "").splitlines():
        line = line.strip()
        if not line:
            continue
        entry, _error = _contact_entry(line)
        if entry is not None:
            links.append(entry)
    return links[:MAX_CONTACT_LINKS]


def check_contact_links(raw: Any) -> "str | None":
    """Pesan kesalahan kontak tambahan, atau ``None`` bila semua baris valid."""

    lines = [line.strip() for line in str(raw or "").splitlines() if line.strip()]
    if not lines:
        return "Kirim minimal satu kontak dengan format Label|URL."
    if len(lines) > MAX_CONTACT_LINKS:
        return f"Maksimal {MAX_CONTACT_LINKS} kontak tambahan."
    for line in lines:
        _entry, error = _contact_entry(line)
        if error:
            return error
    return None


async def safe_answer(query, text: str = "", show_alert: bool = False) -> None:
    try:
        await query.answer(text=text, show_alert=show_alert)
    except Exception:  # noqa: BLE001 - callback lama bisa kedaluwarsa
        pass


# Callback yang masih diproses: cegah tombol yang sama berjalan bersamaan.
_INFLIGHT_CALLBACKS: "set[tuple[int, int, str]]" = set()
# Satu proses callback per chat, supaya tekan beruntun tidak saling menimpa.
_CALLBACK_LOCKS: "dict[int, asyncio.Lock]" = {}


def callback_key(query) -> "tuple[int, int, str] | None":
    """Kunci unik satu callback: (chat, pesan, data tombol)."""

    message = getattr(query, "message", None)
    user = getattr(query, "from_user", None)
    chat_id = getattr(getattr(message, "chat", None), "id", None) or getattr(
        user, "id", None
    )
    if not chat_id:
        return None
    message_id = int(getattr(message, "message_id", 0) or 0)
    return (int(chat_id), message_id, str(getattr(query, "data", "") or ""))


def callback_lock(chat_id: int) -> asyncio.Lock:
    """Kunci proses callback untuk satu chat."""

    lock = _CALLBACK_LOCKS.get(int(chat_id))
    if lock is None:
        lock = asyncio.Lock()
        _CALLBACK_LOCKS[int(chat_id)] = lock
    return lock


def serialized_callback(handler):
    """Bungkus router callback: satu proses per chat, buang tekanan ganda.

    Callback yang sama yang masih berjalan tidak dijalankan ulang (hanya
    dijawab), sehingga tombol yang ditekan berkali-kali dengan cepat tidak
    membuat tampilan bertumpuk atau proses ganda.
    """

    @wraps(handler)
    async def wrapper(update, context):
        query = getattr(update, "callback_query", None)
        key = callback_key(query) if query is not None else None
        if key is None:
            return await handler(update, context)
        if key in _INFLIGHT_CALLBACKS:
            logger.debug("Callback %s masih diproses; diabaikan.", key[2])
            await safe_answer(query)
            return None
        _INFLIGHT_CALLBACKS.add(key)
        try:
            async with callback_lock(key[0]):
                return await handler(update, context)
        finally:
            _INFLIGHT_CALLBACKS.discard(key)

    return wrapper
