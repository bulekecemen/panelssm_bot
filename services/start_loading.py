"""Loading eksklusif untuk /start dan tombol MENU UTAMA.

Animasi meniru inisialisasi server AKSZYNSTORE: satu pesan yang sama diedit
tahap demi tahap sampai 100%, lalu pesan itu berubah menjadi menu utama.
Modul ini hanya dipakai oleh dua jalur tersebut; submenu lain tidak memakainya.

Durasi total sekitar 9-11 detik (target 8-12 detik), setiap tahap memakai
``asyncio.sleep`` sehingga proses bot lain tetap berjalan.
"""

from __future__ import annotations

import asyncio
import logging
import random
from typing import Any

from telegram.constants import ParseMode
from telegram.error import BadRequest, RetryAfter

from utils import helpers

logger = logging.getLogger(__name__)

BRAND = "⚫ <b>AKSZYNSTORE</b>"
TITLE = "⏳ <b>SERVER INITIALIZATION</b>"
FOOTER = "Mohon tunggu, sistem sedang dipersiapkan."
FAILED_FOOTER = "Silakan coba lagi dengan tombol di bawah."
BAR_CELLS = 10

# (persen, tahap, jeda detik menuju tahap berikutnya)
STAGES: "tuple[tuple[int, str, float], ...]" = (
    (0, "Menghubungkan ke server AKSZYNSTORE.", 0.95),
    (10, "Memeriksa koneksi server.", 0.9),
    (20, "Menginisialisasi sistem bot.", 0.95),
    (30, "Memuat konfigurasi sistem.", 0.9),
    (40, "Memeriksa database.", 1.05),
    (50, "Menyiapkan layanan.", 0.9),
    (60, "Memuat komponen menu.", 0.9),
    (70, "Menyiapkan antarmuka.", 0.95),
    (80, "Memverifikasi sistem.", 0.95),
    (90, "Menyelesaikan inisialisasi.", 1.05),
    (100, "Server siap, membuka menu utama.", 0.0),
)

# Koleksi quote: campuran bahasa Indonesia dan Inggris, singkat dan tenang.
# Tambahkan baris baru di sini bila ingin menambah quote.
QUOTES: "tuple[str, ...]" = (
    "Kesuksesan dibangun dari konsistensi, bukan keberuntungan.",
    "Setiap proses besar dimulai dari langkah kecil yang tekun.",
    "Waktu terbaik untuk mulai adalah sekarang.",
    "Kerja keras hari ini adalah hasil tenang di kemudian hari.",
    "Fokus pada proses, hasil akan mengikuti.",
    "Tidak ada hasil instan tanpa proses yang sabar.",
    "Satu langkah hari ini lebih baik dari seribu rencana besok.",
    "Kualitas adalah kebiasaan, bukan kebetulan.",
    "Belajar, berusaha, lalu percaya pada proses.",
    "Pelanggan yang puas adalah aset paling berharga.",
    "Detail kecil membuat layanan terasa berbeda.",
    "Bergerak cepat, tapi jangan lupa menghitung arah.",
    "Sistem yang rapi menghemat waktu dan tenaga.",
    "Tujuan besar butuh kesabaran yang besar.",
    "Kerja yang tenang sering menghasilkan hasil terbaik.",
    "Perbaiki caramu, bukan hanya targetmu.",
    "Kepercayaan dibangun sedikit demi sedikit.",
    "Setiap pesan yang rapi adalah tanda pelayanan yang baik.",
    "Jangan takut lambat, takutlah berhenti.",
    "Pikiran jernih lahir dari langkah yang tertata.",
    "Kesabaran adalah bagian dari strategi.",
    "Layanan baik dimulai dari niat baik.",
    "Sederhana, cepat, dan tepat.",
    "Rapi hari ini, tenang besok.",
    "Kerja cerdas dimulai dari persiapan yang matang.",
    "Setiap detail layak dikerjakan dengan benar.",
    "Tanpa usaha, rencana hanyalah wacana.",
    "Kemajuan kecil tetap kemajuan.",
    "Kejujuran adalah fondasi kepercayaan.",
    "Tempo yang tepat mengalahkan gerak yang terburu-buru.",
    "Sistem yang teruji memberi rasa aman.",
    "Percaya proses, jaga kualitas.",
    "Fondasi kuat menopang pertumbuhan cepat.",
    "Hari ini siap, besok lebih siap.",
    "Success is built on consistency, not luck.",
    "Small steps every day lead to big results.",
    "Patience is part of the process.",
    "Do it well, or do it again.",
    "Great systems make great service possible.",
    "Focus on progress, not perfection.",
    "A calm mind builds better results.",
    "Quality is a habit, not an accident.",
    "Begin now, refine later.",
    "Consistency turns effort into results.",
    "Every great system starts with one careful step.",
    "Trust is earned one good experience at a time.",
    "Speed matters, accuracy matters more.",
    "Preparation is the quiet part of success.",
    "The best time to improve is today.",
    "Delay is not denial, it is preparation.",
    "Build slowly, build strong.",
    "Order is a form of respect for time.",
    "Clarity beats speed.",
    "Keep moving, keep improving.",
    "Good service is a quiet form of marketing.",
    "Details decide the experience.",
    "Start with discipline, end with pride.",
    "Every press deserves a smooth answer.",
    "A ready server keeps customers calm.",
)

