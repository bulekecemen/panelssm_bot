"""Deposit otomatis lewat Atlantic Pedia (atlantich2h.com).

Alur:

1. ``POST /deposit/metode`` diambil dan di-cache di ``atlantic_methods``
   (QRIS, transfer bank, e-wallet, Virtual Account). Pembeli memilih metode,
   lalu bot membuat deposit lewat ``POST /deposit/create``.
2. Job ``atlantic_sync`` memeriksa ``POST /deposit/status`` secara berkala.
3. Saat status menjadi ``success``, pembayaran diverifikasi otomatis tanpa
   admin, lalu pesanan diteruskan ke provider seperti pembayaran manual yang
   disetujui.

Status pembayaran selalu dikonfirmasi lewat API (bukan payload webhook), karena
hosting VPS/Pterodactyl/Termux umumnya tidak punya domain HTTPS publik. Webhook
opsional hanya mencatat event setelah signature md5(username) valid.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import importlib.util
import logging
import struct
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from config import (
    HTTP_TIMEOUT,
    ATLANTIC_API_KEY,
    ATLANTIC_BASE_URL,
    ATLANTIC_TIMEZONE,
    RECEIPT_DIR,
)
from database import Database
from utils import secretbox
from utils.helpers import esc, fmt_deadline, format_rupiah, now_utc, parse_dt, utc_iso

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://atlantich2h.com"
# Atlantic mengirim created_at/expired_at tanpa zona waktu, memakai WIB.
DEFAULT_GATEWAY_TIMEZONE = ATLANTIC_TIMEZONE
GATEWAY_TIMEZONE_FALLBACK = timezone(timedelta(hours=7))
# Status pesanan yang masih boleh dilunasi otomatis.
PAYABLE_STATUSES = ("pending_payment", "rejected", "resend_requested")
# Status Atlantic yang menutup transaksi tanpa pembayaran.
CLOSED_STATUSES = ("expired", "cancelled", "canceled", "cancel", "failed")
# Jenis metode deposit yang dikenal bot.
METHOD_TYPE_LABELS = {
    "qris": "QRIS",
    "bank": "Transfer Bank",
    "ewallet": "E-Wallet",
    "va": "Virtual Account",
}
# Nama field QRIS pada response Atlantic. Beberapa versi API memakai nama
# berbeda, jadi string QRIS dan URL gambar sama-sama dibaca.
QR_TEXT_FIELDS = ("qr_string", "qris", "qr_code", "qris_payload")
QR_IMAGE_FIELDS = ("qr_image", "qr_image_url", "qris_url", "qr_url", "qr_link")
STATUS_LABELS = {
    "pending": "Menunggu pembayaran",
    "processing": "Sedang diproses",
    "paid": "Lunas",
    "success": "Lunas",
    "failed": "Gagal",
    "expired": "Kedaluwarsa",
    "cancelled": "Dibatalkan",
    "canceled": "Dibatalkan",
    "cancel": "Dibatalkan",
}


class AtlanticError(Exception):
    """Kegagalan API Atlantic dengan kode & pesan yang aman ditampilkan."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def api_key(settings: Mapping[str, Any]) -> str:
    """API key Atlantic; nilai terenkripsi di database dibuka di sini."""

    raw = str(settings.get("atlantic_api_key") or ATLANTIC_API_KEY or "").strip()
    return secretbox.unseal(raw).strip() if raw else ""


def clean_api_key(text: object) -> str:
    """Buang spasi dan baris baru dari key hasil salin admin."""

    return "".join(str(text or "").split())


def is_valid_api_key(text: object) -> bool:
    """True bila teks bisa dipakai sebagai API key Atlantic.

    Key Atlantic berupa deretan panjang huruf dan angka tanpa awalan khusus,
    jadi yang diperiksa hanya panjang dan karakter yang bisa dicetak.
    """

    key = clean_api_key(text)
    return 12 <= len(key) <= 512 and key.isprintable()


# Penanda halaman proteksi Cloudflare yang muncul saat IP server diblokir.
CLOUDFLARE_MARKERS = (
    "just a moment",
    "attention required",
    "challenge-platform",
    "cf_chl_opt",
    "__cf_chl",
    "cf-error-details",
    "cloudflare",
)
CLOUDFLARE_BLOCK_MESSAGE = (
    "Koneksi dari server ini diblokir proteksi Cloudflare Atlantic. "
    "Permintaan tidak sampai ke API. Jalankan bot di server atau jaringan lain, "
    "atau minta Atlantic mengizinkan IP server ini. Ini bukan masalah API key."
)


def looks_like_cloudflare_block(text: object) -> bool:
    """True bila teks adalah halaman HTML proteksi Cloudflare."""

    low = str(text or "")[:5000].lower()
    return any(marker in low for marker in CLOUDFLARE_MARKERS)


# Balasan Atlantic saat IP server bot belum masuk daftar IP yang diizinkan.
IP_DENIED_MARKERS = (
    "ip address tidak dikenal",
    "ip tidak dikenal",
    "alamat ip tidak dikenal",
    "ip address not allowed",
    "ip not allowed",
    "unknown ip address",
)


def is_ip_not_allowed(message: object) -> bool:
    """True bila Atlantic menolak karena IP server belum diizinkan."""

    low = str(message or "").lower()
    return any(marker in low for marker in IP_DENIED_MARKERS)


DEPOSIT_UNAVAILABLE_MARKERS = (
    "api deposit tidak tersedia",
    "api deposit not available",
    "deposit tidak tersedia",
    "deposit not available",
)


def deposit_unavailable(message: object) -> bool:
    """True bila akun Atlantic belum mengaktifkan API Deposit."""

    low = str(message or "").lower()
    return any(marker in low for marker in DEPOSIT_UNAVAILABLE_MARKERS)


def access_help(message: object) -> str:
    """Saran untuk kegagalan akses; kosong bila mencoba ulang masih berguna."""

    if deposit_unavailable(message):
        return (
            "⚠️ Akun Atlantic ini belum mengaktifkan <b>API Deposit</b>. "
            "Aktifkan produk Deposit di dashboard Atlantic atau hubungi dukungan "
            "Atlantic. Selama belum aktif, semua metode deposit Atlantic akan "
            "gagal, jadi coba ulang tidak akan menolong."
        )
    if is_ip_not_allowed(message):
        ip = denied_ip(message)
        return (
            "⚠️ IP server bot belum diizinkan Atlantic"
            + (f" (<code>{esc(ip)}</code>)" if ip else "")
            + ". Tambahkan IP itu ke daftar IP yang diizinkan di dashboard "
            "Atlantic. Ini bukan masalah API key."
        )
    low = str(message or "").lower()
    if "credential" in low or "api key" in low or "api_key" in low:
        return (
            "⚠️ Atlantic menolak API key. Periksa key di dashboard Atlantic "
            "(Pengaturan → API Key) dan pastikan langganan masih aktif."
        )
    return ""


