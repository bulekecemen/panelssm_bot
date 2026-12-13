"""Router update: pesan teks, foto, command umum, dan error handler global."""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque

from telegram import Update
from telegram.constants import ParseMode
from telegram.error import NetworkError, RetryAfter, TimedOut
from telegram.ext import ApplicationHandlerStop, ContextTypes

from admin import handle_admin_photo, handle_admin_text
from config import INBOUND_RATE_LIMIT_PER_MINUTE, SESSION_PERSIST_ENABLED, is_admin
from handlers import (
    addsaldo as addsaldo_handlers,
    deposit as deposit_handlers,
    nokos as nokos_handlers,
    skp as skp_handlers,
    user as user_handlers,
)
from services import sessions as session_service
from keyboards import admin_kb, menus, nokos_kb
from services import chatlog
from utils import helpers

logger = logging.getLogger(__name__)

# Gangguan koneksi Telegram sesaat (bukan bug bot). Tidak perlu memicu alert
# admin berulang; cukup dicatat di log.
_TRANSIENT_ERRORS = (NetworkError, TimedOut)


 # Batas pesan masuk per pengguna (in-memory, per proses).
_INBOUND_TIMESTAMPS: "dict[int, deque[float]]" = defaultdict(deque)


def _rate_limited(user_id: "int | None") -> bool:
    if not user_id or INBOUND_RATE_LIMIT_PER_MINUTE <= 0:
        return False
    now = time.monotonic()
    window = 60.0
    bucket = _INBOUND_TIMESTAMPS[int(user_id)]
    while bucket and now - bucket[0] > window:
        bucket.popleft()
    if len(bucket) >= INBOUND_RATE_LIMIT_PER_MINUTE:
        return True
    bucket.append(now)
    return False