# Quote terakhir per pengguna: quote yang sama tidak dipakai dua kali berurutan.
_LAST_QUOTE: "dict[int, int]" = {}
# Satu loading per pengguna: tekan beruntun tidak menjalankan dua animasi.
_LOCKS: "dict[int, asyncio.Lock]" = {}

# Batas aman bila Telegram lambat, supaya task tidak menggantung selamanya.
MAX_WAIT_SECONDS = 30.0


def progress_bar(percent: int, cells: int = BAR_CELLS) -> str:
    """Bar bergaya ``[■■■■□□□□□□]`` untuk satu persen progres."""

    filled = max(0, min(cells, int(round(float(percent) / 100.0 * cells))))
    return "[" + "■" * filled + "□" * (cells - filled) + "]"


def frame(step: int, quote: str) -> str:
    """Teks satu tahap loading (persen, bar, dan quote yang sama)."""

    index = max(0, min(int(step), len(STAGES) - 1))
    percent, stage, _delay = STAGES[index]
    return (
        f"{BRAND}\n\n"
        f"{TITLE}\n"
        f"{stage}\n\n"
        f"<code>{progress_bar(percent)} {percent}%</code>\n\n"
        f"<blockquote>«\"{quote}\"»</blockquote>\n\n"
        f"{FOOTER}"
    )


def failure_text(percent: int, reason: str) -> str:
    """Status jujur saat server/database gagal dimuat."""

    percent = max(0, min(int(percent), 100))
    return (
        f"{BRAND}\n\n"
        f"❌ <b>SERVER BELUM SIAP</b>\n"
        f"{reason}\n\n"
        f"<code>{progress_bar(percent)} {percent}%</code>\n\n"
        f"{FAILED_FOOTER}"
    )


def pick_quote(user_id: int) -> str:
    """Pilih quote acak yang berbeda dari loading sebelumnya pengguna ini."""

    last = _LAST_QUOTE.get(int(user_id))
    choices = [index for index in range(len(QUOTES)) if index != last]
    index = random.choice(choices or list(range(len(QUOTES))))
    _LAST_QUOTE[int(user_id)] = index
    return QUOTES[index]


def _lock(user_id: int) -> asyncio.Lock:
    lock = _LOCKS.get(int(user_id))
    if lock is None:
        lock = asyncio.Lock()
        _LOCKS[int(user_id)] = lock
    return lock


