"""Konfigurasi terpusat PENELSSMSTORE.

Semua nilai rahasia (token bot, API key provider) TIDAK disimpan di file ini,
melainkan dibaca dari file .env di root proyek.
"""

from __future__ import annotations

import os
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
# pengaturan bot (Panel Admin) lalu BOT_NAME.
STORE_NAME: str = _clean(os.getenv("STORE_NAME"))
ACCENT_COLOR: str = _clean(os.getenv("ACCENT_COLOR"), "#7C5CFC")
RECEIPT_FONT: str = _clean(os.getenv("RECEIPT_FONT"), "DejaVuSans.ttf")
# Watermark tipis di seluruh gambar struk. Kosongkan untuk mematikan.
RECEIPT_WATERMARK: str = _clean(os.getenv("RECEIPT_WATERMARK"), "@ownerakszyn")

# Channel arsip order. Bila diisi, dipakai sebagai cadangan ketika channel
# belum diatur dari Panel Admin → Pengaturan Channel Telegram.
CHANNEL_ID: str = _clean(os.getenv("CHANNEL_ID"))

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
# Gambar QR dinamis per pesanan (dibuat saat order menunggu bayar).
QR_IMAGE_DIR: Path = _resolve_path(os.getenv("QR_IMAGE_DIR"), "receipts/qris")

HTTP_TIMEOUT: float = _env_float("HTTP_TIMEOUT", 30.0)
DEFAULT_MARKUP_PERCENT: str = _clean(os.getenv("DEFAULT_MARKUP_PERCENT"), "20")
DEFAULT_MARKUP_FIXED: str = _clean(os.getenv("DEFAULT_MARKUP_FIXED"), "0")
# Banner menu utama: URL https, file_id Telegram, atau path file lokal.
# Kosong = otomatis memakai assets/banner.jpg bila file-nya ada.
MENU_BANNER: str = _clean(os.getenv("MENU_BANNER"))

# Layanan Nokos (nomor virtual) memakai API penyedia nomor virtual.
# API key bisa juga diisi dari Panel Admin; nilai di .env menjadi cadangan.
FIVESIM_API_KEY: str = _clean(os.getenv("FIVESIM_API_KEY"))
FIVESIM_BASE_URL: str = _clean(os.getenv("FIVESIM_BASE_URL"), "https://5sim.net/v1")

PAYMENT_TIMEOUT_MINUTES: int = _env_int("PAYMENT_TIMEOUT_MINUTES", 120)

# ----------------------------------------------------- transfer bank pribadi
# Rekening tujuan transfer. Nilai ini menjadi bawaan; admin bisa mengubahnya
# dari Panel Admin → Rekening Transfer tanpa restart bot.
BANK_NAME: str = _clean(os.getenv("BANK_NAME"), "BCA")
BANK_ACCOUNT_NUMBER: str = _clean(os.getenv("BANK_ACCOUNT_NUMBER"))
BANK_ACCOUNT_HOLDER: str = _clean(os.getenv("BANK_ACCOUNT_HOLDER"))
# Kode unik 3 digit ditambahkan ke total belanja (Rp30.000 -> Rp30.147).
UNIQUE_CODE_MIN: int = _env_int("UNIQUE_CODE_MIN", 100)
UNIQUE_CODE_MAX: int = _env_int("UNIQUE_CODE_MAX", 999)
# Masa berlaku nominal berkode sebelum order kedaluwarsa.
PAYMENT_EXPIRE_MINUTES: int = _env_int(
    "PAYMENT_EXPIRE_MINUTES", _env_int("QR_EXPIRE_MINUTES", 30)
)

# ---------------------------------------------------------- QRIS dinamis pribadi
# String mentah QRIS statis pribadi (bukan gambar). Hanya di server/.env atau
# panel admin; yang dikirim ke pembeli hanya gambar QR hasil olahan.
STATIC_QRIS_PAYMENT_STRING: str = _clean(os.getenv("STATIC_QRIS_PAYMENT_STRING"))
QR_EXPIRE_MINUTES: int = _env_int("QR_EXPIRE_MINUTES", 30)
QR_LOGO_PATH: str = _clean(os.getenv("QR_LOGO_PATH"), "assets/logo_small.png")
QR_PIXEL_BOX: int = _env_int("QR_PIXEL_BOX", 10)