def denied_ip(message: object) -> str:
    """Alamat IP yang disebut Atlantic di dalam tanda kurung, atau ``""``."""

    text = str(message or "")
    start = text.find("(")
    if start == -1:
        return ""
    end = text.find(")", start + 1)
    candidate = text[start + 1 : end if end != -1 else len(text)].strip()
    allowed = set("0123456789abcdefABCDEF:.")
    if candidate and all(ch in allowed for ch in candidate):
        if ":" in candidate or "." in candidate:
            return candidate
    return ""


def gateway_enabled(settings: Mapping[str, Any]) -> bool:
    """True bila admin tidak mematikan payment gateway."""

    raw = str(settings.get("atlantic_enabled", "1")).strip().lower()
    return raw not in ("0", "false", "off", "no")


def base_url(settings: Mapping[str, Any]) -> str:
    raw = str(settings.get("atlantic_base_url") or ATLANTIC_BASE_URL or "").strip()
    return (raw or DEFAULT_BASE_URL).rstrip("/")


def is_valid_timezone(name: object) -> bool:
    """True bila ``name`` adalah nama zona IANA yang dikenal, mis. Asia/Jakarta."""

    try:
        ZoneInfo(str(name or "").strip())
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def gateway_timezone(settings: Mapping[str, Any]):
    """Zona waktu timestamp Atlantic; nilai tidak dikenal kembali ke WIB."""

    name = str(settings.get("atlantic_timezone") or "").strip()
    for candidate in (name, DEFAULT_GATEWAY_TIMEZONE):
        if not candidate:
            continue
        try:
            return ZoneInfo(candidate)
        except (ZoneInfoNotFoundError, ValueError):
            continue
    return GATEWAY_TIMEZONE_FALLBACK  # pragma: no cover - server tanpa tzdata


def gateway_timezone_name(settings: Mapping[str, Any]) -> str:
    """Nama zona waktu gateway untuk ditampilkan ke admin."""

    return getattr(gateway_timezone(settings), "key", DEFAULT_GATEWAY_TIMEZONE)


def parse_gateway_dt(
    value: object, settings: Mapping[str, Any]
) -> "datetime | None":
    """Baca timestamp Atlantic; waktu tanpa zona dianggap zona gateway.

    Contoh response ``/deposit/create``: ``"2023-12-26 14:16:19"`` adalah WIB.
    Bila teks sudah memuat zona (``Z`` atau ``+07:00``), zona itu yang dipakai.
    """

    text = str(value if value is not None else "").strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=gateway_timezone(settings))
    return dt


def is_configured(settings: Mapping[str, Any]) -> bool:
    """True bila API key Atlantic sudah tersedia (menu admin atau .env)."""

    return bool(api_key(settings))


def is_ready(settings: Mapping[str, Any]) -> bool:
    """True bila pembayaran otomatis boleh dipakai (aktif dan ada API key)."""

    return gateway_enabled(settings) and is_configured(settings)


def method_type_enabled(settings: Mapping[str, Any], method_type: object) -> bool:
    """True bila admin mengizinkan jenis metode ini tampil ke pembeli."""

    key = "atlantic_type_" + (str(method_type or "qris").strip().lower() or "qris")
    raw = str(settings.get(key, "1")).strip().lower()
    return raw not in ("0", "false", "off", "no")


def signature_matches(username: object, signature: object) -> bool:
    """True bila ``X-ATL-Signature`` sama dengan md5(username) Atlantic.

    Dokumentasi Atlantic memakai username akun sebagai kunci signature. Bila
    username belum diisi admin, semua webhook ditolak agar transaksi tidak
    pernah berubah tanpa bukti yang valid.
    """

    name = str(username or "").strip()
    given = str(signature or "").strip().lower()
    if not name or not given:
        return False
    expected = hashlib.md5(name.encode("utf-8")).hexdigest()
    return hmac.compare_digest(expected, given)


def _int_amount(value: object) -> int:
    """Baca nominal bulat Atlantic (boleh berupa teks berisi titik)."""

    digits = "".join(ch for ch in str(value if value is not None else "") if ch.isdigit())
    return int(digits) if digits else 0


def normalize_method(raw: object) -> "dict[str, Any] | None":
    """Ubah satu item ``/deposit/metode`` menjadi baris cache."""

    if not isinstance(raw, Mapping):
        return None
    metode = str(raw.get("metode") or raw.get("code") or "").strip()
    method_type = str(raw.get("type") or "").strip().lower()
    if not metode or not method_type:
        return None
    status = str(raw.get("status") or "").strip().lower()
    return {
        "metode": metode,
        "type": method_type,
        "name": str(raw.get("name") or metode).strip(),
        "min_amount": _int_amount(raw.get("min")),
        "max_amount": _int_amount(raw.get("max")),
        "fee": _int_amount(raw.get("fee")),
        "fee_percent": str(raw.get("fee_persen") or "0").strip() or "0",
        "status": status,
        "img_url": str(raw.get("img_url") or "").strip() or None,
        "is_active": 1
        if status in ("", "aktif", "active", "on", "1", "true")
        else 0,
    }


async def fetch_methods(
    settings: Mapping[str, Any], method_type: str = "", metode: str = ""
) -> "list[dict[str, Any]]":
    """Ambil metode deposit langsung dari ``POST /deposit/metode``."""

    payload: "dict[str, Any]" = {}
    if method_type:
        payload["type"] = method_type
    if metode:
        payload["metode"] = metode
    data = await _call(settings, "POST", "/deposit/metode", payload)
    items = data.get("items")
    if not isinstance(items, list):
        items = []
    rows = [normalize_method(item) for item in items]
    return [row for row in rows if row is not None]


async def refresh_methods(
    db: Database, settings: Mapping[str, Any], method_type: str = ""
) -> int:
    """Perbarui cache metode deposit; kembalikan jumlah baris yang disimpan."""

    rows = await fetch_methods(settings, method_type)
    now = utc_iso()
    for row in rows:
        await db.execute(
            """
            INSERT INTO atlantic_methods(
                metode, type, name, min_amount, max_amount, fee, fee_percent,
                status, img_url, is_active, updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(metode, type) DO UPDATE SET
                name        = excluded.name,
                min_amount  = excluded.min_amount,
                max_amount  = excluded.max_amount,
                fee         = excluded.fee,
                fee_percent = excluded.fee_percent,
                status      = excluded.status,
                img_url     = excluded.img_url,
                is_active   = excluded.is_active,
                updated_at  = excluded.updated_at
            """,
            (
                row["metode"],
                row["type"],
                row["name"],
                row["min_amount"],
                row["max_amount"],
                row["fee"],
                row["fee_percent"],
                row["status"],
                row["img_url"],
                row["is_active"],
                now,
            ),
        )
    await db.set_setting("atlantic_methods_synced_at", now)
    return len(rows)