class Boot:
    """Satu sesi loading: pesan, quote, dan task animasi yang sama."""

    def __init__(
        self, bot, chat_id: int, message_id: int, user_id: int, quote: str
    ) -> None:
        self.bot = bot
        self.chat_id = int(chat_id)
        self.message_id = int(message_id)
        self.user_id = int(user_id)
        self.quote = quote
        self.step = 0
        self.failed = False
        self._task: "asyncio.Task | None" = None
        self._done = asyncio.Event()
        self._lock = _lock(user_id)
        self._released = False

    # -------------------------------------------------------------- pesan
    async def _edit(self, text: str, kb: Any = None) -> bool:
        """Edit pesan loading yang sama; rate limit ditunggu, bukan dilempar."""

        for _attempt in range(2):
            try:
                await self.bot.edit_message_text(
                    chat_id=self.chat_id,
                    message_id=self.message_id,
                    text=text,
                    reply_markup=kb,
                    parse_mode=ParseMode.HTML,
                    disable_web_page_preview=True,
                )
                return True
            except BadRequest as exc:
                if "not modified" in str(exc).lower():
                    return True
                logger.info("Pesan loading start tidak bisa diedit: %s", exc)
                return False
            except RetryAfter as exc:
                try:
                    await asyncio.sleep(float(getattr(exc, "retry_after", 1) or 1))
                except asyncio.CancelledError:
                    raise
            except Exception:  # noqa: BLE001 - jaringan Telegram sesaat
                logger.debug("Edit pesan loading start gagal.", exc_info=True)
                return False
        return False

    async def _animate(self) -> None:
        try:
            while self.step < len(STAGES) - 1:
                delay = STAGES[self.step][2] + random.uniform(0.0, 0.2)
                await asyncio.sleep(delay)
                if self.failed:
                    return
                self.step += 1
                await self._edit(frame(self.step, self.quote))
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - animasi tidak boleh mematikan bot
            logger.exception("Animasi loading start berhenti karena error.")
        finally:
            self._done.set()

    def start(self) -> None:
        """Mulai animasi di latar belakang (tidak memblokir handler)."""

        self._task = asyncio.create_task(self._animate())

    # -------------------------------------------------------------- kendali
    def _release(self) -> None:
        if self._released:
            return
        self._released = True
        if self._lock.locked():
            self._lock.release()

    async def finish(self) -> bool:
        """Tunggu sampai 100%. True bila layar boleh berganti jadi menu."""

        try:
            await asyncio.wait_for(self._done.wait(), timeout=MAX_WAIT_SECONDS)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            await self.cancel()
            return False
        ok = not self.failed and self.step >= len(STAGES) - 1
        self._release()
        return ok

    async def cancel(self) -> None:
        """Hentikan animasi tanpa mengubah pesan."""

        self.failed = True
        task = self._task
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._release()

    async def fail(self, reason: str, kb: Any = None) -> bool:
        """Tampilkan status gagal yang jujur pada pesan yang sama."""

        self.failed = True
        task = self._task
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        percent, _stage, _delay = STAGES[max(0, min(self.step, len(STAGES) - 1))]
        ok = await self._edit(failure_text(percent, reason), kb)
        self._release()
        return ok

    def is_busy(self) -> bool:
        """True bila pengguna ini masih punya loading yang berjalan."""

        return self._lock.locked()


async def begin(
    bot,
    chat_id: int,
    message_id: int,
    user_id: int,
) -> "Boot | None":
    """Mulai loading pada pesan menu yang sudah ada (tombol MENU UTAMA).

    Kembalikan ``None`` bila pesan tidak bisa diedit atau pengguna masih punya
    loading lain; pemanggil lalu menampilkan menu seperti biasa.
    """

    if not chat_id or not message_id or not user_id:
        return None
    lock = _lock(user_id)
    if lock.locked():
        logger.debug("Loading start %s masih berjalan; dilewati.", user_id)
        return None
    await lock.acquire()
    boot = Boot(bot, chat_id, message_id, user_id, pick_quote(user_id))
    if not await boot._edit(frame(0, boot.quote)):  # noqa: SLF001 - satu modul
        boot._release()  # noqa: SLF001
        return None
    helpers.remember_message(int(chat_id), int(message_id))
    # Menu lama di atas pesan ini dibersihkan: satu menu per chat.
    await helpers.prune_screens(bot, int(chat_id), int(message_id))
    boot.start()
    return boot


async def begin_by_reply(update, user_id: int) -> "Boot | None":
    """Mulai loading sebagai balasan baru untuk perintah /start."""

    message = getattr(update, "effective_message", None)
    chat = getattr(message, "chat", None)
    chat_id = getattr(chat, "id", None)
    if message is None or not chat_id or not user_id:
        return None
    lock = _lock(user_id)
    if lock.locked():
        logger.debug("Loading start %s masih berjalan; dilewati.", user_id)
        return None
    await lock.acquire()
    boot = Boot(None, int(chat_id), 0, int(user_id), pick_quote(user_id))
    try:
        sent = await message.reply_text(
            frame(0, boot.quote),
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
    except Exception:  # noqa: BLE001 - tanpa pesan loading menu tetap tampil
        logger.debug("Gagal mengirim pesan loading /start.", exc_info=True)
        boot._release()  # noqa: SLF001
        return None
    boot.bot = update.get_bot()
    boot.message_id = int(getattr(sent, "message_id", 0) or 0)
    if not boot.bot or not boot.message_id:
        boot._release()  # noqa: SLF001
        return None
    helpers.remember_message(int(chat_id), boot.message_id)
    # Menu lama dari /start sebelumnya tidak boleh menumpuk.
    await helpers.prune_screens(boot.bot, int(chat_id), boot.message_id)
    boot.start()
    return boot


def reset_memory() -> None:
    """Kosongkan catatan quote/lock (dipakai pemeriksaan mandiri)."""

    _LAST_QUOTE.clear()
    _LOCKS.clear()
