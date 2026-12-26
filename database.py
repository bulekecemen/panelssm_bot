"""Lapisan database SQLite (aiosqlite).

Semua query ditulis eksplisit, memakai parameter terikat, dan penulisan
dilakukan di dalam transaksi agar data tidak korup saat bot restart.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any, AsyncIterator, Iterable

import aiosqlite

from config import (
    BACKUP_DIR,
    BACKUP_KEEP,
    BANK_ACCOUNT_HOLDER,
    BANK_ACCOUNT_NUMBER,
    BANK_NAME,
    DB_PATH,
    DEFAULT_MARKUP_FIXED,
    DEFAULT_MARKUP_PERCENT,
    DEFAULT_SKP_MARKUP_PERCENT,
    PAYMENT_EXPIRE_MINUTES,
    STATUS_SYNC_INTERVAL,
    UNIQUE_CODE_MAX,
    UNIQUE_CODE_MIN,
)
from utils import sqlsafe
from utils.helpers import now_utc, utc_iso

logger = logging.getLogger(__name__)

PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=NORMAL",
    "PRAGMA foreign_keys=ON",
    "PRAGMA busy_timeout=5000",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id        INTEGER NOT NULL UNIQUE,
    username           TEXT,
    full_name          TEXT,
    is_blocked         INTEGER NOT NULL DEFAULT 0,
    balance            INTEGER NOT NULL DEFAULT 0,
    lang               TEXT NOT NULL DEFAULT 'id',
    created_at         TEXT NOT NULL,
    last_seen          TEXT
);

-- Riwayat perubahan saldo. Hanya admin yang boleh menambah/mengurangi.
CREATE TABLE IF NOT EXISTS balance_logs (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id        INTEGER NOT NULL,
    amount             INTEGER NOT NULL,
    note               TEXT NOT NULL DEFAULT '',
    admin_id           INTEGER,
    created_at         TEXT NOT NULL
);

-- Permintaan deposit saldo manual. Saldo baru bertambah setelah admin
-- menyetujui (status approved) dan dicatat di balance_logs.
CREATE TABLE IF NOT EXISTS deposits (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    code               TEXT NOT NULL UNIQUE,
    telegram_id        INTEGER NOT NULL,
    amount             INTEGER NOT NULL,
    method             TEXT NOT NULL DEFAULT 'manual',
    status             TEXT NOT NULL DEFAULT 'pending',
    proof_file_id      TEXT,
    proof_type         TEXT NOT NULL DEFAULT 'none',
    note               TEXT NOT NULL DEFAULT '',
    admin_id           INTEGER,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    reviewed_at        TEXT
);

-- Tagihan deposit otomatis lewat gateway (ZANNPAY/SekaliPay/TOKOSHOPP).
-- Saldo tetap bertambah lewat services.deposits.approve, bukan dari tabel ini.
CREATE TABLE IF NOT EXISTS deposit_payments (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    deposit_id         INTEGER NOT NULL UNIQUE,
    provider           TEXT NOT NULL,
    reference          TEXT NOT NULL,
    external_id        TEXT NOT NULL DEFAULT '',
    amount             INTEGER NOT NULL,
    pay_amount         INTEGER NOT NULL DEFAULT 0,
    payment_link       TEXT NOT NULL DEFAULT '',
    qr_content         TEXT NOT NULL DEFAULT '',
    qr_url             TEXT NOT NULL DEFAULT '',
    checkout_url       TEXT NOT NULL DEFAULT '',
    status             TEXT NOT NULL DEFAULT 'pending',
    gateway_status     TEXT NOT NULL DEFAULT '',
    expires_at         TEXT,
    paid_at            TEXT,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

-- Session userbot owner. Satu baris saja (id=1); ``session_enc`` selalu
-- terenkripsi dan tidak pernah ditampilkan di chat.
CREATE TABLE IF NOT EXISTS userbot_session (
    id                 INTEGER PRIMARY KEY CHECK (id = 1),
    owner_id           INTEGER NOT NULL,
    phone              TEXT NOT NULL DEFAULT '',
    session_enc        TEXT NOT NULL DEFAULT '',
    status             TEXT NOT NULL DEFAULT 'inactive',
    device             TEXT NOT NULL DEFAULT '',
    last_error         TEXT NOT NULL DEFAULT '',
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

-- Pendaftar notifikasi stok (kini dipakai katalog SekaliPay).
CREATE TABLE IF NOT EXISTS stock_alerts (
    telegram_id        INTEGER NOT NULL,
    kind               TEXT NOT NULL DEFAULT 'skp',
    ref_id             INTEGER NOT NULL,
    created_at         TEXT NOT NULL,
    PRIMARY KEY (telegram_id, kind, ref_id)
);

CREATE TABLE IF NOT EXISTS favorites (
    telegram_id        INTEGER NOT NULL,
    service_id         INTEGER NOT NULL,
    created_at         TEXT NOT NULL,
    PRIMARY KEY (telegram_id, service_id),
    FOREIGN KEY (service_id) REFERENCES services(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS providers (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    name               TEXT NOT NULL,
    api_url            TEXT NOT NULL,
    api_key            TEXT NOT NULL,
    api_secret         TEXT,
    adapter            TEXT NOT NULL DEFAULT 'standard',
    extra_config       TEXT NOT NULL DEFAULT '{}',
    is_active          INTEGER NOT NULL DEFAULT 1,
    is_default         INTEGER NOT NULL DEFAULT 0,
    balance            TEXT,
    currency           TEXT DEFAULT 'IDR',
    last_checked       TEXT,
    created_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS categories (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_id        INTEGER NOT NULL,
    name               TEXT NOT NULL,
    markup_percent     TEXT,
    markup_fixed       TEXT,
    is_active          INTEGER NOT NULL DEFAULT 1,
    sort_order         INTEGER NOT NULL DEFAULT 0,
    created_at         TEXT NOT NULL,
    UNIQUE (provider_id, name),
    FOREIGN KEY (provider_id) REFERENCES providers(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS services (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    provider_id          INTEGER NOT NULL,
    category_id          INTEGER NOT NULL,
    provider_service_id  TEXT NOT NULL,
    name                 TEXT NOT NULL,
    type                 TEXT,
    description          TEXT,
    provider_rate        TEXT NOT NULL,
    min_order            INTEGER NOT NULL DEFAULT 1,
    max_order            INTEGER NOT NULL DEFAULT 1000000,
    avg_time             TEXT,
    markup_percent       TEXT,
    markup_fixed         TEXT,
    manual_price         TEXT,
    is_active            INTEGER NOT NULL DEFAULT 1,
    updated_at           TEXT NOT NULL,
    UNIQUE (provider_id, provider_service_id),
    FOREIGN KEY (provider_id) REFERENCES providers(id) ON DELETE CASCADE,
    FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS payment_methods (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    kind               TEXT NOT NULL DEFAULT 'bank',
    label              TEXT NOT NULL,
    details            TEXT NOT NULL,
    instructions       TEXT NOT NULL DEFAULT '',
    image_file_id      TEXT,
    is_active          INTEGER NOT NULL DEFAULT 1,
    sort_order         INTEGER NOT NULL DEFAULT 0,
    created_at         TEXT NOT NULL
);

-- Transaksi QRIS otomatis TOKOSHOPP. Satu pesanan hanya punya satu baris;
-- transaksi baru menimpa baris lama agar tidak ada dua QR aktif sekaligus.
CREATE TABLE IF NOT EXISTS tokoshopp_orders (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    order_kind     TEXT NOT NULL DEFAULT 'smm',
    order_id       INTEGER NOT NULL,
    transaction_id TEXT NOT NULL UNIQUE,
    gateway_order_id TEXT,
    base_amount    INTEGER NOT NULL DEFAULT 0,
    pay_amount     INTEGER NOT NULL DEFAULT 0,
    qr_image       TEXT,
    status         TEXT NOT NULL DEFAULT 'pending',
    gateway_status TEXT NOT NULL DEFAULT 'pending',
    method_id      INTEGER,
    method_label   TEXT NOT NULL DEFAULT '',
    expires_at     TEXT,
    paid_at        TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    UNIQUE (order_kind, order_id)
);

CREATE INDEX IF NOT EXISTS idx_tokoshopp_orders_status
    ON tokoshopp_orders(status);

-- Transaksi QRIS otomatis ZANNPAY. ``gateway_order_id`` adalah trx_id yang
-- dikirim ke ZANNPAY; ``transaction_id`` adalah trx_svr dari server ZANNPAY.
-- Satu pesanan hanya punya satu baris agar tidak ada dua QR aktif sekaligus.
CREATE TABLE IF NOT EXISTS zannpay_orders (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    order_kind     TEXT NOT NULL DEFAULT 'smm',
    order_id       INTEGER NOT NULL,
    transaction_id TEXT NOT NULL UNIQUE,
    gateway_order_id TEXT NOT NULL,
    base_amount    INTEGER NOT NULL DEFAULT 0,
    pay_amount     INTEGER NOT NULL DEFAULT 0,
    qr_content     TEXT,
    qr_url         TEXT,
    checkout_url   TEXT,
    payment_code   TEXT,
    payment_name   TEXT,
    status         TEXT NOT NULL DEFAULT 'pending',
    gateway_status TEXT NOT NULL DEFAULT 'pending',
    method_id      INTEGER,
    method_label   TEXT NOT NULL DEFAULT '',
    expires_at     TEXT,
    paid_at        TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    UNIQUE (order_kind, order_id)
);

CREATE INDEX IF NOT EXISTS idx_zannpay_orders_status
    ON zannpay_orders(status);
CREATE INDEX IF NOT EXISTS idx_zannpay_orders_gateway
    ON zannpay_orders(gateway_order_id);

-- Tagihan otomatis SekaliPay. ``gateway_ref`` adalah merchant_ref_id yang
-- dikirim bot; ``invoice`` adalah nomor tagihan dari SekaliPay. Satu pesanan
-- hanya punya satu baris agar tidak ada dua tagihan aktif sekaligus.
CREATE TABLE IF NOT EXISTS sekalipay_orders (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    order_kind     TEXT NOT NULL DEFAULT 'smm',
    order_id       INTEGER NOT NULL,
    gateway_ref    TEXT NOT NULL UNIQUE,
    invoice        TEXT,
    base_amount    INTEGER NOT NULL DEFAULT 0,
    total_amount   INTEGER NOT NULL DEFAULT 0,
    payment_link   TEXT,
    qr_url         TEXT,
    checkout_url   TEXT,
    payment_code   TEXT,
    payment_name   TEXT,
    status         TEXT NOT NULL DEFAULT 'pending',
    gateway_status TEXT NOT NULL DEFAULT 'pending',
    method_id      INTEGER,
    method_label   TEXT NOT NULL DEFAULT '',
    expires_at     TEXT,
    paid_at        TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    UNIQUE (order_kind, order_id)
);

CREATE INDEX IF NOT EXISTS idx_sekalipay_orders_status
    ON sekalipay_orders(status);
CREATE INDEX IF NOT EXISTS idx_sekalipay_orders_gateway
    ON sekalipay_orders(gateway_ref);

-- ------------------------------------------------------------------ SKP
-- Katalog SekaliPay Reseller (API /v1/item). Kategori, produk, dan varian
-- disimpan terpisah memakai ID asli API agar transaksi memakai ID yang benar.
CREATE TABLE IF NOT EXISTS skp_categories (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    api_id         TEXT NOT NULL UNIQUE,
    name           TEXT NOT NULL,
    slug           TEXT,
    button_label   TEXT,
    emoji          TEXT NOT NULL DEFAULT '📦',
    keywords       TEXT NOT NULL DEFAULT '',
    sort_order     INTEGER NOT NULL DEFAULT 0,
    group_key      TEXT NOT NULL DEFAULT '',
    is_active      INTEGER NOT NULL DEFAULT 1,
    markup_percent TEXT,
    markup_fixed   TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS skp_products (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    api_id         TEXT NOT NULL UNIQUE,
    category_key   TEXT NOT NULL DEFAULT '',
    name           TEXT NOT NULL,
    image          TEXT,
    is_active      INTEGER NOT NULL DEFAULT 1,
    updated_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_skp_products_category
    ON skp_products(category_key);

CREATE TABLE IF NOT EXISTS skp_variants (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    api_id          TEXT NOT NULL UNIQUE,
    product_id      INTEGER NOT NULL,
    name            TEXT NOT NULL,
    sku             TEXT,
    price           INTEGER NOT NULL DEFAULT 0,
    stock           INTEGER NOT NULL DEFAULT -1,
    status          TEXT NOT NULL DEFAULT 'active',
    order_process   TEXT NOT NULL DEFAULT '',
    h2h_provider    TEXT,
    required_fields TEXT NOT NULL DEFAULT '[]',
    provider_meta   TEXT NOT NULL DEFAULT '{}',
    validation      TEXT NOT NULL DEFAULT '{}',
    updated_at      TEXT NOT NULL,
    FOREIGN KEY (product_id) REFERENCES skp_products(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_skp_variants_product
    ON skp_variants(product_id);

-- Pesanan pembeli dari katalog SekaliPay. ``ref_id`` adalah ref_id reseller
-- yang dikirim ke POST /v1/trx dan tidak pernah diganti saat rekonsiliasi.
CREATE TABLE IF NOT EXISTS skp_orders (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice           TEXT NOT NULL UNIQUE,
    user_telegram_id  INTEGER NOT NULL,
    item_id           TEXT NOT NULL,
    variant_name      TEXT NOT NULL DEFAULT '',
    product_name      TEXT NOT NULL DEFAULT '',
    category_name     TEXT NOT NULL DEFAULT '',
    quantity          INTEGER NOT NULL DEFAULT 1,
    cost_price        INTEGER NOT NULL DEFAULT 0,
    sell_price        INTEGER NOT NULL DEFAULT 0,
    profit            INTEGER NOT NULL DEFAULT 0,
    target            TEXT NOT NULL DEFAULT '{}',
    note              TEXT NOT NULL DEFAULT '',
    order_process     TEXT NOT NULL DEFAULT '',
    required_fields   TEXT NOT NULL DEFAULT '[]',
    ref_id            TEXT NOT NULL UNIQUE,
    sekalipay_invoice TEXT,
    status            TEXT NOT NULL DEFAULT 'waiting_payment',
    trx_status        TEXT NOT NULL DEFAULT '',
    dispatch_status   TEXT NOT NULL DEFAULT '',
    result_text       TEXT NOT NULL DEFAULT '',
    seller_note       TEXT,
    admin_note        TEXT,
    created_at        TEXT NOT NULL,
    paid_at           TEXT,
    submitted_at      TEXT,
    updated_at        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_skp_orders_user
    ON skp_orders(user_telegram_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_skp_orders_status ON skp_orders(status);
CREATE INDEX IF NOT EXISTS idx_skp_orders_ref ON skp_orders(ref_id);

-- Event webhook reseller. ``fingerprint`` unik mencegah hasil dikirim dua kali.
CREATE TABLE IF NOT EXISTS skp_webhook_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint  TEXT NOT NULL UNIQUE,
    event        TEXT NOT NULL DEFAULT '',
    ref_id       TEXT,
    invoice      TEXT,
    processed    INTEGER NOT NULL DEFAULT 0,
    error        TEXT,
    payload      TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    processed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_skp_webhook_ref ON skp_webhook_events(ref_id);

-- Invoice top up saldo reseller SekaliPay (POST /v1/balance). ``ref_id`` unik
-- agar percobaan ulang tidak menggandakan tagihan. ``order_id`` diisi bila
-- top up dibuat untuk pesanan yang tertahan karena saldo kurang; setelah
-- kredit masuk, pesanan itu dikirim otomatis.
CREATE TABLE IF NOT EXISTS skp_topups (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    ref_id         TEXT NOT NULL UNIQUE,
    invoice        TEXT,
    code           TEXT NOT NULL,
    amount         INTEGER NOT NULL DEFAULT 0,
    price          INTEGER NOT NULL DEFAULT 0,
    fees           INTEGER NOT NULL DEFAULT 0,
    status         TEXT NOT NULL DEFAULT 'pending',
    payment_link   TEXT,
    qr_link        TEXT,
    expired_at     TEXT,
    order_id       INTEGER,
    created_by     INTEGER,
    credited_at    TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_skp_topups_status ON skp_topups(status);
CREATE INDEX IF NOT EXISTS idx_skp_topups_order ON skp_topups(order_id);

-- Tagihan QRIS otomatis untuk pesanan katalog SKP (SekaliPay merchant,
-- ZANNPAY, atau TOKOSHOPP). Satu pesanan hanya punya satu baris aktif.
CREATE TABLE IF NOT EXISTS skp_gateway_orders (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id       INTEGER NOT NULL UNIQUE,
    provider       TEXT NOT NULL,
    reference      TEXT NOT NULL,
    invoice        TEXT,
    external_id    TEXT,
    base_amount    INTEGER NOT NULL DEFAULT 0,
    pay_amount     INTEGER NOT NULL DEFAULT 0,
    payment_link   TEXT,
    qr_content     TEXT,
    qr_url         TEXT,
    checkout_url   TEXT,
    status         TEXT NOT NULL DEFAULT 'pending',
    gateway_status TEXT NOT NULL DEFAULT 'pending',
    method_id      INTEGER,
    method_label   TEXT NOT NULL DEFAULT '',
    expires_at     TEXT,
    paid_at        TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_skp_gateway_status
    ON skp_gateway_orders(status);
CREATE INDEX IF NOT EXISTS idx_skp_gateway_reference
    ON skp_gateway_orders(reference);
CREATE INDEX IF NOT EXISTS idx_skp_gateway_provider_ref
    ON skp_gateway_orders(provider, reference);

-- Log webhook pembayaran generik (gateway apa pun). ``fingerprint`` mencegah
-- event yang sama diproses dua kali. Isi payload disimpan tanpa secret.
CREATE TABLE IF NOT EXISTS pay_webhooks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    provider     TEXT NOT NULL DEFAULT '',
    event        TEXT NOT NULL DEFAULT '',
    fingerprint  TEXT NOT NULL UNIQUE,
    reference    TEXT,
    external_id  TEXT,
    status       TEXT,
    amount       INTEGER NOT NULL DEFAULT 0,
    signature_ok INTEGER NOT NULL DEFAULT 0,
    processed    INTEGER NOT NULL DEFAULT 0,
    error        TEXT,
    payload      TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    processed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_pay_webhooks_provider ON pay_webhooks(provider);
CREATE INDEX IF NOT EXISTS idx_pay_webhooks_reference ON pay_webhooks(reference);

CREATE TABLE IF NOT EXISTS orders (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice              TEXT NOT NULL UNIQUE,
    user_id              INTEGER NOT NULL,
    user_telegram_id     INTEGER NOT NULL,
    service_id           INTEGER NOT NULL,
    provider_id          INTEGER NOT NULL,
    provider_service_id  TEXT NOT NULL,
    service_name         TEXT NOT NULL,
    target               TEXT NOT NULL,
    quantity             INTEGER NOT NULL,
    provider_rate        TEXT NOT NULL,
    provider_cost        INTEGER NOT NULL DEFAULT 0,
    unit_price           TEXT NOT NULL,
    total_price          INTEGER NOT NULL,
    payment_status       TEXT NOT NULL,
    order_status         TEXT NOT NULL,
    provider_order_id    TEXT,
    provider_message     TEXT,
    admin_note           TEXT,
    created_at           TEXT NOT NULL,
    payment_deadline     TEXT,
    paid_at              TEXT,
    submitted_at         TEXT,
    payment_url          TEXT,
    payment_va           TEXT,
    payment_channel      TEXT,
    payment_ref          TEXT,
    unique_code          INTEGER,
    pay_amount           INTEGER,
    payment_method       TEXT NOT NULL DEFAULT 'transfer_bank',
    updated_at           TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (service_id) REFERENCES services(id)
);

CREATE TABLE IF NOT EXISTS payments (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id           INTEGER NOT NULL,
    method_id          INTEGER,
    method_label       TEXT,
    amount             INTEGER NOT NULL,
    amount_source      TEXT NOT NULL DEFAULT 'requested',
    proof_file_id      TEXT,
    proof_chat_id      INTEGER,
    proof_message_id   INTEGER,
    proof_type         TEXT,
    attempt            INTEGER NOT NULL DEFAULT 1,
    status             TEXT NOT NULL DEFAULT 'waiting',
    submitted_at       TEXT NOT NULL,
    reviewed_at        TEXT,
    reviewed_by        INTEGER,
    note               TEXT,
    FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE
);

-- Riwayat bukti pembayaran nokos. Satu baris per pengiriman sehingga admin
-- dapat membandingkan bukti pertama, kedua, dan seterusnya.
CREATE TABLE IF NOT EXISTS nokos_payments (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id           INTEGER NOT NULL,
    method_id          INTEGER,
    method_label       TEXT,
    amount             INTEGER NOT NULL,
    proof_file_id      TEXT,
    proof_chat_id      INTEGER,
    proof_message_id   INTEGER,
    proof_type         TEXT,
    attempt            INTEGER NOT NULL DEFAULT 1,
    status             TEXT NOT NULL DEFAULT 'waiting',
    submitted_at       TEXT NOT NULL,
    reviewed_at        TEXT,
    reviewed_by        INTEGER,
    note               TEXT,
    FOREIGN KEY (order_id) REFERENCES nokos_orders(id) ON DELETE CASCADE
);

-- Riwayat perubahan status pesanan (SMM & nokos) untuk audit menu admin.
CREATE TABLE IF NOT EXISTS order_status_history (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    order_kind         TEXT NOT NULL,
    order_id           INTEGER NOT NULL,
    invoice            TEXT,
    old_payment        TEXT,
    new_payment        TEXT,
    old_order          TEXT,
    new_order          TEXT,
    actor_id           INTEGER,
    note               TEXT,
    created_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS nokos_orders (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice            TEXT NOT NULL UNIQUE,
    user_id            INTEGER NOT NULL,
    user_telegram_id   INTEGER NOT NULL,
    country            TEXT NOT NULL,
    country_text       TEXT NOT NULL,
    operator           TEXT NOT NULL,
    product            TEXT NOT NULL,
    product_text       TEXT NOT NULL,
    provider_price     TEXT NOT NULL,
    provider_cost      INTEGER NOT NULL DEFAULT 0,
    total_price        INTEGER NOT NULL,
    payment_status     TEXT NOT NULL,
    order_status       TEXT NOT NULL,
    provider_order_id  TEXT,
    phone              TEXT,
    sms_code           TEXT,
    sms_text           TEXT,
    expires_at         TEXT,
    provider_message   TEXT,
    admin_note         TEXT,
    method_id          INTEGER,
    method_label       TEXT,
    proof_file_id      TEXT,
    proof_chat_id      INTEGER,
    proof_message_id   INTEGER,
    proof_type         TEXT,
    created_at         TEXT NOT NULL,
    payment_deadline   TEXT,
    paid_at            TEXT,
    submitted_at       TEXT,
    payment_url        TEXT,
    payment_va         TEXT,
    payment_channel    TEXT,
    payment_ref        TEXT,
    unique_code        INTEGER,
    pay_amount         INTEGER,
    payment_method     TEXT NOT NULL DEFAULT 'transfer_bank',
    updated_at         TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS settings (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);

-- Hak akses admin per bagian menu. Baris kosong berarti semua hak (bawaan
-- lama). Owner selalu punya semua hak.
CREATE TABLE IF NOT EXISTS admin_roles (
    telegram_id  INTEGER PRIMARY KEY,
    perms        TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

-- Struk pembelian (PNG) yang dibuat otomatis setelah pesanan selesai.
-- UNIQUE(order_kind, order_id) menjamin satu transaksi hanya punya satu struk,
-- dan kolom *_status menyimpan status pengiriman agar aman di-retry.
CREATE TABLE IF NOT EXISTS receipts (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_no           TEXT NOT NULL UNIQUE,
    order_kind           TEXT NOT NULL DEFAULT 'smm',
    order_id             INTEGER NOT NULL,
    invoice              TEXT NOT NULL,
    user_telegram_id     INTEGER NOT NULL,
    total                INTEGER NOT NULL DEFAULT 0,
    caption              TEXT,
    buyer_caption        TEXT,
    file_id              TEXT,
    buyer_status         TEXT NOT NULL DEFAULT 'pending',
    buyer_sent_at        TEXT,
    buyer_message_id     INTEGER,
    channel_status       TEXT NOT NULL DEFAULT 'pending',
    channel_chat_id      TEXT,
    channel_message_id   INTEGER,
    channel_sent_at      TEXT,
    attempts             INTEGER NOT NULL DEFAULT 0,
    last_error           TEXT,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL,
    UNIQUE (order_kind, order_id)
);

-- Riwayat percakapan yang disimpan bot (bukan riwayat Telegram).
-- Tabel ini terpisah dari pesanan/pembayaran sehingga bisa dibersihkan tanpa
-- menyentuh data transaksi.
CREATE TABLE IF NOT EXISTS chat_logs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id  INTEGER NOT NULL,
    direction    TEXT NOT NULL,
    kind         TEXT NOT NULL,
    content      TEXT,
    message_id   INTEGER,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id           INTEGER,
    action             TEXT NOT NULL,
    detail             TEXT,
    created_at         TEXT NOT NULL
);

-- Penjaga anti-duplikasi yang bertahan setelah bot restart.
-- ``update_id`` Telegram hanya diproses sekali; PRIMARY KEY membuat klaim
-- kedua untuk id yang sama gagal tanpa error.
CREATE TABLE IF NOT EXISTS processed_updates (
    update_id          INTEGER PRIMARY KEY,
    created_at         TEXT NOT NULL
);

-- Kunci idempoten umum (mis. id notifikasi/webhook) untuk proses lain.
CREATE TABLE IF NOT EXISTS processed_events (
    key                TEXT PRIMARY KEY,
    created_at         TEXT NOT NULL
);

-- Sesi pengguna yang dipersist (state, draft, dsb.) agar tidak hilang
-- saat bot restart. Disimpan sebagai JSON.
CREATE TABLE IF NOT EXISTS user_sessions (
    telegram_id        INTEGER PRIMARY KEY,
    data               TEXT NOT NULL DEFAULT '{}',
    updated_at         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_orders_user        ON orders(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_orders_payment     ON orders(payment_status);
CREATE INDEX IF NOT EXISTS idx_orders_status      ON orders(order_status);
CREATE INDEX IF NOT EXISTS idx_orders_created     ON orders(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_services_category  ON services(category_id, is_active);
CREATE INDEX IF NOT EXISTS idx_services_active    ON services(is_active);
CREATE INDEX IF NOT EXISTS idx_payments_order     ON payments(order_id);
CREATE INDEX IF NOT EXISTS idx_nokos_payments_order ON nokos_payments(order_id);
CREATE INDEX IF NOT EXISTS idx_status_history_order ON order_status_history(order_kind, order_id);
CREATE INDEX IF NOT EXISTS idx_users_telegram     ON users(telegram_id);
CREATE INDEX IF NOT EXISTS idx_nokos_user         ON nokos_orders(user_telegram_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_nokos_payment      ON nokos_orders(payment_status);
CREATE INDEX IF NOT EXISTS idx_nokos_status       ON nokos_orders(order_status);
CREATE INDEX IF NOT EXISTS idx_receipts_order     ON receipts(order_kind, order_id);
CREATE INDEX IF NOT EXISTS idx_receipts_pending   ON receipts(buyer_status, channel_status);
CREATE INDEX IF NOT EXISTS idx_chat_logs_user     ON chat_logs(telegram_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_chat_logs_created  ON chat_logs(created_at);
CREATE INDEX IF NOT EXISTS idx_balance_logs_user  ON balance_logs(telegram_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_deposits_user     ON deposits(telegram_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_deposits_status   ON deposits(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_deposit_pay_ref   ON deposit_payments(provider, reference);
CREATE INDEX IF NOT EXISTS idx_deposit_pay_state ON deposit_payments(status);
CREATE INDEX IF NOT EXISTS idx_stock_alerts_ref   ON stock_alerts(kind, ref_id);
"""

