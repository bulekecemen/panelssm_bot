"""Router update: pesan teks, foto, command umum, dan error handler global."""

from __future__ import annotations

import logging

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ApplicationHandlerStop, ContextTypes

from admin import handle_admin_photo, handle_admin_text
from config import is_admin
from handlers import nokos as nokos_handlers, user as user_handlers
from keyboards import admin_kb, menus, nokos_kb
from services import chatlog

logger = logging.getLogger(__name__)


async def dedup_update(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Proses satu ``update_id`` Telegram tepat satu kali.

    Dijalankan di grup -1 dan bertahan setelah restart karena dicatat di
    database. Update yang sama (retry Telegram, polling ganda, atau dua
    instance pada periode pendek) dihentikan sebelum handler mana pun.
    """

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
        if pending.get("kind") in ("pm_image", "menu_banner"):
            if await handle_admin_photo(update, context):
                return
    if context.user_data.get("nokos_proof_order_id"):
        if await nokos_handlers.handle_proof_photo(update, context):
            return
    await user_handlers.handle_proof_photo(update, context)


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    for key in (
        "state",
        "draft",
        "admin_input",
        "proof_order_id",
        "nokos_proof_order_id",
        "payment_method_id",
    ):
        context.user_data.pop(key, None)
    kb = admin_kb.back_admin() if user and is_admin(user.id) else menus.main_menu()
    await update.effective_message.reply_text(
        "❌ Dibatalkan. Silakan pilih menu kembali.",
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )


async def id_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    await update.effective_message.reply_text(
        "🆔 <b>Informasi Akun</b>\n\n"
        f"Telegram ID kamu: <code>{user.id}</code>\n"
        f"Username: @{user.username or '-'}\n\n"
        "Untuk admin: masukkan ID di atas ke <code>ADMIN_IDS</code> pada file .env.",
        parse_mode=ParseMode.HTML,
    )


async def unknown_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "Perintah tidak dikenal.\nGunakan /start untuk membuka menu utama.",
        reply_markup=menus.main_menu(
            is_admin(update.effective_user.id if update.effective_user else None)
        ),
    )


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Update menyebabkan error: %s", context.error, exc_info=context.error)
    try:
        if isinstance(update, Update) and update.effective_message:
            await update.effective_message.reply_text(
                "⚠️ Terjadi kesalahan saat memproses permintaan.\n"
                "Silakan coba lagi atau hubungi admin bila berulang."
            )
    except Exception:  # noqa: BLE001 - jangan sampai error handler melempar lagi
        logger.debug("Gagal mengirim pesan error ke pengguna.")
