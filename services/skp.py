"""Mesin katalog & pesanan SekaliPay Reseller untuk PENELSSMSTORE.

Modul ini menghubungkan bot ke **Reseller API** (``/api/v1``), bukan gateway
tagihan merchant. Alurnya:

1. Katalog API disinkronkan ke tabel ``skp_categories``/``skp_products``/
   ``skp_variants`` (upsert berdasarkan ID asli API).
2. Pembeli memilih produk dan varian; harga jual = harga modal + markup.
3. Pembeli membayar lewat channel top up reseller (modul ``skp_checkout``)
   atau transfer manual. Pesanan diteruskan ke ``POST /v1/trx`` hanya setelah
   pembayaran terverifikasi.
4. Status dan hasil (lisensi, SN/H2H, SMM) diperbarui dari webhook atau
   pemeriksaan status berkala.

``ref_id`` dibuat sekali per pesanan dan tidak pernah diganti saat rekonsiliasi.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
from datetime import timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Mapping

from config import SEKALIPAY_RESELLER_API_KEY, SEKALIPAY_RESELLER_BASE_URL
from database import Database
from sekalipay.reseller import (
    SekalipayResellerClient,
    SekalipayResellerError,
)
from services import notify
from utils import secretbox
from utils.helpers import format_rupiah, now_utc, parse_dt, utc_iso

logger = logging.getLogger(__name__)

REF_PREFIX = "PENELSSMSTORE-SKP"
NOTE_LIMIT = 50
FINAL_STATUSES = {"completed", "failed", "canceled", "refunded", "partial"}
PAID_TRX = {"paid", "completed", "success", "settlement"}
FAILED_TRX = {"failed", "canceled", "cancelled", "expired", "refunded", "deny"}

# Kelompok katalog tetap (urutan tampil). Setiap kategori API dipetakan ke
# salah satu kelompok lewat kata kunci nama/slug saat sinkronisasi.
CATALOG_GROUPS: "dict[str, dict[str, Any]]" = {
    "apk": {
        "label": "🛍️ APLIKASI PREMIUM",
        "emoji": "🛍️",
        "order": 1,
        "keywords": (
            "apk premium,aplikasi premium,aplikasi,apk,premium,streaming,netflix,"
            "spotify,canva,capcut,adobe,gemini,chatgpt,windows,office,editor,"
            "lisensi,akun premium,vpn,idm,vidio,viu,disney,prime video"
        ),
    },
    "game": {
        "label": "🎮 GAME",
        "emoji": "🎮",
        "order": 2,
        "keywords": (
            "top up game,topup game,game,diamond,mlbb,mobile legends,free fire,"
            "pubg,genshin,uc,valorant,honor of kings,codm,roblox,point blank,"
            "clash of clans,clash royale,steam wallet,epep"
        ),
    },
    "ewallet": {
        "label": "💳 E-WALLET",
        "emoji": "💳",
        "order": 3,
        "keywords": (
            "e-wallet,ewallet,e wallet,dana,ovo,gopay,grab,shopeepay,"
            "linkaja,astra,brizzi,flazz,e-money,tapcash,kartu uang elektronik"
        ),
    },
    "nokos": {
        "label": "📱 NOKOS / NOMOR VIRTUAL",
        "emoji": "📱",
        "order": 4,
        "keywords": (
            "nokos,nomor kosong,nomor virtual,virtual number,otp,verifikasi otp,"
            "kode otp,otp whatsapp,otp telegram"
        ),
    },
    "digital": {
        "label": "📶 TOP UP & DIGITAL SERVICES",
        "emoji": "📶",
        "order": 5,
        "keywords": (
            "pulsa,paket data,paket,data,kuota,internet,sms,telepon,digital,"
            "top up,telkomsel,indosat,xl,axis,tri,smartfren,by.u,byu,esim"
        ),
    },
    "voucher": {
        "label": "🎟️ VOUCHER",
        "emoji": "🎟️",
        "order": 6,
        "keywords": (
            "voucher,gift card,giftcard,google play,itunes,steam,garena,moonton,"
            "unipin,redeem,kode voucher"
        ),
    },
    "smm": {
        "label": "📈 SMM",
        "emoji": "📈",
        "order": 7,
        "keywords": (
            "smm,social media,sosial media,instagram,tiktok,facebook,youtube,"
            "followers,follower,likes,views,saves,story,subscriber,comment,share,"
            "telegram member"
        ),
    },
    "tagihan": {
        "label": "🧾 TAGIHAN (PPOB)",
        "emoji": "🧾",
        "order": 8,
        "keywords": (
            "ppob,tagihan,pascabayar,postpaid,pln,pdam,bpjs,indihome,first media,"
            "biznet,cbn,iconnet,gas pgn,pajak,pbb,air,tv kabel,tv berlangganan,"
            "internet & tv,internet tv"
        ),
    },
}

GROUP_ORDER = tuple(
    key for key, _info in sorted(CATALOG_GROUPS.items(), key=lambda item: item[1]["order"])
)
# Urutan pencocokan kata kunci: yang lebih khusus lebih dulu agar "voucher game"
# masuk VOUCHER, bukan GAME.
GROUP_MATCH_ORDER = (
    "smm",
    "nokos",
    "tagihan",
    "ewallet",
    "voucher",
    "apk",
    "game",
    "digital",
)

# Chip filter per kelompok: (key, label, kata kunci dipisah koma).
CATALOG_FILTERS: "dict[str, tuple[tuple[str, str, str], ...]]" = {
    "game": (
        ("indonesia", "🇮🇩 Indonesia", "indonesia"),
        ("membership", "Membership", "membership"),
        ("diamond", "Diamond", "diamond"),
        ("brazil", "Brazil", "brazil"),
        ("filipina", "Filipina", "filipina,philippines"),
        ("global", "Global", "global"),
        ("malaysia", "Malaysia", "malaysia"),
        ("russia", "Russia", "russia"),
        ("singapore", "Singapore", "singapore"),
        ("turkey", "Turkey", "turkey"),
    ),
    "nokos": (
        ("whatsapp", "WhatsApp", "whatsapp,wa"),
        ("telegram", "Telegram", "telegram"),
        ("google", "Google / Gmail", "google,gmail"),
        ("instagram", "Instagram", "instagram"),
        ("facebook", "Facebook", "facebook"),
        ("tiktok", "TikTok", "tiktok"),
        ("shopee", "Shopee", "shopee"),
    ),
    "digital": (
        ("sms", "📞 SMS & Telepon", "sms,telepon,phone"),
        ("data", "Paket Data", "paket data,kuota,data"),
        ("telkomsel", "Telkomsel", "telkomsel,tsel"),
        ("indosat", "Indosat", "indosat,im3"),
        ("xl", "XL / Axis", "xl,axis"),
        ("tri", "Tri", "tri"),
        ("smartfren", "Smartfren", "smartfren"),
        ("byu", "By.U", "by.u,byu"),
    ),
    "smm": (
        ("instagram", "📸 Instagram", "instagram,ig"),
        ("tiktok", "🎵 TikTok", "tiktok"),
        ("youtube", "▶️ YouTube", "youtube,yt"),
        ("facebook", "📘 Facebook", "facebook,fb"),
        ("telegram", "✈️ Telegram", "telegram"),
        ("twitter", "🐦 Twitter / X", "twitter,x/twitter,x.com"),
        ("shopee", "🛍️ Shopee", "shopee"),
        ("followers", "Followers", "followers,follower"),
        ("likes", "Likes", "likes,like"),
        ("saves", "Saves", "saves,save"),
        ("story", "Story", "story"),
        ("views", "Views", "views,view"),
        ("indonesia", "🇮🇩 Indonesia", "indonesia"),
    ),
    "apk": (
        ("streaming", "🎬 Streaming & Musik", "streaming,musik,netflix,spotify,vidio"),
        ("tools", "🛠️ Tools & Utilitas", "tools,utilitas,vpn,antivirus,windows"),
        ("editor", "🎨 Editor & Kreatif", "editor,kreatif,canva,adobe,capcut"),
        ("edukasi", "📚 Edukasi & Produktivitas", "edukasi,belajar,produktivitas,office"),
    ),
    "voucher": (
        ("game", "🎟️ Voucher Game", "game,diamond,uc,steam"),
        ("gift", "🎬 Gift Card", "gift card,giftcard,google play,itunes"),
    ),
    "ewallet": (
        ("lokal", "💵 E-Wallet Lokal", "dana,ovo,gopay,grab,shopeepay,astra"),
        ("kartu", "💳 Kartu / Uang Elektronik", "flazz,brizzi,e-money,tapcash,kartu"),
    ),
    "tagihan": (
        ("internet", "🌐 Internet & TV Kabel", "internet,indiHome,first media,biznet,cbn"),
        ("bpjs", "🏥 BPJS & PLN", "bpjs,pln"),
        ("utilitas", "⛽ Utilitas (Gas/PDAM)", "gas,pdam,air"),
        ("tv", "📺 TV Berlangganan", "tv,nonton"),
    ),
}


def group_key(name: str) -> str:
    """Kunci kelompok katalog untuk sebuah kategori API."""

    text = str(name or "").lower()
    for key in GROUP_MATCH_ORDER:
        info = CATALOG_GROUPS[key]
        if any(word in text for word in info["keywords"].split(",") if word):
            return key
    return ""


def group_info(key: str) -> "dict[str, Any] | None":
    info = CATALOG_GROUPS.get(str(key or ""))
    if not info:
        return None
    return {
        "key": key,
        "label": info["label"],
        "emoji": info["emoji"],
        "order": info["order"],
    }


def group_label(name: str) -> "tuple[str, str, int]":
    """Label tombol, emoji, dan urutan untuk sebuah kategori API."""

    info = CATALOG_GROUPS.get(group_key(name))
    if info:
        return info["label"], info["emoji"], info["order"]
    return f"📦 {name}".strip(), "📦", 50



def process_badge(process: Any) -> str:
    """Badge pengiriman sesuai ``order_process`` API."""

    value = str(process or "").lower()
    if value in ("auto", "h2h"):
        return "⚡ Pengiriman Instan"
    if value == "manual":
        return "🛠️ Diproses Admin"
    if value == "smm":
        return "📈 Proses Bertahap"
    return ""


def stock_text(stock: Any) -> str:
    value = _int(stock, -1)
    return "⛔ Habis" if value == 0 else "● Tersedia"


def compare_price(row: Mapping[str, Any]) -> int:
    """Harga coret bila API menyediakannya di ``provider_meta``."""

    meta = _json_load(row.get("provider_meta"), {})
    if not isinstance(meta, dict):
        return 0
    for key in ("compare_price", "normal_price", "price_before", "original_price"):
        value = _int(meta.get(key), 0)
        if value > 0:
            return value
    return 0


# --------------------------------------------------------------------- util
def clean_text(value: Any, limit: int = 200) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _json_load(value: Any, default: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value)) if value else default
    except (TypeError, ValueError):
        return default


def _json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def parse_amount(value: Any, default: int = 0) -> int:
    """Baca nominal rupiah dari API: int, float, atau teks berformat.

    Harga API adalah integer, tetapi response bisa memuat float (``6000.0``)
    atau teks bertitik ribuan. Konversi mentah membuat ``6000.0`` menjadi
    ``60000``, jadi pemisah ribuan dan desimal dibaca lebih dulu.
    """

    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return default
        return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    text = re.sub(r"[^0-9,.\-]", "", str(value).strip())
    if not text or not re.search(r"\d", text):
        return default
    negative = text.startswith("-")
    text = text.lstrip("-")
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        head, _, tail = text.rpartition(",")
        text = head.replace(",", "") + ("." + tail if len(tail) in (1, 2) else tail)
    elif "." in text:
        parts = text.split(".")
        # Titik yang selalu mengapit 3 digit adalah pemisah ribuan (6.000).
        if len(parts) > 1 and all(len(part) == 3 for part in parts[1:]):
            text = "".join(parts)
    try:
        amount = int(Decimal(text).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        return default
    return -amount if negative else amount


def _int(value: Any, default: int = 0) -> int:
    return parse_amount(value, default)


# ------------------------------------------------------------------ kredensial
async def api_key(db: Database) -> str:
    stored = await db.get_setting("skp_api_key", "")
    return secretbox.unseal(stored) or SEKALIPAY_RESELLER_API_KEY





async def callback_url(db: Database, settings: "Mapping[str, Any] | None" = None) -> str:
    stored = str(await db.get_setting("skp_callback_url", "") or "").strip()
    if stored:
        return stored
    current = dict(settings or await db.get_settings())
    base = str(current.get("webhook_url") or "").strip()
    return f"{base.rstrip('/')}/webhook/sekalipay/orders" if base else ""


async def is_configured(db: Database) -> bool:
    return bool(await api_key(db))


async def build_client(db: Database) -> SekalipayResellerClient:
    key = await api_key(db)
    if not key:
        raise SekalipayResellerError(
            "API key SekaliPay Reseller belum diisi. Buka Menu Admin → SekaliPay Reseller.",
            "NOT_CONFIGURED",
        )
    return SekalipayResellerClient(
        key, base_url=SEKALIPAY_RESELLER_BASE_URL, timeout=30.0
    )


async def check_connection(db: Database) -> "tuple[bool, str]":
    """Tes autentikasi + saldo reseller."""

    try:
        client = await build_client(db)
        try:
            balance = await asyncio.to_thread(client.balance)
        finally:
            client.close()
    except SekalipayResellerError as exc:
        return False, error_message(exc)
    except Exception as exc:  # noqa: BLE001 - pesan aman ke admin
        logger.exception("Tes koneksi SekaliPay Reseller gagal.")
        return False, f"Gagal menghubungi SekaliPay: {exc}"
    await db.set_setting("skp_status", utc_iso())
    return True, f"Koneksi berhasil. Saldo reseller: {format_rupiah(balance)}"


def error_message(exc: Exception) -> str:
    """Pesan error yang aman dan bisa ditindaklanjuti admin."""

    code = str(getattr(exc, "code", "") or "").upper()
    hints = {
        "INVALID_API_KEY": "API key ditolak. Periksa kembali API key reseller.",
        "ACCOUNT_MUST_BE_RESELLER": "Akun SekaliPay harus berstatus reseller.",
        "INVALID_IP": "IP publik server belum masuk whitelist SekaliPay.",
        "THE_ACCOUNT_HAS_BEEN_SUSPENDED": "Akun SekaliPay ditangguhkan. Hubungi support.",
        "BALANCE_IS_INSUFFICIENT": "Saldo reseller SekaliPay tidak cukup. Lakukan top up.",
        "REF_ID_ALREADY_EXIST": "ref_id sudah dipakai. Sistem memakai transaksi lama.",
        "PRODUCT_TEMPORARILY_UNAVAILABLE": "Produk sedang tidak tersedia. Coba lagi nanti.",
        "OUT_OF_STOCK": "Stok produk habis.",
        "REQUIRED_FIELD_MISSING": "Data tujuan pesanan belum lengkap.",
        "SMM_ORDER_REQUIRES_JSON_NOTE": "Format note SMM tidak valid.",
        "POSTPAID_INQUIRY_EXPIRED": "Tagihan kedaluwarsa. Lakukan inquiry ulang.",
        "POSTPAID_INQUIRY_FAILED": "Cek tagihan gagal. Coba lagi atau proses manual.",
        "POSTPAID_BILL_CHANGED": (
            "Nominal tagihan berubah dan lebih besar dari pembayaran. "
            "Periksa manual sebelum memproses."
        ),
        "RATE_LIMIT_EXCEEDED": "Terlalu banyak request ke SekaliPay. Tunggu sebentar.",
        "TRX_NOT_FOUND": "Transaksi tidak ditemukan di SekaliPay.",
        "TRANSACTION_NOT_FOUND": "Transaksi tidak ditemukan di SekaliPay.",
        "REQUEST_TIMEOUT": "Request timeout. Status akan direkonsiliasi dengan ref_id sama.",
        "CODE_NOT_FOUND_OR_INACTIVE": "Channel pembayaran tidak aktif. Pilih channel lain.",
        "TOPUP_DAILY_LIMIT": "Batas top up harian akun sudah tercapai.",
        "TRX_DAILY_LIMIT": "Batas transaksi harian akun sudah tercapai.",
        "CARD_DAILY_LIMIT": (
            "Batas harian pembayaran kartu tercapai. Pakai channel lain atau "
            "coba lagi besok."
        ),
        "CARD_AMOUNT_LIMIT": (
            "Nominal melebihi batas pembayaran kartu. Pakai channel lain."
        ),
        "CARD_TOO_FAST": (
            "Pembayaran kartu sebelumnya baru saja dibuat. Tunggu sebentar "
            "lalu coba lagi."
        ),
        "INTERNAL_SERVER_ERROR": "Server SekaliPay sedang gangguan. Coba lagi.",
        "NOT_CONFIGURED": "API key SekaliPay Reseller belum diisi.",
    }
    if code.startswith("AMOUNT_MINIMUM_IS_"):
        return "Nominal di bawah batas minimum channel. " + code.split("IS_", 1)[1]
    if code.startswith("AMOUNT_MAXIMUM_IS_"):
        return "Nominal di atas batas maksimum channel. " + code.split("IS_", 1)[1]
    if code in hints:
        return hints[code]
    text = str(getattr(exc, "message", "") or exc).strip()
    return text[:300] or "Terjadi kesalahan pada SekaliPay."


# --------------------------------------------------------------------- fields
def normalize_fields(raw: Any) -> "list[dict[str, Any]]":
    """Ubah ``required_fields`` API menjadi daftar field yang seragam."""

    data = _json_load(raw, [])
    if isinstance(data, dict):
        if isinstance(data.get("fields"), list):
            data = data["fields"]
        else:
            data = [
                {"name": key, **(value if isinstance(value, dict) else {"label": value})}
                for key, value in data.items()
            ]
    fields: "list[dict[str, Any]]" = []
    if isinstance(data, list):
        for entry in data:
            if isinstance(entry, str):
                key = clean_text(entry, 40)
                if key:
                    fields.append(
                        {"key": key, "label": key.replace("_", " ").title(), "required": True}
                    )
                continue
            if not isinstance(entry, dict):
                continue
            key = entry.get("name") or entry.get("key") or entry.get("field") or entry.get("id")
            if not key:
                continue
            key = clean_text(key, 40)
            label = clean_text(entry.get("label") or entry.get("title") or key, 60)
            fields.append(
                {
                    "key": key,
                    "label": label,
                    "required": bool(entry.get("required", True)),
                    "type": clean_text(entry.get("type") or "text", 20),
                    "hint": clean_text(entry.get("hint") or entry.get("description") or "", 120),
                }
            )
    if not fields:
        fields = [
            {"key": "target", "label": "Tujuan / ID Pelanggan", "required": True, "type": "text", "hint": ""}
        ]
    return fields


def field_kind(key: str) -> str:
    text = key.lower()
    if "zone" in text or "server" in text:
        return "zone"
    if "comment" in text:
        return "comment"
    if "provider_qty" in text or "denom" in text:
        return "provider_qty"
    return "target"


def validation_info(raw: Any) -> "dict[str, Any]":
    data = _json_load(raw, {})
    return data if isinstance(data, dict) else {}


def validation_available(variant: Mapping[str, Any]) -> bool:
    return bool(validation_info(variant.get("validation")).get("available"))


# --------------------------------------------------------------- katalog sync
def _iter_catalog(payload: Any) -> "tuple[list[dict], list[dict], list[dict]]":
    """Baca struktur kategori → produk → varian ATAU daftar item datar."""

    if isinstance(payload, dict):
        for key in ("data", "items", "categories", "products", "results"):
            if key in payload and payload.get(key) is not None:
                payload = payload.get(key)
                break
    if isinstance(payload, dict):
        for key in ("data", "items", "categories", "products", "results"):
            if key in payload and payload.get(key) is not None:
                payload = payload.get(key)
                break
    if not isinstance(payload, list):
        return [], [], []

    categories: "dict[str, dict]" = {}
    products: "dict[str, dict]" = {}
    variants: "dict[str, dict]" = {}

    def add_category(raw: Any) -> str:
        if isinstance(raw, dict):
            api_id = clean_text(raw.get("id") or raw.get("slug") or raw.get("name"), 60)
            name = clean_text(raw.get("name") or raw.get("title") or api_id, 80)
            icon = clean_text(raw.get("icon") or raw.get("emoji") or "", 120)
        else:
            api_id = clean_text(raw, 60)
            name, icon = api_id, ""
        if not api_id:
            api_id, name = "0", "Lainnya"
        if api_id not in categories:
            label, emoji, order = group_label(name)
            categories[api_id] = {
                "api_id": api_id,
                "name": name or "Lainnya",
                "slug": clean_text(api_id, 60),
                "button_label": label,
                "emoji": icon if icon and len(icon) <= 4 else emoji,
                "sort_order": order,
                "group_key": group_key(name),
            }
        return api_id

    def add_item(item: Mapping[str, Any], category_key: str, product: "Mapping[str, Any] | None") -> None:
        variant_id = clean_text(
            item.get("item_id") or item.get("variant_id") or item.get("id"), 60
        )
        if not variant_id:
            return
        nested = item.get("product") if isinstance(item.get("product"), dict) else {}
        prod_id = clean_text(
            (product or {}).get("id")
            or item.get("product_id")
            or nested.get("id")
            or variant_id,
            60,
        )
        prod_name = clean_text(
            (product or {}).get("name")
            or item.get("product_name")
            or nested.get("name")
            or item.get("name")
            or "Produk",
            120,
        )
        # Kategori dengan nama tak dikenal tetap bisa dikelompokkan dari nama
        # produk/variannya (mis. "Netflix", "Mobile Legends", "DANA").
        category = categories.get(category_key)
        if category is not None and not category.get("group_key"):
            detected = group_key(prod_name) or group_key(
                clean_text(item.get("name") or item.get("variant_name") or "", 120)
            )
            # Dokumentasi API: layanan SMM memakai ``order_process: smm``.
            if not detected and str(item.get("order_process") or "").lower() == "smm":
                detected = "smm"
                prod_name = prod_name or "SMM"
            if detected:
                label, emoji, order = group_label(prod_name)
                category["group_key"] = detected
                category["button_label"] = label
                category["emoji"] = emoji
                category["sort_order"] = order
        image = (product or {}).get("image") or item.get("image") or ""
        if prod_id not in products:
            products[prod_id] = {
                "api_id": prod_id,
                "category_key": category_key,
                "name": prod_name,
                "image": clean_text(image, 300),
            }
        price = _int(item.get("price") or item.get("sell_price") or 0)
        if price <= 0:
            return
        raw_status = clean_text(item.get("status") or "active", 20).lower()
        if raw_status in {"active", "available", "ready", "in_stock", "instock", "1", "true", "on", ""}:
            status = "active"
        elif raw_status in {"inactive", "disabled", "out_of_stock", "out of stock", "sold_out", "0", "false", "off"}:
            status = "inactive"
        else:
            status = raw_status
        stock = _int(item.get("stock"), -1)
        variants[variant_id] = {
            "api_id": variant_id,
            "product_id": prod_id,
            "name": clean_text(item.get("name") or item.get("variant_name") or "Default", 120),
            "sku": clean_text(item.get("sku") or "", 60),
            "price": price,
            "stock": stock,
            "status": status or "active",
            "order_process": clean_text(
                item.get("order_process") or (product or {}).get("order_process") or "", 20
            ).lower(),
            "h2h_provider": clean_text(item.get("h2h_provider") or "", 60),
            "required_fields": _json_dump(
                item.get("required_fields")
                or (product or {}).get("required_fields")
                or []
            ),
            "provider_meta": _json_dump(
                item.get("provider_meta") or (product or {}).get("provider_meta") or {}
            ),
            "validation": _json_dump(
                item.get("validation") or (product or {}).get("validation") or {}
            ),
        }

    def walk(node: Any, category_key: str, product: "Mapping[str, Any] | None") -> None:
        if not isinstance(node, dict):
            return
        children = node.get("products")
        raw_category = node.get("category")
        if isinstance(raw_category, (dict, str)) and raw_category:
            category_key = add_category(raw_category)
        if isinstance(children, list) and children:
            own_category = category_key or add_category(
                node if node.get("id") or node.get("name") else "0"
            )
            for child in children:
                walk(child, own_category, None)
            if product is not None:
                add_item(node, own_category, product)
            return
        variants = node.get("variants")
        if isinstance(variants, list) and variants:
            for variant in variants:
                if isinstance(variant, dict):
                    add_item(variant, category_key, node)
            return
        if node.get("price") is not None or node.get("item_id"):
            add_item(node, category_key, product)

    for entry in payload:
        if not isinstance(entry, dict):
            continue
        key = ""
        if entry.get("products") or entry.get("icon"):
            key = add_category(entry)
        walk(entry, key, None)

    unknown = [key for key in products if not products[key]["category_key"]]
    if unknown:
        fallback = add_category({"id": "0", "name": "Lainnya"})
        for key in unknown:
            products[key]["category_key"] = fallback

    return list(categories.values()), list(products.values()), list(variants.values())


async def sync_catalog(db: Database, full: bool = False) -> "dict[str, Any]":
    """Sinkronkan katalog. ``full=True`` menonaktifkan item yang hilang."""

    client = await build_client(db)
    cursor = "" if full else str(await db.get_setting("skp_cursor", "") or "")
    stamp = utc_iso()
    try:
        payload = await asyncio.to_thread(client.items, cursor)
    finally:
        client.close()
    # API meminta nilai ``server_time`` dikirim balik sebagai ``updated_since``.
    # Jam server bot yang berbeda bisa membuat perubahan harga terlewat.
    server_time = ""
    if isinstance(payload, dict):
        server_time = clean_text(payload.get("server_time"), 60)

    categories, products, variants = _iter_catalog(payload)
    if not variants and not full:
        return {
            "categories": 0,
            "products": 0,
            "variants": 0,
            "message": "Tidak ada perubahan katalog.",
        }
    now = utc_iso()
    async with db.transaction() as conn:
        if full:
            await conn.execute("UPDATE skp_products SET is_active = 0")
            await conn.execute("UPDATE skp_variants SET status = 'inactive'")
        for row in categories:
            await conn.execute(
                "INSERT INTO skp_categories(api_id, name, slug, button_label, emoji, "
                "keywords, sort_order, group_key, is_active, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,1,?,?) "
                "ON CONFLICT(api_id) DO UPDATE SET name = excluded.name, "
                "slug = excluded.slug, "
                "button_label = COALESCE(skp_categories.button_label, excluded.button_label), "
                "emoji = CASE WHEN skp_categories.button_label IS NULL "
                "THEN excluded.emoji ELSE skp_categories.emoji END, "
                "sort_order = excluded.sort_order, "
                "group_key = excluded.group_key, updated_at = excluded.updated_at",
                (
                    row["api_id"],
                    row["name"],
                    row["slug"],
                    row["button_label"],
                    row["emoji"],
                    "",
                    row["sort_order"],
                    row["group_key"],
                    now,
                    now,
                ),
            )
        cat_map = {
            str(row["api_id"]): int(row["id"])
            for row in await (await conn.execute("SELECT id, api_id FROM skp_categories")).fetchall()
        }
        for row in products:
            await conn.execute(
                "INSERT INTO skp_products(api_id, category_key, name, image, is_active, updated_at) "
                "VALUES(?,?,?,?,1,?) ON CONFLICT(api_id) DO UPDATE SET "
                "category_key = excluded.category_key, name = excluded.name, "
                "image = excluded.image, is_active = 1, updated_at = excluded.updated_at",
                (row["api_id"], row["category_key"], row["name"], row["image"], now),
            )
        prod_map = {
            str(row["api_id"]): int(row["id"])
            for row in await (await conn.execute("SELECT id, api_id FROM skp_products")).fetchall()
        }
        for row in variants:
            prod_pk = prod_map.get(str(row["product_id"]))
            if not prod_pk:
                continue
            prod_row = await (
                await conn.execute(
                    "SELECT category_key FROM skp_products WHERE id = ?", (prod_pk,)
                )
            ).fetchone()
            cat_key = str(prod_row["category_key"]) if prod_row else "0"
            if cat_key not in cat_map:
                continue
            await conn.execute(
                "INSERT INTO skp_variants(api_id, product_id, name, sku, price, stock, "
                "status, order_process, h2h_provider, required_fields, provider_meta, "
                "validation, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(api_id) DO UPDATE SET product_id = excluded.product_id, "
                "name = excluded.name, sku = excluded.sku, price = excluded.price, "
                "stock = excluded.stock, status = excluded.status, "
                "order_process = excluded.order_process, "
                "h2h_provider = excluded.h2h_provider, "
                "required_fields = excluded.required_fields, "
                "provider_meta = excluded.provider_meta, "
                "validation = excluded.validation, updated_at = excluded.updated_at",
                (
                    row["api_id"],
                    prod_pk,
                    row["name"],
                    row["sku"],
                    row["price"],
                    row["stock"],
                    row["status"],
                    row["order_process"],
                    row["h2h_provider"],
                    row["required_fields"],
                    row["provider_meta"],
                    row["validation"],
                    now,
                ),
            )

    await db.set_setting("skp_cursor", server_time or stamp)
    await db.set_setting("skp_synced_at", now)
    return {
        "categories": len(categories),
        "products": len(products),
        "variants": len(variants),
        "message": "Katalog tersinkronisasi.",
    }


async def catalog_summary(db: Database) -> "dict[str, Any]":
    return {
        "categories": int(await db.scalar("SELECT COUNT(*) FROM skp_categories WHERE is_active = 1")),
        "products": int(await db.scalar("SELECT COUNT(*) FROM skp_products WHERE is_active = 1")),
        "variants": int(
            await db.scalar(
                "SELECT COUNT(*) FROM skp_variants WHERE status = 'active'"
            )
        ),
        "synced_at": str(await db.get_setting("skp_synced_at", "") or ""),
    }


async def sale_categories(db: Database) -> "list[dict[str, Any]]":
    return await db.fetchall(
        "SELECT c.*, COUNT(v.id) AS total FROM skp_categories c "
        "JOIN skp_products p ON p.category_key = c.api_id AND p.is_active = 1 "
        "JOIN skp_variants v ON v.product_id = p.id AND v.status = 'active' "
        "WHERE c.is_active = 1 GROUP BY c.id HAVING total > 0 "
        "ORDER BY c.sort_order ASC, c.name ASC"
    )


async def catalog_groups(db: Database) -> "list[dict[str, Any]]":
    """Kelompok katalog tetap beserta jumlah varian aktifnya."""

    # Pemetaan kelompok dihitung ulang dari nama kategori/produk setiap kali
    # katalog dibuka. Baris lama bisa menyimpan kelompok usang (mis. kategori
    # nokos/SMM yang dulu masuk DIGITAL) dan sinkronisasi delta tidak selalu
    # mengirim ulang kategorinya, sehingga tanpa ini kelompok baru tidak muncul.
    rows_cat = await db.fetchall(
        "SELECT id, name, COALESCE(group_key, '') AS group_key FROM skp_categories"
    )
    for row in rows_cat:
        key = group_key(str(row.get("name") or ""))
        if not key:
            # Nama kategori tidak dikenal: pakai nama produknya sebagai petunjuk.
            names = await db.fetchall(
                "SELECT name FROM skp_products WHERE category_key = "
                "(SELECT api_id FROM skp_categories WHERE id = ?) AND is_active = 1 LIMIT 20",
                (int(row["id"]),),
            )
            for entry in names:
                key = group_key(str(entry.get("name") or ""))
                if key:
                    break
        if key and key != str(row.get("group_key") or ""):
            await db.execute(
                "UPDATE skp_categories SET group_key = ? WHERE id = ?",
                (key, int(row["id"])),
            )
    rows = await db.fetchall(
        "SELECT COALESCE(c.group_key, '') AS group_key, COUNT(v.id) AS total "
        "FROM skp_categories c "
        "JOIN skp_products p ON p.category_key = c.api_id AND p.is_active = 1 "
        "JOIN skp_variants v ON v.product_id = p.id AND v.status = 'active' "
        "WHERE c.is_active = 1 GROUP BY COALESCE(c.group_key, '')"
    )
    counts = {str(row.get("group_key") or ""): int(row.get("total") or 0) for row in rows}
    groups: "list[dict[str, Any]]" = []
    for key in GROUP_ORDER:
        total = counts.get(key, 0)
        if total <= 0:
            continue
        groups.append({**group_info(key), "total": total})
    other = sum(
        total for key, total in counts.items() if key and key not in CATALOG_GROUPS
    ) + counts.get("", 0)
    if other > 0:
        groups.append(
            {"key": "other", "label": "📦 LAINNYA", "emoji": "📦", "order": 50, "total": other}
        )
    return groups


async def catalog_total(db: Database) -> int:
    return int(
        await db.scalar(
            "SELECT COUNT(v.id) FROM skp_variants v "
            "JOIN skp_products p ON p.id = v.product_id AND p.is_active = 1 "
            "JOIN skp_categories c ON c.api_id = p.category_key AND c.is_active = 1 "
            "WHERE v.status = 'active'"
        )
    )


def _filter_clause(keywords: str) -> "tuple[str, list[Any]]":
    parts: "list[str]" = []
    params: "list[Any]" = []
    for word in str(keywords or "").split(","):
        word = word.strip().lower()
        if not word:
            continue
        parts.append("(LOWER(p.name) LIKE ? OR LOWER(v.name) LIKE ? OR LOWER(v.sku) LIKE ?)")
        params.extend([f"%{word}%", f"%{word}%", f"%{word}%"])
    return ("(" + " OR ".join(parts) + ")") if parts else "", params


def filter_chips(group: str) -> "tuple[tuple[str, str, str], ...]":
    return CATALOG_FILTERS.get(str(group or ""), ())


def filter_label(group: str, key: str) -> str:
    if key == "all":
        return "Semua"
    for chip_key, label, _keywords in filter_chips(group):
        if chip_key == key:
            return label
    return ""


async def available_filters(db: Database, group: str) -> "list[dict[str, Any]]":
    """Chip filter yang ada datanya, beserta jumlah varian."""

    chips = filter_chips(group)
    if not chips:
        return []
    base_without_group = (
        "FROM skp_variants v JOIN skp_products p ON p.id = v.product_id "
        "JOIN skp_categories c ON c.api_id = p.category_key "
        "WHERE v.status = 'active' AND p.is_active = 1 AND c.is_active = 1 "
    )
    base = (
        "FROM skp_variants v JOIN skp_products p ON p.id = v.product_id "
        "JOIN skp_categories c ON c.api_id = p.category_key "
        "WHERE v.status = 'active' AND p.is_active = 1 AND c.is_active = 1 "
    )
    group_sql, group_params = _group_clause(group)
    total_all = int(
        await db.scalar(
            f"SELECT COUNT(*) {base_without_group} AND {group_sql}",
            group_params,
            0,
        )
    )
    result: "list[dict[str, Any]]" = [
        {"key": "all", "label": "Semua", "total": total_all}
    ]
    for key, label, keywords in chips:
        clause, params = _filter_clause(keywords)
        if not clause:
            continue
        total = int(
            await db.scalar(
                f"SELECT COUNT(*) {base} AND {group_sql} AND {clause}",
                group_params + params,
                0,
            )
        )
        if total > 0:
            result.append({"key": key, "label": label, "total": total})
    return result


def _group_clause(group: str) -> "tuple[str, list[Any]]":
    if not group or group == "all":
        return "1 = 1", []
    if group == "other":
        known = ",".join(f"'{key}'" for key in CATALOG_GROUPS)
        return f"(c.group_key IS NULL OR c.group_key = '' OR c.group_key NOT IN ({known}))", []
    return "c.group_key = ?", [group]


async def group_variants(
    db: Database,
    group: str = "",
    filter_key: str = "",
    search: str = "",
    page: int = 0,
    per_page: int = 8,
) -> "tuple[list[dict[str, Any]], int]":
    """Daftar varian datar untuk satu kelompok, filter, dan pencarian."""

    base = (
        "FROM skp_variants v JOIN skp_products p ON p.id = v.product_id "
        "JOIN skp_categories c ON c.api_id = p.category_key "
        "WHERE v.status = 'active' AND p.is_active = 1 AND c.is_active = 1 "
    )
    params: "list[Any]" = []
    group_sql, group_params = _group_clause(group)
    base += f" AND {group_sql}"
    params.extend(group_params)
    if filter_key:
        clauses = [
            keywords for key, _label, keywords in filter_chips(group) if key == filter_key
        ]
        if clauses:
            clause, clause_params = _filter_clause(clauses[0])
            if clause:
                base += f" AND {clause}"
                params.extend(clause_params)
    term = str(search or "").strip()
    if term:
        base += " AND (p.name LIKE ? OR v.name LIKE ? OR v.sku LIKE ?)"
        params.extend([f"%{term}%", f"%{term}%", f"%{term}%"])
    total = int(await db.scalar(f"SELECT COUNT(*) {base}", params, 0))
    rows = await db.fetchall(
        "SELECT v.*, p.name AS product_name, p.category_key, "
        "c.name AS category_name, c.group_key AS group_key, "
        "c.markup_percent AS cat_markup_percent, "
        "c.markup_fixed AS cat_markup_fixed "
        + base
        + " ORDER BY p.name COLLATE NOCASE ASC, v.price ASC, v.name COLLATE NOCASE ASC "
        "LIMIT ? OFFSET ?",
        params + [int(per_page), int(page) * int(per_page)],
    )
    return rows, total


async def category(db: Database, category_id: int) -> "dict[str, Any] | None":
    return await db.fetchone("SELECT * FROM skp_categories WHERE id = ?", (category_id,))


async def sale_products(
    db: Database,
    category_key: str = "",
    search: str = "",
    page: int = 0,
    per_page: int = 8,
) -> "tuple[list[dict[str, Any]], int]":
    where = ["p.is_active = 1", "v.status = 'active'", "c.is_active = 1"]
    params: "list[Any]" = []
    if category_key:
        where.append("p.category_key = ?")
        params.append(str(category_key))
    if search:
        where.append("(p.name LIKE ? OR v.name LIKE ?)")
        params.extend([f"%{search}%", f"%{search}%"])
    base = (
        "FROM skp_products p JOIN skp_categories c ON c.api_id = p.category_key "
        "JOIN skp_variants v ON v.product_id = p.id WHERE " + " AND ".join(where)
    )
    total = int(await db.scalar(f"SELECT COUNT(DISTINCT p.id) {base}", params))
    rows = await db.fetchall(
        f"SELECT p.*, c.name AS category_name, COUNT(v.id) AS variants, "
        f"MIN(v.price) AS min_price {base} GROUP BY p.id "
        "ORDER BY p.name ASC LIMIT ? OFFSET ?",
        params + [int(per_page), int(page) * int(per_page)],
    )
    return rows, total


async def product(db: Database, product_id: int) -> "dict[str, Any] | None":
    return await db.fetchone(
        "SELECT p.*, c.name AS category_name, c.markup_percent AS cat_markup_percent, "
        "c.markup_fixed AS cat_markup_fixed, c.api_id AS category_key "
        "FROM skp_products p JOIN skp_categories c ON c.api_id = p.category_key "
        "WHERE p.id = ?",
        (product_id,),
    )


async def sale_variants(db: Database, product_id: int) -> "list[dict[str, Any]]":
    return await db.fetchall(
        "SELECT * FROM skp_variants WHERE product_id = ? AND status = 'active' "
        "ORDER BY price ASC, name ASC",
        (product_id,),
    )


async def variant(db: Database, variant_id: int) -> "dict[str, Any] | None":
    return await db.fetchone(
        "SELECT v.*, p.name AS product_name, p.category_key, "
        "c.name AS category_name, c.markup_percent AS cat_markup_percent, "
        "c.markup_fixed AS cat_markup_fixed FROM skp_variants v "
        "JOIN skp_products p ON p.id = v.product_id "
        "JOIN skp_categories c ON c.api_id = p.category_key WHERE v.id = ?",
        (variant_id,),
    )


def sell_price(cost: Any, row: Mapping[str, Any], settings: Mapping[str, Any]) -> int:
    """Harga jual: markup kategori > markup global (persen lalu nominal)."""

    percent_raw = row.get("cat_markup_percent") or settings.get("skp_markup_percent") or 0
    fixed_raw = row.get("cat_markup_fixed") or settings.get("skp_markup_fixed") or 0
    try:
        percent = float(str(percent_raw).replace(",", "."))
    except (TypeError, ValueError):
        percent = 0.0
    try:
        fixed = float(str(fixed_raw).replace(",", "."))
    except (TypeError, ValueError):
        fixed = 0.0
    return max(0, int(round(_int(cost) * (1 + percent / 100.0) + fixed)))


# --------------------------------------------------------------------- orders
def build_reference() -> str:
    stamp = now_utc().strftime("%y%m%d%H%M%S")
    return f"{REF_PREFIX}-{stamp}-{secrets.token_hex(2).upper()}"


async def create_order(
    db: Database,
    telegram_id: int,
    row: Mapping[str, Any],
    values: "Mapping[str, str]",
) -> "dict[str, Any]":
    settings = await db.get_settings()
    cost = _int(row.get("price"))
    price = sell_price(cost, row, settings)
    quantity = 1
    fields = normalize_fields(row.get("required_fields"))
    target = {field["key"]: clean_text(values.get(field["key"], ""), 200) for field in fields}
    reference = build_reference()
    invoice = reference.replace(f"{REF_PREFIX}-", "SKP-", 1)
    now = utc_iso()
    await db.execute(
        "INSERT INTO skp_orders(invoice, user_telegram_id, item_id, variant_name, "
        "product_name, category_name, quantity, cost_price, sell_price, profit, "
        "target, note, order_process, required_fields, ref_id, status, "
        "created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            invoice,
            int(telegram_id),
            str(row.get("api_id")),
            str(row.get("name") or ""),
            str(row.get("product_name") or ""),
            str(row.get("category_name") or ""),
            quantity,
            cost,
            price,
            price - cost,
            _json_dump(target),
            "",
            str(row.get("order_process") or ""),
            _json_dump(fields),
            reference,
            "waiting_payment",
            now,
            now,
        ),
    )
    return await db.fetchone("SELECT * FROM skp_orders WHERE ref_id = ?", (reference,)) or {}


async def get_order(db: Database, order_id: int) -> "dict[str, Any] | None":
    return await db.fetchone("SELECT * FROM skp_orders WHERE id = ?", (int(order_id),))


async def user_orders(db: Database, telegram_id: int, limit: int = 10) -> "list[dict[str, Any]]":
    return await db.fetchall(
        "SELECT * FROM skp_orders WHERE user_telegram_id = ? "
        "ORDER BY created_at DESC LIMIT ?",
        (int(telegram_id), int(limit)),
    )


def payment_text(order: Mapping[str, Any], settings: Mapping[str, Any]) -> str:
    from utils.helpers import esc

    bank = clean_text(settings.get("bank_name") or "-", 40)
    number = clean_text(settings.get("bank_account_number") or "-", 60)
    holder = clean_text(settings.get("bank_account_holder") or "-", 60)
    return (
        "🧾 <b>INVOICE PESANAN</b>\n\n"
        f"Invoice: <code>{esc(order.get('invoice'))}</code>\n"
        f"Produk: {esc(order.get('product_name'))}\n"
        f"Varian: {esc(order.get('variant_name'))}\n"
        f"Total: <b>{format_rupiah(order.get('sell_price'))}</b>\n\n"
        "💳 <b>Pembayaran</b>\n"
        f"Bank: <b>{esc(bank)}</b>\n"
        f"No. Rekening: <code>{esc(number)}</code>\n"
        f"Atas Nama: {esc(holder)}\n\n"
        f"Transfer tepat <b>{format_rupiah(order.get('sell_price'))}</b> "
        "tanpa membulatkan nominal.\n"
        "Setelah membayar, tekan tombol <b>Saya Sudah Bayar</b>."
    )


async def mark_claimed(db: Database, bot, order_id: int) -> "tuple[bool, str]":
    order = await get_order(db, order_id)
    if not order:
        return False, "Pesanan tidak ditemukan."
    if order["status"] != "waiting_payment":
        return False, "Pesanan ini tidak menunggu pembayaran."
    await db.execute(
        "UPDATE skp_orders SET status = 'waiting_verification', updated_at = ? WHERE id = ?",
        (utc_iso(), int(order_id)),
    )
    await notify.notify_admins(
        bot,
        f"💰 <b>Klaim pembayaran SKP</b>\nInvoice: <code>{order['invoice']}</code>\n"
        f"Total: {format_rupiah(order['sell_price'])}\n"
        "Periksa mutasi, lalu tandai lunas di Menu Admin → SekaliPay Reseller.",
    )
    return True, "Klaim pembayaran dikirim. Admin akan memverifikasi."


async def cancel_order(db: Database, order_id: int, by_admin: bool = False) -> str:
    order = await get_order(db, order_id)
    if not order:
        return "Pesanan tidak ditemukan."
    if order["status"] in ("processing", "completed", "submitted"):
        return "Pesanan sudah dikirim ke SekaliPay dan tidak dapat dibatalkan dari bot."
    await db.execute(
        "UPDATE skp_orders SET status = 'canceled', updated_at = ? WHERE id = ?",
        (utc_iso(), int(order_id)),
    )
    return "Pesanan dibatalkan."


def is_postpaid(order: Mapping[str, Any]) -> bool:
    """True bila pesanan termasuk tagihan pascabayar (butuh inquiry)."""

    process = str(order.get("order_process") or "").lower()
    return process in ("postpaid", "pascabayar", "ppob", "inquiry") or (
        group_key(str(order.get("category_name") or "")) == "tagihan"
    )


def _postpaid_target(order: Mapping[str, Any]) -> str:
    target = _json_load(order.get("target"), {})
    if not isinstance(target, dict):
        return ""
    for key, value in target.items():
        if field_kind(str(key)) == "target" and clean_text(value, 200):
            return clean_text(value, 200)
    return ""


def _cart(order: Mapping[str, Any]) -> "dict[str, Any]":
    target = _json_load(order.get("target"), {})
    if not isinstance(target, dict):
        target = {}
    fields = normalize_fields(order.get("required_fields"))
    process = str(order.get("order_process") or "").lower()
    zone_key = ""
    provider_qty = ""
    comment_value = ""
    values: "list[str]" = []
    for field in fields:
        key = field["key"]
        value = clean_text(target.get(key, ""), 200)
        kind = field_kind(key)
        if kind == "zone" and not zone_key:
            zone_key = key
        elif kind == "provider_qty":
            provider_qty = value
        elif kind == "comment" and process == "smm" and not comment_value:
            comment_value = value
        else:
            values.append(value)
    main_value = values[0] if values else ""
    cart: "dict[str, Any]" = {
        "item_id": _int(order.get("item_id")) or order.get("item_id"),
        "quantity": int(order.get("quantity") or 1),
    }
    if process == "smm":
        # Dokumentasi SMM: note wajib JSON {target, opt_smm[], comment_smm}.
        # Field tambahan masuk opt_smm; comment_smm hanya untuk layanan komentar.
        cart["note"] = _json_dump(
            {
                "target": main_value,
                "opt_smm": [value for value in values[1:] if value],
                "comment_smm": comment_value,
            }
        )
    elif provider_qty:
        payload = {"target": main_value, "provider_qty": _int(provider_qty)}
        if zone_key:
            payload["zone_id"] = clean_text(target.get(zone_key, ""), 60)
        cart["note"] = _json_dump(payload)
    else:
        # Produk biasa/H2H: note berisi tujuan utama saja (maks 50 karakter),
        # sedangkan zone/server dikirim di field terpisah carts.*.zone_id.
        note = "|".join(part for part in values if part) or main_value
        cart["note"] = note[:NOTE_LIMIT]
        if zone_key:
            cart["zone_id"] = clean_text(target.get(zone_key, ""), 60)
    return cart


def _result_text(data: Mapping[str, Any]) -> "tuple[str, str]":
    """Ambil hasil lisensi/H2H/SMM dan status dispatch dari data transaksi.

    Reseller API mengirim ``h2h_results`` dan ``smm_results`` sebagai array
    di level atas respons (sejajar dengan ``data``), jadi keduanya dicocokkan
    ke item lewat ``variant_id``.
    """

    lines: "list[str]" = []
    dispatch = clean_text(data.get("dispatch_status") or "", 20)
    items = data.get("items") if isinstance(data.get("items"), list) else []
    top_h2h = data.get("h2h_results")
    top_smm = data.get("smm_results")

    def _rows(raw: Any) -> "list[dict[str, Any]]":
        if isinstance(raw, dict):
            return [raw]
        if isinstance(raw, list):
            return [row for row in raw if isinstance(row, dict)]
        return []

    def _matched(raw: Any, item: Mapping[str, Any], index: int) -> "list[dict[str, Any]]":
        rows = _rows(raw)
        if not rows:
            return []
        variant = str(item.get("variant_id") or item.get("item_id") or "").strip()
        if variant:
            found = [
                row for row in rows
                if str(row.get("variant_id") or "").strip() == variant
            ]
            if found:
                return found
        if len(items) == 1:
            return rows
        if 0 <= index < len(rows) and len(rows) == len(items):
            return [rows[index]]
        return []

    def _add_results(item: Mapping[str, Any], index: int) -> None:
        nonlocal dispatch
        if item.get("dispatch_status"):
            dispatch = clean_text(item.get("dispatch_status"), 20)
        for h2h in _matched(item.get("h2h_results") or top_h2h, item, index):
            if h2h.get("dispatch_status"):
                dispatch = clean_text(h2h.get("dispatch_status"), 20)
            if h2h.get("sn"):
                lines.append(f"SN: {clean_text(h2h.get('sn'), 200)}")
            message = h2h.get("log_message") or h2h.get("dispatch_message")
            if message:
                lines.append(f"Status provider: {clean_text(message, 200)}")
            units = h2h.get("units")
            if isinstance(units, list):
                for unit in units:
                    if isinstance(unit, dict) and unit.get("sn"):
                        lines.append(
                            f"Unit {unit.get('unit') or '-'}: {clean_text(unit.get('sn'), 120)}"
                            f" ({clean_text(unit.get('dispatch_status') or '', 30)})"
                        )
        for smm in _matched(item.get("smm_results") or top_smm, item, index):
            parts = [
                f"Status: {clean_text(smm.get('status'), 40)}" if smm.get("status") else "",
                f"Awal: {smm.get('start_count')}" if smm.get("start_count") is not None else "",
                f"Sisa: {smm.get('remains')}" if smm.get("remains") is not None else "",
                f"Terkirim: {smm.get('delivered_count')}"
                if smm.get("delivered_count") is not None
                else "",
                f"Refund: {format_rupiah(smm.get('refund_amount'))}"
                if _int(smm.get("refund_amount")) > 0
                else "",
            ]
            text = " | ".join(part for part in parts if part)
            if text:
                lines.append(f"SMM: {text}")

    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        license_value = item.get("product_license") or item.get("license")
        if license_value:
            if isinstance(license_value, (dict, list)):
                license_value = _json_dump(license_value)
            lines.append(f"Lisensi/Produk: {clean_text(license_value, 800)}")
        note = item.get("seller_note")
        if note:
            lines.append(f"Catatan penjual: {clean_text(note, 400)}")
        _add_results(item, index)
    if not items:
        # Respons sebagian hanya berisi hasil tanpa array items.
        _add_results({}, 0)
    return "\n".join(lines)[:2500], dispatch


async def _deliver(bot, db: Database, order: Mapping[str, Any], message: str) -> None:
    if not bot:
        return
    try:
        await notify.send(
            bot,
            int(order["user_telegram_id"]),
            message,
            None,
        )
    except Exception:  # noqa: BLE001 - notifikasi gagal tidak membatalkan order
        logger.exception("Gagal mengirim notifikasi SKP %s.", order.get("invoice"))
    await db.execute(
        "UPDATE skp_orders SET result_text = ?, updated_at = ? WHERE id = ?",
        (message[:3000], utc_iso(), int(order["id"])),
    )


async def _apply_trx(
    db: Database, bot, order: Mapping[str, Any], data: Mapping[str, Any], source: str
) -> "dict[str, Any]":
    status = clean_text(data.get("status") or "", 20).lower()
    dispatch = clean_text(data.get("dispatch_status") or "", 20).lower()
    result, extracted_dispatch = _result_text(data)
    if not dispatch:
        dispatch = extracted_dispatch.lower()
    invoice = clean_text(data.get("invoice") or "", 80)
    update_status = str(order.get("status"))
    if status in PAID_TRX:
        update_status = "completed" if status == "completed" or dispatch == "completed" else "processing"
    elif status in FAILED_TRX:
        update_status = "canceled" if status in ("canceled", "cancelled") else "failed"
    elif status == "pending" or (source == "submit" and not status):
        # Transaksi yang sudah dikirim tetapi masih pending harus masuk antrean
        # polling (status processing), bukan tetap paid/submit_failed.
        if source == "submit" or str(order.get("status")) in (
            "processing",
            "submitting",
            "paid",
            "submit_failed",
        ):
            update_status = "processing"
    if dispatch in ("completed", "partial"):
        update_status = "completed" if dispatch == "completed" else "partial"
    if dispatch == "failed" and status not in PAID_TRX:
        update_status = "failed"

    await db.execute(
        "UPDATE skp_orders SET status = ?, trx_status = ?, dispatch_status = ?, "
        "sekalipay_invoice = COALESCE(NULLIF(?, ''), sekalipay_invoice), "
        "result_text = CASE WHEN ? <> '' THEN ? ELSE result_text END, "
        "seller_note = COALESCE(?, seller_note), updated_at = ? WHERE id = ?",
        (
            update_status,
            status or str(order.get("trx_status") or ""),
            dispatch,
            invoice,
            result,
            result,
            clean_text(data.get("seller_note") or "", 500) or None,
            utc_iso(),
            int(order["id"]),
        ),
    )
    fresh = await get_order(db, int(order["id"]))
    if not fresh:
        return {}
    notify_status = {
        "processing": "⏳ <b>PESANAN DIPROSES</b>",
        "completed": "✅ <b>PESANAN BERHASIL</b>",
        "partial": "⚠️ <b>PESANAN SELESAI SEBAGIAN</b>",
        "failed": "❌ <b>PESANAN GAGAL</b>",
        "canceled": "🚫 <b>PESANAN DIBATALKAN</b>",
        "refunded": "💸 <b>PESANAN DI-REFUND</b>",
    }
    if update_status in notify_status and (
        update_status != str(order.get("status")) or result
    ):
        body = [
            notify_status[update_status],
            "",
            f"Invoice: <code>{fresh['invoice']}</code>",
            f"Produk: {fresh['product_name']} — {fresh['variant_name']}",
            f"Status: {status or update_status}",
        ]
        if result:
            body.extend(["", result])
        body.append("")
        body.append("Terima kasih telah berbelanja di PENELSSMSTORE.")
        await _deliver(bot, db, fresh, "\n".join(body))
    return fresh


async def submit_order(bot, db: Database, order_id: int) -> "tuple[bool, str]":
    """Kirim pesanan lunas ke ``POST /v1/trx`` memakai ref_id tetap."""

    order = await get_order(db, order_id)
    if not order:
        return False, "Pesanan tidak ditemukan."
    if order["status"] not in ("paid", "submitting", "submit_failed"):
        return False, "Pesanan belum lunas atau sudah dikirim."
    # 'submitting' hanya boleh diambil lagi setelah 120 detik agar dua
    # pemanggil bersamaan tidak pernah mengirim POST /v1/trx dua kali.
    stale = utc_iso(now_utc() - timedelta(seconds=120))
    claimed = await db.execute(
        "UPDATE skp_orders SET status = 'submitting', updated_at = ? "
        "WHERE id = ? AND (status IN ('paid', 'submit_failed') "
        "OR (status = 'submitting' AND updated_at <= ?))",
        (utc_iso(), int(order_id), stale),
    )
    if not claimed:
        return False, "Pesanan sedang diproses proses lain."
    cart = _cart(order)
    try:
        client = await build_client(db)
        try:
            if is_postpaid(order):
                # Tagihan wajib inquiry dulu; nominal final diambil dari server.
                target = _postpaid_target(order)
                if not target:
                    raise SekalipayResellerError(
                        "Nomor/ID pelanggan tagihan kosong.", "REQUIRED_FIELD_MISSING"
                    )
                info = await asyncio.to_thread(
                    client.inquiry, order["item_id"], target
                )
                token = clean_text(info.get("inquiry_token") or "", 120)
                total = _int(info.get("total") or info.get("bill_amount"), 0)
                if not token:
                    raise SekalipayResellerError(
                        "Token inquiry tagihan tidak diterima.",
                        "POSTPAID_INQUIRY_FAILED",
                    )
                if total > _int(order.get("sell_price"), 0):
                    raise SekalipayResellerError(
                        "Tagihan "
                        f"{format_rupiah(total)} lebih besar dari pembayaran "
                        f"{format_rupiah(order.get('sell_price'))}.",
                        "POSTPAID_BILL_CHANGED",
                    )
                cart["quantity"] = 1
                cart["note"] = target
                cart["inquiry_token"] = token
                await db.execute(
                    "UPDATE skp_orders SET admin_note = ?, updated_at = ? WHERE id = ?",
                    (
                        clean_text(
                            "Tagihan "
                            f"{info.get('nama') or '-'} | {info.get('periode') or '-'} | "
                            f"{format_rupiah(total)}",
                            200,
                        ),
                        utc_iso(),
                        int(order["id"]),
                    ),
                )
            payload = {"ref_id": order["ref_id"], "carts": [cart]}
            data = await asyncio.to_thread(client.create_transaction, payload)
        finally:
            client.close()
    except SekalipayResellerError as exc:
        code = str(exc.code or "").upper()
        if code in ("REF_ID_ALREADY_EXIST", "REQUEST_TIMEOUT", "TRANSACTION_NOT_FOUND", "TRX_NOT_FOUND"):
            ok, message = await refresh_order(bot, db, order_id, notify_user=False)
            return ok, f"{error_message(exc)} {message}"
        await db.execute(
            "UPDATE skp_orders SET status = 'submit_failed', admin_note = ?, updated_at = ? WHERE id = ?",
            (error_message(exc)[:400], utc_iso(), int(order_id)),
        )
        hint = ""
        if code == "BALANCE_IS_INSUFFICIENT":
            hint = "\nBuka pesanan → 💳 Top Up Saldo. Pesanan dikirim otomatis setelah saldo masuk."
        await notify.notify_admins(
            bot,
            f"⚠️ <b>Gagal kirim pesanan SKP</b>\nInvoice: <code>{order['invoice']}</code>\n"
            f"Error: {error_message(exc)}{hint}",
        )
        return False, error_message(exc)
    await db.execute(
        "UPDATE skp_orders SET submitted_at = ?, order_process = COALESCE(NULLIF(?, ''), order_process), "
        "updated_at = ? WHERE id = ?",
        (utc_iso(), clean_text(data.get("order_process") or "", 20), utc_iso(), int(order_id)),
    )
    fresh = await _apply_trx(db, bot, order, data, "submit")
    return True, f"Pesanan dikirim. Status SekaliPay: {fresh.get('trx_status') or '-'}."


async def refresh_order(
    bot, db: Database, order_id: int, notify_user: bool = True
) -> "tuple[bool, str]":
    order = await get_order(db, order_id)
    if not order:
        return False, "Pesanan tidak ditemukan."
    try:
        client = await build_client(db)
        try:
            data = await asyncio.to_thread(client.transaction, order["ref_id"])
        finally:
            client.close()
    except SekalipayResellerError as exc:
        return False, error_message(exc)
    fresh = await _apply_trx(db, bot, order, data, "poll")
    return True, f"Status terbaru: {fresh.get('status')} / {fresh.get('trx_status') or '-'}"


async def poll_pending(bot, db: Database) -> int:
    """Rekonsiliasi pesanan yang sudah dikirim tetapi belum final."""

    cutoff = utc_iso(now_utc() - timedelta(seconds=25))
    rows = await db.fetchall(
        "SELECT id FROM skp_orders WHERE status IN ('processing', 'submitting', 'submit_failed') "
        "AND updated_at <= ? ORDER BY updated_at ASC LIMIT 5",
        (cutoff,),
    )
    changed = 0
    for row in rows:
        try:
            ok, _ = await refresh_order(bot, db, int(row["id"]))
            if ok:
                changed += 1
        except Exception:  # noqa: BLE001 - satu pesanan gagal, lanjut
            logger.exception("Sinkronisasi SKP %s gagal.", row["id"])
    return changed


# -------------------------------------------------------------- top up saldo
def _topup_link(data: Mapping[str, Any]) -> str:
    """Link bayar atau QR dari respons top up; kosong bila belum siap."""

    return str(
        data.get("payment_link")
        or data.get("payment_url")
        or data.get("qr_link")
        or ""
    ).strip()


_TOPUP_FIELDS = (
    "payment_link",
    "payment_url",
    "qr_link",
    "invoice",
    "amount",
    "price",
    "fees",
    "expired_at",
    "expires_at",
)


def _merge_topup(target: "dict[str, Any]", extra: Mapping[str, Any]) -> None:
    """Isi field yang belum ada di ``target`` dari respons berikutnya."""

    if not isinstance(extra, Mapping):
        return
    for key in _TOPUP_FIELDS:
        value = extra.get(key)
        if value not in (None, "", 0) and not target.get(key):
            target[key] = value
    # Samakan nama field supaya bisa disimpan ke kolom skp_topups.
    if not target.get("payment_link") and target.get("payment_url"):
        target["payment_link"] = target["payment_url"]
    if not target.get("expired_at") and target.get("expires_at"):
        target["expired_at"] = target["expires_at"]


def _topup_detail(client: SekalipayResellerClient, ref_id: str) -> "dict[str, Any]":
    """Ambil link/QR top up yang sudah terbit (detail transaksi atau daftar)."""

    found: "dict[str, Any]" = {}
    try:
        data = client.transaction(ref_id)
        if isinstance(data, dict):
            _merge_topup(found, data)
    except SekalipayResellerError:
        pass
    if _topup_link(found):
        return found
    try:
        rows = client.transactions(1, 100)
    except SekalipayResellerError:
        return found
    if isinstance(rows, dict):
        rows = rows.get("transactions")
    if not isinstance(rows, list):
        return found
    for entry in rows:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("ref_id") or "").strip() == ref_id:
            _merge_topup(found, entry)
            break
    return found


async def refresh_topup(db: Database, row: Mapping[str, Any]) -> "dict[str, Any]":
    """Coba lengkapi link/QR top up yang masih kosong memakai ref_id tetap."""

    ref_id = str(row.get("ref_id") or "").strip()
    if not ref_id:
        return dict(row)
    if _topup_link(row):
        return dict(row)
    merged = dict(row)
    try:
        client = await build_client(db)
        try:
            try:
                again = await asyncio.to_thread(
                    client.topup,
                    ref_id,
                    str(row.get("code") or ""),
                    _int(row.get("price") or row.get("amount")),
                )
                if isinstance(again, dict):
                    _merge_topup(merged, again)
            except SekalipayResellerError as exc:
                if str(exc.code or "").upper() != "REF_ID_ALREADY_EXIST":
                    logger.info("Ulangi top up SKP %s gagal: %s", ref_id, error_message(exc))
            if not _topup_link(merged):
                detail = await asyncio.to_thread(_topup_detail, client, ref_id)
                _merge_topup(merged, detail)
        finally:
            client.close()
    except Exception:  # noqa: BLE001 - link belum siap bukan error fatal
        logger.warning("Gagal melengkapi link top up SKP %s.", ref_id, exc_info=True)
        return dict(row)
    changes = {
        key: merged.get(key)
        for key in ("payment_link", "qr_link", "invoice", "amount", "price", "fees", "expired_at")
        if merged.get(key) != row.get(key) and str(merged.get(key) or "") != str(row.get(key) or "")
    }
    if changes:
        sets = ", ".join(f"{key} = ?" for key in changes)
        await db.execute(
            f"UPDATE skp_topups SET {sets}, updated_at = ? WHERE ref_id = ?",
            list(changes.values()) + [utc_iso(), ref_id],
        )
        fresh = await get_topup(db, ref_id)
        if fresh:
            return fresh
    return merged


async def get_topup(db: Database, ref_id: str) -> "dict[str, Any] | None":
    return await db.fetchone("SELECT * FROM skp_topups WHERE ref_id = ?", (ref_id,))

_TOPUP_LOCK = asyncio.Lock()


async def create_topup(
    db: Database,
    code: str,
    amount: int,
    order_id: "int | None" = None,
    actor_id: "int | None" = None,
    channel_row: "Mapping[str, Any] | None" = None,
) -> "dict[str, Any]":
    """Buat invoice top up saldo. Channel dan nominal divalidasi ke API.

    Satu pesanan hanya punya satu invoice aktif: invoice pending dipakai ulang
    agar pembayaran tidak dobel. ``ref_id`` dibuat sekali dan tidak diganti
    saat percobaan ulang.
    """

    amount = _int(amount)
    code = clean_text(code, 60)
    # Batas nominal dibaca dari channel (minimum/maximum /v1/balance/channels),
    # bukan angka tetap. Di sini hanya tolak nominal yang tidak masuk akal.
    if amount <= 0:
        raise SekalipayResellerError(
            "Nominal top up tidak valid.", "INVALID_AMOUNT"
        )
    async with _TOPUP_LOCK:
        if order_id:
            existing = await db.fetchone(
                "SELECT * FROM skp_topups WHERE order_id = ? "
                "AND status IN ('pending', 'awaiting_payment') "
                "ORDER BY id DESC LIMIT 1",
                (int(order_id),),
            )
            if existing:
                expired = parse_dt(existing.get("expired_at"))
                if expired is not None and expired <= now_utc():
                    # Tagihan lama sudah lewat batas waktu: jangan ditampilkan lagi.
                    await _expire_topup(db, existing)
                else:
                    if not _topup_link(existing):
                        existing = await refresh_topup(db, existing)
                    return existing
        client = await build_client(db)
        try:
            channel = dict(channel_row or {})
            if not channel:
                channels = await asyncio.to_thread(client.channels)
                channel = next(
                    (row for row in channels if str(row.get("service")) == code),
                    {},
                )
            if not channel or str(channel.get("status") or "").lower() != "on":
                raise SekalipayResellerError(
                    "Channel pembayaran tidak aktif.", "CODE_NOT_FOUND_OR_INACTIVE"
                )
            minimum = _int(channel.get("minimum"))
            maximum = _int(channel.get("maximum"))
            if minimum and amount < minimum:
                raise SekalipayResellerError(
                    f"Nominal minimal {format_rupiah(minimum)}.",
                    f"AMOUNT_MINIMUM_IS_{minimum}",
                )
            if maximum and amount > maximum:
                raise SekalipayResellerError(
                    f"Nominal maksimal {format_rupiah(maximum)}.",
                    f"AMOUNT_MAXIMUM_IS_{maximum}",
                )
            stamp = now_utc().strftime("%y%m%d%H%M%S")
            ref_id = f"PSSM-TOPUP-{stamp}-{secrets.token_hex(2).upper()}"
            data = await asyncio.to_thread(client.topup, ref_id, code, amount)
            # Link/QR bisa null pada respons pertama. Ulangi dengan ref_id yang
            # sama (idempoten) dan cek detail transaksi; jangan buat ref baru.
            for attempt in range(3):
                if _topup_link(data):
                    break
                stop = False
                if attempt:
                    await asyncio.sleep(2)
                    try:
                        again = await asyncio.to_thread(
                            client.topup, ref_id, code, amount
                        )
                        if isinstance(again, dict):
                            _merge_topup(data, again)
                    except SekalipayResellerError as exc:
                        code_err = str(exc.code or "").upper()
                        logger.info(
                            "Ulangi top up SKP %s gagal: %s",
                            ref_id,
                            error_message(exc),
                        )
                        # Hanya gangguan/timeout yang aman diulang; batas
                        # harian dan channel nonaktif akan gagal sama terus.
                        stop = code_err not in (
                            "REF_ID_ALREADY_EXIST",
                            "REQUEST_TIMEOUT",
                            "INTERNAL_SERVER_ERROR",
                            "CONNECTION_ERROR",
                        )
                if stop or not _topup_link(data):
                    detail = await asyncio.to_thread(_topup_detail, client, ref_id)
                    _merge_topup(data, detail)
                if stop:
                    break
        finally:
            client.close()
        now = utc_iso()
        link = str(data.get("payment_link") or data.get("payment_url") or "")
        qr_link = str(data.get("qr_link") or "")
        await db.execute(
            "INSERT INTO skp_topups(ref_id, invoice, code, amount, price, fees, "
            "status, payment_link, qr_link, expired_at, order_id, created_by, "
            "created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                ref_id,
                clean_text(data.get("invoice") or "", 80),
                code,
                _int(data.get("amount"), amount),
                _int(data.get("price"), amount),
                _int(data.get("fees")),
                clean_text(data.get("status") or "pending", 20),
                link,
                qr_link,
                clean_text(
                    data.get("expired_at") or data.get("expires_at") or "", 40
                ),
                int(order_id) if order_id else None,
                int(actor_id) if actor_id else None,
                now,
                now,
            ),
        )
        await db.audit(actor_id, "skp_topup", f"{code} {amount} {ref_id}")
        row = await get_topup(db, ref_id)
        return row or {}


def _topup_entries(data: Mapping[str, Any]) -> "list[dict[str, Any]]":
    rows = data.get("data") if isinstance(data, Mapping) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _matches_credit(entries: "list[dict[str, Any]]", row: Mapping[str, Any]) -> bool:
    """Cocokkan mutasi kredit topup dengan invoice/ref_id lokal."""

    invoice = str(row.get("invoice") or "").strip()
    ref_id = str(row.get("ref_id") or "").strip()
    for entry in entries:
        if invoice and str(entry.get("invoice") or "").strip() == invoice:
            return True
        if ref_id and str(entry.get("ref_id") or "").strip() == ref_id:
            return True
    return False


async def _mark_order_paid(db: Database, order_id: int) -> None:
    now = utc_iso()
    await db.execute(
        "UPDATE skp_orders SET status = 'paid', paid_at = ?, updated_at = ? "
        "WHERE id = ? AND status IN ('waiting_payment', 'waiting_verification')",
        (now, now, int(order_id)),
    )


async def _credit_topup(db: Database, bot: Any, row: Mapping[str, Any]) -> bool:
    """Klaim kredit top up sekali, lalu kirim pesanan terkait otomatis."""

    now = utc_iso()
    ref_id = str(row.get("ref_id") or "")
    won = await db.execute(
        "UPDATE skp_topups SET status = 'paid', credited_at = ?, updated_at = ? "
        "WHERE ref_id = ? AND status IN ('pending', 'awaiting_payment')",
        (now, now, ref_id),
    )
    if not won:
        return False
    if bot is not None:
        await notify.notify_admins(
            bot,
            "✅ <b>Top up SekaliPay masuk</b>\n"
            f"ref_id: <code>{ref_id}</code>\n"
            f"Saldo masuk: {format_rupiah(row.get('price'))}",
        )
    order_id = _int(row.get("order_id"))
    if order_id:
        await _mark_order_paid(db, order_id)
        if bot is not None:
            await submit_order(bot, db, order_id)
    return True


async def _expire_topup(db: Database, row: Mapping[str, Any]) -> None:
    await db.execute(
        "UPDATE skp_topups SET status = 'expired', updated_at = ? "
        "WHERE ref_id = ? AND status IN ('pending', 'awaiting_payment')",
        (utc_iso(), str(row.get("ref_id") or "")),
    )


async def check_topup(
    db: Database, ref_id: str, bot: Any = None
) -> "tuple[str, str]":
    """Cocokkan kredit top up di mutasi saldo. Kirim pesanan terkait bila ada."""

    row = await get_topup(db, ref_id)
    if not row:
        return "missing", "Invoice top up tidak ditemukan."
    status = str(row.get("status") or "pending").lower()
    if status in {"paid", "credited"}:
        return "paid", "Top up sudah masuk saldo."
    if status in {"expired", "canceled", "cancelled", "failed"}:
        return status, "Invoice top up sudah tidak aktif. Pilih channel lagi."
    row = await refresh_topup(db, row)
    client = await build_client(db)
    try:
        data = await asyncio.to_thread(client.mutations, 1, 100, "credit", "topup")
    finally:
        client.close()
    if _matches_credit(_topup_entries(data), row):
        claimed = await _credit_topup(db, bot, row)
        return (
            "paid",
            "Top up masuk saldo. Pesanan dikirim otomatis."
            if claimed
            else "Top up sudah tercatat.",
        )
    expired = parse_dt(row.get("expired_at"))
    if expired is not None and expired <= now_utc():
        await _expire_topup(db, row)
        return "expired", "Invoice top up sudah kedaluwarsa. Pilih channel lagi."
    return "pending", "Pembayaran belum masuk. Tunggu sebentar lalu cek lagi."


async def poll_topups(bot: Any, db: Database, limit: int = 15) -> int:
    """Polling kredit top up terbuka dengan satu panggilan mutasi."""

    cutoff = utc_iso(now_utc() - timedelta(days=2))
    rows = await db.fetchall(
        "SELECT * FROM skp_topups WHERE status IN ('pending', 'awaiting_payment') "
        "AND created_at >= ? ORDER BY created_at ASC LIMIT ?",
        (cutoff, int(limit)),
    )
    if not rows:
        return 0
    client = await build_client(db)
    try:
        data = await asyncio.to_thread(client.mutations, 1, 100, "credit", "topup")
    finally:
        client.close()
    entries = _topup_entries(data)
    changed = 0
    for row in rows:
        try:
            if _matches_credit(entries, row):
                if await _credit_topup(db, bot, row):
                    changed += 1
                continue
            expired = parse_dt(row.get("expired_at"))
            if expired is not None and expired <= now_utc():
                await _expire_topup(db, row)
        except Exception:  # noqa: BLE001 - satu invoice gagal, lanjut
            logger.exception("Cek top up SKP gagal.", row.get("ref_id"))
    await _refresh_pending_links(db, cutoff)
    return changed


async def _refresh_pending_links(db: Database, cutoff: str, limit: int = 5) -> None:
    """Lengkapi link/QR top up pending yang belum siap.

    Urutan ``updated_at`` membuat giliran berputar: baris yang baru dicoba
    pindah ke belakang, jadi baris lain tidak tertahan selamanya.
    """

    rows = await db.fetchall(
        "SELECT * FROM skp_topups WHERE status IN ('pending', 'awaiting_payment') "
        "AND created_at >= ? AND COALESCE(payment_link, '') = '' "
        "AND COALESCE(qr_link, '') = '' ORDER BY updated_at ASC LIMIT ?",
        (cutoff, int(limit) * 4),
    )
    now = now_utc()
    tried = 0
    for row in rows:
        if tried >= limit:
            break
        expired = parse_dt(row.get("expired_at"))
        if expired is not None and expired <= now:
            continue
        tried += 1
        ref_id = str(row.get("ref_id") or "")
        try:
            await refresh_topup(db, row)
        except Exception:  # noqa: BLE001 - satu invoice gagal, lanjut
            logger.exception("Refresh link top up SKP gagal: %s", ref_id)
        finally:
            await db.execute(
                "UPDATE skp_topups SET updated_at = ? WHERE ref_id = ?",
                (utc_iso(), ref_id),
            )


# -------------------------------------------------------------------- webhook
def webhook_status(data: Mapping[str, Any], event: str) -> str:
    if event == "order.item.sent":
        return "item.sent"
    if event == "webhook.test":
        return "test"
    return clean_text(data.get("status") or "", 40)


async def ingest_webhook(
    db: Database, bot, payload: Mapping[str, Any]
) -> "tuple[int, str]":
    """Simpan event idempoten lalu perbarui pesanan. Kembalikan (HTTP, pesan).

    Reseller API tidak memakai secret key atau signature. Keaslian event
    diperiksa dari ``ref_id`` yang harus ada di tabel ``skp_orders``.
    """

    event = clean_text(payload.get("event") or "", 60)
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    if event == "webhook.test":
        await db.execute(
            "INSERT OR IGNORE INTO skp_webhook_events(fingerprint, event, payload, created_at) "
            "VALUES(?,?,?,?)",
            ("test|" + utc_iso(), event, _json_dump(payload)[:4000], utc_iso()),
        )
        return 200, "Test webhook diterima."
    ref_id = clean_text(data.get("ref_id") or "", 80)
    invoice = clean_text(data.get("invoice") or "", 80)
    status = webhook_status(data, event)
    item_key = ""
    items = data.get("items")
    if isinstance(items, list) and items and isinstance(items[0], dict):
        item_key = clean_text(items[0].get("variant_id") or items[0].get("item_id") or "", 40)
    fingerprint = f"{event}|{ref_id}|{invoice}|{status}|{item_key}"
    inserted = await db.execute(
        "INSERT OR IGNORE INTO skp_webhook_events(fingerprint, event, ref_id, invoice, "
        "payload, created_at) VALUES(?,?,?,?,?,?)",
        (fingerprint, event, ref_id, invoice, _json_dump(payload)[:4000], utc_iso()),
    )
    if not inserted:
        return 200, "Event duplikat."
    order = await db.fetchone("SELECT * FROM skp_orders WHERE ref_id = ?", (ref_id,))
    if order is None:
        await db.execute(
            "UPDATE skp_webhook_events SET error = ?, processed = 1, processed_at = ? "
            "WHERE fingerprint = ?",
            ("Pesanan tidak ditemukan", utc_iso(), fingerprint),
        )
        return 200, "Event dicatat (pesanan tidak dikenal)."
    if bot is not None:
        # Tanpa signature: jangan percaya isi payload. Ambil status asli dari API.
        await refresh_order(bot, db, int(order["id"]))
    else:
        await _apply_trx(db, bot, order, data, "webhook")
    await db.execute(
        "UPDATE skp_webhook_events SET processed = 1, processed_at = ? WHERE fingerprint = ?",
        (utc_iso(), fingerprint),
    )
    return 200, "Event diproses."


__all__ = [
    "available_filters",
    "catalog_groups",
    "catalog_total",
    "check_connection",
    "compare_price",
    "create_order",
    "filter_chips",
    "filter_label",
    "group_info",
    "group_variants",
    "parse_amount",
    "process_badge",
    "stock_text",
    "error_message",
    "get_order",
    "ingest_webhook",
    "is_configured",
    "mark_claimed",
    "normalize_fields",
    "payment_text",
    "poll_pending",
    "refresh_order",
    "sale_categories",
    "sale_products",
    "sale_variants",
    "sell_price",
    "submit_order",
    "sync_catalog",
    "user_orders",
    "validate_account",
    "variant",
    "validation_available",
    "cancel_order",
]


async def validate_account(
    db: Database, item_id: Any, customer_id: str, zone_id: str = ""
) -> "tuple[bool, str]":
    try:
        client = await build_client(db)
        try:
            data = await asyncio.to_thread(client.validate, item_id, customer_id, zone_id)
        finally:
            client.close()
    except SekalipayResellerError as exc:
        code = str(exc.code or "").upper()
        if code == "VALIDATION_SERVICE_UNAVAILABLE":
            return False, "Layanan cek ID sedang terganggu. Coba lagi nanti."
        if code == "NOT_FOUND":
            return False, "ID tidak ditemukan. Periksa kembali data akun."
        if code == "ZONE_ID_REQUIRED":
            return False, "Zone/Server ID wajib diisi."
        if code == "VALIDATION_NOT_AVAILABLE":
            return False, "Produk ini tidak mendukung cek ID."
        return False, error_message(exc)
    name = (
        data.get("display_name")
        or data.get("account_name")
        or data.get("name")
        or ""
    )
    region = data.get("region") or ""
    text = f"Akun: <b>{name or 'ditemukan'}</b>"
    if region:
        text += f"\nRegion: {region}"
    return True, text
