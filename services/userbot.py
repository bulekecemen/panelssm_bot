"""Userbot khusus owner memakai Telethon.

Session disimpan terenkripsi di tabel ``userbot_session`` (satu baris, id=1).
Session TIDAK pernah dikirim ke chat; yang ditampilkan hanya status, nomor
telepon tersamar, dan nama perangkat.

Fitur ini butuh ``USERBOT_API_ID`` dan ``USERBOT_API_HASH`` dari
https://my.telegram.org. Bila Telethon belum terpasang atau kredensial kosong,
bot utama tetap berjalan normal dan userbot berstatus nonaktif.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Mapping

from config import USERBOT_API_HASH, USERBOT_API_ID
from utils import secretbox
from utils.helpers import utc_iso

logger = logging.getLogger(__name__)

STATUS_INACTIVE = "inactive"
STATUS_ACTIVE = "active"
STATUS_OFFLINE = "offline"
STATUS_ERROR = "error"

TIMEOUT = 45

# Pengaturan mute notifikasi di menu admin. "0" = mati.
NOTIFY_SETTING = "userbot_notify"
# Penjaga pesan ganda untuk event yang sama (mis. job pemulihan berulang).
_SEEN: "dict[str, float]" = {}
_SEEN_MAX = 500

# Klien aktif (setelah login/restart).
_client: Any = None
# Klien sementara selama proses login. Hanya di memori, tidak di database.
_pending: "dict[int, Any]" = {}
_pending_phone: "dict[int, str]" = {}
_pending_hash: "dict[int, str]" = {}


def configured() -> bool:
    """True bila API ID dan API hash userbot sudah diisi di .env."""

    return bool(USERBOT_API_ID and USERBOT_API_HASH)


def telethon_available() -> bool:
    try:
        __import__("telethon")
    except Exception:  # noqa: BLE001 - opsional
        return False
    return True


def _imports():
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    return TelegramClient, StringSession


def _new_client(session: str = ""):
    TelegramClient, StringSession = _imports()
    return TelegramClient(
        StringSession(session), int(USERBOT_API_ID), str(USERBOT_API_HASH)
    )


async def _disconnect(client: Any) -> None:
    try:
        await client.disconnect()
    except Exception:  # noqa: BLE001 - klien lama boleh gagal
        logger.debug("Gagal memutus klien userbot.", exc_info=True)


async def get_row(db) -> "dict[str, Any] | None":
    return await db.fetchone("SELECT * FROM userbot_session WHERE id = 1")


async def status(db) -> "dict[str, Any]":
    """Ringkasan status untuk panel admin (tanpa session string)."""

    row = await get_row(db)
    online = bool(_client is not None and getattr(_client, "is_connected", lambda: False)())
    stored = str((row or {}).get("status") or STATUS_INACTIVE)
    if online:
        value = STATUS_ACTIVE
    elif stored == STATUS_ACTIVE:
        # Session tersimpan tetapi klien tidak tersambung: jangan tampilkan
        # "Aktif" yang menyesatkan.
        value = STATUS_OFFLINE
    else:
        value = stored
    return {
        "status": value,
        "online": online,
        "pending_login": int((row or {}).get("owner_id") or 0) in _pending,
        "phone": str((row or {}).get("phone") or ""),
        "device": str((row or {}).get("device") or ""),
        "owner_id": int((row or {}).get("owner_id") or 0),
        "updated_at": str((row or {}).get("updated_at") or ""),
        "last_error": str((row or {}).get("last_error") or ""),
        "has_session": bool((row or {}).get("session_enc")),
        "configured": configured(),
        "telethon": telethon_available(),
    }


async def _mark_error(db, owner_id: int, phone: str, message: str) -> None:
    now = utc_iso()
    await db.execute(
        "INSERT INTO userbot_session(id, owner_id, phone, session_enc, status, "
        "device, last_error, created_at, updated_at) "
        "VALUES(1, ?, ?, '', ?, '', ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET status = excluded.status, "
        "last_error = excluded.last_error, updated_at = excluded.updated_at",
        (int(owner_id), phone, STATUS_ERROR, str(message)[:300], now, now),
    )


async def _save_active(db, owner_id: int, phone: str, session: str, device: str) -> None:
    now = utc_iso()
    sealed = secretbox.seal(session)
    await db.execute(
        "INSERT INTO userbot_session(id, owner_id, phone, session_enc, status, "
        "device, last_error, created_at, updated_at) "
        "VALUES(1, ?, ?, ?, ?, ?, '', ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET owner_id = excluded.owner_id, "
        "phone = excluded.phone, session_enc = excluded.session_enc, "
        "status = excluded.status, device = excluded.device, "
        "last_error = '', updated_at = excluded.updated_at",
        (int(owner_id), phone, sealed, STATUS_ACTIVE, device, now, now),
    )


async def resume(bot, db) -> None:
    """Hubungkan ulang userbot dari session tersimpan saat bot mulai."""

    if not configured() or not telethon_available():
        return
    row = await get_row(db)
    if not row or not row.get("session_enc"):
        return
    session = secretbox.unseal(row["session_enc"])
    if not session:
        await _mark_error(db, int(row["owner_id"]), str(row.get("phone") or ""), "Session tidak dapat dibuka.")
        return
    global _client
    try:
        client = _new_client(session)
        await asyncio.wait_for(client.connect(), TIMEOUT)
        authorized = await asyncio.wait_for(client.is_user_authorized(), TIMEOUT)
        if not authorized:
            await _disconnect(client)
            await _mark_error(
                db, int(row["owner_id"]), str(row.get("phone") or ""), "Session tidak valid. Login ulang."
            )
            return
        if _client is not None:
            await _disconnect(_client)
        _client = client
        from services import userbot_menu

        userbot_menu.register(client, db, bot, int(row["owner_id"]))
        await db.execute(
            "UPDATE userbot_session SET status = ?, last_error = '', updated_at = ? "
            "WHERE id = 1",
            (STATUS_ACTIVE, utc_iso()),
        )
        logger.info("Userbot owner tersambung dari session tersimpan.")
    except Exception as exc:  # noqa: BLE001 - bot utama tetap jalan
        logger.warning("Userbot gagal tersambung: %s", exc)
        await _mark_error(
            db, int(row["owner_id"]), str(row.get("phone") or ""), f"Gagal tersambung: {exc}"
        )


async def request_code(db, owner_id: int, phone: str) -> "tuple[bool, str]":
    """Minta kode OTP Telegram dikirim ke aplikasi pemilik nomor.

    Klien aktif lama diputus lebih dulu: login ulang menggantikan session lama,
    jadi dua klien tidak boleh memakai akun yang sama bersamaan.
    """

    global _client
    if not configured():
        return False, "USERBOT_API_ID / USERBOT_API_HASH belum diisi di .env."
    if not telethon_available():
        return False, "Paket Telethon belum terpasang. Jalankan pip install -r requirements.txt."
    old = _pending.pop(int(owner_id), None)
    if old is not None:
        await _disconnect(old)
    suspended = _client
    if suspended is not None:
        await _disconnect(suspended)
        _client = None
    try:
        client = _new_client()
        await asyncio.wait_for(client.connect(), TIMEOUT)
        sent = await asyncio.wait_for(client.send_code_request(phone), TIMEOUT)
        _pending[int(owner_id)] = client
        _pending_phone[int(owner_id)] = phone
        _pending_hash[int(owner_id)] = str(sent.phone_code_hash)
        return True, "Kode OTP dikirim ke aplikasi Telegram nomor tersebut."
    except Exception as exc:  # noqa: BLE001 - pesan ke admin
        logger.warning("Gagal meminta kode userbot: %s", exc)
        # Login gagal dimulai: sambungkan lagi session lama agar userbot tidak
        # tertinggal dalam keadaan terputus.
        if suspended is not None:
            try:
                await asyncio.wait_for(suspended.connect(), TIMEOUT)
                _client = suspended
            except Exception:  # noqa: BLE001 - biarkan resume berikutnya mencoba
                logger.warning("Session userbot lama belum bisa disambungkan.")
        return False, _friendly_error(exc)


async def submit_code(
    db, owner_id: int, code: str, bot=None
) -> "tuple[str, str]":
    """Masukkan kode OTP. Hasil: ``active``, ``password``, atau ``error``."""

    client = _pending.get(int(owner_id))
    phone = _pending_phone.get(int(owner_id))
    code_hash = _pending_hash.get(int(owner_id))
    if client is None or not phone or not code_hash:
        return "error", "Sesi login tidak ditemukan. Tekan JADI USERBOT lagi."
    try:
        await asyncio.wait_for(
            client.sign_in(phone=phone, code=code, phone_code_hash=code_hash), TIMEOUT
        )
    except Exception as exc:  # noqa: BLE001 - termasuk SessionPasswordNeededError
        name = type(exc).__name__
        if name == "SessionPasswordNeededError":
            return "password", "Akun ini memakai verifikasi dua langkah. Kirim password 2FA."
        logger.warning("Kode OTP userbot ditolak: %s", exc)
        return "error", _friendly_error(exc)
    activated, message = await _activate(db, int(owner_id), client, phone, bot)
    return ("active" if activated else "error"), message


async def submit_password(
    db, owner_id: int, password: str, bot=None
) -> "tuple[str, str]":
    client = _pending.get(int(owner_id))
    phone = _pending_phone.get(int(owner_id))
    if client is None or not phone:
        return "error", "Sesi login tidak ditemukan. Tekan JADI USERBOT lagi."
    try:
        await asyncio.wait_for(client.sign_in(password=password), TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Password 2FA userbot ditolak: %s", exc)
        return "error", _friendly_error(exc)
    activated, message = await _activate(db, int(owner_id), client, phone, bot)
    return ("active" if activated else "error"), message


async def _activate(
    db, owner_id: int, client: Any, phone: str, bot=None
) -> "tuple[bool, str]":
    """Simpan session terenkripsi dan jadikan klien aktif.

    Kembalikan ``(berhasil, pesan)`` eksplisit; pemanggil tidak perlu membaca
    awalan emoji pada pesan.
    """

    global _client
    try:
        me = await asyncio.wait_for(client.get_me(), TIMEOUT)
        name = " ".join(
            part for part in (getattr(me, "first_name", "") or "", getattr(me, "last_name", "") or "") if part
        )
        username = getattr(me, "username", "") or ""
        device = name or "Tanpa nama"
        if username:
            device += f" (@{username})"
        session = client.session.save()
        if not session:
            raise ValueError("Session kosong.")
        await _save_active(db, int(owner_id), phone, session, device[:120])
        if _client is not None and _client is not client:
            await _disconnect(_client)
        _client = client
        _pending.pop(int(owner_id), None)
        _pending_phone.pop(int(owner_id), None)
        _pending_hash.pop(int(owner_id), None)
        await db.audit(int(owner_id), "userbot_login", device[:120])
        if bot is not None:
            # Menu perintah §6.4 langsung tersedia setelah login.
            from services import userbot_menu

            userbot_menu.register(client, db, bot, int(owner_id))
        return True, f"✅ Userbot aktif sebagai {device}."
    except Exception as exc:  # noqa: BLE001
        await _disconnect(client)
        await _mark_error(db, int(owner_id), phone, _friendly_error(exc))
        return False, f"❌ Gagal menyimpan session: {_friendly_error(exc)}"


_ALERT_TITLES = {
    "new": "🆕 PESANAN BARU",
    "paid": "💰 PEMBAYARAN SUKSES",
    "failed": "❌ PESANAN GAGAL",
    "nokos_new": "🆕 PESANAN NOKOS BARU",
    "nokos_paid": "💰 PEMBAYARAN NOKOS SUKSES",
    "nokos_failed": "❌ PEMBELIAN NOMOR GAGAL",
}


def _alert_text(kind: str, order: Mapping[str, Any], reason: str = "") -> str:
    """Teks notifikasi pesanan untuk chat userbot (tanpa HTML)."""

    total = int(order.get("total_price") or 0)
    lines = [_ALERT_TITLES.get(kind, "🔔 NOTIFIKASI PESANAN"), ""]
    lines.extend([
        f"Invoice: {order.get('invoice') or '-'}",
        f"Layanan: {order.get('service_name') or '-'}",
        f"Target: {order.get('target') or '-'}",
    ])
    if order.get("phone"):
        lines.append(f"Nomor: {order['phone']}")
    lines.extend([
        f"Jumlah: {int(order.get('quantity') or 0)}",
        f"Total: Rp {total:,}".replace(",", "."),
        f"Pembeli: {int(order.get('user_telegram_id') or 0)}",
    ])
    if reason:
        lines.append(f"Alasan: {reason[:300]}")
    return "\n".join(lines)


async def notify_owner(
    db, kind: str, order: Mapping[str, Any], reason: str = ""
) -> bool:
    """Kirim notifikasi pesanan ke chat userbot owner.

    Diam bila userbot tidak tersambung atau notifikasi dimatikan admin.
    Tidak pernah membocorkan session; isi pesan hanya data pesanan.
    """

    client = _client
    if client is None or not getattr(client, "is_connected", lambda: False)():
        return False
    try:
        settings = await db.get_settings()
        if str(settings.get(NOTIFY_SETTING, "1")).strip() == "0":
            return False
        event_key = f"{kind}:{order.get('id')}"
        now = time.time()
        if event_key in _SEEN:
            return False
        _SEEN[event_key] = now
        if len(_SEEN) > _SEEN_MAX:
            for key in list(_SEEN)[:100]:
                _SEEN.pop(key, None)
        await asyncio.wait_for(
            client.send_message("me", _alert_text(kind, order, reason)), TIMEOUT
        )
        return True
    except Exception:  # noqa: BLE001 - notifikasi tidak boleh mengganggu order
        logger.warning("Notifikasi userbot gagal dikirim.", exc_info=True)
        _SEEN.pop(f"{kind}:{order.get('id')}", None)
        return False


async def notify_message(db, text: str, key: str = "") -> bool:
    """Kirim teks bebas ke chat userbot owner (mis. deposit baru).

    Diam bila userbot tidak tersambung atau notifikasi dimatikan. ``key``
    mencegah teks yang sama terkirim dua kali.
    """

    client = _client
    if client is None or not getattr(client, "is_connected", lambda: False)():
        return False
    try:
        settings = await db.get_settings()
        if str(settings.get(NOTIFY_SETTING, "1")).strip() == "0":
            return False
        if key:
            if key in _SEEN:
                return False
            _SEEN[key] = time.time()
            if len(_SEEN) > _SEEN_MAX:
                for old in list(_SEEN)[:100]:
                    _SEEN.pop(old, None)
        await asyncio.wait_for(
            client.send_message("me", str(text)[:3500]), TIMEOUT
        )
        return True
    except Exception:  # noqa: BLE001 - notifikasi tidak boleh mengganggu alur
        logger.warning("Notifikasi teks userbot gagal dikirim.", exc_info=True)
        if key:
            _SEEN.pop(key, None)
        return False


async def notifications_enabled(db) -> bool:
    try:
        settings = await db.get_settings()
    except Exception:  # noqa: BLE001 - anggap aktif bila gagal dibaca
        return True
    return str(settings.get(NOTIFY_SETTING, "1")).strip() != "0"


def has_pending_login(owner_id: int) -> bool:
    return int(owner_id) in _pending


async def cancel_login(db, bot, owner_id: int) -> "dict[str, Any]":
    """Batalkan login yang sedang berjalan dan sambungkan lagi session lama."""

    client = _pending.pop(int(owner_id), None)
    _pending_phone.pop(int(owner_id), None)
    _pending_hash.pop(int(owner_id), None)
    if client is not None:
        await _disconnect(client)
    if _client is None:
        await resume(bot, db)
    return await status(db)


async def logout(db, owner_id: int) -> "tuple[bool, str]":
    """Putuskan userbot dan hapus session dari database."""

    global _client
    client = _client
    _client = None
    pending = _pending.pop(int(owner_id), None)
    _pending_phone.pop(int(owner_id), None)
    _pending_hash.pop(int(owner_id), None)
    note = ""
    for item in (client, pending):
        if item is None:
            continue
        try:
            await asyncio.wait_for(item.log_out(), TIMEOUT)
        except Exception:  # noqa: BLE001 - sesi bisa sudah tidak valid
            note = "Session sudah tidak aktif di Telegram."
        await _disconnect(item)
    await db.execute("DELETE FROM userbot_session WHERE id = 1")
    await db.audit(int(owner_id), "userbot_logout", "")
    return True, note or "Userbot diputuskan dan session dihapus dari database."


async def stop() -> None:
    """Tutup klien saat bot berhenti (tanpa logout akun)."""

    global _client
    client = _client
    _client = None
    if client is not None:
        await _disconnect(client)
    for item in list(_pending.values()):
        await _disconnect(item)
    _pending.clear()
    _pending_phone.clear()
    _pending_hash.clear()


def _friendly_error(exc: Exception) -> str:
    """Pesan aman untuk admin; tidak pernah memuat session atau password."""

    name = type(exc).__name__
    mapping = {
        "PhoneNumberInvalidError": "Nomor telepon tidak valid. Pakai format +628xxxxxxxxxx.",
        "PhoneNumberBannedError": "Nomor ini diblokir Telegram.",
        "PhoneCodeInvalidError": "Kode OTP salah. Coba lagi.",
        "PhoneCodeExpiredError": "Kode OTP kedaluwarsa. Minta kode baru.",
        "PasswordHashInvalidError": "Password 2FA salah.",
        "FloodWaitError": "Terlalu banyak percobaan. Tunggu beberapa menit.",
        "ApiIdInvalidError": "USERBOT_API_ID / USERBOT_API_HASH tidak cocok.",
        "AuthKeyUnregisteredError": "Session tidak valid. Login ulang.",
    }
    if name in mapping:
        return mapping[name]
    text = str(exc).strip() or name
    return text[:200]


__all__ = [
    "STATUS_ACTIVE",
    "STATUS_ERROR",
    "STATUS_INACTIVE",
    "STATUS_OFFLINE",
    "NOTIFY_SETTING",
    "cancel_login",
    "configured",
    "notifications_enabled",
    "notify_message",
    "notify_owner",
    "has_pending_login",
    "get_row",
    "logout",
    "request_code",
    "resume",
    "status",
    "stop",
    "submit_code",
    "submit_password",
    "telethon_available",
]
