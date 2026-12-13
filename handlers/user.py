"""Handler sisi pelanggan."""

from __future__ import annotations

import html
import logging
import re
from pathlib import Path
from typing import Any, Mapping, Sequence

from telegram import InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, RetryAfter
from telegram.ext import ContextTypes

from config import (
    ADMIN_IDS,
    APP_VERSION,
    BASE_DIR,
    GIT_COMMIT,
    MENU_BANNER,
    is_admin,
)
from database import Database
from keyboards import admin_kb, menus
from services import (
    animations,
    banners as banner_service,
    catalog,
    channel,
    chatlog,
    forcejoin,
    info,
    mutations,
    notify,
    orders as order_service,
    sekalipay_flow as sekalipay_service,
    tokoshopp_flow as tokoshopp_service,
    zannpay_flow as zannpay_service,
    pricing,
    receipts,
    rich as rich_service,
    start_loading,
    wallet,
)
from services.orders import is_final_status, order_label, order_progress, payment_label
from utils import helpers, i18n, validators
from utils.helpers import (
    esc,
    fmt_dt,
    format_price,
    format_rupiah,
    now_utc,
    paginate,
    parse_dt,
    utc_iso,
)

logger = logging.getLogger(__name__)

# Gateway QRIS otomatis: jenis metode → modul alurnya.
AUTO_FLOWS = {
    "sekalipay": sekalipay_service,
    "tokoshopp": tokoshopp_service,
    "zannpay": zannpay_service,
}

# Tombol yang tetap bisa dipakai walau syarat bergabung belum terpenuhi.
_ACCESS_FREE_ACTIONS = frozenset(
    {
        "home",
        "info",
        "info:refresh",
        "access",
        "access:check",
        "guide",
        "contact",
        "delchat",
        "delchat:yes",
    }
)

PER_PAGE = 8
HISTORY_PER_PAGE = 6
MAX_TARGET_LEN = 500

# Hitung mundur pembayaran: satu pesan yang sama diedit tiap detik sampai
# batas waktu atau status pembayaran berubah. Tidak ada animasi palsu, hanya
# waktu asli dari ``payment_deadline`` di database.
COUNTDOWN_STEP = 1
COUNTDOWN_RE = re.compile(r"⏳ Sisa waktu: <b>\d{2,}:\d{2}(?::\d{2})?</b>")
COUNTDOWN_EXPIRED = (
    "⌛ <b>WAKTU PEMBAYARAN HABIS</b>\n"
    "Invoice ini sudah kedaluwarsa. Silakan buat pesanan baru."
)
# Langkah tombol ➖/➕. Layanan yang batas atasnya lebih kecil dari langkah
# memakai langkah 1 agar tidak melewati batas minimum/maksimum layanan.
QUANTITY_STEP = 100
COUNTDOWN_TABLES = {"orders", "nokos_orders"}
COUNTDOWN_STATUSES = {
    "pending_payment",
    "awaiting_verification",
    "rejected",
    "resend_requested",
}


def get_db(context: ContextTypes.DEFAULT_TYPE) -> Database:
    return context.application.bot_data["db"]


def _lang(user: "Mapping[str, Any] | None") -> str:
    """Bahasa tampilan pengguna (bawaan: Indonesia)."""

    return i18n.normalize((user or {}).get("lang"))


def _mini_app_url(settings: "Mapping[str, Any] | None") -> str:
    """URL Mini App; hanya URL https yang sah dipakai tombol WebApp."""

    value = str((settings or {}).get("mini_app_url") or "").strip()
    return value if value.startswith("https://") else ""


async def upsert_user(db: Database, tg_user) -> "dict[str, Any]":
    now = utc_iso()
    await db.execute(
        """
        INSERT INTO users(telegram_id, username, full_name, created_at, last_seen)
        VALUES(?, ?, ?, ?, ?)
        ON CONFLICT(telegram_id) DO UPDATE SET
            username  = excluded.username,
            full_name = excluded.full_name,
            last_seen = excluded.last_seen
        """,
        (
            int(tg_user.id),
            (tg_user.username or "")[:64] or None,
            (tg_user.full_name or "")[:120] or None,
            now,
            now,
        ),
    )
    user = await db.fetchone(
        "SELECT * FROM users WHERE telegram_id = ?", (int(tg_user.id),)
    )
    if user is None:  # pragma: no cover - proteksi tambahan
        raise RuntimeError("Gagal menyimpan data pengguna.")
    return user


def _is_blocked(user: Mapping[str, Any]) -> bool:
    return bool(user.get("is_blocked"))


def _as_int(value: Any) -> int:
    """Ubah nilai dari ``user_data`` menjadi int tanpa melempar error."""

    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _page_line(page: int, pages: int) -> str:
    """Label navigasi katalog: ``📄 Halaman 2/8``."""

    total = max(1, int(pages))
    return f"📄 Halaman {int(page) + 1}/{total}"


def _enrich_prices(
    rows: Sequence[Mapping[str, Any]], settings: Mapping[str, Any]
) -> "list[dict[str, Any]]":
    enriched: "list[dict[str, Any]]" = []
    for row in rows:
        item = dict(row)
        item["sell_price"] = pricing.service_unit_price(item, settings)
        enriched.append(item)
    return enriched


_BOT_STARTED = helpers.now_utc()


def _runtime_text() -> str:
    """Lama bot hidup sejak proses dijalankan (format seperti 0h 24m 54s)."""

    seconds = max(0, int((helpers.now_utc() - _BOT_STARTED).total_seconds()))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}h {minutes}m {secs}s"


def _main_text(
    settings: Mapping[str, Any],
    user: "Mapping[str, Any] | None" = None,
    total_orders: int = 0,
    total_paid: int = 0,
    bot_paid: int = 0,
    total_members: int = 0,
) -> str:
    name = str(settings.get("bot_name") or "PENELSSMSTORE").strip().upper()
    info = str(settings.get("store_info") or "").strip()
    tagline = str(
        settings.get("menu_tagline") or "⭐ Trusted & High Quality Product"
    ).strip()
    lines = [
        f"<b>{esc(name)}</b>",
        f"<tg-spoiler>👤 AUTO ORDER {esc(name)}</tg-spoiler>",
        f"<tg-spoiler>{esc(tagline)}</tg-spoiler>",
        "",
    ]
    if user is not None:
        username = str(user.get("username") or "").strip()
        lines.extend(
            [
                "<blockquote expandable>",
                "<b>📊 Info Member (tap buat detail)</b>",
                "",
                f"👤 Member: {'@' + esc(username) if username else '-'}",
                f"🆔 User ID: <code>{int(user['telegram_id'])}</code>",
                f"🧾 Total Pesanan: {total_orders}",
                f"💸 Total Transaksi: {format_rupiah(total_paid)}",
                f"📅 Bergabung: {fmt_dt(user.get('created_at'), '%d/%m/%Y')}",
                f"💰 Total Pendapatan Bot: {format_rupiah(bot_paid)}",
                f"👥 Total Member: {total_members}",
                f"⏱ Runtime: {_runtime_text()}",
                "</blockquote>",
                "",
            ]
        )
    lines.append(info or "Selamat datang! Silakan pilih menu di bawah ini 👇")
    return "\n".join(lines)


RICH_BANNER_TAG = '<img src="tg://photo?id=banner"/>'


def _rich_banner(
    banner: Any,
) -> "tuple[str, list[dict[str, Any]], Any]":
    """Tag gambar, media, dan file unggahan untuk banner menu.

    Banner dari admin bisa berupa file_id Telegram, URL ``http(s)``, atau file
    lokal bawaan proyek. File lokal diunggah bersama rich message, jadi banner
    tetap tampil dan tetap bisa diganti dari panel admin.
    """

    if banner is None:
        return "", [], None
    if isinstance(banner, Path):
        if not banner.is_file():
            return "", [], None
        media = {
            "id": "banner",
            "media": {
                "type": "photo",
                "media": f"attach://{rich_service.PHOTO_FIELD}",
            },
        }
        return RICH_BANNER_TAG, [media], banner
    value = str(banner).strip()
    if not value.startswith(("http://", "https://", "AgAC", "AgAD")):
        return "", [], None
    media = {"id": "banner", "media": {"type": "photo", "media": value}}
    return RICH_BANNER_TAG, [media], None


def _menu_rich_html(
    settings: Mapping[str, Any],
    user: "Mapping[str, Any] | None" = None,
    total_orders: int = 0,
    total_paid: int = 0,
    bot_paid: int = 0,
    total_members: int = 0,
    banner_tag: str = "",
) -> str:
    """HTML rich message menu utama: data member dalam tabel Info/Detail."""

    name = str(settings.get("bot_name") or "PENELSSMSTORE").strip().upper()
    info = str(settings.get("store_info") or "").strip()
    tagline = str(
        settings.get("menu_tagline") or "⭐ Trusted & High Quality Product"
    ).strip()
    parts = [
        banner_tag,
        f"<p><b>{esc(name)}</b></p>",
        f"<p><tg-spoiler>👤 AUTO ORDER {esc(name)}</tg-spoiler></p>",
        f"<p><tg-spoiler>{esc(tagline)}</tg-spoiler></p>",
    ]
    if user is not None:
        username = str(user.get("username") or "").strip()
        rows = (
            ("👥 Member", "@" + esc(username) if username else "-"),
            ("🆔 User ID", f"<code>{int(user['telegram_id'])}</code>"),
            ("🧾 Total Pesanan", str(int(total_orders))),
            ("💸 Total Transaksi", esc(format_rupiah(total_paid))),
            ("📅 Bergabung", esc(fmt_dt(user.get("created_at"), "%d/%m/%Y"))),
            ("💰 Total Pendapatan Bot", esc(format_rupiah(bot_paid))),
            ("👥 Total Member", str(int(total_members))),
            ("⏱ Runtime", esc(_runtime_text())),
        )
        cells = "".join(
            f"<tr><td>{label}</td><td>{value}</td></tr>" for label, value in rows
        )
        parts.append(
            "<details><summary>📊 Tap untuk melihat Info Member</summary>"
            "<blockquote><table bordered striped>"
            "<tr><th>Info</th><th>Detail</th></tr>"
            f"{cells}</table></blockquote></details>"
        )
    if info:
        body = "".join(
            f"<p>{esc(part.strip())}</p>"
            for part in re.split(r"\n\s*\n", info)
            if part.strip()
        )
        parts.append(
            f"<details><summary>📄 Tentang {esc(name)}</summary>"
            f"<blockquote>{body}</blockquote></details>"
        )
    else:
        parts.append("<p>Selamat datang! Silakan pilih menu di bawah ini 👇</p>")
    return "".join(parts)


async def _drop_screen(message: Any) -> None:
    """Hapus layar lama setelah layar baru terkirim."""

    if message is None:
        return
    try:
        await message.delete()
    except Exception:  # noqa: BLE001 - pesan boleh sudah hilang
        logger.debug("Gagal menghapus layar lama.", exc_info=True)


async def _edit_rich(
    bot: Any,
    old: Any,
    html_text: str,
    kb: Any,
    media: "list[dict[str, Any]] | None" = None,
) -> bool:
    """Ganti rich message lama di tempat. False = perlu kirim layar baru."""

    chat = getattr(old, "chat", None)
    chat_id = getattr(chat, "id", None)
    message_id = getattr(old, "message_id", None)
    if not chat_id or not message_id:
        return False
    # Perbarui pesan yang ditekan lebih dulu, supaya perubahan tampak di
    # tempat yang benar dan tidak memunculkan menu ganda di atas.
    target = int(message_id)
    try:
        await rich_service.edit(
            bot,
            int(chat_id),
            int(target),
            html_text,
            kb,
            media=media,
        )
    except Exception as exc:  # noqa: BLE001 - edit opsional, jangan gagalkan menu
        logger.info("Edit tabel menu gagal (%s); kirim layar baru.", exc)
        return False
    helpers.remember_message(int(chat_id), int(target))
    return True


async def _send_rich(
    bot: Any,
    chat_id: int,
    html_text: str,
    kb: Any,
    media: "list[dict[str, Any]] | None" = None,
    photo: Any = None,
    plain_html: "str | None" = None,
) -> bool:
    """Kirim menu utama sebagai rich message. False = pakai cara lama."""

    try:
        result = await rich_service.send(
            bot, int(chat_id), html_text, kb, media=media, photo=photo
        )
        # Ingat pesan menu baru supaya tombol berikutnya mengedit pesan ini,
        # bukan mengirim menu tambahan.
        if isinstance(result, Mapping):
            helpers.remember_message(int(chat_id), result.get("message_id"))
        return True
    except Exception as exc:  # noqa: BLE001 - tabel opsional, jangan gagalkan menu
        logger.warning("Kirim tabel menu gagal (%s).", exc)
    if (media or photo) and plain_html:
        try:
            await rich_service.send(bot, int(chat_id), plain_html, kb)
            return True
        except Exception as exc:  # noqa: BLE001 - tanpa banner juga gagal
            logger.warning("Kirim tabel menu tanpa banner gagal (%s).", exc)
    return False


def _menu_banner(settings: "Mapping[str, Any] | None" = None) -> "Any":
    """Banner menu: pengaturan admin > MENU_BANNER > assets/banner.jpg."""

    raw = str((settings or {}).get("menu_banner") or MENU_BANNER or "").strip()
    if raw:
        if raw.startswith(("http://", "https://", "AgAC", "AgAD")):
            return raw
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = BASE_DIR / path
        if path.is_file():
            return path
        logger.warning("Banner menu tidak ditemukan: %s", raw)
        return None
    default = BASE_DIR / "assets" / "banner.jpg"
    return default if default.is_file() else None


async def _menu_stats(db: Database, telegram_id: int) -> "tuple[int, int, int, int]":
    """(pesanan user, transaksi user, pendapatan bot, total member)."""

    row = await db.fetchone(
        "SELECT "
        "(SELECT COUNT(*) FROM orders WHERE user_telegram_id = ?) AS user_orders, "
        "(SELECT COALESCE(SUM(total_price), 0) FROM orders "
        " WHERE user_telegram_id = ? AND payment_status = 'paid') AS user_paid, "
        "(SELECT COALESCE(SUM(total_price), 0) FROM orders "
        " WHERE payment_status = 'paid') AS bot_paid, "
        "(SELECT COUNT(*) FROM users) AS total_members",
        (telegram_id, telegram_id),
    )
    if not row:
        return 0, 0, 0, 0
    return (
        int(row["user_orders"] or 0),
        int(row["user_paid"] or 0),
        int(row["bot_paid"] or 0),
        int(row["total_members"] or 0),
    )


def _access_label(state: Mapping[str, Any]) -> str:
    """Teks status akses untuk Info Bot, termasuk alasan bila tidak wajib."""

    if not state.get("required"):
        if state.get("admin"):
            return "Tidak diwajibkan (akun admin)"
        if not state.get("enabled"):
            return "Tidak diwajibkan (syarat mati)"
        return "Tidak diwajibkan (channel kosong)"
    return "✅ Terbuka" if state.get("joined") else "🔒 Belum aktif"