# ------------------------------------------- QRIS otomatis (Open API BuatQris)
# Integrasi opsional: QR dinamis bernominal + status lunas otomatis dari
# webhook/pengecekan berkala. Kredensial tidak pernah ditulis di kode; isi di
# .env atau dari Panel Admin → QRIS Otomatis. Nilai kosong = fitur nonaktif.
BUATQRIS_ENABLED: str = _clean(os.getenv("BUATQRIS_ENABLED"), "0")
BUATQRIS_BASE_URL: str = _clean(os.getenv("BUATQRIS_BASE_URL"), "https://api.buatqris.site")
BUATQRIS_ACCOUNT_ID: str = _clean(os.getenv("BUATQRIS_ACCOUNT_ID"))
BUATQRIS_SECRET_TOKEN: str = _clean(os.getenv("BUATQRIS_SECRET_TOKEN"))
BUATQRIS_SIGNING_SECRET: str = _clean(os.getenv("BUATQRIS_SIGNING_SECRET"))
BUATQRIS_QRIS_METHOD: str = _clean(os.getenv("BUATQRIS_QRIS_METHOD"))
BUATQRIS_FEE_BY: str = _clean(os.getenv("BUATQRIS_FEE_BY"), "user")
# Interval pengecekan status transaksi pending (detik). Minimum 30.
BUATQRIS_SYNC_INTERVAL: int = _env_int("BUATQRIS_SYNC_INTERVAL", 60)

# Sumber data mutasi rekening: csv_import | webhook_aggregator | sms_forwarder.
MUTATION_PROVIDER: str = _clean(os.getenv("MUTATION_PROVIDER"), "csv_import").lower()
# Token wajib untuk endpoint webhook/SMS (samakan dengan aggregator/Tasker).
MUTATION_WEBHOOK_TOKEN: str = _clean(os.getenv("WEBHOOK_TOKEN"))
MUTATION_WEBHOOK_HOST: str = _clean(os.getenv("MUTATION_WEBHOOK_HOST"), "0.0.0.0")
MUTATION_WEBHOOK_PORT: int = _env_int("MUTATION_WEBHOOK_PORT", 8080)

# Mode webhook (opsional). Isi WEBHOOK_URL agar bot menerima update lewat HTTPS
# (produksi). Kosong = polling (bawaan, aman untuk Pterodactyl/Termux).
WEBHOOK_URL: str = _clean(os.getenv("WEBHOOK_URL"))
WEBHOOK_LISTEN: str = _clean(os.getenv("WEBHOOK_LISTEN"), "0.0.0.0")
WEBHOOK_PORT: int = _env_int("WEBHOOK_PORT", 8443)
WEBHOOK_PATH: str = _clean(os.getenv("WEBHOOK_PATH"), "webhook")
WEBHOOK_SECRET: str = _clean(os.getenv("WEBHOOK_SECRET"))

# Batas pesan masuk per pengguna per menit (anti-flood). 0 = nonaktif.
INBOUND_RATE_LIMIT_PER_MINUTE: int = _env_int("INBOUND_RATE_LIMIT_PER_MINUTE", 30)

# Persistensi session user ke database (bertahan setelah restart).
SESSION_PERSIST_ENABLED: bool = _clean(os.getenv("SESSION_PERSIST_ENABLED"), "1") == "1"
STATUS_SYNC_INTERVAL: int = _env_int("STATUS_SYNC_INTERVAL", 300)
BACKUP_INTERVAL_HOURS: int = _env_int("BACKUP_INTERVAL_HOURS", 24)

# Batas jumlah backup yang disimpan agar disk tidak penuh.
BACKUP_KEEP: int = _env_int("BACKUP_KEEP", 14)


def is_admin(telegram_id: "int | None") -> bool:
    """True jika telegram_id terdaftar sebagai admin di .env."""

    return bool(telegram_id) and int(telegram_id) in ADMIN_IDS


def ensure_directories() -> None:
    """Membuat folder data/logs/backups bila belum ada."""

    Path(DB_PATH).expanduser().parent.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    RECEIPT_DIR.mkdir(parents=True, exist_ok=True)
    QR_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
