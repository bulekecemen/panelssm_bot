"""Teks antarmuka bot dalam beberapa bahasa.

Bahasa yang tersedia: Indonesia (id), English (en), Melayu (ms), dan 中文 (zh).
Bahasa disimpan per pengguna di kolom ``users.lang``.

Yang diterjemahkan: label tombol menu utama dan layar-layar baru (bahasa,
saldo, notifikasi stok). Nama layanan, katalog, dan teks dari admin tetap
memakai bahasa aslinya.
"""

from __future__ import annotations

DEFAULT_LANG = "id"

# Kode bahasa -> label tombol pemilih bahasa.
LANGS: "dict[str, str]" = {
    "id": "🇮🇩 Indonesia",
    "en": "🇬🇧 English",
    "ms": "🇲🇾 Melayu",
    "zh": "🇨🇳 中文",
}

STRINGS: "dict[str, dict[str, str]]" = {
    # ---------------------------------------------------------- menu utama
    "buy": {
        "id": "🛒 Menu Layanan",
        "en": "🛒 Services",
        "ms": "🛒 Menu Perkhidmatan",
        "zh": "🛒 服务菜单",
    },
    "check": {
        "id": "🔎 Cek Pesanan",
        "en": "🔎 Track Order",
        "ms": "🔎 Semak Pesanan",
        "zh": "🔎 查询订单",
    },
    "catalog": {
        "id": "🛍️ Katalog Produk",
        "en": "🛍️ Product Catalog",
        "ms": "🛍️ Katalog Produk",
        "zh": "🛍️ 产品目录",
    },
    "nokos": {
        "id": "📱 Nokos",
        "en": "📱 Virtual Number",
        "ms": "📱 Nombor Maya",
        "zh": "📱 虚拟号码",
    },
    "fav": {
        "id": "⭐ Favorit",
        "en": "⭐ Favorites",
        "ms": "⭐ Kegemaran",
        "zh": "⭐ 收藏",
    },
    "hist": {
        "id": "🧾 Riwayat",
        "en": "🧾 History",
        "ms": "🧾 Sejarah",
        "zh": "🧾 历史",
    },
    "guide": {
        "id": "Panduan",
        "en": "Guide",
        "ms": "Panduan",
        "zh": "指南",
    },
    "info": {
        "id": "ℹ️ Info Bot",
        "en": "ℹ️ Bot Info",
        "ms": "ℹ️ Info Bot",
        "zh": "ℹ️ 机器人信息",
    },
    "contact": {
        "id": "📞 Hubungi Admin",
        "en": "📞 Contact Admin",
        "ms": "📞 Hubungi Admin",
        "zh": "📞 联系管理员",
    },
    "delchat": {
        "id": "🧹 Hapus Riwayat Chat",
        "en": "🧹 Clear Chat History",
        "ms": "🧹 Padam Sejarah Sembang",
        "zh": "🧹 清除聊天记录",
    },
    "admin": {
        "id": "⚙️ Admin",
        "en": "⚙️ Admin",
        "ms": "⚙️ Admin",
        "zh": "⚙️ 管理员",
    },
    "lang": {
        "id": "🌐 Bahasa",
        "en": "🌐 Language",
        "ms": "🌐 Bahasa",
        "zh": "🌐 语言",
    },
    "balance": {
        "id": "💰 Saldo Saya",
        "en": "💰 My Balance",
        "ms": "💰 Baki Saya",
        "zh": "💰 我的余额",
    },
    "menu_home": {
        "id": "🏠 Menu Utama",
        "en": "🏠 Main Menu",
        "ms": "🏠 Menu Utama",
        "zh": "🏠 主菜单",
    },
    "mini": {
        "id": "🌐 Mini App",
        "en": "🌐 Mini App",
        "ms": "🌐 Mini App",
        "zh": "🌐 迷你应用",
    },
    # ------------------------------------------------------------- bahasa
    "lang_title": {
        "id": "🌐 <b>Pilih Bahasa</b>",
        "en": "🌐 <b>Choose Language</b>",
        "ms": "🌐 <b>Pilih Bahasa</b>",
        "zh": "🌐 <b>选择语言</b>",
    },
    "lang_choose": {
        "id": "Pilih bahasa tampilan bot:",
        "en": "Choose the bot display language:",
        "ms": "Pilih bahasa paparan bot:",
        "zh": "请选择机器人显示语言：",
    },
    "lang_saved": {
        "id": "Bahasa disimpan.",
        "en": "Language saved.",
        "ms": "Bahasa disimpan.",
        "zh": "语言已保存。",
    },
    "lang_note": {
        "id": "Menu, saldo, dan notifikasi memakai bahasa ini.",
        "en": "The menu, balance and notifications use this language.",
        "ms": "Menu, baki dan pemberitahuan menggunakan bahasa ini.",
        "zh": "菜单、余额和通知使用此语言。",
    },
    # -------------------------------------------------------------- saldo
    "bal_title": {
        "id": "💰 <b>Saldo Saya</b>",
        "en": "💰 <b>My Balance</b>",
        "ms": "💰 <b>Baki Saya</b>",
        "zh": "💰 <b>我的余额</b>",
    },
    "bal_amount": {
        "id": "Saldo: <b>{amount}</b>",
        "en": "Balance: <b>{amount}</b>",
        "ms": "Baki: <b>{amount}</b>",
        "zh": "余额：<b>{amount}</b>",
    },
    "bal_history": {
        "id": "Mutasi terakhir:",
        "en": "Latest transactions:",
        "ms": "Mutasi terkini:",
        "zh": "最近交易：",
    },
    "bal_empty": {
        "id": "Belum ada mutasi saldo.",
        "en": "No balance transactions yet.",
        "ms": "Belum ada mutasi baki.",
        "zh": "暂无余额交易。",
    },
    "bal_note": {
        "id": "Saldo ditambahkan oleh admin. Hubungi admin bila saldo belum masuk.",
        "en": "The admin adds the balance. Contact the admin if it is missing.",
        "ms": "Baki ditambah oleh admin. Hubungi admin jika baki belum masuk.",
        "zh": "余额由管理员添加。如未到账，请联系管理员。",
    },
    # -------------------------------------------------- notifikasi stok
    "stock_btn": {
        "id": "🔔 Beri Tahu Saya",
        "en": "🔔 Notify Me",
        "ms": "🔔 Beritahu Saya",
        "zh": "🔔 通知我",
    },
    "stock_ok": {
        "id": "🔔 Kamu akan diberi tahu saat stok tersedia lagi.",
        "en": "🔔 You will be notified when the item is back in stock.",
        "ms": "🔔 Anda akan dimaklumkan apabila stok tersedia semula.",
        "zh": "🔔 补货后我们会通知你。",
    },
    "stock_out": {
        "id": "❌ Stok sedang habis. Tekan tombol di bawah untuk notifikasi.",
        "en": "❌ Out of stock. Press the button below for a notification.",
        "ms": "❌ Stok sedang habis. Tekan butang di bawah untuk pemberitahuan.",
        "zh": "❌ 暂时缺货。点击下方按钮获取通知。",
    },
    "stock_already": {
        "id": "Kamu sudah terdaftar untuk notifikasi stok produk ini.",
        "en": "You are already registered for this stock notification.",
        "ms": "Anda sudah berdaftar untuk pemberitahuan stok ini.",
        "zh": "你已登记此商品的补货通知。",
    },
    "stock_message": {
        "id": "🔔 <b>Stok tersedia lagi</b>\n\n{product}\n{detail}\n\nBuka katalog untuk membeli.",
        "en": "🔔 <b>Back in stock</b>\n\n{product}\n{detail}\n\nOpen the catalog to buy.",
        "ms": "🔔 <b>Stok tersedia semula</b>\n\n{product}\n{detail}\n\nBuka katalog untuk membeli.",
        "zh": "🔔 <b>已补货</b>\n\n{product}\n{detail}\n\n打开目录即可购买。",
    },
}


def normalize(code: object) -> str:
    """Kembalikan kode bahasa yang dikenal; selain itu bahasa bawaan."""

    value = str(code or "").strip().lower()
    return value if value in LANGS else DEFAULT_LANG


def t(lang: object, key: str, **values: object) -> str:
    """Teks satu kunci dalam bahasa ``lang`` (cadangan: bahasa bawaan)."""

    table = STRINGS.get(key) or {}
    text = table.get(normalize(lang)) or table.get(DEFAULT_LANG) or key
    try:
        return text.format(**values)
    except (KeyError, IndexError):
        return text