async def _force_state(
    context: ContextTypes.DEFAULT_TYPE,
    settings: Mapping[str, Any],
    user_id: int,
    use_cache: bool = True,
) -> "dict[str, Any]":
    """Periksa syarat bergabung. Kegagalan pemeriksaan = akses ditutup."""

    try:
        return await forcejoin.check(
            context.bot, settings, int(user_id), use_cache=use_cache
        )
    except Exception:  # noqa: BLE001 - jangan pernah membuka akses karena error
        logger.exception("Pemeriksaan syarat bergabung gagal.")
        return {"required": True, "joined": False, "missing": [], "errors": ["gagal memeriksa channel"]}


async def _show_force_join(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    state: "Mapping[str, Any] | None" = None,
) -> None:
    """Layar Force Join: tombol bergabung, cek ulang, dan kembali."""

    db = get_db(context)
    settings = await db.get_settings()
    if state is None:
        state = await _force_state(context, settings, int(update.effective_user.id))
    if not state.get("required"):
        await helpers.safe_answer(
            update.callback_query, "Akun ini tidak diwajibkan bergabung."
        )
        await helpers.render(
            update.callback_query,
            "🔓 <b>AKSES TERBUKA</b>\n\n"
            "Akun ini tidak diwajibkan bergabung ke channel.\n"
            "Semua fitur bisa dipakai.",
            menus.back_menu(),
        )
        return
    channels = forcejoin.channels(settings)
    missing_keys = {str(item.get("key") or "") for item in state.get("missing") or []}
    lines = [
        "🔒 <b>AKSES BELUM TERBUKA</b>",
        "",
        "Untuk mendapatkan akses seluruh fitur bot,",
        "Anda wajib bergabung ke channel berikut:",
        "",
    ]
    for index, item in enumerate(channels, 1):
        label = esc(item.get("label") or "Channel")
        mark = "✅" if item.get("key") not in missing_keys else str(item.get("emoji") or "📢")
        lines.append(f"{index}. {mark} {label}")
    lines.extend(["", "Setelah bergabung, tekan tombol <b>CEK KEANGGOTAAN</b>."])
    if state.get("errors"):
        lines.extend(
            [
                "",
                "⚠️ Sebagian channel belum bisa diperiksa. Pastikan bot sudah "
                "menjadi admin channel, lalu coba lagi.",
            ]
        )
    await helpers.render(update.callback_query, "\n".join(lines), menus.force_join(channels))