async def dedup_update(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Proses satu ``update_id`` Telegram tepat satu kali.

    Dijalankan di grup -1 dan bertahan setelah restart karena dicatat di
    database. Update yang sama (retry Telegram, polling ganda, atau dua
    instance pada periode pendek) dihentikan sebelum handler mana pun.
    Juga menerapkan batas laju pesan masuk per pengguna.
    """

    user = getattr(update, "effective_user", None)
    user_id = getattr(user, "id", None)
    if user_id and _rate_limited(user_id):
        try:
            if update.effective_message:
                await update.effective_message.reply_text(
                    "⚠️ Kamu mengirim pesan terlalu cepat. Tunggu sebentar lalu coba lagi."
                )
        except Exception:  # noqa: BLE001
            pass
        raise ApplicationHandlerStop

    db = context.application.bot_data.get("db")
    if db is None:
        return
    try:
        first_time = await db.claim_update(update.update_id)
    except Exception:  # noqa: BLE001 - jangan blokir bot karena DB sibuk
        logger.exception("Gagal mencatat update %s.", update.update_id)
        return
    if not first_time:
        logger.info("Update %s sudah pernah diproses; diabaikan.", update.update_id)
        raise ApplicationHandlerStop


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None or not message.text:
        return

    if is_admin(user.id) and context.user_data.get("admin_input"):
        if await handle_admin_text(update, context):
            return

    await chatlog.record(
        context.application.bot_data["db"], user.id, "in", "text", message.text
    )

    state = context.user_data.get("state")
    if state in ("skp_form", "skp_search"):
        if await skp_handlers.handle_text(update, context):
            return
    if state == "dep_amount":
        if await deposit_handlers.handle_amount_text(update, context):
            return
    if state in addsaldo_handlers.STEPS:
        if await addsaldo_handlers.handle_text(update, context):
            return
    if state == "await_search":
        await user_handlers.handle_search_text(update, context)
    elif state == "await_link":
        await user_handlers.handle_link_text(update, context)
    elif state == "await_qty":
        await user_handlers.handle_qty_text(update, context)
    elif state == "nokos_search":
        await nokos_handlers.handle_search_text(update, context)
    elif state == "nokos_await_proof":
        await message.reply_text(
            "📸 Silakan kirim <b>FOTO</b> bukti transfer (bukan teks) untuk "
            "invoice nokos yang sedang menunggu pembayaran.",
            reply_markup=nokos_kb.back_home("❌ Batalkan", "nks:home"),
            parse_mode=ParseMode.HTML,
        )
    else:
        await user_handlers.fallback_text(update, context)


async def on_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user and not is_admin(user.id):
        await chatlog.record(
            context.application.bot_data["db"],
            user.id,
            "in",
            "photo",
            "📷 Foto/gambar dikirim",
        )
    if user and is_admin(user.id):
        pending = context.user_data.get("admin_input") or {}
        if pending.get("kind") in ("pm_image", "menu_banner", "anim_media"):
            if await handle_admin_photo(update, context):
                return
    if context.user_data.get("deposit_proof_id"):
        if await deposit_handlers.handle_proof_photo(update, context):
            return
    if context.user_data.get("nokos_proof_order_id"):
        if await nokos_handlers.handle_proof_photo(update, context):
            return
    await user_handlers.handle_proof_photo(update, context)


async def on_animation(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """GIF/video/sticker dari admin saat mengatur media animasi.

    Media dari pengguna biasa diabaikan (tidak ada balasan) agar bot tidak
    mengirim pesan tambahan yang tidak diminta.
    """

    user = update.effective_user
    if not user or not is_admin(user.id):
        return
    pending = context.user_data.get("admin_input") or {}
    if pending.get("kind") != "anim_media":
        return
    await handle_admin_photo(update, context)


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    pending = context.user_data.get("admin_input") or {}
    if (
        user
        and is_admin(user.id)
        and str(pending.get("kind") or "").startswith("ub_")
    ):
        db = context.application.bot_data.get("db")
        if db is not None:
            from services import userbot as userbot_service

            await userbot_service.cancel_login(db, context.bot, int(user.id))
    for key in (
        "state",
        "draft",
        "admin_input",
        "proof_order_id",
        "nokos_proof_order_id",
        "deposit_proof_id",
        "dep_amount",
        "payment_method_id",
        "skp_draft",
        "addsaldo_draft",
    ):
        context.user_data.pop(key, None)
    kb = admin_kb.back_admin() if user and is_admin(user.id) else menus.main_menu()
    # Konfirmasi singkat bersifat sementara (dihapus otomatis sesuai pengaturan),
    # menu tetap dikirim terpisah agar bisa dipakai setelah pesan hilang.
    await helpers.temp(
        update, context, "❌ Proses dibatalkan.", None
    )
    await update.effective_message.reply_text(
        "Silakan pilih menu kembali.",
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )


async def id_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    await helpers.temp(
        update,
        context,
        "🆔 <b>Informasi Akun</b>\n\n"
        f"Telegram ID kamu: <code>{user.id}</code>\n"
        f"Username: @{user.username or '-'}\n\n"
        "Untuk admin: masukkan ID di atas ke <code>ADMIN_IDS</code> pada file .env.",
    )


_WEBHOOK_STATE = {
    0: "⏳ menunggu",
    1: "✅ diproses",
    2: "♻️ duplikat",
    3: "❔ tidak cocok",
    4: "⚠️ gagal",
}


async def resetowner_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Pulihkan owner ke .env bila ID owner di database salah ketik (khusus admin)."""

    user = update.effective_user
    if not is_admin(user.id if user else None):
        await unknown_command(update, context)
        return
    db = context.application.bot_data.get("db")
    if db is None or update.message is None:
        return
    from services import userbot as userbot_service

    if not await userbot_service.get_saved_owner(db):
        await update.message.reply_text(
            "ℹ️ ID owner di database belum diatur. Owner memakai nilai .env / "
            "admin pertama."
        )
        return
    ok, message = await userbot_service.reset_owner(db, int(user.id))
    await update.message.reply_text(("✅ " if ok else "❌ ") + message)


async def webhooklog_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Tampilkan 10 event webhook pembayaran terakhir (khusus admin)."""

    user = update.effective_user
    if not is_admin(user.id if user else None):
        await unknown_command(update, context)
        return
    db = context.application.bot_data.get("db")
    if db is None or update.message is None:
        return
    from services import admins as admins_service

    if not await admins_service.has(db, user.id, "logs"):
        await update.message.reply_text(
            "⛔ Kamu tidak punya hak untuk melihat log webhook."
        )
        return
    rows = await db.fetchall(
        "SELECT id, provider, reference, status, amount, processed, error, created_at "
        "FROM pay_webhooks ORDER BY id DESC LIMIT 10"
    )
    if not rows:
        text = (
            "📥 <b>Webhook Pembayaran</b>\n\nBelum ada event masuk.\n\n"
            "URL: <code>/webhook/pay/&lt;nama&gt;</code>"
        )
    else:
        lines = ["📥 <b>Webhook Pembayaran (10 terakhir)</b>", ""]
        for row in rows:
            state = _WEBHOOK_STATE.get(int(row["processed"]), "?")
            lines.append(
                f"{state} <b>{helpers.esc(str(row['provider'] or 'generic'))}</b> "
                f"· {helpers.esc(str(row['status'] or '-'))}"
            )
            line = f"   <code>{helpers.esc(str(row['reference'] or '-'))}</code>"
            if int(row["amount"] or 0):
                line += f" · Rp{int(row['amount']):,}".replace(",", ".")
            lines.append(line)
            if row["error"]:
                lines.append(f"   ⚠️ {helpers.esc(str(row['error'])[:120])}")
        lines.append("")
        lines.append("Detail lengkap tersimpan di tabel <code>pay_webhooks</code>.")
        text = "\n".join(lines)
    await update.message.reply_text(
        text, parse_mode=ParseMode.HTML, disable_web_page_preview=True
    )


async def unknown_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await helpers.temp(
        update,
        context,
        "Perintah tidak dikenal.\nGunakan /start untuk membuka menu utama.",
        menus.main_menu(
            is_admin(update.effective_user.id if update.effective_user else None)
        ),
    )


async def load_session(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Muat sesi pengguna dari DB ke context.user_data (group -2)."""

    if not SESSION_PERSIST_ENABLED:
        return
    db = context.application.bot_data.get("db")
    user = getattr(update, "effective_user", None)
    if db is None or user is None:
        return
    if context.user_data:
        # Update lain dari pengguna yang sama bisa berjalan bersamaan
        # (concurrent_updates). Sesi di memori adalah versi terbaru; snapshot
        # DB bisa lebih lama sehingga tidak boleh menimpanya.
        return
    try:
        data = await session_service.load(db, int(user.id))
    except Exception:  # noqa: BLE001
        return
    if not data:
        return
    try:
        context.user_data.clear()
        context.user_data.update(data)
    except Exception:  # noqa: BLE001
        pass


async def save_session(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Simpan snapshot context.user_data ke DB (group 99)."""

    if not SESSION_PERSIST_ENABLED:
        return
    db = context.application.bot_data.get("db")
    user = getattr(update, "effective_user", None)
    if db is None or user is None:
        return
    try:
        await session_service.save(db, int(user.id), dict(context.user_data or {}))
    except Exception:  # noqa: BLE001
        pass


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    error = context.error
    if isinstance(error, RetryAfter):
        # Batas laju Telegram yang masih terlalu lama untuk ditunggu handler.
        # Bukan bug bot: jangan kirim pesan error ke pengguna maupun admin.
        wait = getattr(getattr(error, "retry_after", None), "total_seconds", None)
        logger.warning(
            "Telegram masih membatasi laju: tunggu %.0f detik.",
            wait() if wait else 0,
        )
        return
    if isinstance(error, _TRANSIENT_ERRORS):
        # NetworkError/TimedOut berasal dari koneksi ke Telegram (mis.
        # ``NetworkError: httpx.ReadError``), bukan kesalahan logika bot.
        logger.warning("Gangguan jaringan Telegram saat memproses update: %s", error)
        return
    logger.error("Update menyebabkan error: %s", error, exc_info=error)
    try:
        if isinstance(update, Update) and update.effective_message:
            await update.effective_message.reply_text(
                "⚠️ Terjadi kesalahan saat memproses permintaan.\n"
                "Silakan coba lagi atau hubungi admin bila berulang."
            )
    except Exception:  # noqa: BLE001 - jangan sampai error handler melempar lagi
        logger.debug("Gagal mengirim pesan error ke pengguna.")
    # Beri tahu admin (throttled via claim_event bila DB tersedia) agar error
    # berulang tidak spam.
    try:
        db = context.application.bot_data.get("db")
        if db is not None:
            key = f"err:{type(context.error).__name__}:{str(context.error)[:80]}"
            if await db.claim_event(key):
                from services import notify as notify_service

                await notify_service.notify_admins(
                    context.bot,
                    "⚠️ <b>Error bot</b>\n\n"
                    f"<code>{type(context.error).__name__}</code>: "
                    f"{str(context.error)[:300]}",
                )
    except Exception:  # noqa: BLE001
        logger.debug("Gagal mengirim alert error ke admin.")
