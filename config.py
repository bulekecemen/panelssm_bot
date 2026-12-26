"""Konfigurasi terpusat PENELSSMSTORE.

Semua nilai rahasia (token bot, API key provider) TIDAK disimpan di file ini,
melainkan dibaca dari file .env di root proyek.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _clean(value: "str | None", default: str = "") -> str:
    if value is None:
        return default
    value = value.strip()
    return value or default


def _parse_admin_ids() -> list[int]:
    raw = _clean(os.getenv("ADMIN_IDS"))
    result: list[int] = []
    for part in raw.replace(";", ",").replace(" ", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            admin_id = int(part)
            if admin_id not in result:
                result.append(admin_id)
    return result


BOT_TOKEN: str = _clean(os.getenv("BOT_TOKEN"))
ADMIN_IDS: list[int] = _parse_admin_ids()
BOT_NAME: str = _clean(os.getenv("BOT_NAME"), "PENELSSMSTORE")
TIMEZONE: str = _clean(os.getenv("TIMEZONE"), "Asia/Jakarta")
LOG_LEVEL: str = _clean(os.getenv("LOG_LEVEL"), "INFO").upper()
CURRENCY: str = _clean(os.getenv("CURRENCY"), "IDR")

# Identitas struk pembelian. Bila STORE_NAME kosong, nama toko diambil dari
# pengaturan bot (Menu Admin) lalu BOT_NAME.
STORE_NAME: str = _clean(os.getenv("STORE_NAME"))
ACCENT_COLOR: str = _clean(os.getenv("ACCENT_COLOR"), "#7C5CFC")
RECEIPT_FONT: str = _clean(os.getenv("RECEIPT_FONT"), "DejaVuSans.ttf")
# Watermark tipis di seluruh gambar struk. Kosongkan untuk mematikan.
RECEIPT_WATERMARK: str = _clean(os.getenv("RECEIPT_WATERMARK"), "@ownerakszyn")

# Channel arsip order. Bila diisi, dipakai sebagai cadangan ketika channel
# belum diatur dari Menu Admin → Pengaturan Channel Telegram.
CHANNEL_ID: str = _clean(os.getenv("CHANNEL_ID"))

# Syarat bergabung (Force Join). Nilai ini hanya cadangan: pengaturan dari
# Menu Admin → Pengaturan Bot selalu dipakai lebih dulu.
STORE_CHANNEL_ID: str = _clean(os.getenv("STORE_CHANNEL_ID"))
STORE_CHANNEL_URL: str = _clean(os.getenv("STORE_CHANNEL_URL"))
TESTIMONI_CHANNEL_ID: str = _clean(os.getenv("TESTIMONI_CHANNEL_ID"))
TESTIMONI_CHANNEL_URL: str = _clean(os.getenv("TESTIMONI_CHANNEL_URL"))

# Versi bot yang tampil di menu Info Bot dan log startup. Nilai dibaca dari
# variabel APP_VERSION di tab Startup panel, jadi bisa diubah tanpa edit kode.
APP_VERSION: str = _clean(os.getenv("APP_VERSION"), "1.1.0")


def _read_git_commit() -> str:
    """Baca hash commit singkat dari folder ``.git`` tanpa memanggil git.

    Kosong bila kode diunggah manual (tanpa ``.git``). Nilai dari variabel
    ``GIT_COMMIT`` dipakai lebih dulu bila diisi.
    """

    value = _clean(os.getenv("GIT_COMMIT"))
    if value:
        return value[:7].lower()

    git_dir = BASE_DIR / ".git"
    try:
        if git_dir.is_file():
            content = git_dir.read_text(encoding="utf-8").strip()
            if not content.startswith("gitdir:"):
                return ""
            target = Path(content.split(":", 1)[1].strip())
            git_dir = target if target.is_absolute() else (BASE_DIR / target).resolve()
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        # Worktree memakai folder ref bersama yang ditulis di berkas commondir.
        dirs = [git_dir]
        try:
            common = (git_dir / "commondir").read_text(encoding="utf-8").strip()
            common_dir = (git_dir / common).resolve()
            if common_dir != git_dir:
                dirs.append(common_dir)
        except OSError:
            pass
        if head.startswith("ref:"):
            ref = head.split(":", 1)[1].strip()
            head = ""
            for base in dirs:
                try:
                    head = (base / ref).read_text(encoding="utf-8").strip()
                    break
                except OSError:
                    continue
            if not head:
                for base in dirs:
                    try:
                        packed = (base / "packed-refs").read_text(encoding="utf-8")
                    except OSError:
                        continue
                    for line in packed.splitlines():
                        parts = line.split(maxsplit=1)
                        if len(parts) == 2 and parts[1].strip() == ref:
                            head = parts[0]
                            break
                    if head:
                        break
    except OSError:
        return ""
    head = head.lower()
    if len(head) < 7 or any(ch not in "0123456789abcdef" for ch in head):
        return ""
    return head[:7]


GIT_COMMIT: str = _read_git_commit()


def version_text() -> str:
    """Teks versi untuk Info Bot dan log: ``1.1.0 (2d6da86)``."""

    return f"{APP_VERSION} ({GIT_COMMIT})" if GIT_COMMIT else APP_VERSION

def _resolve_path(raw: "str | None", default: str) -> Path:
    path = Path(_clean(raw, default)).expanduser()
    if not path.is_absolute():
        path = BASE_DIR / path
    return path


def _env_int(name: str, default: int) -> int:
    """Baca nilai bulat dari environment; kosong/tidak valid memakai default."""

    raw = _clean(os.getenv(name))
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    """Baca nilai desimal dari environment; kosong/tidak valid memakai default."""

    raw = _clean(os.getenv(name))
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


DB_PATH: str = str(_resolve_path(os.getenv("DB_PATH"), "data/penelssmstore.db"))
LOG_DIR: Path = _resolve_path(os.getenv("LOG_DIR"), "logs")
BACKUP_DIR: Path = _resolve_path(os.getenv("BACKUP_DIR"), "backups")
RECEIPT_DIR: Path = _resolve_path(os.getenv("RECEIPT_DIR"), "receipts")

HTTP_TIMEOUT: float = _env_float("HTTP_TIMEOUT", 30.0)
DEFAULT_MARKUP_PERCENT: str = _clean(os.getenv("DEFAULT_MARKUP_PERCENT"), "20")
DEFAULT_MARKUP_FIXED: str = _clean(os.getenv("DEFAULT_MARKUP_FIXED"), "0")
# Markup awal katalog SekaliPay Reseller. 0 = harga jual sama dengan harga
# reseller di dokumentasi API. Jangan ikut markup katalog SMM lama (20%).
DEFAULT_SKP_MARKUP_PERCENT: str = _clean(
    os.getenv("DEFAULT_SKP_MARKUP_PERCENT"), "0"
)
# Banner menu utama: URL https, file_id Telegram, atau path file lokal.
# Kosong = otomatis memakai assets/banner.jpg bila file-nya ada.
MENU_BANNER: str = _clean(os.getenv("MENU_BANNER"))

# Animasi bot (GIF, animated sticker, confetti). Media utama diatur admin dari
# Menu Admin → Pengaturan Bot → 🎬 Animasi. Nilai environment hanya cadangan
# agar hosting bisa mengisi tanpa panel.
ANIMATIONS_ENABLED: bool = _clean(os.getenv("ANIMATIONS_ENABLED"), "1") == "1"
ANIMATIONS_COOLDOWN: int = _env_int("ANIMATIONS_COOLDOWN_SECONDS", 10)
ANIMATION_EVENTS: tuple[str, ...] = (
    "welcome",
    "loading",
    "catalog",
    "processing",
    "verifying",
    "success",
    "failed",
    "celebration",
)
ANIMATION_FALLBACKS: dict[str, str] = {
    f"{event}:{kind}": _clean(os.getenv(f"ANIM_{event.upper()}_{kind.upper()}"))
    for event in ANIMATION_EVENTS
    for kind in ("gif", "sticker")
}

# Layanan Nokos (nomor virtual) memakai API penyedia nomor virtual.
# API key bisa juga diisi dari Menu Admin; nilai di .env menjadi cadangan.
FIVESIM_API_KEY: str = _clean(os.getenv("FIVESIM_API_KEY"))
FIVESIM_BASE_URL: str = _clean(os.getenv("FIVESIM_BASE_URL"), "https://5sim.net/v1")

# TOKOSHOPP (tokoshopp.web.id) untuk QRIS & withdraw. API key juga bisa diisi
# dari Menu Admin → Metode Pembayaran → 🛍️ TOKOSHOPP; nilai di .env cadangan.
TOKOSHOPP_API_KEY: str = _clean(os.getenv("TOKOSHOPP_API_KEY"))
TOKOSHOPP_BASE_URL: str = _clean(
    os.getenv("TOKOSHOPP_BASE_URL"), "https://tokoshopp.web.id"
)

# ZANNPAY (api.zannpay.com) untuk QRIS otomatis. Merchant, secret key, dan PIN
# juga bisa diisi dari Menu Admin → Metode Pembayaran → 💠 ZANNPAY; nilai di
# .env menjadi cadangan. Secret key & PIN disimpan terenkripsi di database.
ZANNPAY_MERCHANT: str = _clean(os.getenv("ZANNPAY_MERCHANT"))
ZANNPAY_SECRET_KEY: str = _clean(os.getenv("ZANNPAY_SECRET_KEY"))
ZANNPAY_PIN: str = _clean(os.getenv("ZANNPAY_PIN"))
ZANNPAY_BASE_URL: str = _clean(
    os.getenv("ZANNPAY_BASE_URL"), "https://api.zannpay.com/v1"
)
# Kode metode ZANNPAY untuk QRIS; bawaan QRIS National Nobu.
ZANNPAY_PAYMENT: str = _clean(os.getenv("ZANNPAY_PAYMENT"), "QRISNB")
# Beban biaya: "merchant" agar pembeli membayar tepat sebesar total pesanan.
ZANNPAY_TYPE_FEE: str = _clean(os.getenv("ZANNPAY_TYPE_FEE"), "merchant")
# ZANNPAY mengirim created_at/expired_at tanpa zona; bawaan WIB.
ZANNPAY_TIMEZONE: str = _clean(os.getenv("ZANNPAY_TIMEZONE"), "Asia/Jakarta")
# URL callback webhook ZANNPAY. Kosong = diambil dari WEBHOOK_URL +
# /webhook/pay/zannpay.
ZANNPAY_CALLBACK_URL: str = _clean(os.getenv("ZANNPAY_CALLBACK_URL"))

# SekaliPay (sekalipay.com) untuk QRIS otomatis memakai **Reseller API**.
# API key bisa diisi dari Menu Admin → Payment Gateway → SekaliPay; nilai di
# .env menjadi cadangan dan disimpan terenkripsi di database.
SEKALIPAY_API_KEY: str = _clean(os.getenv("SEKALIPAY_API_KEY"))
SEKALIPAY_SECRET_KEY: str = _clean(os.getenv("SEKALIPAY_SECRET_KEY"))
SEKALIPAY_BASE_URL: str = _clean(
    os.getenv("SEKALIPAY_BASE_URL"), "https://sekalipay.com/api"
)
# Kode channel QRIS di Reseller API, mis. QRIS_CUSTOM.
SEKALIPAY_PAYMENT_CODE: str = _clean(
    os.getenv("SEKALIPAY_PAYMENT_CODE"), "QRIS_CUSTOM"
)
# URL webhook. Kosong = URL Callback di dashboard SekaliPay yang dipakai.
SEKALIPAY_CALLBACK_URL: str = _clean(os.getenv("SEKALIPAY_CALLBACK_URL"))
# URL kembali setelah pembeli membayar; harus domain yang terdaftar di
# SekaliPay. Kosong = Return URL bawaan dashboard.
SEKALIPAY_RETURN_URL: str = _clean(os.getenv("SEKALIPAY_RETURN_URL"))
# Data pembeli wajib untuk API SekaliPay; bot tidak menyimpan email/telepon.
SEKALIPAY_CUSTOMER_EMAIL: str = _clean(
    os.getenv("SEKALIPAY_CUSTOMER_EMAIL"), "pelanggan@example.com"
)
SEKALIPAY_CUSTOMER_PHONE: str = _clean(
    os.getenv("SEKALIPAY_CUSTOMER_PHONE"), "081200000000"
)

# SekaliPay **Reseller API** (katalog produk & order memakai saldo reseller).
# Berbeda dari gateway merchant di atas: autentikasi memakai header X-APIKEY.
# API key juga bisa diisi dari Menu Admin → SekaliPay Reseller (tersimpan
# terenkripsi di database); nilai di .env menjadi cadangan.
# Tidak ada secret key/signature untuk Reseller API: cukup X-APIKEY.
SEKALIPAY_RESELLER_API_KEY: str = _clean(os.getenv("SEKALIPAY_RESELLER_API_KEY"))
SEKALIPAY_RESELLER_BASE_URL: str = _clean(
    os.getenv("SEKALIPAY_RESELLER_BASE_URL"), "https://sekalipay.com/api"
)

# ----------------------------------------------------- transfer bank pribadi
# Rekening tujuan transfer. Nilai ini menjadi bawaan; admin bisa mengubahnya
# dari Menu Admin → Rekening Transfer tanpa restart bot.
BANK_NAME: str = _clean(os.getenv("BANK_NAME"), "BCA")
BANK_ACCOUNT_NUMBER: str = _clean(os.getenv("BANK_ACCOUNT_NUMBER"))
BANK_ACCOUNT_HOLDER: str = _clean(os.getenv("BANK_ACCOUNT_HOLDER"))
# Kode unik 3 digit ditambahkan ke total belanja (Rp30.000 -> Rp30.147).
UNIQUE_CODE_MIN: int = _env_int("UNIQUE_CODE_MIN", 100)
UNIQUE_CODE_MAX: int = _env_int("UNIQUE_CODE_MAX", 999)
# Masa berlaku nominal berkode sebelum order kedaluwarsa.
PAYMENT_EXPIRE_MINUTES: int = _env_int("PAYMENT_EXPIRE_MINUTES", 30)

# Mode webhook (opsional). Isi WEBHOOK_URL agar bot menerima update lewat HTTPS
# (produksi). Kosong = polling (bawaan, aman untuk Pterodactyl/Termux).
def _webhook_path(raw: "str | None") -> str:
    """Path webhook tanpa garis miring di ujung; bawaan ``webhook``.

    Bawaan lama dipertahankan agar instalasi yang sudah berjalan tidak putus.
    Panduan memakai ``telegram/webhook`` sebagai contoh.
    """

    text = _clean(raw, "webhook").strip("/")
    return text or "webhook"


def _webhook_base(raw: "str | None", path: str) -> str:
    """URL dasar webhook. URL penuh (termasuk path) juga diterima."""

    url = _clean(raw).rstrip("/")
    suffix = f"/{path.strip('/')}"
    if url.endswith(suffix):
        url = url[: -len(suffix)].rstrip("/")
    return url


WEBHOOK_PATH: str = _webhook_path(os.getenv("WEBHOOK_PATH"))
WEBHOOK_URL: str = _webhook_base(os.getenv("WEBHOOK_URL"), WEBHOOK_PATH)
WEBHOOK_LISTEN: str = _clean(os.getenv("WEBHOOK_LISTEN"), "0.0.0.0")
WEBHOOK_PORT: int = _env_int("WEBHOOK_PORT", 8443)
WEBHOOK_SECRET: str = _clean(os.getenv("WEBHOOK_SECRET"))
# Telegram hanya menerima secret 1-256 karakter: huruf, angka, ``_``, ``-``.
WEBHOOK_SECRET_VALID: bool = (not WEBHOOK_SECRET) or bool(
    re.fullmatch(r"[A-Za-z0-9_-]{1,256}", WEBHOOK_SECRET)
)

# Webhook pembayaran generik: gateway apa pun mengirim POST ke
# /webhook/pay/<provider> dengan header X-Signature = sha256=HMAC(body).
PAY_WEBHOOK_SECRET: str = _clean(os.getenv("PAY_WEBHOOK_SECRET"))


def _parse_webhook_secrets(raw: "str | None") -> dict[str, str]:
    """Baca ``provider:secret,provider2:secret2`` menjadi dict."""

    result: dict[str, str] = {}
    for item in str(raw or "").replace(";", ",").split(","):
        name, _, value = item.partition(":")
        name = name.strip().lower()
        value = value.strip()
        if name and value:
            result[name] = value
    return result


# Secret khusus per provider webhook: "tripay:abc,midtrans:def". Provider yang
# tidak tercantum memakai PAY_WEBHOOK_SECRET. Jadi satu bot bisa menerima
# webhook dari banyak layanan tanpa kode baru.
PAY_WEBHOOK_SECRETS: dict[str, str] = _parse_webhook_secrets(
    os.getenv("PAY_WEBHOOK_SECRETS")
)
# Webhook pembayaran (Flask) bisa ikut dijalankan oleh main.py di thread latar.
# Port harus beda dari WEBHOOK_PORT (port webhook Telegram).
PAY_WEBHOOK_ENABLED: bool = _clean(os.getenv("PAY_WEBHOOK_ENABLED"), "0") == "1"
PAY_WEBHOOK_PORT: int = _env_int("PAY_WEBHOOK_PORT", 8445)

# Batas pesan masuk per pengguna per menit (anti-flood). 0 = nonaktif.
INBOUND_RATE_LIMIT_PER_MINUTE: int = _env_int("INBOUND_RATE_LIMIT_PER_MINUTE", 30)

# Persistensi session user ke database (bertahan setelah restart).
SESSION_PERSIST_ENABLED: bool = _clean(os.getenv("SESSION_PERSIST_ENABLED"), "1") == "1"
STATUS_SYNC_INTERVAL: int = _env_int("STATUS_SYNC_INTERVAL", 300)
BACKUP_INTERVAL_HOURS: int = _env_int("BACKUP_INTERVAL_HOURS", 24)

# Batas jumlah backup yang disimpan agar disk tidak penuh.
BACKUP_KEEP: int = _env_int("BACKUP_KEEP", 14)
# Kirim file backup ke chat pribadi admin (ADMIN_IDS) setiap backup otomatis.
# 0 = hanya simpan di folder backups/.
BACKUP_SEND_TO_ADMIN: bool = _clean(os.getenv("BACKUP_SEND_TO_ADMIN"), "1") == "1"


# ------------------------------------------------------------- userbot owner
# Kredensial aplikasi Telegram untuk userbot, dibuat di https://my.telegram.org
# (API development tools). Kosong = fitur userbot nonaktif, bot tetap jalan.
USERBOT_API_ID: int = _env_int("USERBOT_API_ID", 0)
USERBOT_API_HASH: str = _clean(os.getenv("USERBOT_API_HASH"))
# 1 = PyroUbot ikut berjalan di dalam main.py (embedded). 0 = jangan jalankan
# PyroUbot dari main.py; jalankan proses terpisah ``python -m PyroUbot``.
USERBOT_EMBEDDED_ENABLED: bool = _clean(os.getenv("USERBOT_EMBEDDED_ENABLED"), "1") != "0"
# Hanya ID ini yang boleh membuka userbot. Kosong = admin pertama di ADMIN_IDS.
# Nilai ini bisa diganti saat bot berjalan dari menu Admin → Userbot → ID Owner.
USERBOT_OWNER_ID: int = _env_int(
    "USERBOT_OWNER_ID", ADMIN_IDS[0] if ADMIN_IDS else 0
)
# Nilai owner yang diatur dari menu bot (0 = pakai .env / admin pertama).
_OWNER_RUNTIME: int = 0


def owner_id() -> int:
    """ID owner yang berlaku sekarang: dari menu bot, lalu .env."""

    return int(_OWNER_RUNTIME or USERBOT_OWNER_ID or 0)


def set_owner_id(value: "int | None") -> None:
    """Ubah owner saat bot berjalan. 0 = kembali ke nilai .env."""

    global _OWNER_RUNTIME
    _OWNER_RUNTIME = int(value or 0)


def is_owner(telegram_id: "int | None") -> bool:
    """True jika ID adalah admin dan pemilik yang boleh memakai userbot."""

    if not is_admin(telegram_id):
        return False
    owner = owner_id()
    return not owner or int(telegram_id) == owner


def is_admin(telegram_id: "int | None") -> bool:
    """True jika telegram_id admin di .env atau owner yang diatur dari menu."""

    if not telegram_id:
        return False
    value = int(telegram_id)
    return value in ADMIN_IDS or (bool(owner_id()) and value == owner_id())


def ensure_directories() -> None:
    """Membuat folder data/logs/backups bila belum ada."""

    Path(DB_PATH).expanduser().parent.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    RECEIPT_DIR.mkdir(parents=True, exist_ok=True)