async def _passes_force_join(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> bool:
    """True bila pengguna boleh memakai fitur yang dilindungi.

    Pemeriksaan selalu memakai Telegram Bot API (bukan tombol atau cache),
    jadi pengguna yang keluar dari channel langsung kehilangan akses.
    """

    db = get_db(context)
    settings = await db.get_settings()
    if not forcejoin.is_ready(settings):
        return True
    state = await _force_state(context, settings, int(update.effective_user.id))
    if state.get("joined"):
        return True
    await helpers.safe_answer(
        update.callback_query, "Ikuti channel wajib dulu untuk membuka akses.", True
    )
    await _show_force_join(update, context, state)
    return False


async def _show_bot_info(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Menu Info Bot: tabel dua kolom dari data database.

    Pesan sementara loading ber-quote ditampilkan lebih dulu, lalu diedit
    menjadi menu akhir. Bila data gagal dimuat, pesan itu menjadi pemberitahuan
    error dengan tombol coba lagi, jadi tidak ada pesan loading tertinggal.
    """

    query = update.callback_query
    placeholder = await helpers.loading(update)
    db = get_db(context)
    kb = menus.retry("m:info")
    try:
        settings = await db.get_settings()
        user = await upsert_user(db, update.effective_user)
        state = await _force_state(context, settings, int(user["telegram_id"]))
        owner = await info.owner_tag(
            context.bot, db, ADMIN_IDS[0] if ADMIN_IDS else 0
        )
        rows = await info.snapshot(
            db,
            user,
            settings,
            _access_label(state),
            APP_VERSION,
            GIT_COMMIT,
            owner=owner,
            member=info.member_tag(update.effective_user),
        )
    except Exception:  # noqa: BLE001 - tampilkan pesan gagal, bukan layar kosong
        logger.exception("Gagal memuat menu Info Bot.")
        text = (
            "⚠️ <b>Info bot gagal dimuat</b>\n\n"
            "Terjadi kendala saat mengambil data. Silakan coba lagi."
        )
        if not await helpers.finish_loading(placeholder, text, kb):
            await helpers.render(query, text, kb)
        return

    details = "\n".join(
        f"• <b>{html.escape(str(label))}</b>: {html.escape(str(value))}"
        for label, value in rows
    )
    access_available = bool(state.get("required") and not state.get("joined"))
    note = (
        "ℹ️ Akses ditutup karena kamu belum atau sudah tidak bergabung ke "
        "channel. Tekan <b>DAPATKAN AKSES</b> untuk membukanya lagi."
        if access_available
        else "ℹ️ Akses akun ini terbuka."
    )
    text = "📊 <b>INFORMASI BOT</b>\n\n" f"{details}\n\n" f"{note}"
    kb = menus.info_menu(access_available=access_available)
    if not await helpers.finish_loading(placeholder, text, kb):
        await helpers.render(query, text, kb)


async def _check_force_join(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Tombol CEK KEANGGOTAAN: periksa ulang ke Telegram lalu lanjutkan."""

    query = update.callback_query
    db = get_db(context)
    settings = await db.get_settings()
    if not forcejoin.is_ready(settings):
        await helpers.safe_answer(query, "Syarat bergabung sedang tidak aktif.")
        await show_main(update, context)
        return
    # Tombol ini sengaja melewati cache: hasil harus yang terbaru dari Telegram.
    state = await _force_state(
        context, settings, int(update.effective_user.id), use_cache=False
    )
    if state.get("joined"):
        await helpers.safe_answer(
            query, "✅ Verifikasi berhasil. Akses berhasil dibuka."
        )
        await helpers.render(
            query,
            "✅ <b>VERIFIKASI BERHASIL</b>\n\n"
            "Anda sudah bergabung dengan channel wajib.\n\n"
            "🔓 Akses berhasil dibuka.\n"
            "Silakan gunakan seluruh fitur bot.",
            menus.back_menu("🛒 Mulai Belanja", "m:buy"),
        )
        return
    await helpers.safe_answer(
        query, "Masih ada channel yang belum diikuti.", True
    )
    await _show_force_join(update, context, state)


def _countdown_name(table: str, order_id: int) -> str:
    return f"countdown:{table}:{order_id}"


def schedule_countdown(
    context: ContextTypes.DEFAULT_TYPE,
    message: Any,
    table: str,
    order_id: int,
    deadline: Any,
    text: str,
    kb: Any = None,
) -> None:
    """Jadwalkan edit pesan pembayaran tiap 45 detik (hitung mundur asli).

    ``kb`` wajib dikirim ulang setiap edit: Telegram menghapus inline keyboard
    bila ``reply_markup`` tidak disertakan. Tanpa ``kb`` job tidak dijadwalkan.
    """

    if message is None or kb is None or table not in COUNTDOWN_TABLES:
        return
    left = helpers.remaining_seconds(deadline)
    if left is None or left <= 0 or left > 6 * 3600:
        return
    queue = getattr(context.application, "job_queue", None)
    if queue is None:
        return
    name = _countdown_name(table, int(order_id))
    data = {
        "chat_id": int(getattr(message, "chat_id", 0) or 0),
        "message_id": int(getattr(message, "message_id", 0) or 0),
        "table": table,
        "order_id": int(order_id),
        "deadline": str(deadline),
        "text": text,
        "photo": bool(getattr(message, "photo", None)),
        "markup": kb,
    }
    if not data["chat_id"] or not data["message_id"]:
        return
    try:
        for job in queue.get_jobs_by_name(name):
            job.schedule_removal()
    except Exception:  # noqa: BLE001 - job lama boleh tidak ada
        pass
    try:
        queue.run_once(countdown_tick, 2, data=data, name=name)
    except Exception:  # noqa: BLE001 - hitung mundur tidak boleh memblokir layar
        logger.debug("Gagal menjadwalkan hitung mundur.", exc_info=True)


async def _edit_countdown(
    context: ContextTypes.DEFAULT_TYPE, data: Mapping[str, Any], text: str
) -> bool:
    """Edit pesan pembayaran yang sama. True bila Telegram menerima edit."""

    markup = data.get("markup")
    if markup is None:
        return False
    try:
        if data.get("photo"):
            await context.bot.edit_message_caption(
                chat_id=int(data["chat_id"]),
                message_id=int(data["message_id"]),
                caption=helpers.clip_html_text(text, helpers.MAX_CAPTION),
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
            )
        else:
            await context.bot.edit_message_text(
                chat_id=int(data["chat_id"]),
                message_id=int(data["message_id"]),
                text=text,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
                reply_markup=markup,
            )
        return True
    except Exception:  # noqa: BLE001 - pesan bisa sudah dihapus/diubah pengguna
        logger.debug("Edit hitung mundur gagal.", exc_info=True)
        return False


async def countdown_tick(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Perbarui baris "Sisa waktu" pada pesan pembayaran tiap detik."""

    job = getattr(context, "job", None)
    data = dict(getattr(job, "data", None) or {})
    table = str(data.get("table") or "")
    if table not in COUNTDOWN_TABLES:
        return
    order_id = int(data.get("order_id") or 0)
    # Tanpa keyboard, edit akan MENGHAPUS tombol. Lebih baik tidak diedit.
    markup = data.get("markup")
    if markup is None:
        return
    left = helpers.remaining_seconds(data.get("deadline"))
    if left is None:
        return
    base_text = str(data.get("text") or "")
    if left <= 0:
        # Timer berhenti dan pesan menampilkan waktu habis. Status pembayaran
        # tetap ditentukan job kedaluwarsa & verifikasi gateway, bukan timer.
        await _edit_countdown(context, data, COUNTDOWN_RE.sub(COUNTDOWN_EXPIRED, base_text))
        return
    db = context.application.bot_data.get("db")
    if db is not None:
        row = await db.fetchone(
            f"SELECT payment_status FROM {table} WHERE id = ?", (order_id,)
        )
        if not row or str(row["payment_status"]) not in COUNTDOWN_STATUSES:
            return
    text = COUNTDOWN_RE.sub(
        f"⏳ Sisa waktu: <b>{helpers.format_remaining(left)}</b>", base_text
    )
    if text == base_text:
        return
    next_text = text
    delay = COUNTDOWN_STEP
    try:
        if data.get("photo"):
            await context.bot.edit_message_caption(
                chat_id=int(data["chat_id"]),
                message_id=int(data["message_id"]),
                caption=helpers.clip_html_text(text, helpers.MAX_CAPTION),
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
            )
        else:
            await context.bot.edit_message_text(
                chat_id=int(data["chat_id"]),
                message_id=int(data["message_id"]),
                text=text,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
                reply_markup=markup,
            )
    except RetryAfter as exc:
        # Batas edit Telegram: timer tetap hidup, coba lagi setelah jeda.
        delay = max(COUNTDOWN_STEP, float(getattr(exc, "retry_after", 3) or 3))
        next_text = base_text
    except BadRequest as exc:
        if "not modified" not in str(exc).lower():
            logger.debug("Edit hitung mundur gagal.", exc_info=True)
            return
        # Teks sama persis: jadwalkan ulang tanpa menghentikan timer.
        next_text = base_text
    except Exception:  # noqa: BLE001 - pesan sudah dihapus/diubah pengguna
        logger.debug("Edit hitung mundur gagal.", exc_info=True)
        return
    queue = getattr(context.application, "job_queue", None)
    if queue is None:
        return
    try:
        queue.run_once(
            countdown_tick,
            delay,
            data={**data, "text": next_text},
            name=_countdown_name(table, order_id),
        )
    except Exception:  # noqa: BLE001
        logger.debug("Gagal menjadwalkan ulang hitung mundur.", exc_info=True)


async def _main_failed(update: Update, placeholder: Any = None) -> None:
    """Pesan gagal yang ramah + tombol Coba Lagi (bukan layar kosong)."""

    text = (
        "⚠️ <b>Menu gagal dimuat</b>\n\n"
        "Terjadi kendala saat mengambil data toko. Silakan coba lagi."
    )
    kb = menus.retry()
    if placeholder is not None:
        try:
            await placeholder.edit_text(
                text, reply_markup=kb, parse_mode=ParseMode.HTML
            )
            return
        except Exception:  # noqa: BLE001 - pesan loading bisa sudah hilang
            logger.debug("Gagal menulis pesan gagal ke pesan loading.", exc_info=True)
    query = update.callback_query
    if query is not None:
        try:
            await helpers.render(query, text, kb)
            return
        except Exception:  # noqa: BLE001
            logger.debug("Gagal mengirim layar gagal.", exc_info=True)
    message = update.effective_message
    if message is None:
        return
    try:
        await message.reply_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)
    except Exception:  # noqa: BLE001 - jangan lempar error kedua
        logger.debug("Gagal mengirim pesan gagal.", exc_info=True)


async def show_main(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    placeholder: Any = None,
) -> None:
    """Tampilkan menu utama setelah loading inisialisasi server.

    ``placeholder`` = objek :class:`services.start_loading.Boot` dari /start.
    Untuk tombol **MENU UTAMA**, loading dimulai pada pesan menu yang sedang
    aktif. Menu baru tampil setelah progres mencapai 100%; bila data gagal
    dimuat, pengguna melihat status gagal yang jujur + tombol **Coba Lagi**.
    """

    boot = placeholder if isinstance(placeholder, start_loading.Boot) else None
    query = update.callback_query
    # Loading server HANYA untuk /start dan tombol MENU UTAMA (`m:home`).
    if boot is None and query is not None and str(query.data) == "m:home":
        message = getattr(query, "message", None)
        chat = getattr(message, "chat", None) or update.effective_chat
        chat_id = getattr(chat, "id", None)
        pressed_id = getattr(message, "message_id", None)
        if chat_id and pressed_id:
            boot = await start_loading.begin(
                context.bot,
                int(chat_id),
                int(pressed_id),
                int(update.effective_user.id),
            )

    try:
        db = get_db(context)
        settings = await db.get_settings()
        tg_user = update.effective_user
        user = await upsert_user(db, tg_user) if tg_user else None
        total_orders = 0
        total_paid = 0
        bot_paid = 0
        total_members = 0
        if user is not None:
            total_orders, total_paid, bot_paid, total_members = await _menu_stats(
                db, int(user["telegram_id"])
            )
        text = _main_text(
            settings, user, total_orders, total_paid, bot_paid, total_members
        )
    except Exception:  # noqa: BLE001 - tampilkan tombol Coba Lagi, bukan diam
        logger.exception("Gagal memuat menu utama.")
        if boot is not None:
            await boot.fail(
                "Data server atau database tidak dapat dimuat.", menus.retry()
            )
        else:
            await _main_failed(update, placeholder)
        return

    if boot is not None and not await boot.finish():
        await boot.fail("Inisialisasi server gagal diselesaikan.", menus.retry())
        return

    kb = menus.main_menu(
        is_admin(tg_user.id if tg_user else None),
        lang=_lang(user),
        mini_app_url=_mini_app_url(settings),
    )
    banner = _menu_banner(settings)
    banner_tag, banner_media, banner_photo = _rich_banner(banner)
    rich_html = _menu_rich_html(
        settings,
        user,
        total_orders,
        total_paid,
        bot_paid,
        total_members,
        banner_tag=banner_tag,
    )
    rich_plain = (
        _menu_rich_html(
            settings, user, total_orders, total_paid, bot_paid, total_members
        )
        if banner_tag
        else None
    )

    if update.callback_query:
        # Animasi "loading" hanya saat menu dibuka lewat tombol, bukan /start.
        await animations.loading(context.bot, tg_user.id if tg_user else None, settings)
        old = update.callback_query.message
        chat = getattr(old, "chat", None) or update.effective_chat
        chat_id = getattr(chat, "id", None)
        # Layar lama diedit di tempat (seperti menu Nokos) agar chat tidak
        # berkedip. Banner file lokal tidak bisa diedit, jadi lewati jalur ini.
        if (
            banner_photo is None
            and old is not None
            and await _edit_rich(
                context.bot, old, rich_html, kb, media=banner_media or None
            )
        ):
            return
        if chat_id and await _send_rich(
            context.bot,
            int(chat_id),
            rich_html,
            kb,
            media=banner_media,
            photo=banner_photo,
            plain_html=rich_plain,
        ):
            await _drop_screen(old)
            # Menu lama di atas ikut dibersihkan supaya tidak ada dua menu.
            await helpers.prune_screens(
                context.bot,
                int(chat_id),
                helpers.active_message_id(int(chat_id)),
            )
            return
        await helpers.render(update.callback_query, text, kb, photo=banner)
        return

    if boot is not None:
        # Pesan loading yang sama berubah menjadi menu utama (tanpa pesan baru).
        ref = helpers.ScreenRef(context.bot, boot.chat_id, boot.message_id)
        if banner_photo is None and await _edit_rich(
            context.bot, ref, rich_html, kb, media=banner_media or None
        ):
            return
        await helpers.render_to(
            context.bot, boot.chat_id, boot.message_id, text, kb, photo=banner
        )
        return

    message = update.effective_message
    chat = update.effective_chat or getattr(message, "chat", None)
    chat_id = getattr(chat, "id", None)
    if chat_id and await _send_rich(
        context.bot,
        int(chat_id),
        rich_html,
        kb,
        media=banner_media,
        photo=banner_photo,
        plain_html=rich_plain,
    ):
        return
    if banner is not None:
        try:
            await message.reply_photo(
                photo=banner,
                caption=helpers.clip_html_text(text, helpers.MAX_CAPTION),
                reply_markup=kb,
                parse_mode=ParseMode.HTML,
            )
            return
        except Exception:  # noqa: BLE001 - banner opsional
            logger.warning("Gagal kirim banner menu, memakai teks.")
    await message.reply_text(
        text,
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


# ------------------------------------------------------------------ commands
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = get_db(context)
    context.user_data.clear()
    user = await upsert_user(db, update.effective_user)
    if _is_blocked(user):
        await update.effective_message.reply_text(
            "🚫 Akun kamu diblokir. Hubungi admin untuk informasi lebih lanjut."
        )
        return
    # Loading inisialisasi server tampil dulu di satu pesan; pesan yang sama
    # berubah menjadi menu utama setelah progres mencapai 100%.
    boot = await start_loading.begin_by_reply(update, int(update.effective_user.id))
    # Animasi sambutan dikirim di latar belakang agar menu tidak tertunda.
    try:
        settings = await db.get_settings()
        context.application.create_task(
            animations.welcome(
                context.bot, int(update.effective_user.id), settings
            ),
            update=update,
            name=f"anim-welcome:{update.effective_user.id}",
        )
    except Exception:  # noqa: BLE001 - animasi tidak boleh menggagalkan /start
        logger.debug("Gagal menjadwalkan animasi sambutan.", exc_info=True)
    # Struk yang sebelumnya gagal terkirim karena pembeli belum memulai bot
    # dikirim sekarang tanpa menahan tampilan menu utama.
    try:
        context.application.create_task(
            receipts.deliver_waiting_for_user(
                context.bot, db, int(update.effective_user.id)
            ),
            update=update,
            name=f"receipt-wait:{update.effective_user.id}",
        )
    except Exception:  # noqa: BLE001 - antrean struk tidak boleh menggagalkan /start
        logger.debug("Gagal menjadwalkan pengiriman struk antrean.", exc_info=True)
    await show_main(update, context, placeholder=boot)


async def guide_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = get_db(context)
    settings = await db.get_settings()
    await update.effective_message.reply_text(
        esc(settings.get("guide_text") or "-"),
        reply_markup=menus.back_menu(),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def search_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = get_db(context)
    user = await upsert_user(db, update.effective_user)
    if _is_blocked(user):
        return
    query = " ".join(context.args or []).strip()
    if not query:
        context.user_data["state"] = "await_search"
        await update.effective_message.reply_text(
            "🔍 Kirim kata kunci layanan yang ingin dicari.\n"
            "Contoh: <code>followers instagram</code>",
            reply_markup=menus.cancel_draft(),
            parse_mode=ParseMode.HTML,
        )
        return
    await _show_search(update, context, query, 0)


# ------------------------------------------------------------------- helpers
async def _lang_for(db: Database, telegram_id: int) -> str:
    """Bahasa pengguna dari database (bawaan: Indonesia)."""

    value = await db.scalar(
        "SELECT lang FROM users WHERE telegram_id = ?",
        (int(telegram_id),),
        default="id",
    )
    return i18n.normalize(value)


async def _get_category_name(db: Database, category_id: int) -> str:
    row = await db.fetchone("SELECT name FROM categories WHERE id = ?", (category_id,))
    return str(row["name"]) if row else "Kategori"


async def _show_categories(
    update: Update, context: ContextTypes.DEFAULT_TYPE, page: int = 0
) -> None:
    await helpers.typing(update)
    db = get_db(context)
    lang = await _lang_for(db, int(update.effective_user.id))
    rows = await catalog.list_categories(db)
    if not rows:
        query = update.callback_query
        text = i18n.t(lang, "svc_cat_title") + "\n\n" + i18n.t(lang, "svc_no_active")
        if query:
            await helpers.render(query, text, menus.back_menu())
        else:
            await update.effective_message.reply_text(
                text, reply_markup=menus.back_menu(), parse_mode=ParseMode.HTML
            )
        return

    page_rows, safe_page, pages, total = paginate(rows, page, PER_PAGE)
    text = "\n\n".join(
        [
            i18n.t(lang, "svc_cat_title"),
            i18n.t(lang, "svc_cat_count", total=total),
            _page_line(safe_page, pages),
            i18n.t(lang, "svc_price_hint"),
            i18n.t(lang, "svc_platform_hint"),
        ]
    )
    kb = menus.categories(page_rows, safe_page, pages, lang)
    if update.callback_query:
        await helpers.render(update.callback_query, text, kb)
    else:
        await update.effective_message.reply_text(
            text, reply_markup=kb, parse_mode=ParseMode.HTML
        )


async def _show_services(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    category_id: int,
    page: int = 0,
) -> None:
    await helpers.typing(update)
    db = get_db(context)
    lang = await _lang_for(db, int(update.effective_user.id))
    settings = await db.get_settings()
    rows = await catalog.services_in_category(db, category_id)
    category_name = await _get_category_name(db, category_id)

    if not rows:
        text = (
            f"📁 <b>{esc(category_name)}</b>\n\n"
            + i18n.t(lang, "svc_empty_cat")
        )
        if update.callback_query:
            await helpers.render(update.callback_query, text, menus.back_menu("📂 Kategori", "m:cats"))
        else:
            await update.effective_message.reply_text(
                text,
                reply_markup=menus.back_menu("📂 Kategori", "m:cats"),
                parse_mode=ParseMode.HTML,
            )
        return

    enriched = _enrich_prices(rows, settings)
    page_rows, safe_page, pages, total = paginate(enriched, page, PER_PAGE)
    text = "\n".join(
        [
            f"📁 <b>{esc(category_name)}</b>",
            "",
            i18n.t(lang, "svc_showing", shown=len(page_rows), total=total),
            _page_line(safe_page, pages),
            i18n.t(lang, "svc_pick"),
        ]
    )
    # Simpan halaman terakhir supaya tombol Kembali dari detail layanan
    # mengarah ke halaman kategori yang sama, bukan halaman 1.
    context.user_data["catalog_page"] = {
        "category_id": int(category_id),
        "page": int(safe_page),
    }
    kb = menus.services(page_rows, category_id, safe_page, pages, lang)
    if update.callback_query:
        await helpers.render(update.callback_query, text, kb)
    else:
        await update.effective_message.reply_text(
            text, reply_markup=kb, parse_mode=ParseMode.HTML
        )


def _platform_info(slug: str) -> "dict[str, str] | None":
    return catalog.PLATFORMS.get(str(slug).lower())


async def _show_platform_grid(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Layar Menu Suntik Sosmed: grid 3 kolom semua platform + Lainnya."""

    db = get_db(context)
    lang = await _lang_for(db, int(update.effective_user.id))
    settings = await db.get_settings()
    text = "\n\n".join(
        [
            i18n.t(lang, "plat_title"),
            i18n.t(lang, "plat_desc"),
            i18n.t(lang, "plat_more"),
        ]
    )
    query = update.callback_query
    photo = _menu_banner(settings)
    if query is not None:
        await helpers.render(query, text, menus.platform_grid(lang), photo=photo)
    else:
        await update.effective_message.reply_text(
            text, reply_markup=menus.platform_grid(lang), parse_mode=ParseMode.HTML
        )


async def _show_platform(
    update: Update, context: ContextTypes.DEFAULT_TYPE, slug: str
) -> None:
    """Menu satu platform: sub-kategori + akses seluruh layanan platform."""

    platform = _platform_info(slug)
    if platform is None:
        await _show_categories(update, context, 0)
        return

    db = get_db(context)
    lang = await _lang_for(db, int(update.effective_user.id))
    settings = await db.get_settings()
    label = platform["label"]
    emoji = platform["emoji"]
    rows = await catalog.platform_categories(db, slug)
    if not rows:
        await helpers.render(
            update.callback_query,
            f"{emoji} <b>{esc(label)}</b>\n\n"
            + i18n.t(lang, "plat_none", label=esc(label))
            + "\n"
            + i18n.t(lang, "plat_none_hint"),
            menus.back_menu(i18n.t(lang, "btn_cat"), "m:cats"),
        )
        return
    total = sum(int(row["total"]) for row in rows)
    lines = [
        f"{emoji} <b>{esc(label)}</b>",
        "",
        i18n.t(lang, "plat_count", total=total, count=len(rows)),
        i18n.t(lang, "plat_pick"),
    ]
    await helpers.render(
        update.callback_query,
        "\n".join(lines),
        menus.platform_menu(rows, slug, label, lang),
        photo=_menu_banner(settings),
    )


async def _show_platform_category(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    slug: str,
    category_id: int,
    page: int = 0,
) -> None:
    """Layanan satu sub-kategori, hanya untuk platform yang sedang dibuka."""

    platform = _platform_info(slug)
    if platform is None:
        await _show_categories(update, context, 0)
        return

    await helpers.typing(update)
    db = get_db(context)
    lang = await _lang_for(db, int(update.effective_user.id))
    settings = await db.get_settings()
    label = platform["label"]
    emoji = platform["emoji"]
    rows = await catalog.platform_category_services(db, category_id, slug)
    category_name = await _get_category_name(db, category_id)
    if not rows:
        await helpers.render(
            update.callback_query,
            f"{emoji} <b>{esc(category_name)}</b>\n\n"
            + i18n.t(lang, "plat_none", label=esc(label)),
            menus.back_menu(f"📁 {label}", f"m:{slug}"),
        )
        return
    enriched = _enrich_prices(rows, settings)
    page_rows, safe_page, pages, total = paginate(enriched, page, PER_PAGE)
    text = "\n".join(
        [
            f"{emoji} <b>{esc(category_name)}</b>",
            "",
            i18n.t(lang, "svc_platform_only", label=esc(label)),
            i18n.t(lang, "svc_showing", shown=len(page_rows), total=total),
            _page_line(safe_page, pages),
            i18n.t(lang, "svc_pick"),
        ]
    )
    context.user_data["catalog_page"] = {
        "category_id": int(category_id),
        "page": int(safe_page),
        "platform": str(slug),
    }
    kb = menus.platform_category(
        page_rows, slug, label, int(category_id), safe_page, pages, lang
    )
    await helpers.render(
        update.callback_query, text, kb, photo=_menu_banner(settings)
    )


async def _show_platform_services(
    update: Update, context: ContextTypes.DEFAULT_TYPE, slug: str, page: int = 0
) -> None:
    """Semua layanan satu platform (Followers, Likes, Views, …) dengan pagination."""

    await helpers.typing(update)
    platform = _platform_info(slug)
    if platform is None:
        await _show_categories(update, context, 0)
        return

    db = get_db(context)
    lang = await _lang_for(db, int(update.effective_user.id))
    settings = await db.get_settings()
    label = platform["label"]
    emoji = platform["emoji"]
    rows = await catalog.platform_services(db, slug)
    if not rows:
        await helpers.render(
            update.callback_query,
            f"{emoji} <b>{esc(label)}</b>\n\n"
            + i18n.t(lang, "plat_none", label=esc(label)),
            menus.back_menu(i18n.t(lang, "btn_cat"), "m:cats"),
        )
        return
    enriched = _enrich_prices(rows, settings)
    page_rows, safe_page, pages, total = paginate(enriched, page, PER_PAGE)
    text = "\n".join(
        [
            i18n.t(lang, "svc_platform_all", emoji=emoji, label=esc(label)),
            "",
            i18n.t(lang, "svc_showing", shown=len(page_rows), total=total),
            _page_line(safe_page, pages),
            i18n.t(lang, "svc_pick"),
        ]
    )
    context.user_data["catalog_page"] = {
        "platform_all": str(slug),
        "page": int(safe_page),
    }
    await helpers.render(
        update.callback_query,
        text,
        menus.platform_services(page_rows, safe_page, pages, slug, label, lang),
        photo=_menu_banner(settings),
    )


def _service_detail_text(
    service: Mapping[str, Any],
    settings: Mapping[str, Any],
    lang: str = i18n.DEFAULT_LANG,
) -> str:
    unit = pricing.service_unit_price(service, settings)
    t = lambda key, **kw: i18n.t(lang, key, **kw)  # noqa: E731 - pemendek label
    lines = [
        t("svc_detail_title"),
        "",
        f"{t('lbl_name')}: <b>{esc(service['name'])}</b>",
        f"{t('lbl_service_id')}: <code>{esc(service['provider_service_id'])}</code>",
        f"{t('lbl_category')}: {esc(service.get('category_name') or '-')}",
        f"{t('lbl_type')}: {esc(service.get('type') or '-')}",
        f"{t('lbl_price')}: <b>{format_price(unit)}</b>",
        f"{t('lbl_min_order')}: {int(service['min_order']):,}".replace(",", ".")
        + f"\n{t('lbl_max_order')}: {int(service['max_order']):,}".replace(",", "."),
        f"{t('lbl_eta')}: {esc(service.get('avg_time') or t('lbl_na'))}",
    ]
    description = str(service.get("description") or "").strip()
    if description:
        lines.append("")
        lines.append(f"{t('lbl_desc')}:\n{helpers.clip_html(description, 500)}")
    return "\n".join(lines)


async def _show_favorites(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Daftar layanan favorit pengguna."""

    await helpers.typing(update)
    db = get_db(context)
    lang = await _lang_for(db, int(update.effective_user.id))
    settings = await db.get_settings()
    rows = await catalog.favorite_services(
        db, int(update.effective_user.id)
    )
    if rows:
        rows = _enrich_prices(rows, settings)
        text = "\n\n".join(
            [
                i18n.t(lang, "fav_title"),
                i18n.t(lang, "fav_count", count=len(rows)),
                i18n.t(lang, "fav_hint"),
            ]
        )
    else:
        rows = []
        text = "\n\n".join(
            [
                i18n.t(lang, "fav_title"),
                i18n.t(lang, "fav_empty"),
                i18n.t(lang, "fav_empty_hint"),
            ]
        )
    await helpers.render(update.callback_query, text, menus.favorites(rows, lang))


async def _show_service_detail(
    update: Update, context: ContextTypes.DEFAULT_TYPE, service_id: int
) -> None:
    db = get_db(context)
    lang = await _lang_for(db, int(update.effective_user.id))
    settings = await db.get_settings()
    service = await catalog.get_service(db, service_id)
    if not service:
        await helpers.safe_answer(
            update.callback_query,
            "Layanan tidak tersedia atau sedang dinonaktifkan."
            if lang == "id"
            else i18n.t(lang, "svc_empty_cat"),
            True,
        )
        return
    text = _service_detail_text(service, settings, lang)
    saved = context.user_data.get("catalog_page") or {}
    page = max(0, _as_int(saved.get("page")))
    # Tombol Kembali mengikuti layar asal: satu platform tetap satu platform.
    back_cb = None
    platform_slug = str(saved.get("platform") or "")
    platform_all = str(saved.get("platform_all") or "")
    if platform_all:
        back_cb = f"pf:{platform_all}:{page}"
    elif platform_slug and _as_int(saved.get("category_id")) == int(
        service["category_id"]
    ):
        back_cb = f"pc:{platform_slug}:{service['category_id']}:{page}"
    elif _as_int(saved.get("category_id")) == int(service["category_id"]):
        back_cb = f"s:{service['category_id']}:{page}"
    is_favorite = await db.is_favorite(
        int(update.effective_user.id), int(service["id"])
    )
    kb = menus.service_detail(
        int(service["id"]),
        int(service["category_id"]),
        page,
        is_favorite,
        back_cb,
        lang,
    )
    banner = banner_service.service_banner(service, settings)
    await helpers.render(update.callback_query, text, kb, photo=banner)


async def _show_search(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    query_text: str,
    page: int = 0,
) -> None:
    db = get_db(context)
    lang = await _lang_for(db, int(update.effective_user.id))
    settings = await db.get_settings()
    rows = await catalog.search_services(db, query_text)
    if not rows:
        text = "\n\n".join(
            [
                i18n.t(lang, "search_title"),
                i18n.t(lang, "search_none", query=esc(query_text)),
                i18n.t(lang, "search_try"),
            ]
        )
        kb = menus.back_menu(i18n.t(lang, "btn_search_again"), "m:search")
        if update.callback_query:
            await helpers.render(update.callback_query, text, kb)
        else:
            await update.effective_message.reply_text(
                text, reply_markup=kb, parse_mode=ParseMode.HTML
            )
        return

    enriched = _enrich_prices(rows, settings)
    page_rows, safe_page, pages, total = paginate(enriched, page, PER_PAGE)
    text = "\n".join(
        [
            i18n.t(lang, "search_title"),
            "",
            f"{i18n.t(lang, 'search_kw')}: <b>{esc(query_text)}</b>",
            i18n.t(lang, "search_found", total=total),
            _page_line(safe_page, pages),
        ]
    )
    kb = menus.search_results(page_rows, safe_page, pages, lang)
    if update.callback_query:
        await helpers.render(update.callback_query, text, kb)
    else:
        await update.effective_message.reply_text(
            text, reply_markup=kb, parse_mode=ParseMode.HTML
        )


async def handle_search_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = (update.effective_message.text or "").strip()
    if len(text) < 2:
        await update.effective_message.reply_text(
            "Kata kunci minimal 2 karakter. Coba lagi:",
            reply_markup=menus.cancel_draft(),
        )
        return
    context.user_data["search_query"] = text
    context.user_data["state"] = None
    await _show_search(update, context, text, 0)


# ------------------------------------------------------------------ purchase
async def _start_purchase(
    update: Update, context: ContextTypes.DEFAULT_TYPE, service_id: int
) -> None:
    await helpers.typing(update)
    db = get_db(context)
    settings = await db.get_settings()
    service = await catalog.get_service(db, service_id)
    if not service:
        await helpers.safe_answer(
            update.callback_query, "Layanan tidak tersedia atau dinonaktifkan.", True
        )
        return
    lang = await _lang_for(db, int(update.effective_user.id))
    unit = pricing.service_unit_price(service, settings)
    context.user_data["draft"] = {"service_id": int(service["id"])}
    context.user_data["state"] = "await_link"
    text = "\n".join(
        [
            i18n.t(lang, "buy_title"),
            "",
            f"{i18n.t(lang, 'lbl_name')}: <b>{esc(service['name'])}</b>",
            f"{i18n.t(lang, 'lbl_price')}: {format_price(unit)}",
            f"{i18n.t(lang, 'lbl_min')}: {int(service['min_order']):,}".replace(",", ".")
            + f" • {i18n.t(lang, 'lbl_max')}: {int(service['max_order']):,}".replace(
                ",", "."
            ),
            "",
            i18n.t(lang, "buy_step1"),
            i18n.t(lang, "buy_send"),
            "Contoh: <code>https://instagram.com/namakamu</code>",
        ]
    )
    await helpers.render(update.callback_query, text, menus.cancel_draft())


async def handle_link_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = get_db(context)
    lang = await _lang_for(db, int(update.effective_user.id))
    draft = context.user_data.get("draft") or {}
    service = await catalog.get_service(db, int(draft.get("service_id") or 0))
    if not service:
        context.user_data.clear()
        await update.effective_message.reply_text(
            i18n.t(lang, "sess_end"),
            reply_markup=menus.main_menu(),
        )
        return

    target = validators.validate_target(update.effective_message.text)
    if not target:
        await update.effective_message.reply_text(
            i18n.t(lang, "link_invalid")
            + "\nContoh: <code>https://instagram.com/namakamu</code>",
            reply_markup=menus.cancel_draft(),
            parse_mode=ParseMode.HTML,
        )
        return

    settings = await db.get_settings()
    minimum = int(service["min_order"])
    draft["target"] = target
    draft["quantity"] = minimum
    context.user_data["draft"] = draft
    context.user_data["state"] = "await_qty"
    unit = pricing.service_unit_price(service, settings)
    total = pricing.order_total(unit, minimum)
    await update.effective_message.reply_text(
        _quantity_text(service, draft, minimum, unit, total, lang),
        reply_markup=menus.quantity_pad(minimum),
        parse_mode=ParseMode.HTML,
    )


def _quantity_step(service: Mapping[str, Any]) -> int:
    """Langkah tombol ➖/➕: 100 unit, sesuai aturan layanan SMM.

    Bila rentang layanan lebih sempit dari 100 (layanan satuan), langkahnya 1
    agar pengguna tetap bisa mencapai batas minimum/maksimum layanan.
    """

    minimum = max(1, int(service.get("min_order") or 1))
    maximum = max(minimum, int(service.get("max_order") or minimum))
    return QUANTITY_STEP if maximum - minimum >= QUANTITY_STEP else 1


def _quantity_text(
    service: Mapping[str, Any],
    draft: Mapping[str, Any],
    quantity: int,
    unit: int,
    total: int,
    lang: str = i18n.DEFAULT_LANG,
) -> str:
    t = lambda key, **kw: i18n.t(lang, key, **kw)  # noqa: E731 - pemendek label
    lines = [
        t("qty_title"),
        "",
        f"{t('lbl_name')}: <b>{esc(service['name'])}</b>",
        f"{t('lbl_target')}: {esc(draft.get('target') or '-')}",
        f"{t('lbl_price')}: {format_price(unit)}",
        f"{t('lbl_step')}: {_quantity_step(service)}"
        f" (min {int(service['min_order']):,}/max {int(service['max_order']):,})".replace(
            ",", "."
        ),
        f"{t('lbl_qty')}: <b>{quantity:,}".replace(",", ".") + "</b>",
        f"{t('lbl_total')}: <b>{format_rupiah(total)}</b>",
        f"{t('lbl_min')}: {int(service['min_order']):,}".replace(",", ".")
        + f" • {t('lbl_max')}: {int(service['max_order']):,}".replace(",", "."),
        "",
        t("qty_step"),
        t("qty_press"),
    ]
    if pricing.below_minimum(total):
        lines.extend(
            [
                "",
                t("qty_min_warn"),
                t(
                    "qty_min_note",
                    amount=format_rupiah(pricing.MIN_ORDER_TOTAL),
                ),
            ]
        )
    return "\n".join(lines)


def _summary_text(
    service: Mapping[str, Any],
    draft: Mapping[str, Any],
    quantity: int,
    unit: int,
    total: int,
    settings: Mapping[str, Any],
    lang: str = i18n.DEFAULT_LANG,
) -> str:
    t = lambda key, **kw: i18n.t(lang, key, **kw)  # noqa: E731 - pemendek label
    return "\n".join(
        [
            t("sum_title"),
            "",
            f"{t('lbl_name')}: <b>{esc(service['name'])}</b>",
            f"{t('lbl_service_id')}: <code>{esc(service['provider_service_id'])}</code>",
            f"{t('lbl_target')}: {esc(draft['target'])}",
            f"{t('lbl_qty')}: {quantity:,}".replace(",", "."),
            f"{t('lbl_price')}: {format_price(unit)}",
            f"<b>{t('sum_pay')}: {format_rupiah(total)}</b>",
            "",
            t(
                "sum_deadline",
                minutes=mutations.expire_minutes(settings),
            ),
            "",
            t("sum_confirm"),
        ]
    )


async def _change_quantity(
    update: Update, context: ContextTypes.DEFAULT_TYPE, change: str
) -> None:
    db = get_db(context)
    query = update.callback_query
    lang = await _lang_for(db, int(update.effective_user.id))
    draft = context.user_data.get("draft") or {}
    service = await catalog.get_service(db, int(draft.get("service_id") or 0))
    if not service or not draft.get("target"):
        context.user_data.clear()
        await helpers.render(
            query,
            i18n.t(lang, "sess_end"),
            menus.back_menu(),
        )
        return

    minimum = int(service["min_order"])
    maximum = int(service["max_order"])
    step = _quantity_step(service)
    quantity = max(minimum, min(maximum, int(draft.get("quantity") or minimum)))
    if change == "plus":
        quantity = min(maximum, quantity + step)
    elif change == "minus":
        quantity = max(minimum, quantity - step)

    settings = await db.get_settings()
    unit = pricing.service_unit_price(service, settings)
    total = pricing.order_total(unit, quantity)
    draft["quantity"] = quantity
    context.user_data["draft"] = draft

    if change == "ok":
        if pricing.below_minimum(total):
            await helpers.safe_answer(
                query,
                i18n.t(
                    lang,
                    "min_short",
                    amount=format_rupiah(pricing.MIN_ORDER_TOTAL),
                ),
                True,
            )
            context.user_data["state"] = "await_qty"
            await helpers.render(
                query,
                _quantity_text(service, draft, quantity, unit, total, lang),
                menus.quantity_pad(quantity),
            )
            return
        context.user_data["state"] = "await_confirm"
        await helpers.render(
            query,
            _summary_text(service, draft, quantity, unit, total, settings, lang),
            menus.confirm_order(int(service["id"]), lang),
        )
        return

    context.user_data["state"] = "await_qty"
    await helpers.render(
        query,
        _quantity_text(service, draft, quantity, unit, total, lang),
        menus.quantity_pad(quantity),
    )


async def handle_qty_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = get_db(context)
    lang = await _lang_for(db, int(update.effective_user.id))
    draft = context.user_data.get("draft") or {}
    service = await catalog.get_service(db, int(draft.get("service_id") or 0))
    if not service or not draft.get("target"):
        context.user_data.clear()
        await update.effective_message.reply_text(
            i18n.t(lang, "sess_end"),
            reply_markup=menus.main_menu(),
        )
        return

    quantity, error = validators.parse_quantity(
        update.effective_message.text, int(service["min_order"]), int(service["max_order"])
    )
    if error:
        await update.effective_message.reply_text(
            f"❌ {error}", reply_markup=menus.cancel_draft()
        )
        return

    settings = await db.get_settings()
    unit = pricing.service_unit_price(service, settings)
    total = pricing.order_total(unit, int(quantity))
    draft["quantity"] = int(quantity)
    context.user_data["draft"] = draft
    if pricing.below_minimum(total):
        context.user_data["state"] = "await_qty"
        await update.effective_message.reply_text(
            _quantity_text(service, draft, int(quantity), unit, total, lang),
            reply_markup=menus.quantity_pad(int(quantity)),
            parse_mode=ParseMode.HTML,
        )
        return
    context.user_data["state"] = "await_confirm"
    await update.effective_message.reply_text(
        _summary_text(service, draft, int(quantity), unit, total, settings, lang),
        reply_markup=menus.confirm_order(int(service["id"]), lang),
        parse_mode=ParseMode.HTML,
    )


PAYABLE_STATUSES = ("pending_payment", "rejected", "resend_requested")


def _deadline_passed(order: Mapping[str, Any]) -> bool:
    """True bila batas waktu pembayaran pesanan sudah lewat."""

    deadline = parse_dt(order.get("payment_deadline"))
    return deadline is not None and deadline <= now_utc()


def _pay_amount(order: Mapping[str, Any]) -> int:
    return int(order.get("pay_amount") or order.get("total_price") or 0)


async def _active_methods(db) -> "list[dict[str, Any]]":
    return await db.fetchall(
        "SELECT * FROM payment_methods WHERE is_active = 1 ORDER BY sort_order, id"
    )


def _is_automatic(method: Mapping[str, Any]) -> bool:
    """True untuk gateway otomatis: TOKOSHOPP atau ZANNPAY."""

    return str(method.get("kind") or "") in AUTO_FLOWS


async def _method_kind(db: Database, method_id: int) -> str:
    """Jenis metode pembayaran dari ID tombol, atau ``""``."""

    if not method_id:
        return ""
    row = await db.fetchone(
        "SELECT kind FROM payment_methods WHERE id = ?", (int(method_id),)
    )
    return str(row["kind"] or "") if row else ""


async def _show_payment_card(
    update: Update, context: ContextTypes.DEFAULT_TYPE, order: Mapping[str, Any]
) -> None:
    """Tampilkan daftar metode pembayaran aktif untuk satu invoice."""

    db = get_db(context)
    uid = int(update.effective_user.id)
    lang = await _lang_for(db, uid)
    methods = await _active_methods(db)
    code = int(order.get("unique_code") or 0)
    lines = [
        i18n.t(lang, "pay_choose_title"),
        "",
        f"{i18n.t(lang, 'pay_invoice')}: <code>{esc(order['invoice'])}</code>",
        f"{i18n.t(lang, 'lbl_name')}: {esc(order.get('service_name') or '-')}",
        f"{i18n.t(lang, 'pay_total_shop')}: {format_rupiah(order.get('total_price'))}",
    ]
    if code:
        lines.append(f"{i18n.t(lang, 'pay_code')}: <b>+{code}</b>")
        lines.append(
            f"{i18n.t(lang, 'pay_amount')}: <b>{format_rupiah(_pay_amount(order))}</b>"
        )
    lines.append(
        f"{i18n.t(lang, 'pay_deadline')}: {fmt_dt(order.get('payment_deadline'))}"
    )
    countdown = helpers.countdown_text(order.get("payment_deadline"))
    if countdown:
        lines.append(countdown)
    lines.append("")
    automatic = [row for row in methods if _is_automatic(row)]
    automatic.sort(key=lambda row: 0 if str(row.get("kind")) == "zannpay" else 1)
    manual = [row for row in methods if not _is_automatic(row)]
    balance = await wallet.balance(db, uid)
    # Saldo hanya memotong harga belanja; kode unik tidak ikut terpotong.
    amount = int(order.get("total_price") or 0)
    saldo = amount if balance >= amount else 0
    if saldo:
        lines.append("")
        lines.append(i18n.t(lang, "pay_saldo_note"))
    if automatic:
        lines.append("")
        lines.append(i18n.t(lang, "pay_auto_title"))
        lines.append(i18n.t(lang, "pay_auto_note"))
    if manual:
        if automatic:
            lines.append("")
        lines.append(i18n.t(lang, "pay_manual_title"))
        lines.append(i18n.t(lang, "pay_manual_note"))
    if automatic or manual:
        lines.append("")
        lines.append(i18n.t(lang, "pay_pick"))
        if manual:
            lines.append(i18n.t(lang, "pay_manual_after"))
    else:
        # Tidak ada metode aktif: tetap jelaskan langkah yang bisa dipakai
        # (hubungi admin atau isi saldo), walau saldo pengguna mencukupi.
        lines.append("")
        lines.append(i18n.t(lang, "pay_none"))
    text = "\n".join(lines)
    kb = menus.payment_options(
        int(order["id"]), bool(automatic), bool(manual), lang, saldo
    )
    if update.callback_query:
        message = await helpers.render(update.callback_query, text, kb)
        schedule_countdown(
            context,
            message,
            "orders",
            int(order["id"]),
            order.get("payment_deadline"),
            text,
            kb,
        )
    else:
        await update.effective_message.reply_text(
            text, reply_markup=kb, parse_mode=ParseMode.HTML
        )


async def _show_payment_group(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order_id: int,
    group: str,
) -> None:
    """Buka kelompok Pembayaran Otomatis atau Pembayaran Manual."""

    query = update.callback_query
    db = get_db(context)
    order = await db.fetchone(
        "SELECT * FROM orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    if not order:
        await helpers.safe_answer(query, "Pesanan tidak ditemukan.", True)
        return
    if order["payment_status"] not in PAYABLE_STATUSES:
        await helpers.safe_answer(
            query,
            f"Status pembayaran: {payment_label(order['payment_status'])}.",
            True,
        )
        await _show_order_detail(update, context, order_id)
        return

    methods = await _active_methods(db)
    automatic = [row for row in methods if _is_automatic(row)]
    automatic.sort(key=lambda row: 0 if str(row.get("kind")) == "zannpay" else 1)
    manual = [row for row in methods if not _is_automatic(row)]
    selected = automatic if group == "a" else manual
    if not selected:
        await helpers.safe_answer(
            query,
            "Pembayaran otomatis belum tersedia. Pilih Pembayaran Manual atau "
            "hubungi admin."
            if group == "a"
            else "Pembayaran manual belum tersedia. Pilih Pembayaran Otomatis "
            "atau hubungi admin.",
            True,
        )
        return
    if len(selected) == 1:
        await _show_payment_card_method(update, context, order, selected[0])
        return

    title = (
        "💳 <b>Pembayaran Otomatis</b>"
        if group == "a"
        else "🧾 <b>Pembayaran Manual</b>"
    )
    note = (
        "Pilih metode pembayaran otomatis yang ingin dipakai."
        if group == "a"
        else "Pilih metode transfer, lalu kirim foto bukti pembayaran."
    )
    text = (
        f"{title}\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Nominal Bayar: <b>{format_rupiah(_pay_amount(order))}</b>\n"
        f"Batas Bayar: {fmt_dt(order.get('payment_deadline'))}\n\n"
        f"{note}"
    )
    await helpers.render(
        query, text, menus.payment_group(order_id, selected, group)
    )


async def _show_payment_card_method(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order: Mapping[str, Any],
    method: Mapping[str, Any],
    payment_code: str = "",
) -> None:
    """Kartu detail satu metode: rekening/QRIS, nominal, dan instruksi."""

    flow = AUTO_FLOWS.get(str(method.get("kind") or ""))
    if flow is not None:
        await _show_qris_auto_card(
            update, context, order, method, flow, payment_code
        )
        return

    code = int(order.get("unique_code") or 0)
    is_qris = str(method.get("kind") or "") == "qris"
    amount_label = "Nominal Bayar" if is_qris else "Nominal Transfer"
    details = str(method.get("details") or "-").strip()
    instructions = str(method.get("instructions") or "").strip()
    if not instructions:
        instructions = (
            "Scan gambar QRIS di atas, masukkan nominal bayar persis seperti yang "
            "tertera, lalu kirim foto bukti pembayaran."
            if is_qris
            else "Transfer persis sesuai nominal di atas, termasuk kode unik. "
            "Jangan dibulatkan. Setelah membayar, tekan tombol Kirim Bukti Pembayaran."
        )
    text = (
        f"💳 <b>{esc(method.get('label') or 'Pembayaran')}</b>\n\n"
        "<blockquote>" + esc(details) + "</blockquote>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Total Belanja: {format_rupiah(order.get('total_price'))}\n"
    )
    if code:
        text += (
            f"Kode Unik: <b>+{code}</b>\n"
            f"{amount_label}: <b>{format_rupiah(_pay_amount(order))}</b>\n"
        )
    text += (
        f"Batas Bayar: {fmt_dt(order.get('payment_deadline'))}\n\n"
        f"{esc(instructions)}"
    )
    if is_qris and not method.get("image_file_id"):
        text += (
            "\n\n⚠️ Gambar QRIS belum diunggah admin. Tekan "
            "<b>📞 Hubungi Admin</b> untuk meminta gambar QRIS."
        )
    method_id = int(method.get("id") or 0)
    image = method.get("image_file_id")
    kb = menus.payment_card(int(order["id"]), method_id)
    if update.callback_query:
        message = await helpers.render(
            update.callback_query, text, kb, photo=image or None
        )
        schedule_countdown(
            context,
            message,
            "orders",
            int(order["id"]),
            order.get("payment_deadline"),
            text,
            kb,
        )
    else:
        await update.effective_message.reply_text(
            text, reply_markup=kb, parse_mode=ParseMode.HTML
        )


async def _show_qris_auto_card(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order: Mapping[str, Any],
    method: Mapping[str, Any],
    flow,
    payment_code: str = "",
) -> None:
    """Pembayaran otomatis (TOKOSHOPP / ZANNPAY) untuk pesanan SMM."""

    if _deadline_passed(order):
        await helpers.render(
            update.callback_query,
            "⏰ <b>Waktu pembayaran sudah lewat</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Batas waktu: {fmt_dt(order.get('payment_deadline'))}\n\n"
            "Pembayaran ini tidak bisa dilanjutkan. Silakan buat pesanan baru.",
            menus.kb(
                [
                    [menus.success("🛒 Pesan Baru", "m:buy")],
                    [menus.neutral("🔎 Cek Pesanan", f"od:{order['id']}")],
                ]
            ),
        )
        return

    db = get_db(context)
    settings = await db.get_settings()
    back = menus.back_menu("⬅️ Metode Pembayaran", f"pm:{order['id']}")
    if not flow.is_ready(settings):
        await helpers.render(
            update.callback_query,
            "⚡ <b>Pembayaran Otomatis belum aktif</b>\n\n"
            f"Admin belum mengisi pengaturan {esc(flow.LABEL)}. Pilih metode "
            "lain atau hubungi admin.",
            back,
        )
        return

    if bool(getattr(flow, "CHANNEL_PICKER", False)) and not payment_code:
        active = await flow.active_transaction(db, "smm", int(order["id"]))
        if active is None:
            options = await flow.channels(settings)
            if len(options) > 1:
                await helpers.render(
                    update.callback_query,
                    "⚡ <b>Pilih Metode Pembayaran</b>\n\n"
                    f"Invoice: <code>{esc(order['invoice'])}</code>\n"
                    f"Nominal: <b>{format_rupiah(_pay_amount(order))}</b>\n\n"
                    "Pilih QRIS atau kanal lain (virtual account, e-wallet, "
                    "dan seterusnya).",
                    menus.payment_channels(
                        int(order["id"]), int(method.get("id") or 0), options
                    ),
                )
                return
            if options:
                payment_code = options[0]["code"]

    try:
        if payment_code and getattr(flow, "CHANNEL_PICKER", False):
            transaction = await flow.ensure_transaction(
                db, "smm", order, settings, method, payment_code=payment_code
            )
        else:
            transaction = await flow.ensure_transaction(
                db, "smm", order, settings, method
            )
    except flow.GatewayError as exc:
        logger.warning(
            "%s gagal membuat order %s: %s", flow.LABEL, order["invoice"], exc
        )
        await helpers.render(
            update.callback_query,
            "❌ <b>Pembayaran otomatis gagal dibuat</b>\n\n"
            f"{esc(str(exc))}\n\n"
            "Coba lagi beberapa saat atau pilih metode pembayaran lain.",
            back,
        )
        return

    store = str(settings.get("bot_name") or "PENELSSMSTORE").strip() or "PENELSSMSTORE"
    text = flow.payment_text(order, transaction, store)
    countdown = helpers.countdown_text(order.get("payment_deadline"))
    if countdown:
        text += f"\n\n{countdown}"
    image = flow.qr_image(order["invoice"], transaction)
    if image is None and not str(transaction.get("checkout_url") or "").strip():
        text += (
            "\n\n⚠️ Gambar QR tidak tersedia. Tekan "
            "<b>🔄 CEK PEMBAYARAN</b> lalu hubungi admin bila tetap kosong."
        )
    kb = menus.auto_card(int(order["id"]), int(method.get("id") or 0))
    message = await helpers.render(
        update.callback_query,
        text,
        kb,
        photo=image,
    )
    schedule_countdown(
        context,
        message,
        "orders",
        int(order["id"]),
        order.get("payment_deadline"),
        text,
        kb,
    )


async def _check_auto_payment(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order_id: int,
    method_id: int = 0,
) -> None:
    """Tombol Cek Status: verifikasi pembayaran otomatis saat itu juga."""

    query = update.callback_query
    db = get_db(context)
    order = await db.fetchone(
        "SELECT * FROM orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    if not order:
        await helpers.safe_answer(query, "Pesanan tidak ditemukan.", True)
        return
    if order["payment_status"] not in PAYABLE_STATUSES + ("awaiting_verification",):
        await helpers.safe_answer(
            query,
            f"Status pembayaran: {payment_label(order['payment_status'])}.",
            True,
        )
        return

    settings = await db.get_settings()
    flow = AUTO_FLOWS.get(await _method_kind(db, method_id))
    if flow is None:
        await helpers.safe_answer(query, "Metode pembayaran otomatis tidak aktif.", True)
        return
    await animations.verifying(context.bot, int(update.effective_user.id), settings)
    await helpers.stage(query, "🔍 Memeriksa pembayaran…")
    ok, message, transaction = await flow.check_and_settle(
        context.bot, db, settings, "smm", order_id
    )
    await helpers.safe_answer(query, message, show_alert=True)
    status = str((transaction or {}).get("status") or "").lower()
    if ok:
        await _show_order_detail(update, context, order_id)
        return
    if transaction is None or status in ("expired", "cancelled", "canceled"):
        fresh = await db.fetchone(
            "SELECT * FROM orders WHERE id = ? AND user_telegram_id = ?",
            (order_id, int(update.effective_user.id)),
        )
        if fresh is not None and fresh["payment_status"] in PAYABLE_STATUSES:
            await _show_payment_card(update, context, fresh)
            return
    await _show_order_detail(update, context, order_id)


async def _cancel_auto_payment(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order_id: int,
    method_id: int = 0,
) -> None:
    """Tombol Batalkan Pembayaran: tutup pembayaran aktif lalu hapus tampilannya."""

    query = update.callback_query
    db = get_db(context)
    order = await db.fetchone(
        "SELECT * FROM orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    if not order:
        await helpers.safe_answer(query, "Pesanan tidak ditemukan.", True)
        return

    settings = await db.get_settings()
    flow = AUTO_FLOWS.get(await _method_kind(db, method_id))
    if flow is None:
        await helpers.safe_answer(query, "Metode pembayaran otomatis tidak aktif.", True)
        return
    ok, message = await flow.cancel_transaction(
        context.bot, db, settings, "smm", order_id
    )
    await helpers.safe_answer(query, message, show_alert=not ok)
    if not ok:
        await _show_order_detail(update, context, order_id)
        return

    # Layar QRIS lama diganti layar pilihan pembayaran (pesan lama dihapus),
    # lalu satu catatan sementara ditampilkan sesuai pengaturan auto hapus.
    fresh = await db.fetchone(
        "SELECT * FROM orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    if fresh is not None:
        await _show_payment_card(update, context, fresh)
    await helpers.temp(
        update,
        context,
        "❌ Pembayaran dibatalkan. Gambar QRIS/link lama sudah tidak berlaku.\n"
        "Tekan <b>💳 PEMBAYARAN OTOMATIS</b> untuk membuat pembayaran baru.",
    )


async def _show_order_payment(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order_id: int,
    method_id: int = 0,
    payment_code: str = "",
) -> None:
    """Tampilkan metode pembayaran / detail rekening untuk satu order milik pengguna."""

    db = get_db(context)
    order = await db.fetchone(
        "SELECT * FROM orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    if not order:
        await helpers.render(
            update.callback_query, "Pesanan tidak ditemukan.", menus.back_menu()
        )
        return
    if order["payment_status"] not in PAYABLE_STATUSES:
        extra = ""
        if order.get("admin_note"):
            extra = f"\n\nCatatan Admin: {helpers.clip_html(order['admin_note'], 200)}"
        await helpers.render(
            update.callback_query,
            f"Status pembayaran: <b>{payment_label(order['payment_status'])}</b>.{extra}",
            menus.back_menu("⬅️ Detail Pesanan", f"od:{order['id']}"),
        )
        return
    if method_id:
        method = await db.fetchone(
            "SELECT * FROM payment_methods WHERE id = ?", (method_id,)
        )
        if not method or not int(method["is_active"]):
            await helpers.render(
                update.callback_query,
                "Metode pembayaran ini sudah tidak tersedia. Silakan pilih metode lain.",
                menus.payment_methods(
                    int(order["id"]), await _active_methods(db)
                ),
            )
            return
        await _show_payment_card_method(
            update, context, order, method, payment_code
        )
        return
    await _show_payment_card(update, context, order)


async def _confirm_order(
    update: Update, context: ContextTypes.DEFAULT_TYPE, service_id: int
) -> None:
    db = get_db(context)
    lang = await _lang_for(db, int(update.effective_user.id))
    query = update.callback_query
    # Draft diklaim lebih dulu agar dua ketukan "Konfirmasi Pesanan" yang
    # berjalan bersamaan tidak membuat dua invoice sekaligus.
    draft = context.user_data.pop("draft", None) or {}
    context.user_data.pop("state", None)
    if (
        int(draft.get("service_id") or 0) != service_id
        or not draft.get("target")
        or not draft.get("quantity")
    ):
        await helpers.safe_answer(
            query, "Sesi pembelian berakhir. Silakan mulai lagi.", True
        )
        return

    await helpers.stage(query, "⏳ Memeriksa pesanan…")
    service = await catalog.get_service(db, service_id)
    if not service:
        await helpers.safe_answer(query, "Layanan tidak tersedia.", True)
        return

    user = await upsert_user(db, update.effective_user)
    if _is_blocked(user):
        await helpers.safe_answer(query, "Akun kamu diblokir.", True)
        return

    # Periksa ulang syarat bergabung: pengguna bisa keluar channel setelah
    # membuka menu belanja. Draft dikembalikan agar bisa lanjut setelah join.
    if not await _passes_force_join(update, context):
        context.user_data["draft"] = draft
        context.user_data["state"] = "await_confirm"
        return

    settings = await db.get_settings()
    quantity = int(draft["quantity"])
    quantity, error = validators.parse_quantity(
        str(quantity), int(service["min_order"]), int(service["max_order"])
    )
    if error:
        await helpers.safe_answer(query, error, True)
        return

    unit = pricing.service_unit_price(service, settings)
    total = pricing.order_total(unit, int(quantity))
    if pricing.below_minimum(total):
        context.user_data["draft"] = draft
        context.user_data["state"] = "await_qty"
        await helpers.safe_answer(
            query,
            i18n.t(
                lang,
                "min_short",
                amount=format_rupiah(pricing.MIN_ORDER_TOTAL),
            ),
            True,
        )
        await helpers.render(
            query,
            _quantity_text(service, draft, int(quantity), unit, total, lang),
            menus.quantity_pad(int(quantity)),
        )
        return

    order_settings = dict(settings)
    await helpers.stage(query, "📝 Membuat invoice…")
    try:
        order = await order_service.create_order(
            db, user, service, int(quantity), str(draft["target"]), order_settings
        )
    except Exception:
        logger.exception("Gagal membuat pesanan untuk user %s", user["telegram_id"])
        # Kembalikan draft supaya pengguna bisa menekan Konfirmasi lagi.
        context.user_data["draft"] = draft
        context.user_data["state"] = "await_confirm"
        await helpers.safe_answer(
            query, "Gagal membuat pesanan. Silakan coba lagi.", True
        )
        return

    context.user_data.clear()

    # Konfeti kecil setelah pesanan benar-benar tersimpan di database.
    try:
        context.application.create_task(
            animations.order_celebration(
                context.bot,
                db,
                int(update.effective_user.id),
                settings,
                kind="smm",
                order_id=int(order["id"]),
                invoice=str(order["invoice"]),
            ),
            update=update,
            name=f"anim-created:smm:{order['id']}",
        )
    except Exception:  # noqa: BLE001 - animasi tidak boleh menggagalkan order
        logger.debug("Gagal menjadwalkan animasi pesanan dibuat.", exc_info=True)

    # Pembeli memilih metode dulu; bukti transfer baru diminta setelah metode
    # dipilih lewat tombol "Kirim Bukti Transfer".
    await helpers.stage(query, "💳 Menyiapkan pembayaran…")
    await _show_payment_card(update, context, order)
    await notify.notify_admins(
        context.bot,
        "🆕 <b>Pesanan Baru</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Pelanggan: {esc(user.get('full_name') or '-')} "
        f"(<code>{user['telegram_id']}</code>)\n"
        f"Layanan: {esc(order['service_name'])}\n"
        f"Target: {esc(order['target'])}\n"
        f"Jumlah: {int(order['quantity']):,}".replace(",", ".")
        + f"\nTotal: <b>{format_rupiah(order['total_price'])}</b>\n"
        "Status: Menunggu Pembayaran",
    )
    await channel.notify(
        context.bot,
        db,
        "orders",
        "🆕 <b>Pesanan Baru</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Layanan: {esc(order['service_name'])}\n"
        f"Jumlah: {int(order['quantity']):,}".replace(",", ".")
        + f"\nTotal: <b>{format_rupiah(order['total_price'])}</b>\n"
        "Status: Menunggu Pembayaran",
    )


# ------------------------------------------------------------------ payments
async def _ask_proof(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order_id: int,
    method_id: int = 0,
) -> None:
    """Mulai mode unggah bukti: pengguna tinggal mengirim foto."""

    query = update.callback_query
    db = get_db(context)
    order = await db.fetchone(
        "SELECT * FROM orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    if not order:
        await helpers.safe_answer(query, "Pesanan tidak ditemukan.", True)
        return
    if order["payment_status"] not in PAYABLE_STATUSES:
        await helpers.safe_answer(
            query,
            f"Status pembayaran: {payment_label(order['payment_status'])}.",
            True,
        )
        return

    context.user_data["proof_order_id"] = int(order["id"])
    context.user_data.pop("payment_method_id", None)
    if method_id:
        context.user_data["payment_method_id"] = int(method_id)
    context.user_data["state"] = "await_proof"
    await helpers.safe_answer(query, "Silakan kirim foto bukti transfer.")

    text = (
        "📤 <b>Kirim Bukti Pembayaran</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Nominal: <b>{format_rupiah(_pay_amount(order))}</b>\n\n"
        "Kirim <b>FOTO</b> atau gambar bukti transfer ke chat ini.\n"
        "Bukti akan diteruskan ke admin untuk diperiksa. Pesanan diproses "
        "hanya setelah admin menyetujui pembayaran."
    )
    await helpers.render(
        query, text, menus.back_menu("⬅️ Info Pembayaran", f"pm:{order_id}")
    )


async def _mark_transfer_claimed(
    update: Update, context: ContextTypes.DEFAULT_TYPE, order_id: int
) -> None:
    """Tombol "Saya sudah transfer": antre verifikasi, bukan melunasi order."""

    query = update.callback_query
    db = get_db(context)
    order = await db.fetchone(
        "SELECT * FROM orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    if not order:
        await helpers.safe_answer(query, "Pesanan tidak ditemukan.", True)
        return
    if order["payment_status"] == "awaiting_verification":
        await helpers.safe_answer(
            query,
            "Pembayaranmu sudah ditandai dan menunggu verifikasi admin.",
            True,
        )
        return
    if order["payment_status"] not in PAYABLE_STATUSES:
        await helpers.safe_answer(
            query,
            f"Status pembayaran: {payment_label(order['payment_status'])}.",
            True,
        )
        return

    settings = await db.get_settings()
    ok, note, updated = await order_service.attach_proof(
        db,
        order_id,
        {"label": mutations.bank_label(settings)},
        None,
        int(update.effective_chat.id),
        None,
        "none",
    )
    if not ok or updated is None:
        await helpers.safe_answer(query, note, True)
        return

    await helpers.safe_answer(query, "Ditandai. Menunggu verifikasi admin.", True)
    await notify.notify_admins(
        context.bot,
        "💸 <b>Pembeli Menandai Sudah Bayar</b>\n\n"
        f"Invoice: <code>{esc(updated['invoice'])}</code>\n"
        f"Nominal: <b>{format_rupiah(updated.get('pay_amount') or updated['total_price'])}</b>\n"
        "Pelanggan belum mengirim foto bukti.\n\n"
        "Periksa bukti pembayaran, lalu pilih Verifikasi, Tolak, atau Minta "
        "Kirim Ulang bukti.",
        kb=admin_kb.payment_review(int(updated["id"])),
    )
    await _show_order_detail(update, context, order_id)


async def _cancel_order_user(
    update: Update, context: ContextTypes.DEFAULT_TYPE, order_id: int
) -> None:
    """Pembeli membatalkan order yang belum dibayar."""

    query = update.callback_query
    db = get_db(context)
    ok, message = await order_service.cancel_by_user(
        context.bot, db, order_id, int(update.effective_user.id)
    )
    await helpers.safe_answer(query, message, show_alert=not ok)
    await _show_order_detail(update, context, order_id)


async def handle_proof_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = get_db(context)
    message = update.effective_message
    user = await upsert_user(db, update.effective_user)
    if _is_blocked(user):
        return

    order_id = context.user_data.get("proof_order_id")
    order = None
    if order_id:
        order = await db.fetchone(
            "SELECT * FROM orders WHERE id = ? AND user_telegram_id = ?",
            (int(order_id), int(user["telegram_id"])),
        )
    if order is None:
        order = await db.fetchone(
            "SELECT * FROM orders WHERE user_telegram_id = ? "
            "AND payment_status IN ('pending_payment', 'rejected', 'resend_requested') "
            "ORDER BY created_at DESC LIMIT 1",
            (int(user["telegram_id"]),),
        )
    if order is None:
        await message.reply_text(
            "Tidak ada invoice yang menunggu pembayaran atau pengiriman ulang bukti.\n"
            "Silakan buat pesanan terlebih dahulu melalui menu Beli Layanan.",
            reply_markup=menus.main_menu(is_admin(update.effective_user.id)),
        )
        return

    method = None
    method_id = context.user_data.get("payment_method_id")
    if method_id:
        method = await db.fetchone(
            "SELECT * FROM payment_methods WHERE id = ?", (int(method_id),)
        )
    if method is None:
        method = await db.fetchone(
            "SELECT * FROM payment_methods WHERE is_active = 1 ORDER BY sort_order, id LIMIT 1"
        )

    if message.document and int(message.document.file_size or 0) > 10 * 1024 * 1024:
        await message.reply_text(
            "❌ Ukuran file bukti maksimal 10 MB. Kirim ulang sebagai foto biasa.",
            reply_markup=menus.cancel_draft(),
        )
        return
    if message.photo:
        file_id = message.photo[-1].file_id
        proof_type = "photo"
    elif message.document:
        file_id = message.document.file_id
        proof_type = "document"
    else:
        file_id = None
        proof_type = "none"

    ok, note, updated = await order_service.attach_proof(
        db,
        int(order["id"]),
        method,
        file_id,
        message.chat_id,
        message.message_id,
        proof_type,
    )
    if not ok or updated is None:
        await message.reply_text(f"❌ {note}", reply_markup=menus.main_menu())
        return

    attempt = int(
        await db.scalar(
            "SELECT COUNT(*) FROM payments WHERE order_id = ?",
            (int(updated["id"]),),
            default=0,
        )
    )

    # Teruskan bukti ke seluruh admin.
    summary = (
        "💳 <b>Bukti Pembayaran Baru</b>\n\n"
        f"Invoice: <code>{esc(updated['invoice'])}</code>\n"
        f"Pelanggan: {esc(user.get('full_name') or '-')} "
        f"(<code>{user['telegram_id']}</code>)\n"
        f"Layanan: {esc(updated['service_name'])}\n"
        f"Jumlah: {int(updated['quantity']):,}".replace(",", ".")
        + f"\nTotal: <b>{format_rupiah(updated['total_price'])}</b>\n"
        f"Metode: {esc(method['label']) if method else 'Transfer Manual'}\n"
        f"Bukti ke: <b>{attempt}</b>\n"
        f"Waktu: {fmt_dt(updated['updated_at'])}\n\n"
        "Periksa bukti pembayaran, lalu pilih Verifikasi, Tolak, atau Minta "
        "Kirim Ulang bukti."
    )
    for admin_id in ADMIN_IDS:
        try:
            await context.bot.forward_message(
                chat_id=admin_id,
                from_chat_id=message.chat_id,
                message_id=message.message_id,
            )
            await context.bot.send_message(
                chat_id=admin_id,
                text=summary,
                reply_markup=admin_kb.payment_review(int(updated["id"])),
                parse_mode=ParseMode.HTML,
            )
        except Exception:  # noqa: BLE001 - satu admin gagal tidak menghentikan
            logger.warning("Gagal meneruskan bukti pembayaran ke admin %s", admin_id)

    await channel.notify(
        context.bot,
        db,
        "payments",
        "💳 <b>Bukti Pembayaran Masuk</b>\n\n"
        f"Invoice: <code>{esc(updated['invoice'])}</code>\n"
        f"Total: <b>{format_rupiah(updated['total_price'])}</b>\n"
        f"Metode: {esc(method['label']) if method else 'Transfer Manual'}\n"
        "Status: Menunggu verifikasi admin\n"
        "Foto bukti hanya dikirim ke admin (tidak dipublikasikan di channel).",
        event_key=f"chan:proof:{updated['invoice']}",
    )

    context.user_data.pop("proof_order_id", None)
    context.user_data.pop("payment_method_id", None)
    context.user_data["state"] = None
    confirmation = (
        "📨 <b>Bukti pembayaran diterima</b>\n\n"
        f"Invoice: <code>{esc(updated['invoice'])}</code>\n"
        f"Total: {format_rupiah(updated['total_price'])}\n"
        f"Bukti ke: {attempt}\n"
        "Status: Menunggu Verifikasi Admin\n\n"
        "Admin akan memeriksa pembayaranmu. Pesanan otomatis diproses setelah "
        "pembayaran diverifikasi."
    )
    keyboard = menus.main_menu(is_admin(update.effective_user.id))
    echoed = False
    if file_id:
        # Tampilkan kembali foto bukti di percakapan bot sebagai konfirmasi.
        try:
            await message.reply_photo(
                photo=file_id,
                caption=helpers.clip_html_text(confirmation, helpers.MAX_CAPTION),
                reply_markup=keyboard,
                parse_mode=ParseMode.HTML,
            )
            echoed = True
        except Exception:  # noqa: BLE001 - fallback ke teks
            logger.info("Bukti pembayaran tidak bisa ditampilkan ulang.")
    if not echoed:
        await message.reply_text(
            confirmation, reply_markup=keyboard, parse_mode=ParseMode.HTML
        )


# ------------------------------------------------------------------- history
def _order_line(order: Mapping[str, Any]) -> "dict[str, Any]":
    return {
        "id": order["id"],
        "invoice": order["invoice"],
        "headline": f"{format_rupiah(order['total_price'])} • {payment_label(order['payment_status'])}",
    }


async def _show_active_orders(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await helpers.typing(update)
    db = get_db(context)
    uid = int(update.effective_user.id)
    rows = await db.fetchall(
        "SELECT * FROM orders WHERE user_telegram_id = ? "
        "AND order_status NOT IN ('completed','partial','canceled','failed','payment_expired') "
        "ORDER BY created_at DESC LIMIT 10",
        (uid,),
    )
    if not rows:
        text = (
            "🔎 <b>Cek Pesanan</b>\n\n"
            "Tidak ada pesanan yang sedang berjalan.\n"
            "Gunakan menu Riwayat Transaksi untuk melihat semua pesanan."
        )
        kb = menus.back_menu()
    else:
        lines = ["🔎 <b>Cek Pesanan</b>", "", "Pilih pesanan untuk melihat detail dan status terbaru.", ""]
        for order in rows:
            lines.append(
                f"• <code>{esc(order['invoice'])}</code> — {esc(order['service_name'])[:40]}\n"
                f"  {payment_label(order['payment_status'])} / {order_label(order['order_status'])}"
            )
        text = "\n".join(lines)
        kb = menus.orders_list([_order_line(r) for r in rows], 0, 1)
    await helpers.render(update.callback_query, text, kb)


async def _show_history(
    update: Update, context: ContextTypes.DEFAULT_TYPE, page: int = 0
) -> None:
    await helpers.typing(update)
    db = get_db(context)
    uid = int(update.effective_user.id)
    rows = await db.fetchall(
        "SELECT * FROM orders WHERE user_telegram_id = ? ORDER BY created_at DESC",
        (uid,),
    )
    lang = await _lang_for(db, uid)
    if not rows:
        text = (
            i18n.t(lang, "history_title")
            + "\n\n"
            + i18n.t(lang, "hist_empty")
        )
        kb = menus.back_menu()
    else:
        page_rows, safe_page, pages, total = paginate(rows, page, HISTORY_PER_PAGE)
        spent = sum(int(r["total_price"]) for r in rows if r["payment_status"] == "paid")
        text = "\n".join(
            [
                i18n.t(lang, "history_title"),
                "",
                i18n.t(lang, "hist_count", total=total),
                i18n.t(lang, "hist_paid", amount=format_rupiah(spent)),
                "",
                i18n.t(lang, "hist_pick"),
            ]
        )
        kb = menus.history(
            [_order_line(r) for r in page_rows], safe_page, pages
        )
    await helpers.render(update.callback_query, text, kb)


def order_detail_text(
    order: Mapping[str, Any],
    has_proof: bool = False,
    proof_count: int = 0,
    lang: str = i18n.DEFAULT_LANG,
) -> str:
    t = lambda key, **kw: i18n.t(lang, key, **kw)  # noqa: E731 - pemendek label
    status_lines = [
        f"{t('pay_invoice')}: <code>{esc(order['invoice'])}</code>",
        f"{t('lbl_name')}: {esc(order['service_name'])}",
        f"Status: <b>{i18n.label(lang, order_label(order['order_status']))}</b>",
    ]
    info = str(order.get("provider_message") or "").strip()
    if info:
        status_lines.append(f"ℹ️ {helpers.clip_html(info, 200)}")

    lines = [
        t("ord_title"),
        "",
        "<blockquote>" + "\n".join(status_lines) + "</blockquote>",
        "",
        f"{t('lbl_progress')}:",
        i18n.label(
            lang, order_progress(order["payment_status"], order["order_status"])
        ),
        "",
        f"{t('lbl_service_id')}: <code>{esc(order['provider_service_id'])}</code>",
        f"{t('lbl_target')}: {esc(order['target'])}",
        f"{t('lbl_qty')}: {int(order['quantity']):,}".replace(",", "."),
        f"{t('lbl_price')}: {format_price(order['unit_price'])}",
        f"{t('sum_pay')}: <b>{format_rupiah(order['total_price'])}</b>",
        f"{t('lbl_date')}: {fmt_dt(order['created_at'])}",
        f"{t('lbl_pay_status')}: <b>{i18n.label(lang, payment_label(order['payment_status']))}</b>",
    ]
    if order.get("payment_deadline") and order["payment_status"] == "pending_payment":
        lines.append(f"{t('pay_deadline')}: {fmt_dt(order['payment_deadline'])}")
    if order.get("paid_at"):
        lines.append(f"{t('lbl_paid_at')}: {fmt_dt(order['paid_at'])}")
    if order.get("provider_order_id"):
        lines.append(f"ID: <code>{esc(order['provider_order_id'])}</code>")
    if order.get("provider_sn"):
        lines.append(f"SN: <code>{esc(order['provider_sn'])}</code>")
    if order.get("admin_note"):
        lines.append(f"ℹ️ {helpers.clip_html(order['admin_note'], 200)}")
    if has_proof:
        lines.append(
            f"🖼️ ({int(proof_count) or 1}) — " + t("btn_show_proof")
        )
    if order["payment_status"] in ("rejected", "resend_requested"):
        lines.append(t("ord_resend"))
    return "\n".join(lines)


async def _show_order_detail(
    update: Update, context: ContextTypes.DEFAULT_TYPE, order_id: int
) -> None:
    await helpers.typing(update)
    db = get_db(context)
    lang = await _lang_for(db, int(update.effective_user.id))
    order = await db.fetchone(
        "SELECT * FROM orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    if not order:
        await helpers.safe_answer(update.callback_query, "Pesanan tidak ditemukan.", True)
        return
    can_refresh = bool(order.get("provider_order_id")) and not is_final_status(
        order["order_status"]
    )
    can_pay = order["payment_status"] in PAYABLE_STATUSES
    proof_count = int(
        await db.scalar(
            "SELECT COUNT(*) FROM payments WHERE order_id = ?",
            (int(order["id"]),),
            default=0,
        )
    )
    has_proof = proof_count > 0
    has_receipt = int(
        await db.scalar(
            "SELECT COUNT(*) FROM receipts WHERE order_kind = 'smm' AND order_id = ?",
            (int(order["id"]),),
            default=0,
        )
    ) > 0
    await helpers.render(
        update.callback_query,
        order_detail_text(order, has_proof, proof_count, lang),
        menus.order_detail_user(
            int(order["id"]), can_refresh, can_pay, has_proof, has_receipt
        ),
    )


async def _show_proof(
    update: Update, context: ContextTypes.DEFAULT_TYPE, order_id: int
) -> None:
    """Tampilkan kembali foto bukti pembayaran milik pelanggan."""

    db = get_db(context)
    query = update.callback_query
    order = await db.fetchone(
        "SELECT * FROM orders WHERE id = ? AND user_telegram_id = ?",
        (order_id, int(update.effective_user.id)),
    )
    if not order:
        await helpers.safe_answer(query, "Pesanan tidak ditemukan.", True)
        return
    proofs = await db.fetchall(
        "SELECT * FROM payments WHERE order_id = ? ORDER BY id ASC", (order_id,)
    )
    with_file = [row for row in proofs if row.get("proof_file_id")]
    if not with_file:
        await helpers.safe_answer(
            query, "Belum ada bukti pembayaran untuk pesanan ini.", True
        )
        return
    payment = with_file[-1]
    lines = [
        "🖼️ <b>Bukti Pembayaran</b>",
        "",
        f"Invoice: <code>{esc(order['invoice'])}</code>",
        f"Metode: {esc(payment.get('method_label') or '-')}",
        "",
        f"<b>Riwayat bukti ({len(proofs)} pengiriman)</b>",
    ]
    for row in proofs:
        mark = {
            "waiting": "🟡 menunggu verifikasi",
            "verified": "✅ disetujui",
            "rejected": "❌ ditolak",
            "resend_requested": "🔁 minta kirim ulang",
        }.get(str(row.get("status") or ""), str(row.get("status") or "-"))
        lines.append(
            f"Bukti ke-{int(row.get('attempt') or 1)}: "
            f"{fmt_dt(row.get('submitted_at'))} — {mark}"
        )
    caption = "\n".join(lines)
    try:
        await context.bot.send_photo(
            chat_id=int(update.effective_user.id),
            photo=str(payment["proof_file_id"]),
            caption=helpers.clip_html_text(caption, helpers.MAX_CAPTION),
            parse_mode=ParseMode.HTML,
        )
        await helpers.safe_answer(query, "Bukti pembayaran ditampilkan.")
    except Exception:  # noqa: BLE001 - file lama bisa tidak tersedia
        logger.exception("Gagal menampilkan bukti pesanan %s", order_id)
        await helpers.safe_answer(
            query, "Bukti pembayaran tidak dapat ditampilkan.", True
        )


async def _show_receipt(
    update: Update, context: ContextTypes.DEFAULT_TYPE, order_id: int
) -> None:
    """Kirim ulang struk PNG milik pesanan ini."""

    db = get_db(context)
    if not await order_service.order_belongs_to(
        db, order_id, int(update.effective_user.id)
    ):
        await helpers.safe_answer(
            update.callback_query, "Pesanan tidak ditemukan.", True
        )
        return
    query = update.callback_query
    await helpers.stage(
        query, "🧾 Menyiapkan struk…\n\nMohon tunggu, struk sedang dibuat."
    )
    ok, message = await receipts.resend_to_user(
        context.bot, db, "smm", order_id, int(update.effective_user.id)
    )
    await helpers.safe_answer(query, message, show_alert=not ok)
    await helpers.typing(update)
    await _show_order_detail(update, context, order_id)


# ----------------------------------------------------------------- callbacks
async def _delete_own_chat(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Hapus pesan bot di chat pengguna ini, lalu bersihkan riwayatnya sendiri."""

    query = update.callback_query
    db = get_db(context)
    telegram_id = int(update.effective_user.id)
    report = await chatlog.delete_bot_messages_for_user(
        context.bot, db, telegram_id
    )
    removed = await chatlog.delete_for_user(db, telegram_id)
    await db.audit(
        telegram_id,
        "chat_deleted_self",
        f"telegram {report['deleted']}/{report['attempted']} "
        f"gagal {report['failed']}; {removed} pesan",
    )

    lines = ["✅ <b>Riwayat Chat Saya Dihapus</b>", ""]
    if not removed and not report["attempted"]:
        lines.append("Belum ada riwayat chat tersimpan untuk akun ini.")
    else:
        lines.extend(
            [
                f"Pesan dihapus dari database bot: <b>{removed}</b>",
                f"Pesan bot dicoba hapus di Telegram: <b>{report['attempted']}</b> "
                f"(berhasil {report['deleted']}, gagal {report['failed']})",
            ]
        )
        if report["skipped"]:
            lines.append(
                f"⚠️ {report['skipped']} pesan tidak dicoba karena batas "
                f"{chatlog.MAX_DELETE_MESSAGES} per proses."
            )
        for reason, total in sorted(
            report["errors"].items(), key=lambda item: item[1], reverse=True
        ):
            lines.append(f"• {esc(reason)}: <b>{total}</b>")
        lines.append(
            "Sisanya tidak bisa dihapus karena batas 48 jam / hak akses Telegram."
        )
    lines.extend(
        [
            "Pesan yang kamu kirim sendiri tidak bisa dihapus bot di chat "
            "pribadi; hapus manual bila ingin ikut bersih.",
            "Data pesanan, pembayaran, dan struk tetap utuh.",
        ]
    )
    await helpers.render(query, "\n".join(lines), menus.back_menu())


async def _show_language(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    user: "Mapping[str, Any] | None" = None,
    note: str = "",
) -> None:
    """Layar pilih bahasa: Indonesia, English, Melayu, 中文."""

    db = get_db(context)
    if user is None:
        user = await upsert_user(db, update.effective_user)
    lang = _lang(user)
    lines = [i18n.t(lang, "lang_title"), "", i18n.t(lang, "lang_choose"), ""]
    for code, label in i18n.LANGS.items():
        mark = "✅ " if code == lang else ""
        lines.append(f"{mark}{label}")
    lines.extend(["", f"<i>{i18n.t(lang, 'lang_note')}</i>"])
    if note:
        lines.insert(0, f"✅ <b>{esc(note)}</b>\n")
    await helpers.render(
        update.callback_query, "\n".join(lines), menus.language_menu(lang, lang)
    )


async def _show_balance(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Layar saldo pengguna: jumlah dan mutasi terakhir."""

    db = get_db(context)
    user = await upsert_user(db, update.effective_user)
    lang = _lang(user)
    tg_id = int(user["telegram_id"])
    amount = await wallet.balance(db, tg_id)
    rows = await wallet.history(db, tg_id, 5)
    lines = [
        i18n.t(lang, "bal_title"),
        "",
        i18n.t(lang, "bal_amount", amount=format_rupiah(amount)),
        "",
    ]
    if rows:
        lines.append(i18n.t(lang, "bal_history"))
        for row in rows:
            note = str(row.get("note") or "").strip()
            lines.append(
                f"• <b>{esc(wallet.format_signed(int(row['amount'] or 0)))}</b>"
                f" — {esc(fmt_dt(row.get('created_at'), '%d/%m/%Y %H:%M'))}"
                + (f"\n  <i>{esc(note)}</i>" if note else "")
            )
    else:
        lines.append(i18n.t(lang, "bal_empty"))
    lines.extend(["", f"<i>{i18n.t(lang, 'bal_note')}</i>"])
    await helpers.render(update.callback_query, "\n".join(lines), menus.wallet_menu(lang))


async def saldo_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Perintah /saldo: saldo tersedia dan mutasi terakhir."""

    db = get_db(context)
    user = await upsert_user(db, update.effective_user)
    tg_id = int(user["telegram_id"])
    amount = await wallet.balance(db, tg_id)
    rows = await wallet.history(db, tg_id, 10)
    lines = [
        "💰 <b>Saldo Saya</b>",
        "",
        f"Saldo tersedia: <b>{format_rupiah(amount)}</b>",
        "",
    ]
    if rows:
        lines.append("<b>Mutasi terakhir</b>")
        for row in rows:
            note = str(row.get("note") or "").strip()
            lines.append(
                f"• <b>{esc(wallet.format_signed(int(row['amount'] or 0)))}</b> — "
                f"{esc(fmt_dt(row.get('created_at'), '%d/%m/%Y %H:%M'))}"
            )
            if note:
                lines.append(f"  <i>{esc(note)}</i>")
    else:
        lines.append("Belum ada mutasi saldo.")
    lines.extend(["", "Isi saldo lewat tombol di bawah."])
    await update.effective_message.reply_text(
        "\n".join(lines),
        reply_markup=menus.wallet_menu(_lang(user)),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def riwayat_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Perintah /riwayat: ringkasan transaksi SMM dan nokos terakhir."""

    db = get_db(context)
    uid = int(update.effective_user.id)
    smm = await db.fetchall(
        "SELECT invoice, service_name AS name, total_price, payment_status, "
        "order_status, created_at FROM orders WHERE user_telegram_id = ? "
        "ORDER BY created_at DESC LIMIT 6",
        (uid,),
    )
    nokos = await db.fetchall(
        "SELECT invoice, product_text AS name, total_price, payment_status, "
        "order_status, created_at FROM nokos_orders WHERE user_telegram_id = ? "
        "ORDER BY created_at DESC LIMIT 4",
        (uid,),
    )
    items = [dict(row) for row in smm] + [dict(row) for row in nokos]
    items.sort(key=lambda row: str(row.get("created_at") or ""), reverse=True)
    lines = ["🧾 <b>Riwayat Transaksi</b>", ""]
    if items:
        for row in items:
            lines.append(
                f"• <code>{esc(row['invoice'])}</code> — {esc(row['name'])[:40]}\n"
                f"  {format_rupiah(row['total_price'])} • "
                f"{payment_label(row['payment_status'])} / "
                f"{order_label(row['order_status'])}\n"
                f"  <i>{esc(fmt_dt(row['created_at']))}</i>"
            )
    else:
        lines.append("Belum ada transaksi.")
    lines.extend(["", "Pilih tombol di bawah untuk riwayat lengkap."])
    keyboard = InlineKeyboardMarkup(
        [
            [
                menus.primary("🧾 Riwayat SMM", "m:hist"),
                menus.primary("📱 Riwayat Nokos", "nks:hist"),
            ],
            [menus.neutral("🏠 Menu Utama", "m:home")],
        ]
    )
    await update.effective_message.reply_text(
        "\n".join(lines),
        reply_markup=keyboard,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def cb_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await helpers.safe_answer(query)
    db = get_db(context)
    user = await upsert_user(db, update.effective_user)
    if _is_blocked(user):
        await helpers.render(
            query,
            "🚫 Akun kamu diblokir. Hubungi admin untuk informasi lebih lanjut.",
            None,
        )
        return

    action = query.data.split(":", 1)[1] if ":" in query.data else ""

    # Animasi loading untuk semua menu. Menu utama sudah memutarnya sendiri.
    # Tombol jumlah ➖/➕ hanya mengubah angka di layar yang sama, jadi dilewati
    # supaya terasa cepat.
    if action != "home" and action not in (
        "qty_minus",
        "qty_plus",
        "qty_cur",
        "lang",
        "bal",
    ) and not action.startswith("lang:"):
        try:
            settings = await db.get_settings()
            await animations.loading(
                context.bot, int(update.effective_user.id), settings
            )
        except Exception:  # noqa: BLE001 - animasi tidak boleh memblokir menu
            logger.debug("Animasi loading menu gagal.", exc_info=True)

    # Syarat bergabung diperiksa ulang di setiap tombol. Pengguna yang keluar
    # dari channel langsung kehilangan akses dan harus membukanya lagi.
    if action not in _ACCESS_FREE_ACTIONS and not await _passes_force_join(
        update, context
    ):
        return

    if action == "delchat":
        await helpers.render(
            query,
            "🧹 <b>Hapus Riwayat Chat Saya</b>\n\n"
            "Bot akan mencoba menghapus pesan-pesan yang pernah bot kirim di "
            "chat ini (sesuai batas 48 jam & hak akses Telegram), lalu "
            "menghapus riwayat percakapan yang bot simpan.\n\n"
            "Data pesanan, pembayaran, bukti transfer, dan struk "
            "<b>tidak dihapus</b>.\n\n"
            "Lanjutkan?",
            menus.delete_chat_confirm(),
        )
        return
    if action == "delchat:yes":
        await _delete_own_chat(update, context)
        return
    if action == "home":
        context.user_data.pop("draft", None)
        context.user_data.pop("state", None)
        await show_main(update, context)
    elif action == "lang":
        await _show_language(update, context, user)
    elif action.startswith("lang:"):
        code = i18n.normalize(action.split(":", 1)[1])
        await db.execute(
            "UPDATE users SET lang = ? WHERE telegram_id = ?",
            (code, int(user["telegram_id"])),
        )
        user = dict(user)
        user["lang"] = code
        await helpers.safe_answer(query, i18n.t(code, "lang_saved"))
        await _show_language(update, context, user, note=i18n.t(code, "lang_saved"))
    elif action == "bal":
        await _show_balance(update, context)
    elif action == "dep":
        from handlers import deposit as deposit_handlers

        await deposit_handlers.show_deposit(update, context)
    elif action == "buy":
        if not await _passes_force_join(update, context):
            return
        await _show_platform_grid(update, context)
    elif action == "info" or action == "info:refresh":
        await _show_bot_info(update, context)
    elif action == "access":
        await _show_force_join(update, context)
    elif action == "access:check":
        await _check_force_join(update, context)
    elif action == "qty_cur":
        draft = context.user_data.get("draft") or {}
        quantity = int(draft.get("quantity") or 0)
        await helpers.safe_answer(
            query, f"Jumlah sekarang: {quantity:,}".replace(",", ".")
        )
    elif action == "cats":
        await _show_categories(update, context, 0)
    elif action == "fav":
        await _show_favorites(update, context)
    elif action in (
        "ig",
        "yt",
        "tt",
        "fb",
        "web",
        "tg",
        "sp",
        "tw",
        "shp",
        "kick",
        "twitch",
        "wa",
        "th",
        "li",
        "sc",
        "snack",
        "reddit",
        "pin",
        "snap",
        "likee",
        "google",
        "dc",
        "capcut",
    ):
        await _show_platform(update, context, action)
    elif action == "check":
        await _show_active_orders(update, context)
    elif action == "hist":
        await _show_history(update, context, 0)
    elif action == "guide":
        settings = await db.get_settings()
        await helpers.render(
            query,
            "📖 <b>Panduan Pembelian</b>\n\n"
            "<blockquote expandable>"
            + esc(settings.get("guide_text") or "-")
            + "</blockquote>",
            menus.back_menu(),
        )
    elif action == "contact":
        settings = await db.get_settings()
        contact = str(settings.get("contact_admin") or "").strip()
        url = _contact_url(contact)
        links = helpers.read_contact_links(settings.get("contact_links"))
        lines = [
            "📞 <b>Hubungi Admin</b>",
            "",
            "<blockquote>",
            f"Kontak: <b>{esc(contact or 'Belum diatur')}</b>",
        ]
        for label, link in links:
            lines.append(f"{esc(label)}: <code>{esc(link)}</code>")
        lines.extend(
            [
                "",
                "Silakan hubungi admin untuk kendala pembayaran, pesanan, atau "
                "pertanyaan lainnya.</blockquote>",
            ]
        )
        await helpers.render(
            query,
            "\n".join(lines),
            menus.contact_admin(url, links) if (url or links) else menus.back_menu(),
        )
    elif action in ("qty_minus", "qty_plus", "qty_ok"):
        await _change_quantity(update, context, action.split("_", 1)[1])
    elif action == "search":
        context.user_data["state"] = "await_search"
        await helpers.render(
            query,
            "🔍 <b>Cari Layanan</b>\n\n"
            "Kirim kata kunci layanan yang ingin dicari.\n"
            "Contoh: <code>followers</code> atau <code>tiktok views</code>",
            menus.cancel_draft(),
        )
    else:
        await show_main(update, context)


def _contact_url(contact: str) -> "str | None":
    if not contact:
        return None
    if contact.startswith(("http://", "https://")):
        return contact
    if contact.startswith("@"):
        return f"https://t.me/{contact[1:]}"
    digits = contact.lstrip("+")
    if digits.isdigit():
        return f"tg://user?id={digits}"
    return None


async def cb_catalog(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await helpers.safe_answer(query)
    parts = query.data.split(":")
    action = parts[0]

    # Tombol katalog lama juga harus ikut syarat bergabung.
    if not await _passes_force_join(update, context):
        return

    if action in ("cat", "ig", "pf", "pc", "c", "s", "srch"):
        try:
            settings = await get_db(context).get_settings()
            await animations.catalog(
                context.bot, update.effective_user.id, settings
            )
        except Exception:  # noqa: BLE001 - animasi tidak boleh memblokir katalog
            logger.debug("Gagal menampilkan animasi katalog.", exc_info=True)

    if action == "cat":
        page = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        await _show_categories(update, context, page)
    elif action == "ig":
        page = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        await _show_platform_services(update, context, "ig", page)
    elif action == "pf" and len(parts) >= 2:
        page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        await _show_platform_services(update, context, parts[1], page)
    elif action == "pc" and len(parts) >= 4:
        category_id = int(parts[2]) if parts[2].isdigit() else 0
        page = int(parts[3]) if parts[3].isdigit() else 0
        await _show_platform_category(
            update, context, parts[1], category_id, page
        )
    elif action == "c" and len(parts) >= 3:
        category_id = int(parts[1]) if parts[1].isdigit() else 0
        page = int(parts[2]) if parts[2].isdigit() else 0
        await _show_services(update, context, category_id, page)
    elif action == "s" and len(parts) >= 3:
        category_id = int(parts[1]) if parts[1].isdigit() else 0
        page = int(parts[2]) if parts[2].isdigit() else 0
        await _show_services(update, context, category_id, page)
    elif action == "d" and len(parts) >= 2 and parts[1].isdigit():
        await _show_service_detail(update, context, int(parts[1]))
    elif action == "buy" and len(parts) >= 2 and parts[1].isdigit():
        if not await _passes_force_join(update, context):
            return
        await _start_purchase(update, context, int(parts[1]))
    elif action == "fav":
        sub = parts[1] if len(parts) > 1 else ""
        service_id = _as_int(parts[2]) if len(parts) > 2 else 0
        if sub != "t" or service_id <= 0:
            await helpers.safe_answer(query)
            return
        db = get_db(context)
        service = await catalog.get_service(db, service_id)
        if not service:
            await helpers.safe_answer(
                query, "Layanan tidak tersedia atau sedang dinonaktifkan.", True
            )
            return
        saved = await db.toggle_favorite(
            int(update.effective_user.id), service_id
        )
        await helpers.safe_answer(
            query,
            "⭐ Disimpan ke favorit." if saved else "💔 Dihapus dari favorit.",
        )
        await _show_service_detail(update, context, service_id)
    elif action == "srch":
        page = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        query_text = context.user_data.get("search_query") or ""
        if not query_text:
            await _show_categories(update, context, 0)
            return
        await _show_search(update, context, str(query_text), page)


async def cb_order(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    parts = query.data.split(":")
    action = parts[0]

    # Tombol pesanan/pembayaran lama juga harus ikut syarat bergabung.
    if not await _passes_force_join(update, context):
        return

    if action == "co" and len(parts) >= 2 and parts[1].isdigit():
        await helpers.safe_answer(query, "Membuat invoice…")
        await _confirm_order(update, context, int(parts[1]))
        return

    if action == "paydone" and len(parts) >= 2 and parts[1].isdigit():
        await _mark_transfer_claimed(update, context, int(parts[1]))
        return

    if action == "paycancel" and len(parts) >= 2 and parts[1].isdigit():
        await _cancel_order_user(update, context, int(parts[1]))
        return

    if action == "paysaldo" and len(parts) >= 2 and parts[1].isdigit():
        db = get_db(context)
        order_id = int(parts[1])
        lang = await _lang_for(db, int(update.effective_user.id))
        await helpers.safe_answer(query, "⏳ Memproses saldo…") 
        try:
            ok, message = await order_service.pay_with_balance(
                context.bot, db, order_id, int(update.effective_user.id)
            )
        except Exception:  # noqa: BLE001 - tampilkan pesan gagal yang jelas
            logger.exception("Bayar dengan saldo gagal untuk %s", order_id)
            ok, message = False, i18n.t(lang, "saldo_not_enough", balance="-", total="-")
        await helpers.safe_answer(query, message, show_alert=not ok)
        await _show_order_detail(update, context, order_id)
        return

    if action == "pk" and len(parts) >= 2 and parts[1].isdigit():
        method = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        await _check_auto_payment(update, context, int(parts[1]), method)
        return

    if action == "pkc" and len(parts) >= 2 and parts[1].isdigit():
        method = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        await _cancel_auto_payment(update, context, int(parts[1]), method)
        return

    if (
        action == "pmc"
        and len(parts) >= 4
        and parts[1].isdigit()
        and parts[2].isdigit()
    ):
        await _show_order_payment(
            update, context, int(parts[1]), int(parts[2]), parts[3][:32]
        )
        return

    if action == "pmo" and len(parts) >= 3 and parts[1].isdigit():
        group = "m" if parts[2] == "m" else "a"
        await _show_payment_group(update, context, int(parts[1]), group)
        return

    await helpers.safe_answer(query)

    if action == "pm" and len(parts) >= 2 and parts[1].isdigit():
        method = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        await _show_order_payment(update, context, int(parts[1]), method)
    elif action == "payproof" and len(parts) >= 2 and parts[1].isdigit():
        method = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        await _ask_proof(update, context, int(parts[1]), method)
    elif action == "pay" and len(parts) >= 2:
        sub = parts[1]
        raw_id = parts[2] if sub in ("qris", "bank") and len(parts) > 2 else sub
        if not raw_id.isdigit():
            await helpers.safe_answer(query, "Tujuan pembayaran tidak dikenal.", True)
            return
        await _show_order_payment(update, context, int(raw_id))
    elif action == "ck" and len(parts) >= 2 and parts[1].isdigit():
        db = get_db(context)
        order_id = int(parts[1])
        if not await order_service.order_belongs_to(
            db, order_id, int(update.effective_user.id)
        ):
            await helpers.safe_answer(query, "Pesanan tidak ditemukan.", True)
            return
        await helpers.stage(query, "🔍 Memeriksa status pesanan…")
        ok, message = await order_service.refresh_status(
            context.bot, db, order_id
        )
        await helpers.safe_answer(query, message, show_alert=not ok)
        order = await db.fetchone(
            "SELECT * FROM orders WHERE id = ? AND user_telegram_id = ?",
            (int(parts[1]), int(update.effective_user.id)),
        )
        if order:
            can_refresh = bool(order.get("provider_order_id")) and not is_final_status(
                order["order_status"]
            )
            proof_count = int(
                await db.scalar(
                    "SELECT COUNT(*) FROM payments WHERE order_id = ?",
                    (int(order["id"]),),
                    default=0,
                )
            )
            has_proof = proof_count > 0
            has_receipt = int(
                await db.scalar(
                    "SELECT COUNT(*) FROM receipts WHERE order_kind = 'smm' "
                    "AND order_id = ?",
                    (int(order["id"]),),
                    default=0,
                )
            ) > 0
            await helpers.render(
                query,
                order_detail_text(
                    order,
                    has_proof,
                    proof_count,
                    await _lang_for(db, int(update.effective_user.id)),
                ),
                menus.order_detail_user(
                    int(order["id"]),
                    can_refresh,
                    order["payment_status"] in PAYABLE_STATUSES,
                    has_proof,
                    has_receipt,
                ),
            )
    elif action == "od" and len(parts) >= 2 and parts[1].isdigit():
        sub = parts[2] if len(parts) > 2 else ""
        if sub == "p":
            await _show_proof(update, context, int(parts[1]))
        elif sub == "r":
            await _show_receipt(update, context, int(parts[1]))
        else:
            await _show_order_detail(update, context, int(parts[1]))
    elif action == "h":
        page = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        await _show_history(update, context, page)
    else:
        await show_main(update, context)


async def fallback_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if context.user_data.get("state") == "await_proof":
        await helpers.temp(
            update,
            context,
            "📸 Silakan kirim <b>FOTO</b> bukti transfer (bukan teks) untuk "
            "invoice yang sedang menunggu pembayaran.",
            menus.cancel_draft(),
        )
        return
    await helpers.temp(
        update,
        context,
        "Gunakan tombol menu di bawah ini untuk bernavigasi.",
        menus.main_menu(is_admin(update.effective_user.id)),
    )