DEFAULT_SETTINGS = {
    "bot_name": "PENELSSMSTORE",
    "store_info": (
        "PENELSSMSTORE adalah layanan SMM profesional untuk kebutuhan "
        "social media marketing: followers, likes, views, komentar, dan lainnya."
    ),
    "contact_admin": "@admin_penelssmstore",
    # Kontak tambahan (WhatsApp, Instagram, dll): satu baris ``Label|URL``.
    "contact_links": "",
    "guide_text": (
        "PANDUAN PEMBELIAN\n"
        "1. Pilih menu Beli Layanan / Kategori Layanan.\n"
        "2. Pilih layanan, lalu baca detail harga, minimal & maksimal order.\n"
        "3. Masukkan link/username target dan jumlah pesanan.\n"
        "4. Periksa ringkasan, lalu tekan Konfirmasi Pesanan.\n"
        "5. Bayar sesuai invoice melalui metode pembayaran yang tersedia.\n"
        "6. Kirim FOTO bukti transfer ke chat bot ini.\n"
        "7. Admin akan memverifikasi pembayaran, lalu pesanan diproses otomatis.\n"
        "8. Pantau status melalui menu Cek Pesanan / Riwayat Transaksi.\n\n"
        "Catatan: pesanan tidak akan diproses sebelum pembayaran diverifikasi admin."
    ),
    "menu_tagline": "⭐ Trusted & High Quality Product",
    "menu_banner": "",
    # URL https halaman Mini App (tombol WebApp di menu utama). Kosong = mati.
    "mini_app_url": "",
    # Deposit saldo manual oleh pengguna. Saldo hanya masuk setelah admin
    # menyetujui bukti pembayaran. Nominal dalam rupiah.
    "deposit_manual_enabled": "0",
    # Deposit otomatis lewat gateway yang sudah siap (QRIS/VA). Hanya tampil
    # bila kredensial gateway benar-benar sudah diisi admin.
    "deposit_auto_enabled": "0",
    "deposit_min": "10000",
    "deposit_max": "10000000",
    # Deposit terbuka tanpa bukti otomatis kedaluwarsa setelah N menit.
    # 0 = tanpa batas waktu.
    "deposit_expire_minutes": "60",
    # Jumlah deposit terbuka yang boleh dimiliki satu pengguna (1 - 10).
    "deposit_max_open": "2",
    "deposit_instructions": "",
    # Notifikasi pesanan ke chat userbot owner. "0" = mati (mute).
    "userbot_notify": "1",
    "nokos_enabled": "1",
    "nokos_api_key": "",
    "nokos_kurs": "16000",
    "nokos_markup_percent": "35",
    "markup_percent": DEFAULT_MARKUP_PERCENT,
    "markup_fixed": DEFAULT_MARKUP_FIXED,
    # Markup katalog SekaliPay Reseller (harga modal -> harga jual).
    # Bawaan 0 agar harga jual sama dengan harga API reseller.
    "skp_markup_percent": DEFAULT_SKP_MARKUP_PERCENT,
    "skp_markup_fixed": DEFAULT_MARKUP_FIXED,
    "status_sync_interval": STATUS_SYNC_INTERVAL,
    # Pesan sementara (konfirmasi/instruksi) dihapus otomatis setelah N detik.
    # 0 = jangan dihapus otomatis.
    "notice_autodelete_seconds": "45",
    # Animasi bot (GIF, animated sticker, confetti). Kosong = tidak dikirim.
    # Diisi admin dari Menu Admin → Pengaturan Bot → 🎬 Animasi.
    "animations_enabled": "1",
    "animations_cooldown_seconds": "10",
    "anim_welcome_gif": "",
    "anim_welcome_sticker": "",
    "anim_loading_gif": "",
    "anim_loading_sticker": "",
    "anim_catalog_gif": "",
    "anim_catalog_sticker": "",
    "anim_processing_gif": "",
    "anim_processing_sticker": "",
    "anim_verifying_gif": "",
    "anim_verifying_sticker": "",
    "anim_success_gif": "",
    "anim_success_sticker": "",
    "anim_failed_gif": "",
    "anim_failed_sticker": "",
    "anim_celebration_gif": "",
    "anim_celebration_sticker": "",
    # Rekening tujuan transfer & aturan kode unik (dapat diubah dari panel).
    "bank_name": BANK_NAME,
    "bank_account_number": BANK_ACCOUNT_NUMBER,
    "bank_account_holder": BANK_ACCOUNT_HOLDER,
    "payment_expire_minutes": PAYMENT_EXPIRE_MINUTES,
    "unique_code_min": UNIQUE_CODE_MIN,
    "unique_code_max": UNIQUE_CODE_MAX,
    # Channel Telegram untuk struk & notifikasi toko (diatur dari menu admin).
    "channel_id": "",
    "channel_receipts_enabled": "1",
    "channel_orders_enabled": "1",
    "channel_payments_enabled": "1",
    "channel_caption": (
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
    ),
    # Syarat bergabung ke Channel Store & Channel Testimoni sebelum membeli.
    # ID dipakai untuk memeriksa keanggotaan, URL untuk tombol bergabung.
    "force_join_enabled": "0",
    "store_channel_id": "",
    "store_channel_url": "",
    "testimoni_channel_id": "",
    "testimoni_channel_url": "",
}


