"""Entry point PENELSSMSTORE — bot Telegram SMM Panel.

Jalankan:  python main.py
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from telegram import BotCommand, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    TypeHandler,
    filters,
)

from config import (
    ADMIN_IDS,
    BASE_DIR,
    BOT_NAME,
    BOT_TOKEN,
    WEBHOOK_URL,
    ensure_directories,
)
from admin import admin_entry, cb_admin
from admin.panel import (
    handle_mutation_document,
    mutation_list_command,
    mutation_match_command,
    mutation_upload_command,
)
from database import open_database
from handlers import common, nokos as nokos_handlers, user as user_handlers
from services import chatlog, receipts as receipts_service
from services.jobs import setup_jobs
from utils.logger import setup_logging

logger = logging.getLogger(__name__)

COMMANDS = [
    BotCommand("start", "Menu utama"),
    BotCommand("menu", "Buka menu utama"),
    BotCommand("search", "Cari layanan"),
    BotCommand("nokos", "Nokos / nomor virtual"),
    BotCommand("panduan", "Panduan pembelian"),
    BotCommand("id", "Lihat Telegram ID saya"),
    BotCommand("cancel", "Batalkan proses berjalan"),
    BotCommand("mutasi", "Antrean mutasi bank (admin)"),
]


async def post_init(application: Application) -> None:
    db = await open_database()
    application.bot_data["db"] = db
    # Pesan keluar dari services.notify ikut dicatat di tabel chat_logs.
    chatlog.bind(db)

    # Struk dikirim sebagai gambar PNG. Hosting seperti Pterodactyl hanya
    # memasang dependensi sekali, jadi Pillow bisa belum ada walau sudah
    # tercantum di requirements.txt: coba pasang sekali di sini.
    loop = asyncio.get_running_loop()
    pillow_ready = await loop.run_in_executor(None, receipts_service.ensure_pillow)
    if not pillow_ready:
        logger.error(
            "Struk akan dikirim sebagai teks: Pillow tidak tersedia. Jalankan "
            "'%s' lalu restart bot.",
            receipts_service.install_hint(),
        )

    try:
        await application.bot.set_my_commands(COMMANDS)
    except Exception:  # noqa: BLE001 - bukan alasan untuk menghentikan bot
        logger.warning("Gagal mengatur daftar command bot.", exc_info=True)

    if not WEBHOOK_URL:
        # Saat beralih dari mode webhook ke polling, webhook lama harus
        # dihapus. Tanpa ini Telegram menolak getUpdates (409 Conflict) dan
        # bot tidak menerima pesan sama sekali.
        try:
            await application.bot.delete_webhook(drop_pending_updates=False)
        except Exception:  # noqa: BLE001 - offline bukan alasan berhenti
            logger.warning(
                "Gagal menghapus webhook lama sebelum polling.", exc_info=True
            )

    settings = await db.get_settings()
    try:
        sync_interval = int(str(settings.get("status_sync_interval") or 300))
    except (TypeError, ValueError):
        sync_interval = 300
    setup_jobs(application, sync_interval)

    # Sumber mutasi webhook/SMS dan webhook BuatQris membutuhkan endpoint HTTP
    # kecil. CSV tidak memerlukan server apa pun (admin mengunggah file).
    from services import buatqris as buatqris_service

    provider = str(settings.get("mutation_provider") or "").strip().lower()
    qris_auto = buatqris_service.buatqris_config(settings)["enabled"]
    if provider in ("webhook_aggregator", "sms_forwarder") or qris_auto:
        from config import (
            MUTATION_WEBHOOK_HOST,
            MUTATION_WEBHOOK_PORT,
            MUTATION_WEBHOOK_TOKEN,
        )
        from services.mutation_server import MutationServer

        server = MutationServer(
            db,
            application.bot,
            loop,
            MUTATION_WEBHOOK_TOKEN,
            MUTATION_WEBHOOK_PORT,
            MUTATION_WEBHOOK_HOST,
            qris_auto,
        )
        if server.start():
            application.bot_data["mutation_server"] = server
    logger.info("%s aktif. Admin terdaftar: %s", BOT_NAME, ADMIN_IDS or "(kosong)")

    for admin_id in ADMIN_IDS:
        try:
            await application.bot.send_message(
                chat_id=admin_id,
                text=(
                    f"🤖 <b>{BOT_NAME}</b> berhasil dijalankan.\n\n"
                    "Panel admin: /admin\n"
                    "Pastikan provider dan metode pembayaran sudah dikonfigurasi."
                ),
                parse_mode="HTML",
            )
        except Exception:  # noqa: BLE001
            logger.warning("Tidak dapat mengirim pesan startup ke admin %s", admin_id)


async def post_shutdown(application: Application) -> None:
    server = application.bot_data.pop("mutation_server", None)
    if server is not None:
        server.stop()
    db = application.bot_data.get("db")
    if db is not None:
        await db.close()
    logger.info("Bot berhenti dengan aman.")


def register_handlers(application: Application) -> None:
    # Grup -2: muat sesi pengguna dari DB sebelum handler lain.
    application.add_handler(TypeHandler(Update, common.load_session), group=-2)
    # Grup -1: saring update ganda SEBELUM handler lain berjalan.
    application.add_handler(TypeHandler(Update, common.dedup_update), group=-1)
    # Grup 99: simpan sesi pengguna setelah handler selesai.
    application.add_handler(TypeHandler(Update, common.save_session), group=99)

    application.add_handler(CommandHandler("start", user_handlers.start))
    application.add_handler(CommandHandler("menu", user_handlers.start))
    application.add_handler(CommandHandler(["panduan", "help"], user_handlers.guide_command))
    application.add_handler(CommandHandler("search", user_handlers.search_command))
    application.add_handler(CommandHandler("nokos", nokos_handlers.nokos_command))
    application.add_handler(CommandHandler("admin", admin_entry))
    application.add_handler(CommandHandler("id", common.id_command))
    application.add_handler(CommandHandler("cancel", common.cancel))
    application.add_handler(
        CommandHandler("unggah_mutasi", mutation_upload_command)
    )
    application.add_handler(CommandHandler("mutasi", mutation_list_command))
    application.add_handler(CommandHandler("cocokkan", mutation_match_command))

    application.add_handler(
        CallbackQueryHandler(cb_admin, pattern=r"^adm:")
    )
    application.add_handler(
        CallbackQueryHandler(nokos_handlers.cb_nokos, pattern=r"^nks:")
    )
    application.add_handler(
        CallbackQueryHandler(user_handlers.cb_menu, pattern=r"^m:")
    )
    application.add_handler(
        CallbackQueryHandler(
            user_handlers.cb_catalog, pattern=r"^(cat|ig|pf|c|s|d|buy|srch):"
        )
    )
    application.add_handler(
        CallbackQueryHandler(
            user_handlers.cb_order,
            pattern=r"^(co|pm|payproof|paycheck|ck|od|h|pay|paydone|paycancel):",
        )
    )

    application.add_handler(
        MessageHandler(filters.Document.ALL, handle_mutation_document)
    )
    application.add_handler(
        MessageHandler(filters.PHOTO | filters.Document.IMAGE, common.on_photo)
    )
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, common.on_text)
    )
    application.add_handler(MessageHandler(filters.COMMAND, common.unknown_command))
    application.add_error_handler(common.error_handler)


def build_application() -> Application:
    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .concurrent_updates(True)
        .connect_timeout(20)
        .read_timeout(30)
        .write_timeout(30)
        .pool_timeout(20)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    register_handlers(application)
    return application


_LOCK_HANDLE = None


def _acquire_instance_lock() -> None:
    """Pastikan hanya satu proses bot yang mem-polling token yang sama.

    Dua instance membuat Telegram mengirim update bergantian (pesan/handler
    ganda). Lock dilepas otomatis oleh OS saat proses berhenti. Di platform
    tanpa ``fcntl`` pemeriksaan dilewati.
    """

    global _LOCK_HANDLE
    try:
        import fcntl
    except ImportError:  # pragma: no cover - Windows
        return
    path = Path(BASE_DIR) / "data" / "bot.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+")  # noqa: SIM115 - harus tetap terbuka selama bot hidup
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        logger.critical(
            "Instance bot lain masih berjalan (lock %s). Hentikan dulu proses "
            "itu sebelum menjalankan bot lagi.",
            path,
        )
        raise SystemExit(1)
    handle.seek(0)
    handle.truncate()
    handle.write(str(os.getpid()))
    handle.flush()
    _LOCK_HANDLE = handle


def _prepare_event_loop() -> None:
    """Siapkan event loop sebelum polling.

    Mulai Python 3.14, ``asyncio.get_event_loop()`` tidak lagi membuat event
    loop otomatis dan melempar ``RuntimeError: There is no current event loop
    in thread 'MainThread'``. ``python-telegram-bot`` 21.6 memanggil fungsi
    tersebut di dalam ``run_polling()``, jadi loop harus dibuat lebih dulu.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


