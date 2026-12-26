"""Entry point PENELSSMSTORE — bot Telegram SMM Panel.

Jalankan:  python main.py
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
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
    USERBOT_API_HASH,
    USERBOT_API_ID,
    USERBOT_EMBEDDED_ENABLED,
    WEBHOOK_PATH,
    WEBHOOK_SECRET,
    WEBHOOK_SECRET_VALID,
    WEBHOOK_URL,
    ensure_directories,
    version_text,
)
from admin import admin_entry, cb_admin
from database import open_database
from handlers import (
    addsaldo as addsaldo_handlers,
    common,
    deposit as deposit_handlers,
    nokos as nokos_handlers,
    skp as skp_handlers,
    user as user_handlers,
)
from services import chatlog, receipts as receipts_service
from services.jobs import setup_jobs
from utils import helpers
from utils.logger import setup_logging
from utils.telegram_request import ThrottledRequest

logger = logging.getLogger(__name__)

COMMANDS = [
    BotCommand("start", "Menu utama"),
    BotCommand("menu", "Buka menu utama"),
    BotCommand("search", "Cari layanan"),
    BotCommand("nokos", "Nokos / nomor virtual"),
    BotCommand("panduan", "Panduan pembelian"),
    BotCommand("saldo", "Saldo dan mutasi terakhir"),
    BotCommand("riwayat", "Riwayat transaksi"),
    BotCommand("addsaldo", "Tambah saldo pengguna (admin)"),
    BotCommand("id", "Lihat Telegram ID saya"),
    BotCommand("cancel", "Batalkan proses berjalan"),
]


def _userbot_deps_dir() -> Path:
    """Folder deps yang dipakai Pterodactyl (PYTHONPATH), atau ./deps."""

    for part in os.getenv("PYTHONPATH", "").split(os.pathsep):
        if part and Path(part).name == "deps":
            return Path(part)
    return BASE_DIR / "deps"


def _log_largest_dirs(limit: int = 12) -> None:
    """Catat folder terbesar di BASE_DIR untuk mencari penyebab disk penuh."""

    import shutil

    try:
        used = shutil.disk_usage(BASE_DIR)
        logger.error(
            "Sisa disk %.0f MB dari %.0f MB.", used.free / 1_000_000, used.total / 1_000_000
        )
        sizes = []
        for item in BASE_DIR.iterdir():
            try:
                total = 0
                if item.is_dir() and not item.is_symlink():
                    for p in item.rglob("*"):
                        try:
                            if p.is_file() and not p.is_symlink():
                                total += p.stat().st_size
                        except OSError:
                            continue
                else:
                    total = item.stat().st_size
                sizes.append((total, item.name))
            except OSError:
                continue
        sizes.sort(reverse=True)
        for size, name in sizes[:limit]:
            logger.error("  %8.1f MB  %s", size / 1_000_000, name)
    except Exception:  # noqa: BLE001 - hanya diagnostik
        logger.warning("Gagal menghitung ukuran folder.", exc_info=True)


def _install_userbot_requirements() -> bool:
    """Pasang dependensi ke folder deps bila dependensi PyroUbot belum ada."""

    import subprocess
    import sys

    import shutil

    target = _userbot_deps_dir()
    # requirements.txt memuat dependensi bot toko sekaligus PyroUbot. Jangan
    # pakai requirements-userbot.txt saja: folder deps dihapus dulu, jadi bot
    # toko (telegram, flask, dll.) ikut hilang bila hanya paket userbot yang
    # dipasang.
    req = BASE_DIR / "requirements.txt"
    if not req.is_file():
        req = BASE_DIR / "requirements-userbot.txt"
    if not req.is_file():
        return False
    # Folder deps lama bisa berisi paket berat yang sudah dihapus dari
    # requirements (ntgcalls ±140 MB, opencv/numpy) dan memenuhi disk.
    if target.exists():
        logger.warning("Menghapus folder deps lama di %s sebelum pasang ulang...", target)
        shutil.rmtree(target, ignore_errors=True)
    # Sisa cache/temp pip dari percobaan sebelumnya ikut memenuhi disk.
    shutil.rmtree(Path.home() / ".cache" / "pip", ignore_errors=True)
    for leftover in Path("/tmp").glob("pip-*"):
        shutil.rmtree(leftover, ignore_errors=True)
    probe = target.parent if target.parent.exists() else BASE_DIR
    try:
        free = shutil.disk_usage(probe).free
    except OSError:
        free = 0
    if free and free < 250 * 1024 * 1024:
        logger.error(
            "Disk tersisa %.0f MB (minimal 250 MB; dependensi butuh +-180 MB). "
            "Instalasi dependensi PyroUbot dibatalkan; kosongkan disk lalu "
            "restart server.",
            free / 1_000_000,
        )
        _log_largest_dirs()
        return False
    logger.warning(
        "Dependensi PyroUbot belum lengkap; memasang %s ke %s...",
        req.name,
        target,
    )
    try:
        target.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--no-cache-dir",
                "--no-compile",
                "--target",
                str(target),
                "-r",
                str(req),
            ],
            capture_output=True,
            text=True,
            timeout=900,
        )
    except Exception:  # noqa: BLE001 - bot toko tetap jalan tanpa userbot
        logger.exception("Gagal menjalankan pip untuk dependensi PyroUbot.")
        return False
    if proc.returncode != 0:
        tail = "\n".join((proc.stderr or proc.stdout or "").strip().splitlines()[-12:])
        logger.warning(
            "Instalasi dependensi PyroUbot gagal (kode %s): %s", proc.returncode, tail
        )
        _log_largest_dirs()
        return False
    if str(target) not in sys.path:
        sys.path.insert(0, str(target))
    import importlib

    importlib.invalidate_caches()
    logger.info("Dependensi PyroUbot selesai dipasang ke %s.", target)
    return True


async def _start_pyroubot() -> None:
    """Impor PyroUbot; bila dependensi hilang, pasang dulu lalu coba lagi."""

    import importlib
    import sys

    if not USERBOT_EMBEDDED_ENABLED:
        logger.info(
            "PyroUbot embedded dimatikan (USERBOT_EMBEDDED_ENABLED=0). "
            "Jalankan proses terpisah: python -m PyroUbot"
        )
        return
    token_filled = bool(os.getenv("USERBOT_BOT_TOKEN", "").strip())
    if not (token_filled or USERBOT_API_ID or USERBOT_API_HASH):
        logger.info(
            "PyroUbot tidak dijalankan: USERBOT_BOT_TOKEN, USERBOT_API_ID, dan "
            "USERBOT_API_HASH belum diisi."
        )
        return

    try:
        try:
            from PyroUbot import runtime as userbot_runtime
        except ModuleNotFoundError as exc:
            logger.warning(
                "PyroUbot gagal dimuat (%s); mencoba memasang dependensi.", exc
            )
            if not await asyncio.to_thread(_install_userbot_requirements):
                logger.error(
                    "PyroUbot tidak dijalankan: dependensi belum lengkap. "
                    "Hapus folder deps lalu restart server."
                )
                return
            for name in list(sys.modules):
                if name == "PyroUbot" or name.startswith("PyroUbot."):
                    sys.modules.pop(name, None)
            importlib.invalidate_caches()
            from PyroUbot import runtime as userbot_runtime
        await userbot_runtime.start()
    except Exception:  # noqa: BLE001 - bot toko tetap jalan tanpa userbot
        logger.exception("PyroUbot gagal dimuat; bot utama tetap berjalan.")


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

    if WEBHOOK_URL:
        # URL penuh (mis. https://bot.domain/telegram/webhook) juga diterima:
        # config.py sudah membuang path webhook dari WEBHOOK_URL.
        logger.info(
            "URL webhook Telegram: %s",
            f"{WEBHOOK_URL.rstrip('/')}/{WEBHOOK_PATH.lstrip('/')}",
        )
        if not WEBHOOK_SECRET:
            logger.warning(
                "WEBHOOK_SECRET kosong: endpoint webhook Telegram tidak dijaga "
                "secret. Isi secret acak di .env lalu restart."
            )
        elif not WEBHOOK_SECRET_VALID:
            logger.error(
                "WEBHOOK_SECRET ditolak Telegram: hanya huruf, angka, _ dan - "
                "(1-256 karakter). Perbaiki lalu restart."
            )

    settings = await db.get_settings()
    try:
        sync_interval = int(str(settings.get("status_sync_interval") or 300))
    except (TypeError, ValueError):
        sync_interval = 300
    setup_jobs(application, sync_interval)

    # PyroUbot (pengganti userbot lama): bot manajemen + semua userbot.
    # Dijalankan di latar agar kegagalan PyroUbot tidak menghentikan bot toko.
    application.bot_data["pyroubot_task"] = asyncio.create_task(_start_pyroubot())

    logger.info("%s aktif. Admin terdaftar: %s", BOT_NAME, ADMIN_IDS or "(kosong)")

    for admin_id in ADMIN_IDS:
        try:
            await application.bot.send_message(
                chat_id=admin_id,
                text=(
                    f"🤖 <b>{BOT_NAME}</b> berhasil dijalankan.\n\n"
                    "Menu admin: /admin\n"
                    "Pastikan API SMM dan metode pembayaran sudah dikonfigurasi."
                ),
                parse_mode="HTML",
            )
        except Exception:  # noqa: BLE001
            logger.warning("Tidak dapat mengirim pesan startup ke admin %s", admin_id)


async def post_shutdown(application: Application) -> None:
    task = application.bot_data.pop("pyroubot_task", None)
    if task is not None:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    try:
        from PyroUbot import runtime as userbot_runtime

        await userbot_runtime.stop()
    except Exception:  # noqa: BLE001
        logger.warning("PyroUbot gagal berhenti dengan bersih.", exc_info=True)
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
    application.add_handler(CommandHandler("saldo", user_handlers.saldo_command))
    application.add_handler(CommandHandler("riwayat", user_handlers.riwayat_command))
    application.add_handler(CommandHandler("search", user_handlers.search_command))
    application.add_handler(CommandHandler("nokos", nokos_handlers.nokos_command))
    application.add_handler(CommandHandler("admin", admin_entry))
    application.add_handler(
        CommandHandler("addsaldo", addsaldo_handlers.addsaldo_command)
    )
    application.add_handler(CommandHandler("id", common.id_command))
    application.add_handler(CommandHandler("webhooklog", common.webhooklog_command))
    application.add_handler(CommandHandler("cancel", common.cancel))
    # Setiap router callback dibungkus kunci proses per chat: tombol yang
    # ditekan beruntun tidak dijalankan bersamaan atau dua kali.
    application.add_handler(
        CallbackQueryHandler(helpers.serialized_callback(cb_admin), pattern=r"^adm:")
    )
    application.add_handler(
        CallbackQueryHandler(
            helpers.serialized_callback(nokos_handlers.cb_nokos), pattern=r"^nks:"
        )
    )
    application.add_handler(
        CallbackQueryHandler(
            helpers.serialized_callback(skp_handlers.cb_skp), pattern=r"^skp:"
        )
    )
    application.add_handler(
        CallbackQueryHandler(
            helpers.serialized_callback(user_handlers.cb_menu), pattern=r"^m:"
        )
    )
    application.add_handler(
        CallbackQueryHandler(
            helpers.serialized_callback(user_handlers.cb_catalog),
            pattern=r"^(cat|ig|pf|pc|c|s|d|buy|srch|fav):",
        )
    )
    application.add_handler(
        CallbackQueryHandler(
            helpers.serialized_callback(deposit_handlers.cb_deposit),
            pattern=r"^dep:",
        )
    )
    application.add_handler(
        CallbackQueryHandler(
            helpers.serialized_callback(addsaldo_handlers.cb_addsaldo),
            pattern=r"^asl:",
        )
    )
    application.add_handler(
        CallbackQueryHandler(
            helpers.serialized_callback(deposit_handlers.cb_admin_deposit),
            pattern=r"^adep:",
        )
    )
    application.add_handler(
        CallbackQueryHandler(
            helpers.serialized_callback(user_handlers.cb_order),
            pattern=r"^(co|pm|pmo|pmc|pkc|payproof|ck|od|h|pay|paydone|paycancel|paysaldo|pk):",
        )
    )

    application.add_handler(
        MessageHandler(filters.PHOTO | filters.Document.IMAGE, common.on_photo)
    )
    application.add_handler(
        MessageHandler(
            filters.ANIMATION | filters.VIDEO | filters.Sticker.ALL,
            common.on_animation,
        )
    )
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, common.on_text)
    )
    application.add_handler(MessageHandler(filters.COMMAND, common.unknown_command))
    application.add_error_handler(common.error_handler)


def build_application() -> Application:
    # Satu pengendali laju untuk SEMUA permintaan Telegram (handler, service,
    # scheduler). Tanpa ini kiriman beruntun memicu RetryAfter/Flood control.
    request = ThrottledRequest(
        connection_pool_size=256,
        connect_timeout=20,
        read_timeout=30,
        write_timeout=30,
        pool_timeout=20,
    )
    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .request(request)
        .concurrent_updates(True)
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


def _run_polling_with_retry(
    application: Application,
    attempts: int = 0,
    delay: float = 10.0,
    max_delay: float = 60.0,
) -> None:
    """Jalankan polling; coba lagi bila koneksi awal ke Telegram gagal.

    Di jaringan seluler atau hosting, ``get_me`` saat start bisa timeout atau
    ditolak sesaat. Bila koneksi putus, bot menunggu lalu mencoba lagi tanpa
    berhenti (``attempts=0``). Tanpa ini, bot mati dan hanya menampilkan
    traceback. ``RetryAfter`` juga ditunggu sesuai waktu dari Telegram.
    """

    from telegram.error import InvalidToken, NetworkError, RetryAfter

    attempt = 0
    wait = delay
    while True:
        attempt += 1
        try:
            application.run_polling(
                allowed_updates=Update.ALL_TYPES,
                drop_pending_updates=False,
            )
            return
        except InvalidToken as exc:
            logger.critical(
                "BOT_TOKEN ditolak Telegram. Periksa token dari @BotFather "
                "di tab Startup / .env lalu restart: %s",
                exc,
            )
            raise
        except (NetworkError, RetryAfter) as exc:
            if isinstance(exc, RetryAfter):
                wait = max(wait, float(exc.retry_after.total_seconds()))
            if attempts and attempt >= attempts:
                logger.critical(
                    "Tidak dapat terhubung ke Telegram setelah %s percobaan: "
                    "%s: %s\nPeriksa internet, DNS, atau proxy di server ini.",
                    attempts,
                    type(exc).__name__,
                    exc,
                )
                raise
            logger.warning(
                "Koneksi ke Telegram gagal (%s: %s). Mencoba lagi dalam %.0f "
                "detik (percobaan %s).",
                type(exc).__name__,
                exc,
                wait,
                attempt,
            )
            time.sleep(wait)
            wait = min(wait * 2, max_delay)
            # run_polling menutup event loop saat gagal; siapkan loop baru.
            _prepare_event_loop()


def _start_pay_webhook(listen: str, port: int, telegram_port: "int | None") -> None:
    """Jalankan webhook pembayaran di thread latar.

    Port harus beda dari port webhook Telegram, karena keduanya membuka
    socket di proses yang sama.
    """

    if telegram_port == port:
        logger.error(
            "PAY_WEBHOOK_PORT (%s) sama dengan WEBHOOK_PORT; webhook pembayaran "
            "tidak dijalankan. Ganti PAY_WEBHOOK_PORT.",
            port,
        )
        return
    try:
        from webhook import run_server
    except Exception:  # noqa: BLE001 - bot tetap jalan tanpa webhook pembayaran
        logger.exception("Webhook pembayaran gagal dimuat; bot tetap berjalan.")
        return

    thread = threading.Thread(
        target=run_server,
        args=(listen, port),
        name="pay_webhook",
        daemon=True,
    )
    thread.start()
    logger.info(
        "Webhook pembayaran aktif di port %s (rute /webhook/pay/<provider>).", port
    )


def main() -> None:
    ensure_directories()
    setup_logging()
    logger.info("Versi bot: %s", version_text())

    if not BOT_TOKEN:
        logger.critical(
            "BOT_TOKEN belum diisi. Salin .env.example menjadi .env lalu isi token dari @BotFather."
        )
        raise SystemExit(1)
    if not ADMIN_IDS:
        logger.warning(
            "ADMIN_IDS kosong: menu admin tidak dapat diakses. "
            "Isi Telegram ID admin di .env (gunakan /id pada bot)."
        )

    _acquire_instance_lock()
    application = build_application()
    _prepare_event_loop()

    from config import (
        PAY_WEBHOOK_ENABLED,
        PAY_WEBHOOK_PORT,
        WEBHOOK_LISTEN,
        WEBHOOK_PORT,
    )

    if PAY_WEBHOOK_ENABLED:
        _start_pay_webhook(
            WEBHOOK_LISTEN,
            PAY_WEBHOOK_PORT,
            WEBHOOK_PORT if WEBHOOK_URL else None,
        )

    if WEBHOOK_URL:
        logger.info(
            "Memulai webhook Telegram di %s (port %s)…",
            f"{WEBHOOK_URL.rstrip('/')}/{WEBHOOK_PATH.lstrip('/')}",
            WEBHOOK_PORT,
        )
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
        _run_polling_with_retry(application)


if __name__ == "__main__":
    main()