async def cached_methods(
    db: Database, settings: Mapping[str, Any], method_type: str = ""
) -> "list[dict[str, Any]]":
    """Metode aktif dari cache, hanya jenis yang diizinkan admin."""

    rows = await db.fetchall(
        "SELECT * FROM atlantic_methods WHERE is_active = 1 ORDER BY type, name, id"
    )
    result: "list[dict[str, Any]]" = []
    for row in rows:
        item = dict(row)
        if method_type and item["type"] != method_type:
            continue
        if not method_type_enabled(settings, item["type"]):
            continue
        result.append(item)
    return result


async def method_by_id(db: Database, method_id: int) -> "dict[str, Any] | None":
    row = await db.fetchone("SELECT * FROM atlantic_methods WHERE id = ?", (method_id,))
    return dict(row) if row is not None else None


def method_label(row: Mapping[str, Any]) -> str:
    """Label metode untuk pembeli, mis. ``QRIS`` atau ``BCA (Transfer Bank)``."""

    name = str(row.get("name") or row.get("metode") or "Metode").strip()
    kind = METHOD_TYPE_LABELS.get(str(row.get("type") or ""), "")
    return f"{name} ({kind})" if kind else name


async def _call(
    settings: Mapping[str, Any],
    method: str,
    path: str,
    payload: "Mapping[str, Any] | None" = None,
) -> "dict[str, Any]":
    """Panggil satu endpoint Atlantic dan kembalikan ``data``-nya."""

    key = api_key(settings)
    if not key:
        raise AtlanticError(
            "no_api_key",
            "API key Atlantic belum diisi. Buka Menu Admin → Metode Pembayaran → "
            "Atlantic.",
        )
    url = f"{base_url(settings)}{path}"
    form = {"api_key": key}
    if payload:
        form.update({str(k): v for k, v in payload.items() if v is not None})
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            response = await client.request(
                method,
                url,
                data=form,
                headers={"content-type": "application/x-www-form-urlencoded"},
            )
    except httpx.HTTPError as exc:
        logger.warning("Atlantic tidak dapat dihubungi: %s", exc)
        raise AtlanticError(
            "network_error",
            "Server Atlantic tidak dapat dihubungi. Coba lagi beberapa saat.",
        ) from exc

    try:
        body = response.json()
    except ValueError as exc:
        if response.status_code in (403, 503) and looks_like_cloudflare_block(
            response.text
        ):
            logger.warning(
                "Atlantic memblokir koneksi bot lewat Cloudflare (HTTP %s).",
                response.status_code,
            )
            raise AtlanticError("cloudflare_block", CLOUDFLARE_BLOCK_MESSAGE) from exc
        raise AtlanticError(
            "invalid_response", "Atlantic mengirim balasan yang tidak dikenali."
        ) from exc
    if not isinstance(body, dict):
        raise AtlanticError("invalid_response", "Atlantic mengirim balasan yang tidak dikenali.")
    status_ok = body.get("status")
    if status_ok not in (True, "true", "success"):
        message = str(body.get("message") or "Permintaan Atlantic gagal diproses.")
        raise AtlanticError(str(body.get("code") or f"http_{response.status_code}"), message)
    data = body.get("data")
    if isinstance(data, dict):
        return dict(data)
    if isinstance(data, list):
        # Beberapa endpoint (metode) mengembalikan list.
        return {"items": data}
    return {}


def _field(data: Mapping[str, Any], names: "tuple[str, ...]") -> str:
    """Nilai teks pertama yang tidak kosong dari beberapa nama field."""

    for name in names:
        value = data.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _deep_field(data: Any, names: "tuple[str, ...]", depth: int = 0) -> str:
    """Cari nama field QRIS sampai ke dalam objek bersarang."""

    if depth > 4:
        return ""
    if isinstance(data, Mapping):
        value = _field(data, names)
        if value:
            return value
        children: Any = data.values()
    elif isinstance(data, (list, tuple)):
        children = data
    else:
        return ""
    for child in children:
        found = _deep_field(child, names, depth + 1)
        if found:
            return found
    return ""


def _strings(data: Any, depth: int = 0):
    """Semua teks di dalam response, termasuk yang bersarang."""

    if depth > 4:
        return
    if isinstance(data, Mapping):
        for child in data.values():
            yield from _strings(child, depth + 1)
    elif isinstance(data, (list, tuple)):
        for child in data:
            yield from _strings(child, depth + 1)
    elif isinstance(data, str) and data.strip():
        yield data.strip()


def _looks_like_qr(value: str) -> bool:
    """True untuk payload QRIS, data gambar, atau URL gambar QR."""

    text = value.strip()
    low = text.lower()
    if text.startswith("000201") and len(text) >= 40:
        return True
    if low.startswith("data:image/"):
        return True
    if low.startswith(("http://", "https://")):
        path = low.split("?", 1)[0]
        return path.endswith((".png", ".jpg", ".jpeg", ".webp")) or "/qr" in path
    return False


def qr_value(data: Mapping[str, Any]) -> str:
    """String QRIS dari response; URL gambar dipakai bila string tidak ada."""

    value = _deep_field(data, QR_TEXT_FIELDS) or _deep_field(data, QR_IMAGE_FIELDS)
    if value:
        return value
    # Nama field bisa berubah atau dibungkus objek lain; kenali dari isinya.
    for candidate in _strings(data):
        if _looks_like_qr(candidate):
            return candidate
    return ""

def _expiry_stamp(value: Any, settings: Mapping[str, Any]) -> "str | None":
    """Batas waktu Atlantic dalam UTC ISO, atau ``None`` bila tidak layak.

    Waktu tanpa zona dibaca memakai zona gateway (bawaan WIB), karena Atlantic
    mengirim ``expired_at`` dalam WIB. Atlantic kadang juga mengirim angka
    epoch atau waktu yang sudah lewat. Nilai seperti itu tidak disimpan supaya
    kartu pembayaran tidak menampilkan batas waktu yang salah; pemanggil lalu
    memakai batas waktu pesanan buatan bot.
    """

    text = str(value if value is not None else "").strip()
    if not text:
        return None
    dt = parse_gateway_dt(text, settings)
    if dt is None and text.replace(".", "", 1).isdigit():
        stamp = int(float(text))
        if stamp > 10_000_000_000:  # milidetik
            stamp //= 1000
        try:
            dt = datetime.fromtimestamp(stamp, timezone.utc)
        except (OverflowError, OSError, ValueError):  # pragma: no cover
            dt = None
    if dt is None:
        logger.info("Batas waktu Atlantic tidak dikenali: %s", text[:40])
        return None
    if dt <= now_utc():
        logger.warning(
            "Batas waktu Atlantic %s sudah lewat; memakai batas waktu pesanan.",
            text[:40],
        )
        return None
    return utc_iso(dt)