def main() -> None:
    ensure_directories()
    setup_logging()

    if not BOT_TOKEN:
        logger.critical(
            "BOT_TOKEN belum diisi. Salin .env.example menjadi .env lalu isi token dari @BotFather."
        )
        raise SystemExit(1)
    if not ADMIN_IDS:
        logger.warning(
            "ADMIN_IDS kosong: panel admin tidak dapat diakses. "
            "Isi Telegram ID admin di .env (gunakan /id pada bot)."
        )

    _acquire_instance_lock()
    application = build_application()
    _prepare_event_loop()

    from config import WEBHOOK_LISTEN, WEBHOOK_PORT, WEBHOOK_PATH, WEBHOOK_SECRET

    if WEBHOOK_URL:
        logger.info("Memulai webhook Telegram di %s…", WEBHOOK_URL)
        application.run_webhook(
            listen=WEBHOOK_LISTEN,
            port=WEBHOOK_PORT,
            url_path=WEBHOOK_PATH,
            webhook_url=f"{WEBHOOK_URL.rstrip('/')}/{WEBHOOK_PATH.lstrip('/')}",
            secret_token=WEBHOOK_SECRET or None,
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=False,
        )
    else:
        logger.info("Memulai polling Telegram…")
        application.run_polling(
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=False,
        )


if __name__ == "__main__":
    main()