class Database:
    """Wrapper aiosqlite dengan satu koneksi & lock untuk transaksi tulis."""

    def __init__(self, path: str = DB_PATH) -> None:
        self.path = str(Path(path).expanduser())
        self._conn: "aiosqlite.Connection | None" = None
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ koneksi
    async def connect(self) -> None:
        if self._conn is not None:
            return
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        for pragma in PRAGMAS:
            await self._conn.execute(pragma)
        await self._conn.executescript(SCHEMA)
        await self._conn.commit()
        await self._migrate()
        await self._seed_settings()
        logger.info("Database siap: %s", self.path)

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database belum dikoneksikan.")
        return self._conn

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None
            logger.info("Koneksi database ditutup.")

    async def _migrate(self) -> None:
        """Tambahkan kolom baru pada database lama tanpa kehilangan data."""

        cursor = await self.conn.execute("PRAGMA table_info(providers)")
        columns = {row["name"] for row in await cursor.fetchall()}
        await cursor.close()
        if "api_secret" not in columns:
            await self.conn.execute("ALTER TABLE providers ADD COLUMN api_secret TEXT")
            await self.conn.commit()
            logger.info("Migrasi database: kolom providers.api_secret ditambahkan.")

        # Saldo pengguna dan bahasa antarmuka pilihan pengguna.
        cursor = await self.conn.execute("PRAGMA table_info(users)")
        columns = {row["name"] for row in await cursor.fetchall()}
        await cursor.close()
        for name, definition in (
            ("balance", "INTEGER NOT NULL DEFAULT 0"),
            ("lang", "TEXT NOT NULL DEFAULT 'id'"),
        ):
            if name not in columns:
                await self.conn.execute(
                    f"ALTER TABLE users ADD COLUMN {name} {definition}"
                )
                await self.conn.commit()
                logger.info(
                    "Migrasi database: kolom users.%s ditambahkan.", name
                )

        # Jenis dan kunci idempotensi mutasi saldo (adjust/deposit/refund).
        cursor = await self.conn.execute("PRAGMA table_info(balance_logs)")
        log_columns = {row["name"] for row in await cursor.fetchall()}
        await cursor.close()
        for name, definition in (
            ("ref", "TEXT"),
            ("kind", "TEXT NOT NULL DEFAULT 'adjust'"),
        ):
            if name not in log_columns:
                await self.conn.execute(
                    f"ALTER TABLE balance_logs ADD COLUMN {name} {definition}"
                )
                await self.conn.commit()
                logger.info(
                    "Migrasi database: kolom balance_logs.%s ditambahkan.", name
                )
        try:
            await self.conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_balance_logs_ref "
                "ON balance_logs(ref) WHERE ref IS NOT NULL"
            )
            await self.conn.commit()
        except Exception:  # noqa: BLE001 - indeks lama boleh gagal
            logger.info("Indeks unik balance_logs.ref tidak dapat dibuat.")

        # Kelompok katalog tetap (7 kategori tampilan) untuk SKP.
        cursor = await self.conn.execute("PRAGMA table_info(skp_categories)")
        columns = {row["name"] for row in await cursor.fetchall()}
        await cursor.close()
        if "group_key" not in columns:
            await self.conn.execute(
                "ALTER TABLE skp_categories ADD COLUMN group_key TEXT NOT NULL DEFAULT ''"
            )
            await self.conn.commit()
            logger.info(
                "Migrasi database: kolom skp_categories.group_key ditambahkan."
            )

        # Kunci idempotensi pembayaran online per pesanan.
        for table in ("orders", "nokos_orders"):
            table = sqlsafe.ident(table, ("orders", "nokos_orders"))
            cursor = await self.conn.execute(f"PRAGMA table_info({table})")
            columns = {row["name"] for row in await cursor.fetchall()}
            await cursor.close()
            if "idempotency_key" not in columns:
                await self.conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN idempotency_key TEXT"
                )
                await self.conn.commit()
                logger.info(
                    "Migrasi database: kolom %s.idempotency_key ditambahkan.", table
                )

        # Kunci idempotensi pada tabel payments (pembayaran online/manual).
        cursor = await self.conn.execute("PRAGMA table_info(payments)")
        columns = {row["name"] for row in await cursor.fetchall()}
        await cursor.close()
        if "idempotency_key" not in columns:
            await self.conn.execute(
                "ALTER TABLE payments ADD COLUMN idempotency_key TEXT"
            )
            await self.conn.commit()
            logger.info("Migrasi database: kolom payments.idempotency_key ditambahkan.")

        # Kolom pembayaran transfer bank (kode unik) untuk pesanan SMM & nokos.
        for table in ("orders", "nokos_orders"):
            table = sqlsafe.ident(table, ("orders", "nokos_orders"))
            cursor = await self.conn.execute(f"PRAGMA table_info({table})")
            columns = {row["name"] for row in await cursor.fetchall()}
            await cursor.close()
            additions = (
                ("unique_code", "INTEGER"),
                ("pay_amount", "INTEGER"),
                ("payment_method", "TEXT NOT NULL DEFAULT 'transfer_bank'"),
            )
            for column, kind in additions:
                column = sqlsafe.ident(column, {name for name, _ in additions})
                kind = sqlsafe.ident(kind.split()[0], {"INTEGER", "TEXT", "REAL"}) + kind[len(kind.split()[0]):]
                if column in columns:
                    continue
                await self.conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN {column} {kind}"
                )
                await self.conn.commit()
                logger.info(
                    "Migrasi database: kolom %s.%s ditambahkan.", table, column
                )
            # Sisa kolom pembayaran online lama tidak dipakai lagi. Drop bisa
            # gagal pada SQLite lama; dalam hal itu kolom dibiarkan kosong.
            for legacy in (
                "payment_url",
                "payment_va",
                "payment_channel",
                "payment_expires_at",
                "doku_checked_at",
            ):
                if legacy not in columns:
                    continue
                try:
                    await self.conn.execute(
                        f"ALTER TABLE {table} DROP COLUMN {legacy}"
                    )
                    await self.conn.commit()
                    logger.info(
                        "Migrasi database: kolom lama %s.%s dihapus.", table, legacy
                    )
                except Exception:  # noqa: BLE001 - SQLite lama
                    logger.info(
                        "Kolom lama %s.%s dibiarkan (SQLite tidak mendukung DROP).",
                        table,
                        legacy,
                    )

        # Identitas pengirim bukti pembayaran (chat_id Telegram pengirim).
        cursor = await self.conn.execute("PRAGMA table_info(payments)")
        columns = {row["name"] for row in await cursor.fetchall()}
        await cursor.close()
        if "sender_id" not in columns:
            await self.conn.execute("ALTER TABLE payments ADD COLUMN sender_id INTEGER")
            await self.conn.commit()
            logger.info("Migrasi database: kolom payments.sender_id ditambahkan.")

        # Sumber nominal bukti: 'requested' (dari tagihan) atau 'received'
        # (dicatat admin dari mutasi rekening) untuk pemeriksaan pra-verifikasi.
        cursor = await self.conn.execute("PRAGMA table_info(payments)")
        columns = {row["name"] for row in await cursor.fetchall()}
        await cursor.close()
        if "amount_source" not in columns:
            await self.conn.execute(
                "ALTER TABLE payments ADD COLUMN amount_source TEXT NOT NULL "
                "DEFAULT 'requested'"
            )
            await self.conn.commit()
            logger.info("Migrasi database: kolom payments.amount_source ditambahkan.")

        # Nomor pengiriman bukti (1, 2, 3, ...) untuk riwayat kirim ulang.
        for table in ("payments", "nokos_payments"):
            table = sqlsafe.ident(table, ("payments", "nokos_payments"))
            cursor = await self.conn.execute(f"PRAGMA table_info({table})")
            columns = {row["name"] for row in await cursor.fetchall()}
            await cursor.close()
            if "attempt" not in columns:
                await self.conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN attempt INTEGER NOT NULL DEFAULT 1"
                )
                await self.conn.commit()
                logger.info("Migrasi database: kolom %s.attempt ditambahkan.", table)

        # Instruksi pembayaran per metode (ditampilkan ke pembeli).
        cursor = await self.conn.execute("PRAGMA table_info(payment_methods)")
        columns = {row["name"] for row in await cursor.fetchall()}
        await cursor.close()
        if "instructions" not in columns:
            await self.conn.execute(
                "ALTER TABLE payment_methods ADD COLUMN instructions TEXT NOT NULL DEFAULT ''"
            )
            await self.conn.commit()
            logger.info(
                "Migrasi database: kolom payment_methods.instructions ditambahkan."
            )

        # ID pesan bot pada riwayat chat, agar pesan yang masih dalam batas
        # waktu Telegram bisa dihapus saat admin membersihkan riwayat.
        cursor = await self.conn.execute("PRAGMA table_info(chat_logs)")
        columns = {row["name"] for row in await cursor.fetchall()}
        await cursor.close()
        if "message_id" not in columns:
            await self.conn.execute(
                "ALTER TABLE chat_logs ADD COLUMN message_id INTEGER"
            )
            await self.conn.commit()
            logger.info("Migrasi database: kolom chat_logs.message_id ditambahkan.")

        # Kolom kanal pembayaran (QRIS/VA/e-wallet) pada transaksi ZANNPAY.
        cursor = await self.conn.execute("PRAGMA table_info(zannpay_orders)")
        columns = {row["name"] for row in await cursor.fetchall()}
        await cursor.close()
        for column in ("payment_code", "payment_name"):
            if column not in columns:
                await self.conn.execute(
                    f"ALTER TABLE zannpay_orders ADD COLUMN {column} TEXT"
                )
                await self.conn.commit()
                logger.info(
                    "Migrasi database: kolom zannpay_orders.%s ditambahkan.", column
                )

        # SN/ nomor referensi dari webhook prabayar & pascabayar.
        for table in ("orders", "nokos_orders"):
            table = sqlsafe.ident(table, ("orders", "nokos_orders"))
            cursor = await self.conn.execute(f"PRAGMA table_info({table})")
            columns = {row["name"] for row in await cursor.fetchall()}
            await cursor.close()
            if "provider_sn" not in columns:
                await self.conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN provider_sn TEXT"
                )
                await self.conn.commit()
                logger.info(
                    "Migrasi database: kolom %s.provider_sn ditambahkan.", table
                )

        # Sisa pengaturan pembayaran online lama dibersihkan total, termasuk
        # API key PayKita lama yang tidak dipakai lagi.
        cursor = await self.conn.execute(
            "DELETE FROM settings WHERE key LIKE 'doku_%' "
            "OR key LIKE 'paykita_%' OR key LIKE 'digikita_%'"
        )
        deleted = cursor.rowcount
        await cursor.close()
        await self.conn.commit()
        if deleted:
            logger.info("Migrasi database: %s setting pembayaran lama dihapus.", deleted)

        # Order lama tanpa kode unik tidak bisa diverifikasi otomatis; tandai
        # manual review (nomor invoice tidak diubah).
        for table in ("orders", "nokos_orders"):
            changed = await self.conn.execute(
                f"UPDATE {table} SET payment_status = 'manual_review', "
                "order_status = 'manual_review', updated_at = ? "
                "WHERE payment_status IN ('pending_payment', 'awaiting_verification') "
                "AND pay_amount IS NULL",
                (utc_iso(),),
            )
            await self.conn.commit()
            if changed.rowcount:
                logger.info(
                    "Migrasi database: %s order lama tanpa kode unik ditandai "
                    "manual_review.",
                    changed.rowcount,
                )

        # Harga katalog SekaliPay harus sama dengan harga API reseller. Versi
        # lama mewarisi markup katalog umum (20%), sehingga semua harga tampil
        # lebih tinggi dari dokumentasi API. Reset sekali bila masih bawaan.
        cursor = await self.conn.execute(
            "SELECT value FROM settings WHERE key = 'skp_price_sync_v1'"
        )
        marker = await cursor.fetchone()
        await cursor.close()
        if marker is None:
            reset = await self.conn.execute(
                "UPDATE settings SET value = '0' WHERE key = 'skp_markup_percent' "
                "AND TRIM(value) IN ('20', '20.0', '20,0')"
            )
            await self.conn.execute(
                "INSERT INTO settings(key, value) VALUES('skp_price_sync_v1', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (utc_iso(),),
            )
            await self.conn.commit()
            if reset.rowcount:
                logger.info(
                    "Migrasi database: markup SKP lama 20%% direset ke 0%% "
                    "agar harga sama dengan API reseller."
                )

    async def _seed_settings(self) -> None:
        now = utc_iso()
        async with self._lock:
            for key, value in DEFAULT_SETTINGS.items():
                stored = str(value)
                await self.conn.execute(
                    "INSERT INTO settings(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO NOTHING",
                    (key, stored),
                )
            await self.conn.execute(
                "INSERT INTO audit_log(actor_id, action, detail, created_at) "
                "VALUES(?, ?, ?, ?)",
                (None, "database_ready", f"schema {now}", now),
            )
            await self.conn.commit()

    # ------------------------------------------------------------------- query
    async def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        async with self._lock:
            cursor = await self.conn.execute(sql, tuple(params))
            await self.conn.commit()
            return cursor.rowcount

    async def fetchone(self, sql: str, params: Iterable[Any] = ()) -> "dict[str, Any] | None":
        async with self._lock:
            cursor = await self.conn.execute(sql, tuple(params))
            row = await cursor.fetchone()
            await cursor.close()
        return dict(row) if row is not None else None

    async def fetchall(self, sql: str, params: Iterable[Any] = ()) -> "list[dict[str, Any]]":
        async with self._lock:
            cursor = await self.conn.execute(sql, tuple(params))
            rows = await cursor.fetchall()
            await cursor.close()
        return [dict(row) for row in rows]

    async def scalar(self, sql: str, params: Iterable[Any] = (), default: Any = 0) -> Any:
        async with self._lock:
            cursor = await self.conn.execute(sql, tuple(params))
            row = await cursor.fetchone()
            await cursor.close()
        if row is None:
            return default
        value = row[0]
        return default if value is None else value

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        """Transaksi tulis eksklusif.

        Di dalam blok ini gunakan `conn` langsung (jangan panggil `execute` /
        `fetchone` milik Database agar tidak deadlock).
        """

        async with self._lock:
            conn = self.conn
            await conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except Exception:
                await conn.rollback()
                raise
            else:
                await conn.commit()

    # ---------------------------------------------------------------- settings
    async def get_settings(self) -> "dict[str, str]":
        rows = await self.fetchall("SELECT key, value FROM settings")
        settings = dict(DEFAULT_SETTINGS)
        settings.update({row["key"]: row["value"] for row in rows})
        return settings

    async def get_setting(self, key: str, default: "str | None" = None) -> "str | None":
        value = await self.scalar(
            "SELECT value FROM settings WHERE key = ?", (key,), default=None
        )
        if value is None:
            return DEFAULT_SETTINGS.get(key, default)
        return str(value)

    async def set_setting(self, key: str, value: str) -> None:
        await self.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )

    async def int_setting(self, key: str, default: int) -> int:
        raw = await self.get_setting(key)
        try:
            return int(str(raw).strip())
        except (TypeError, ValueError):
            return default

    # ------------------------------------------------------------------ audit
    async def audit(self, actor_id: "int | None", action: str, detail: str = "") -> None:
        try:
            await self.execute(
                "INSERT INTO audit_log(actor_id, action, detail, created_at) "
                "VALUES(?, ?, ?, ?)",
                (actor_id, action, detail[:1000], utc_iso()),
            )
        except Exception:  # noqa: BLE001 - audit tidak boleh menghentikan bot
            logger.exception("Gagal menulis audit log: %s", action)

    # ------------------------------------------------------- anti-duplikasi
    async def toggle_favorite(self, telegram_id: int, service_id: int) -> bool:
        """Simpan/hapus layanan favorit. True bila sekarang tersimpan."""

        async with self._lock:
            cursor = await self.conn.execute(
                "DELETE FROM favorites WHERE telegram_id = ? AND service_id = ?",
                (int(telegram_id), int(service_id)),
            )
            if cursor.rowcount:
                await self.conn.commit()
                return False
            await self.conn.execute(
                "INSERT INTO favorites(telegram_id, service_id, created_at) "
                "VALUES(?, ?, ?)",
                (int(telegram_id), int(service_id), utc_iso()),
            )
            await self.conn.commit()
            return True

    async def is_favorite(self, telegram_id: int, service_id: int) -> bool:
        count = await self.scalar(
            "SELECT COUNT(*) FROM favorites WHERE telegram_id = ? "
            "AND service_id = ?",
            (int(telegram_id), int(service_id)),
            default=0,
        )
        return int(count or 0) > 0

    async def favorite_ids(self, telegram_id: int) -> "list[int]":
        rows = await self.fetchall(
            "SELECT service_id FROM favorites WHERE telegram_id = ? "
            "ORDER BY created_at DESC, service_id DESC",
            (int(telegram_id),),
        )
        return [int(row["service_id"]) for row in rows]

    async def claim_update(self, update_id: int) -> bool:
        """Klaim satu ``update_id`` Telegram.

        True bila update baru (berhak diproses), False bila sudah pernah
        diproses sebelum bot restart. Aman dipanggil bersamaan karena
        PRIMARY KEY pada tabel yang sama.
        """

        async with self._lock:
            cursor = await self.conn.execute(
                "INSERT OR IGNORE INTO processed_updates(update_id, created_at) "
                "VALUES(?, ?)",
                (int(update_id), utc_iso()),
            )
            await self.conn.commit()
            return cursor.rowcount == 1

    async def claim_event(self, key: str) -> bool:
        """Klaim kunci idempoten (mis. ``doku:<invoice>:paid``)."""

        async with self._lock:
            cursor = await self.conn.execute(
                "INSERT OR IGNORE INTO processed_events(key, created_at) "
                "VALUES(?, ?)",
                (str(key)[:200], utc_iso()),
            )
            await self.conn.commit()
            return cursor.rowcount == 1

    async def release_event(self, key: str) -> None:
        """Lepas kunci idempoten agar pengiriman yang gagal bisa dicoba ulang.

        Dipakai ``services.channel``: klaim dibuat sebelum mengirim agar tidak
        ada notifikasi ganda, tetapi bila Telegram menolak, klaim dihapus
        supaya percobaan berikutnya tidak dianggap "sudah terkirim".
        """

        try:
            await self.execute(
                "DELETE FROM processed_events WHERE key = ?", (str(key)[:200],)
            )
        except Exception:  # noqa: BLE001 - pelepasan klaim bukan hal kritis
            logger.debug("Gagal melepas kunci event %s.", key, exc_info=True)

    async def prune_updates(self, days: int = 7) -> int:
        """Hapus catatan update lama agar tabel tidak tumbuh terus."""

        cutoff = utc_iso(now_utc() - timedelta(days=max(1, int(days))))
        async with self._lock:
            cursor = await self.conn.execute(
                "DELETE FROM processed_updates WHERE created_at < ?", (cutoff,)
            )
            await self.conn.commit()
            removed = cursor.rowcount
            cursor = await self.conn.execute(
                "DELETE FROM processed_events WHERE created_at < ?", (cutoff,)
            )
            await self.conn.commit()
            return int(removed or 0) + int(cursor.rowcount or 0)

    # ------------------------------------------------------------------ backup
    async def backup(self, backup_dir: Path = BACKUP_DIR, keep: int = BACKUP_KEEP) -> Path:
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = now_utc().astimezone().strftime("%Y%m%d-%H%M%S")
        destination = backup_dir / f"penelssmstore-{stamp}.db"
        async with self._lock:
            target = await aiosqlite.connect(str(destination))
            try:
                await self.conn.backup(target)
            finally:
                await target.close()
        self._rotate_backups(backup_dir, keep)
        logger.info("Backup database dibuat: %s", destination)
        return destination

    @staticmethod
    def _rotate_backups(backup_dir: Path, keep: int) -> None:
        if keep <= 0:
            return
        files = sorted(backup_dir.glob("penelssmstore-*.db"), key=lambda p: p.stat().st_mtime)
        for old in files[:-keep]:
            try:
                old.unlink()
            except OSError:
                logger.warning("Gagal menghapus backup lama: %s", old)


async def open_database(path: str = DB_PATH) -> Database:
    db = Database(path)
    await db.connect()
    return db