def deadline_passed(
    order: Mapping[str, Any],
    transaction: "Mapping[str, Any] | None" = None,
) -> bool:
    """True bila batas waktu pesanan atau QRIS sudah lewat.

    Batas waktu terdekat yang dipakai, sama seperti yang tampil di kartu.
    QRIS dengan batas waktu lewat tidak bisa dibayar lagi, jadi kartunya
    tidak boleh ditampilkan.
    """

    deadline = parse_dt(order.get("payment_deadline"))
    if transaction is not None:
        stamp = parse_dt(transaction.get("expires_at"))
        if stamp is not None and (deadline is None or stamp < deadline):
            deadline = stamp
    return deadline is not None and deadline <= now_utc()


# ------------------------------------------------------------------ endpoint
async def get_profile(settings: Mapping[str, Any]) -> "dict[str, Any]":
    return await _call(settings, "POST", "/get_profile", {})


async def _unique_reff_id(db: Database, invoice: object) -> str:
    """reff_id baru yang belum pernah dipakai deposit lain.

    Spesifikasi Atlantic minta ``reff_id`` unik per request. Nomor invoice saja
    tidak cukup karena invoice yang sama dipakai lagi setelah tagihan lama
    kedaluwarsa atau dibatalkan.
    """

    base = f"{str(invoice or 'INV').strip()}-{int(now_utc().timestamp())}"
    candidate = base[:110]
    suffix = 1
    while (
        await db.fetchone(
            "SELECT 1 AS ada FROM atlantic_orders "
            "WHERE reff_id = ? OR reference = ? LIMIT 1",
            (candidate, candidate),
        )
        is not None
    ):
        suffix += 1
        candidate = f"{base[:110]}-{suffix}"
    return candidate


async def audit_status(
    db: Database, row: Mapping[str, Any], new_status: str
) -> None:
    """Catat perubahan status transaksi Atlantic di audit log."""

    detail = (
        f"{row.get('reference') or '-'} {row.get('status')}->{new_status} "
        f"atlantic={row.get('atlantic_id') or '-'}"
    )
    await db.execute(
        "INSERT INTO audit_log(actor_id, action, detail, created_at) "
        "VALUES(0, 'atlantic_status', ?, ?)",
        (detail[:900], utc_iso()),
    )


async def create_deposit(
    settings: Mapping[str, Any],
    base_amount: int,
    reference: str,
    metode: str,
    method_type: str,
) -> "dict[str, Any]":
    """Buat deposit Atlantic untuk metode apa pun (QRIS/bank/e-wallet/VA)."""

    return await _call(
        settings,
        "POST",
        "/deposit/create",
        {
            "reff_id": str(reference)[:120],
            "nominal": int(base_amount),
            "type": str(method_type),
            "metode": str(metode),
        },
    )


async def create_qris_order(
    settings: Mapping[str, Any],
    base_amount: int,
    reference: str,
) -> "dict[str, Any]":
    """Buat deposit QRIS dinamis lewat Atlantic."""

    return await create_deposit(settings, base_amount, reference, "qris", "ewallet")


async def fetch_order(settings: Mapping[str, Any], atlantic_id: str) -> "dict[str, Any]":
    return await _call(settings, "POST", "/deposit/status", {"id": atlantic_id})


async def cancel_order(
    settings: Mapping[str, Any], atlantic_id: str
) -> "dict[str, Any]":
    return await _call(settings, "POST", "/deposit/cancel", {"id": atlantic_id})


# --------------------------------------------------------------- transaksi
# Kunci per pesanan agar dua ketukan beruntun tidak membuat dua order Atlantic.
_LOCKS: "dict[tuple[str, int], asyncio.Lock]" = {}


def _order_lock(order_kind: str, order_id: int) -> asyncio.Lock:
    key = (order_kind, int(order_id))
    lock = _LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _LOCKS[key] = lock
    return lock


async def ensure_transaction(
    db: Database,
    order_kind: str,
    order: Mapping[str, Any],
    settings: Mapping[str, Any],
    method: Mapping[str, Any],
    deposit_method: "Mapping[str, Any] | None" = None,
) -> "dict[str, Any]":
    """Ambil transaksi Atlantic yang aktif; buat baru bila belum ada/kedaluwarsa."""

    lock = _order_lock(order_kind, int(order.get("id") or 0))
    async with lock:
        return await _ensure_transaction(
            db, order_kind, order, settings, method, deposit_method
        )


async def _ensure_transaction(
    db: Database,
    order_kind: str,
    order: Mapping[str, Any],
    settings: Mapping[str, Any],
    method: Mapping[str, Any],
    deposit_method: "Mapping[str, Any] | None" = None,
) -> "dict[str, Any]":
    """Isi ``ensure_transaction`` (dipanggil sambil memegang kunci pesanan).

    Satu pesanan hanya punya satu baris ``atlantic_orders``. Transaksi baru
    menimpa baris lama sehingga tidak pernah ada dua QR aktif sekaligus.
    """

    if not gateway_enabled(settings):
        raise AtlanticError(
            "gateway_disabled",
            "QRIS otomatis sedang dinonaktifkan admin. Pilih metode lain.",
        )
    order_id = int(order["id"])
    deadline = parse_dt(order.get("payment_deadline"))
    if deadline is not None and deadline <= now_utc():
        raise AtlanticError(
            "payment_expired",
            "Batas waktu pembayaran sudah lewat. Silakan buat pesanan baru.",
        )
    method_type = str((deposit_method or {}).get("type") or "ewallet").strip().lower()
    metode = str((deposit_method or {}).get("metode") or "qris").strip() or "qris"
    label = (
        method_label(deposit_method)
        if deposit_method is not None
        else str(method.get("label") or "QRIS Otomatis (Atlantic)")
    )
    base_amount = int(order.get("total_price") or 0)
    if base_amount <= 0:
        raise AtlanticError("invalid_amount", "Total pesanan tidak valid.")
    minimum = int((deposit_method or {}).get("min_amount") or 0)
    maximum = int((deposit_method or {}).get("max_amount") or 0)
    if minimum and base_amount < minimum:
        raise AtlanticError(
            "below_minimum",
            f"Nominal minimum untuk {label} adalah {format_rupiah(minimum)}. "
            "Pilih metode lain atau tambah jumlah pesanan.",
        )
    if maximum and base_amount > maximum:
        raise AtlanticError(
            "above_maximum",
            f"Nominal maksimum untuk {label} adalah {format_rupiah(maximum)}. "
            "Pilih metode lain atau kurangi jumlah pesanan.",
        )

    existing = await db.fetchone(
        "SELECT * FROM atlantic_orders WHERE order_kind = ? AND order_id = ? "
        "AND status = 'pending'",
        (order_kind, order_id),
    )
    if existing is not None and not deadline_passed(order, existing):
        same = (
            str(existing.get("method_type") or "qris") == method_type
            and str(existing.get("metode") or "qris") == metode
        )
        if same:
            if method_type == "qris" and not str(existing.get("qris") or "").strip():
                # Baris lama bisa tersimpan tanpa QRIS bila response create
                # tidak memuatnya. Ambil ulang dari endpoint status.
                refreshed = await _refresh_qr(db, settings, existing)
                return refreshed or dict(existing)
            return dict(existing)
        # Pembeli memilih metode lain: tutup transaksi lama dulu supaya tidak
        # ada dua tagihan aktif untuk satu pesanan.
        await _close_stale(db, settings, existing)
    elif existing is not None:
        # Tagihan lama sudah lewat waktu dan tidak bisa dibayar.
        await _close_stale(db, settings, existing)

    reference = await _unique_reff_id(db, order["invoice"])
    data = await create_deposit(
        settings, base_amount, reference, metode, method_type
    )
    atlantic_id = str(data.get("id") or "").strip()
    if not atlantic_id:
        raise AtlanticError(
            "invalid_response", "Atlantic tidak mengembalikan ID transaksi."
        )
    if method_type == "qris" and not qr_value(data):
        # QRIS bisa disusulkan dari endpoint status saat kartu dibuka lagi.
        logger.warning(
            "Atlantic tidak mengirim QRIS untuk %s. Field tersedia: %s",
            order["invoice"],
            ", ".join(sorted(str(key) for key in data)),
        )

    now = utc_iso()
    pay_amount = int(data.get("nominal") or data.get("pay_amount") or base_amount)
    expires_at = _expiry_stamp(
        data.get("expired_at") or data.get("expires_at"), settings
    )
    # Simpan batas waktu terdekat supaya baris kedaluwarsa tepat waktu dan
    # kartu tidak pernah menawarkan tagihan yang sudah mati.
    stamp = parse_dt(expires_at)
    if deadline is not None and (stamp is None or deadline < stamp):
        expires_at = utc_iso(deadline)
    await db.execute(
        """
        INSERT INTO atlantic_orders(
            order_kind, order_id, atlantic_id, reference, reff_id, base_amount,
            pay_amount, qris, status, gateway_status, method_id, method_label,
            method_type, metode, fee, tambahan, pay_url, va_number, bank_code,
            account_number, account_holder, expires_at, created_at, updated_at
        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, 'pending', 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(order_kind, order_id) DO UPDATE SET
            atlantic_id  = excluded.atlantic_id,
            reference   = excluded.reference,
            reff_id     = excluded.reff_id,
            base_amount = excluded.base_amount,
            pay_amount  = excluded.pay_amount,
            qris        = excluded.qris,
            status      = 'pending',
            gateway_status = 'pending',
            method_id   = excluded.method_id,
            method_label= excluded.method_label,
            method_type = excluded.method_type,
            metode      = excluded.metode,
            fee         = excluded.fee,
            tambahan    = excluded.tambahan,
            pay_url     = excluded.pay_url,
            va_number   = excluded.va_number,
            bank_code   = excluded.bank_code,
            account_number = excluded.account_number,
            account_holder = excluded.account_holder,
            expires_at  = excluded.expires_at,
            created_at  = excluded.created_at,
            updated_at  = excluded.updated_at
        """,
        (
            order_kind,
            order_id,
            atlantic_id,
            str(order["invoice"]),
            reference,
            base_amount,
            pay_amount,
            qr_value(data) or None,
            int(method.get("id") or 0) or None,
            label,
            method_type,
            str(data.get("metode") or metode),
            _int_amount(data.get("fee")),
            _int_amount(data.get("tambahan")),
            str(data.get("url") or data.get("payment_url") or "").strip() or None,
            str(data.get("nomor_va") or data.get("va_number") or "").strip() or None,
            str(data.get("bank") or "").strip() or None,
            str(data.get("tujuan") or data.get("nomor_tujuan") or "").strip() or None,
            str(data.get("atas_nama") or data.get("nama") or "").strip() or None,
            expires_at,
            now,
            now,
        ),
    )
    row = await db.fetchone(
        "SELECT * FROM atlantic_orders WHERE order_kind = ? AND order_id = ?",
        (order_kind, order_id),
    )
    if row is None:  # pragma: no cover - proteksi tambahan
        raise AtlanticError("database_error", "Transaksi QRIS gagal disimpan.")
    return dict(row)


async def _close_stale(
    db: Database, settings: Mapping[str, Any], row: Mapping[str, Any]
) -> None:
    """Tutup transaksi lama yang sudah lewat waktu (best effort)."""

    atlantic_id = str(row.get("atlantic_id") or "").strip()
    if atlantic_id and is_configured(settings):
        try:
            await cancel_order(settings, atlantic_id)
        except AtlanticError as exc:
            logger.info(
                "Atlantic tidak menutup QRIS lama %s: %s", atlantic_id, exc.message
            )
    await db.execute(
        "UPDATE atlantic_orders SET status = 'expired', gateway_status = 'expired', "
        "updated_at = ? WHERE id = ? AND status = 'pending'",
        (utc_iso(), int(row["id"])),
    )


async def _refresh_qr(
    db: Database, settings: Mapping[str, Any], row: Mapping[str, Any]
) -> "dict[str, Any] | None":
    """Ambil QRIS yang belum tersimpan dari endpoint status Atlantic."""

    atlantic_id = str(row.get("atlantic_id") or "").strip()
    if not atlantic_id:
        return None
    try:
        data = await fetch_order(settings, atlantic_id)
    except AtlanticError as exc:
        logger.info("Muat ulang QRIS %s gagal: %s", atlantic_id, exc.message)
        return None
    value = qr_value(data)
    if not value:
        logger.warning(
            "Atlantic tetap tidak mengirim QRIS untuk %s. Field tersedia: %s",
            atlantic_id,
            ", ".join(sorted(str(key) for key in data)),
        )
        return None
    await db.execute(
        "UPDATE atlantic_orders SET qris = ?, updated_at = ? WHERE id = ?",
        (value, utc_iso(), int(row["id"])),
    )
    updated = dict(row)
    updated["qris"] = value
    return updated


def _qr_png_bytes(matrix: "list[list[bool]]", box: int = 8) -> bytes:
    """PNG hitam-putih dari matriks QR, tanpa butuh Pillow."""

    rows = bytearray()
    for row in matrix:
        line = bytearray()
        for dark in row:
            line += b"\x00" * box if dark else b"\xff" * box
        scan = b"\x00" + bytes(line)
        rows += scan * box
    size = len(matrix[0]) * box
    header = struct.pack(">IIBBBBB", size, size, 8, 0, 0, 0, 0)

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(rows), 9))
        + chunk(b"IEND", b"")
    )


def _qr_png_file(invoice: str, data: bytes) -> Path:
    folder = Path(RECEIPT_DIR) / "qris"
    folder.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch for ch in str(invoice) if ch.isalnum() or ch in "-_")
    path = folder / f"{safe or 'qris'}.png"
    path.write_bytes(data)
    return path


QRCODE_HINT = "pip install qrcode"
_missing_qrcode_logged = False


def qr_dependency_ready() -> bool:
    """True bila paket ``qrcode`` tersedia untuk membuat gambar QRIS."""

    try:
        return importlib.util.find_spec("qrcode") is not None
    except (ImportError, ValueError):  # pragma: no cover - lingkungan aneh
        return False


def _warn_missing_qrcode() -> None:
    """Catat sekali bahwa paket ``qrcode`` belum terpasang."""

    global _missing_qrcode_logged
    if _missing_qrcode_logged:
        return
    _missing_qrcode_logged = True
    logger.warning(
        "Gambar QRIS otomatis tidak bisa dibuat: paket 'qrcode' belum "
        "terpasang. Jalankan: %s lalu restart bot.",
        QRCODE_HINT,
    )


def qr_image(invoice: str, qris_text: Any) -> "Path | str | None":
    """Ubah string QRIS menjadi PNG, atau teruskan URL gambar dari API.

    Kembalian ``Path`` atau URL siap dikirim sebagai foto oleh
    ``helpers.render``; ``None`` bila tidak ada QRIS. Gambar PNG ditulis
    sendiri agar tidak bergantung pada Pillow (di Termux Pillow dipasang
    terpisah dan sering belum ada).
    """

    text = str(qris_text or "").strip()
    if not text:
        return None
    if text.startswith(("http://", "https://")):
        return text
    low = text.lower()
    if low.startswith("data:image/") and ";base64," in low:
        try:
            raw = base64.b64decode(text.split(",", 1)[1], validate=False)
        except (TypeError, ValueError):
            logger.warning("Gambar QRIS base64 rusak untuk %s", invoice)
            return None
        return _qr_png_file(invoice, raw)
    try:
        import qrcode
    except ImportError:
        _warn_missing_qrcode()
        return None
    try:
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=8,
            border=4,
        )
        qr.add_data(text)
        qr.make(fit=True)
        return _qr_png_file(invoice, _qr_png_bytes(qr.get_matrix()))
    except Exception:  # noqa: BLE001 - QR opsional, teks tetap tampil
        logger.warning("Gagal membuat gambar QRIS untuk %s", invoice, exc_info=True)
        return None


def _order_table(order_kind: str) -> str:
    return "nokos_orders" if order_kind == "nokos" else "orders"


async def settle_paid(
    bot,
    db: Database,
    row: Mapping[str, Any],
    data: "Mapping[str, Any] | None" = None,
) -> bool:
    """Tandai transaksi Atlantic lunas lalu verifikasi pesanannya otomatis."""

    from services import nokos as nokos_service
    from services import notify, orders as order_service

    now = utc_iso()
    order_kind = str(row.get("order_kind") or "smm")
    order_id = int(row.get("order_id") or 0)
    table = _order_table(order_kind)
    pay_amount = int(
        (data or {}).get("nominal") or row.get("pay_amount") or 0
    )
    method_label = str(row.get("method_label") or "QRIS Otomatis (Atlantic)")
    method_id = int(row.get("method_id") or 0) or None

    late_order: "dict[str, Any] | None" = None
    async with db.transaction() as conn:
        remote_status = str((data or {}).get("status") or "paid").lower()
        cursor = await conn.execute(
            "UPDATE atlantic_orders SET status = 'paid', gateway_status = ?, "
            "pay_amount = ?, updated_at = ? WHERE id = ? AND status = 'pending'",
            (remote_status, pay_amount, now, int(row["id"])),
        )
        claimed = cursor.rowcount == 1
        await cursor.close()
        if not claimed:
            return False

        cursor = await conn.execute(
            f"SELECT * FROM {table} WHERE id = ?", (order_id,)
        )
        found = await cursor.fetchone()
        await cursor.close()
        if found is None:
            return False
        order = dict(found)

        if order["payment_status"] == "paid":
            return False
        if order["payment_status"] in ("expired", "canceled"):
            logger.warning(
                "Pembayaran Atlantic masuk setelah pesanan %s ditutup.",
                order["invoice"],
            )
            await conn.execute(
                "INSERT INTO audit_log(actor_id, action, detail, created_at) "
                "VALUES(?, ?, ?, ?)",
                (
                    0,
                    "atlantic_paid_late",
                    f"{order['invoice']} amount={pay_amount} status={order['payment_status']}",
                    now,
                ),
            )
            # Notifikasi dikirim setelah transaksi selesai agar lock database
            # tidak ditahan selama panggilan Telegram API.
            late_order = order
        elif order["payment_status"] != "awaiting_verification":
            cursor = await conn.execute(
                f"UPDATE {table} SET payment_status = 'awaiting_verification', "
                "order_status = 'waiting_verification', admin_note = NULL, "
                "updated_at = ? WHERE id = ? AND payment_status IN "
                "('pending_payment', 'rejected', 'resend_requested')",
                (now, order_id),
            )
            changed = cursor.rowcount == 1
            await cursor.close()
            if not changed:
                return False

            payments_table = "nokos_payments" if order_kind == "nokos" else "payments"
            attempt = int(
                await _scalar_conn(
                    conn,
                    f"SELECT COUNT(*) FROM {payments_table} WHERE order_id = ?",
                    (order_id,),
                )
            ) + 1
            if order_kind == "nokos":
                await conn.execute(
                    "INSERT INTO nokos_payments(order_id, method_id, method_label, "
                    "amount, proof_type, attempt, status, submitted_at) "
                    "VALUES(?, ?, ?, ?, 'qris', ?, 'waiting', ?)",
                    (
                        order_id,
                        method_id,
                        method_label[:120],
                        pay_amount,
                        attempt,
                        now,
                    ),
                )
            else:
                await conn.execute(
                    "INSERT INTO payments(order_id, method_id, method_label, "
                    "amount, proof_type, attempt, status, submitted_at) "
                    "VALUES(?, ?, ?, ?, 'qris', ?, 'waiting', ?)",
                    (
                        order_id,
                        method_id,
                        method_label[:120],
                        pay_amount,
                        attempt,
                        now,
                    ),
                )

        await conn.execute(
            "INSERT INTO audit_log(actor_id, action, detail, created_at) "
            "VALUES(?, ?, ?, ?)",
            (
                0,
                "atlantic_paid",
                f"{order['invoice']} amount={pay_amount} "
                f"atlantic={row.get('atlantic_id')}",
                now,
            ),
        )

    if late_order is not None:
        await notify.notify_admins(
            bot,
            "⚠️ <b>Pembayaran QRIS masuk setelah invoice ditutup</b>\n\n"
            f"Invoice: <code>{esc(late_order['invoice'])}</code>\n"
            f"Nominal: <b>{format_rupiah(pay_amount)}</b>\n"
            f"Status pesanan: {esc(late_order['payment_status'])}\n\n"
            "Periksa dashboard Atlantic dan tindak lanjuti manual "
            "(refund atau buat pesanan baru).",
        )
        return False

    if order_kind == "nokos":
        ok, message = await nokos_service.approve_payment(bot, db, order_id, 0)
    else:
        ok, message = await order_service.approve_payment(bot, db, order_id, 0)

    await notify.notify_admins(
        bot,
        "⚡ <b>QRIS Otomatis Lunas</b>\n\n"
        f"Invoice: <code>{esc(order['invoice'])}</code>\n"
        f"Nominal: <b>{format_rupiah(pay_amount)}</b>\n"
        f"ID Atlantic: <code>{esc(row.get('atlantic_id'))}</code>\n"
        f"Status verifikasi: {'✅ diteruskan' if ok else '⚠️ perlu dicek'}"
        + ("" if ok else f"\nAlasan: {esc(message)}"),
    )
    return ok


async def _scalar_conn(conn, sql: str, params: "tuple[Any, ...]" = ()) -> Any:
    cursor = await conn.execute(sql, params)
    row = await cursor.fetchone()
    await cursor.close()
    return row[0] if row is not None else 0


async def check_and_settle(
    bot,
    db: Database,
    settings: Mapping[str, Any],
    order_kind: str,
    order_id: int,
) -> "tuple[bool, str, dict[str, Any] | None]":
    """Periksa status satu transaksi sekarang (dipakai tombol pembeli)."""

    row = await db.fetchone(
        "SELECT * FROM atlantic_orders WHERE order_kind = ? AND order_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (order_kind, order_id),
    )
    if row is None:
        return False, "Transaksi QRIS belum dibuat. Buka kembali info pembayaran.", None
    if str(row["status"]) == "paid":
        return False, "Pembayaran QRIS ini sudah lunas.", dict(row)
    if not is_ready(settings):
        return False, "QRIS otomatis belum diaktifkan admin.", dict(row)
    try:
        data = await fetch_order(settings, str(row["atlantic_id"]))
    except AtlanticError as exc:
        return False, exc.message, dict(row)

    status = str(data.get("status") or "pending").lower()
    if status == "processing":
        if str(row.get("gateway_status") or "") != "processing":
            await db.execute(
                "UPDATE atlantic_orders SET gateway_status = 'processing', "
                "updated_at = ? WHERE id = ? AND status = 'pending'",
                (utc_iso(), int(row["id"])),
            )
            await audit_status(db, row, "processing")
        return (
            False,
            "Pembayaran sedang diproses Atlantic. Tunggu sebentar lalu cek lagi.",
            dict(row),
        )
    if status in ("paid", "success"):
        settled = await settle_paid(bot, db, row, data)
        return (
            True,
            "Pembayaran diterima. Pesanan sedang diproses."
            if settled
            else "Pembayaran sudah tercatat sebelumnya.",
            dict(row),
        )
    if status in CLOSED_STATUSES:
        await db.execute(
            "UPDATE atlantic_orders SET status = ?, gateway_status = ?, "
            "updated_at = ? WHERE id = ?",
            (status, status, utc_iso(), int(row["id"])),
        )
        await audit_status(db, row, status)
        label = STATUS_LABELS.get(status, status)
        return False, f"Transaksi QRIS {label.lower()}. Silakan buat ulang.", dict(row)
    return False, "Pembayaran belum terdeteksi. Tunggu sebentar lalu cek lagi.", dict(row)


def status_label(status: Any) -> str:
    """Label status transaksi yang aman ditampilkan ke pembeli."""

    key = str(status or "pending").lower()
    return STATUS_LABELS.get(key, "Menunggu pembayaran")


def payment_text(
    order: Mapping[str, Any], transaction: Mapping[str, Any], store: str
) -> str:
    """Teks instruksi pembayaran untuk QRIS, bank, e-wallet, atau VA."""

    method_type = str(transaction.get("method_type") or "qris").lower()
    amount = int(transaction.get("pay_amount") or order.get("total_price") or 0)
    fee = int(transaction.get("fee") or 0)
    deadline = fmt_deadline(
        transaction.get("expires_at"), order.get("payment_deadline")
    )
    lines = [
        f"⚡ <b>{esc(transaction.get('method_label') or 'Pembayaran Otomatis')}</b>",
        "",
        f"🏪 Toko: <b>{esc(store)}</b>",
        f"Invoice: <code>{esc(order['invoice'])}</code>",
        f"Layanan: {esc(order.get('service_name') or '-')}",
        f"Nominal: <b>{format_rupiah(amount)}</b>",
        f"Status: <b>{esc(status_label(transaction.get('status')))}</b>",
        f"Batas Waktu: {deadline}",
    ]
    if fee:
        lines.append(
            f"Biaya gateway: {format_rupiah(fee)} "
            "(sudah termasuk dalam nominal di atas)"
        )
    lines.extend(["", "<b>Cara bayar</b>"])
    if method_type == "bank":
        lines.extend(
            [
                f"Bank: <b>{esc(transaction.get('bank_code') or '-')}</b>",
                f"No. Rekening: <code>{esc(transaction.get('account_number') or '-')}</code>",
                f"Atas Nama: {esc(transaction.get('account_holder') or '-')}",
                "",
                "1. Transfer TEPAT sebesar nominal di atas (sudah termasuk angka "
                "unik dari Atlantic).",
                "2. Jangan dibulatkan atau ditambah.",
                "3. Tekan tombol 🔄 CEK PEMBAYARAN setelah transfer.",
            ]
        )
    elif method_type == "va":
        lines.extend(
            [
                f"Bank: <b>{esc(transaction.get('bank_code') or '-')}</b>",
                f"Nomor VA: <code>{esc(transaction.get('va_number') or '-')}</code>",
                "",
                "1. Buka m-banking/aplikasi bank, pilih Transfer ke Virtual Account.",
                "2. Masukkan nomor VA di atas dan nominal persis seperti tertera.",
                "3. Tekan tombol 🔄 CEK PEMBAYARAN setelah membayar.",
            ]
        )
    elif method_type == "ewallet":
        lines.extend(
            [
                "1. Buka tautan pembayaran di bawah ini.",
                "2. Selesaikan pembayaran di aplikasi e-wallet.",
                f"Tautan: {esc(transaction.get('pay_url') or '-')}",
                "3. Tekan tombol 🔄 CEK PEMBAYARAN setelah membayar.",
            ]
        )
    else:
        lines.extend(
            [
                "1. Buka aplikasi bank atau e-wallet, pilih Scan QRIS.",
                "2. Scan gambar QR di atas. Nominal sudah terisi otomatis, jangan diubah.",
                "3. Setelah membayar, tekan tombol 🔄 CEK PEMBAYARAN.",
                "Pembayaran dicek sistem; pesanan diproses tanpa menunggu admin.",
            ]
        )
    lines.extend(
        ["", f"Kode Transaksi: <code>{esc(transaction.get('atlantic_id'))}</code>"]
    )
    return "\n".join(lines)


async def cancel_transaction(
    bot,
    db: Database,
    settings: Mapping[str, Any],
    order_kind: str,
    order_id: int,
) -> "tuple[bool, str]":
    """Batalkan QRIS yang masih aktif supaya tidak ada dua QR berjalan.

    Status pembayaran diperiksa lebih dulu: bila ternyata sudah dibayar di
    Atlantic, transaksi diselesaikan (bukan dibatalkan) agar uang pembeli tidak
    hilang. Semua langkah dilindungi kunci per pesanan dan status baris, jadi
    dua ketukan beruntun tidak memproses pembayaran dua kali.
    """

    lock = _order_lock(order_kind, int(order_id))
    async with lock:
        row = await db.fetchone(
            "SELECT * FROM atlantic_orders WHERE order_kind = ? AND order_id = ? "
            "ORDER BY id DESC LIMIT 1",
            (order_kind, int(order_id)),
        )
        if row is None:
            return False, "Transaksi QRIS belum dibuat."
        status = str(row.get("status") or "pending").lower()
        if status in ("paid", "success"):
            return False, "Pembayaran QRIS ini sudah lunas."
        if status in CLOSED_STATUSES:
            return False, (
                f"Transaksi QRIS sudah {STATUS_LABELS.get(status, status).lower()}. "
                "Buat QRIS baru bila ingin membayar."
            )
        if str(row.get("gateway_status") or "") == "processing":
            return False, (
                "Pembayaran sedang diproses Atlantic dan tidak bisa dibatalkan "
                "sekarang. Tunggu hasilnya lalu cek lagi."
            )

        if is_configured(settings):
            try:
                data = await fetch_order(settings, str(row["atlantic_id"]))
            except AtlanticError as exc:
                logger.info(
                    "Cek status sebelum batal %s gagal: %s",
                    row["atlantic_id"],
                    exc.message,
                )
                data = None
            if data is not None:
                remote = str(data.get("status") or "pending").lower()
                if remote in ("paid", "success"):
                    await settle_paid(bot, db, row, data)
                    return False, (
                        "Pembayaran QRIS ternyata sudah diterima. Pesanan "
                        "diproses, QRIS tidak dibatalkan."
                    )
                if remote == "processing":
                    await db.execute(
                        "UPDATE atlantic_orders SET gateway_status = 'processing', "
                        "updated_at = ? WHERE id = ? AND status = 'pending'",
                        (utc_iso(), int(row["id"])),
                    )
                    await audit_status(db, row, "processing")
                    return False, (
                        "Pembayaran sedang diproses Atlantic dan tidak bisa "
                        "dibatalkan sekarang. Tunggu hasilnya lalu cek lagi."
                    )
            try:
                await cancel_order(settings, str(row["atlantic_id"]))
            except AtlanticError as exc:
                logger.info(
                    "Atlantic menolak pembatalan %s: %s", row["atlantic_id"], exc.message
                )

        changed = await db.execute(
            "UPDATE atlantic_orders SET status = 'cancelled', "
            "gateway_status = COALESCE(gateway_status, 'pending'), updated_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (utc_iso(), int(row["id"])),
        )
        if not changed:
            return False, "Transaksi QRIS sudah tidak aktif."
        return True, "Pembayaran QRIS dibatalkan. Gambar QRIS lama tidak berlaku lagi."


async def poll_pending(bot, db: Database, limit: int = 10) -> int:
    """Periksa transaksi QRIS yang masih menunggu pembayaran."""

    settings = await db.get_settings()
    if not is_ready(settings):
        return 0
    rows = await db.fetchall(
        "SELECT * FROM atlantic_orders WHERE status = 'pending' "
        "ORDER BY id ASC LIMIT ?",
        (limit,),
    )
    settled = 0
    for row in rows:
        # Tanya Atlantic dulu: pembayaran yang masuk tepat sebelum batas waktu
        # tetap dilunasi, bukan ditandai kedaluwarsa hanya dari jam lokal.
        try:
            data = await fetch_order(settings, str(row["atlantic_id"]))
        except AtlanticError as exc:
            logger.info("Cek status Atlantic %s gagal: %s", row["atlantic_id"], exc.message)
            continue
        status = str(data.get("status") or "pending").lower()
        if status == "processing":
            if str(row.get("gateway_status") or "") != "processing":
                await db.execute(
                    "UPDATE atlantic_orders SET gateway_status = 'processing', "
                    "updated_at = ? WHERE id = ? AND status = 'pending'",
                    (utc_iso(), int(row["id"])),
                )
                await audit_status(db, row, "processing")
            continue
        if status in ("paid", "success"):
            if await settle_paid(bot, db, row, data):
                settled += 1
            continue
        if status in CLOSED_STATUSES:
            await db.execute(
                "UPDATE atlantic_orders SET status = ?, gateway_status = ?, "
                "updated_at = ? WHERE id = ?",
                (status, status, utc_iso(), int(row["id"])),
            )
            await audit_status(db, row, status)
            continue
        expires = parse_dt(row.get("expires_at"))
        if expires is not None and expires < now_utc():
            await db.execute(
                "UPDATE atlantic_orders SET status = 'expired', "
                "gateway_status = 'pending', updated_at = ? "
                "WHERE id = ? AND status = 'pending'",
                (utc_iso(), int(row["id"])),
            )
    return settled
