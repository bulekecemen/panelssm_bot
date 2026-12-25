"""Userbot khusus owner memakai Pyrogram (paket ``pyrofork``).

Session disimpan terenkripsi di tabel ``userbot_session`` (satu baris, id=1).
Session TIDAK pernah dikirim ke chat; yang ditampilkan hanya status, nomor
telepon tersamar, dan nama perangkat.

Fitur ini butuh ``api_id`` dan ``api_hash`` dari https://my.telegram.org. Keduanya
diisi langsung di bot (Admin → Userbot → API ID & Hash) dan disimpan di tabel
``settings``; ``USERBOT_API_ID`` / ``USERBOT_API_HASH`` di ``.env`` hanya cadangan
lama. Bila Pyrogram belum terpasang atau kredensial kosong, bot utama tetap
berjalan normal dan userbot berstatus nonaktif.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import logging
import time
from typing import Any, Mapping

from config import (
    ADMIN_IDS,
    USERBOT_API_HASH,
    USERBOT_API_ID,
    USERBOT_OWNER_ID,
    owner_id as config_owner_id,
    set_owner_id as _set_runtime_owner,
)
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
# Kredensial aplikasi Telegram. API hash disimpan terenkripsi.
API_ID_SETTING = "userbot_api_id"
API_HASH_SETTING = "userbot_api_hash"
# ID owner yang diatur dari menu bot. Kosong = USERBOT_OWNER_ID / admin pertama.
OWNER_SETTING = "userbot_owner_id"
# Penjaga pesan ganda untuk event yang sama (mis. job pemulihan berulang).
_SEEN: "dict[str, float]" = {}
_SEEN_MAX = 500

# Klien aktif (setelah login/restart).
_client: Any = None
# Klien sementara selama proses login. Hanya di memori, tidak di database.
_pending: "dict[int, Any]" = {}
_pending_phone: "dict[int, str]" = {}
_pending_hash: "dict[int, str]" = {}
# Bot dan task penunggu untuk login QR (tanpa kode OTP).
_pending_bot: "dict[int, Any]" = {}
_qr_tasks: "dict[int, Any]" = {}
# Token QR Telegram berlaku ~30 detik; ulangi beberapa kali sebelum menyerah.
QR_WAIT = 30
QR_ROUNDS = 10


async def get_credentials(db) -> "tuple[int, str]":
    """API ID dan API hash userbot: dari database, lalu dari .env."""

    raw_id = ""
    raw_hash = ""
    try:
        raw_id = str(await db.get_setting(API_ID_SETTING, "") or "")
        raw_hash = str(await db.get_setting(API_HASH_SETTING, "") or "")
    except Exception:  # noqa: BLE001 - .env tetap dipakai bila DB gagal
        logger.warning("Kredensial userbot dari database gagal dibaca.")
    try:
        api_id = int(raw_id.strip())
    except (TypeError, ValueError):
        api_id = 0
    api_hash = secretbox.unseal(raw_hash).strip()
    if not api_id:
        api_id = int(USERBOT_API_ID or 0)
    if not api_hash:
        api_hash = str(USERBOT_API_HASH or "").strip()
    return api_id, api_hash


async def configured(db) -> bool:
    """True bila API ID dan API hash userbot sudah diatur."""

    api_id, api_hash = await get_credentials(db)
    return bool(api_id and api_hash)


def _valid_api_hash(value: str) -> bool:
    text = str(value or "").strip()
    return len(text) == 32 and all(ch in "0123456789abcdef" for ch in text.lower())


async def set_api_id(db, actor_id: int, value: str) -> "tuple[bool, str]":
    """Simpan API ID userbot yang dikirim owner lewat chat."""

    text = "".join(ch for ch in str(value or "") if ch.isdigit())
    if not text or len(text) < 5 or len(text) > 12:
        return False, "API ID harus angka, 5-12 digit. Salin dari my.telegram.org."
    await db.set_setting(API_ID_SETTING, text)
    await db.audit(int(actor_id), "userbot_api_id", "diperbarui")
    return True, "API ID tersimpan."


async def get_owner_id(db) -> int:
    """ID owner tersimpan di database, atau nilai .env bila kosong."""

    try:
        raw = str(await db.get_setting(OWNER_SETTING, "") or "").strip()
    except Exception:  # noqa: BLE001 - .env tetap dipakai bila DB gagal
        raw = ""
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 0
    return value or int(USERBOT_OWNER_ID or 0)


async def load_owner(db) -> int:
    """Muat ID owner dari database saat bot mulai."""

    value = await get_owner_id(db)
    _set_runtime_owner(value)
    return value


async def get_saved_owner(db) -> int:
    """ID owner yang tersimpan di database (0 bila belum diatur)."""

    try:
        raw = str(await db.get_setting(OWNER_SETTING, "") or "").strip()
    except Exception:  # noqa: BLE001 - anggap belum diatur
        return 0
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


async def reset_owner(db, actor_id: int) -> "tuple[bool, str]":
    """Hapus ID owner dari database; owner kembali ke .env / admin pertama."""

    if not await get_saved_owner(db):
        return False, "ID owner di database belum diatur. Tidak ada yang perlu direset."
    await db.execute("DELETE FROM settings WHERE key = ?", (OWNER_SETTING,))
    _set_runtime_owner(0)
    await db.audit(int(actor_id), "userbot_owner_id", "reset")
    return True, "ID owner direset. Owner kembali ke nilai .env / admin pertama."


async def owner_candidate(
    db, value: str
) -> "tuple[dict[str, Any] | None, str]":
    """Cek calon owner dan kembalikan nama/username untuk konfirmasi.

    Hasil ``(data, "")`` bila ID sah; ``id`` 0 berarti reset ke `.env`.
    Hasil ``(None, pesan)`` bila ID tidak sah atau tidak dikenal.
    """

    text = "".join(ch for ch in str(value or "") if ch.isdigit())
    if text == "0":
        return {"id": 0, "full_name": "", "username": ""}, ""
    if not text or len(text) < 5 or len(text) > 20:
        return None, "ID owner harus angka Telegram ID, 5-20 digit."
    owner = int(text)
    row = await db.fetchone(
        "SELECT full_name, username FROM users WHERE telegram_id = ?", (owner,)
    )
    if row is not None:
        return {
            "id": owner,
            "full_name": str(row.get("full_name") or ""),
            "username": str(row.get("username") or ""),
        }, ""
    if owner in ADMIN_IDS:
        return {"id": owner, "full_name": "Admin .env", "username": ""}, ""
    return None, (
        f"ID {owner} belum pernah memakai bot, jadi mungkin salah ketik. "
        "Minta akun itu kirim /start dulu, lalu ulangi. "
        "Ketik 0 untuk kembali ke owner .env."
    )


async def set_owner(db, actor_id: int, value: str) -> "tuple[bool, str]":
    """Simpan ID owner baru dari menu bot. ``0`` = kembali ke .env."""

    text = "".join(ch for ch in str(value or "") if ch.isdigit())
    if text == "0":
        return await reset_owner(db, actor_id)
    if not text or len(text) < 5 or len(text) > 20:
        return False, "ID owner harus angka Telegram ID, 5-20 digit."
    owner = int(text)
    # Cegah salah ketik mengunci semua admin: ID harus dikenal bot dulu.
    if owner not in ADMIN_IDS:
        row = await db.fetchone(
            "SELECT 1 AS ada FROM users WHERE telegram_id = ?", (owner,)
        )
        if row is None:
            return False, (
                f"ID {owner} belum pernah memakai bot, jadi mungkin salah ketik. "
                "Minta akun itu kirim /start dulu, lalu ulangi. "
                "Ketik 0 untuk kembali ke owner .env."
            )
    await db.set_setting(OWNER_SETTING, str(owner))
    _set_runtime_owner(owner)
    await db.audit(int(actor_id), "userbot_owner_id", str(owner))
    return True, f"ID owner disimpan: {owner}."


async def set_api_hash(db, actor_id: int, value: str) -> "tuple[bool, str]":
    """Simpan API hash userbot (terenkripsi, tidak pernah ditampilkan)."""

    text = str(value or "").strip()
    if not _valid_api_hash(text):
        return False, "API Hash harus 32 huruf/angka hex. Salin dari my.telegram.org."
    await db.set_setting(API_HASH_SETTING, secretbox.seal(text.lower()))
    await db.audit(int(actor_id), "userbot_api_hash", "diperbarui")
    return True, "API Hash tersimpan terenkripsi."


def pyrogram_available() -> bool:
    try:
        __import__("pyrogram")
    except Exception:  # noqa: BLE001 - opsional
        return False
    return True


def _imports():
    from pyrogram import Client

    return Client


def _new_client(session: str = "", api_id: int = 0, api_hash: str = ""):
    Client = _imports()
    return Client(
        name="panelssm_userbot",
        api_id=int(api_id),
        api_hash=str(api_hash),
        session_string=session or None,
        in_memory=True,
        device_model="PanelSSM Userbot",
    )


def _is_online(client: Any) -> bool:
    """True bila klien ada dan tersambung (atribut atau method)."""

    if client is None:
        return False
    value = getattr(client, "is_connected", False)
    if callable(value):
        try:
            value = value()
        except Exception:  # noqa: BLE001 - anggap terputus
            return False
    return bool(value)


async def _initialize(client: Any) -> None:
    """Mulai dispatcher Pyrogram sekali agar update/perintah masuk."""

    if getattr(client, "is_initialized", False):
        return
    target = getattr(client, "initialize", None)
    if not callable(target):
        return
    try:
        result = target()
        if inspect.isawaitable(result):
            await result
    except ConnectionError:
        pass


async def _export_session(client: Any) -> str:
    """Ambil string session dari klien Pyrogram (atau klien palsu)."""

    target = getattr(client, "export_session_string", None)
    if callable(target):
        value = target()
        if inspect.isawaitable(value):
            value = await value
        if value:
            return str(value)
    session = getattr(client, "session", None)
    save = getattr(session, "save", None)
    if callable(save):
        value = save()
        return str(value or "")
    return ""


def _qr_url(result: Any) -> str:
    """Bangun tautan ``tg://login`` dari hasil ``sign_in_qrcode``."""

    token = getattr(result, "token", None)
    if not token:
        return ""
    if isinstance(token, (bytes, bytearray)):
        token = base64.b64encode(bytes(token)).decode("ascii")
    return f"tg://login?token={token}"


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
    api_id, api_hash = await get_credentials(db)
    online = _is_online(_client)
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
        "configured": bool(api_id and api_hash),
        "api_id": int(api_id or 0),
        "has_hash": bool(api_hash),
        "owner": int(config_owner_id() or 0),
        "pyrogram": pyrogram_available(),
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

    if not await configured(db) or not pyrogram_available():
        return
    api_id, api_hash = await get_credentials(db)
    row = await get_row(db)
    if not row or not row.get("session_enc"):
        return
    session = secretbox.unseal(row["session_enc"])
    if not session:
        await _mark_error(db, int(row["owner_id"]), str(row.get("phone") or ""), "Session tidak dapat dibuka.")
        return
    global _client
    try:
        client = _new_client(session, api_id, api_hash)
        await asyncio.wait_for(client.connect(), TIMEOUT)
        try:
            me = await asyncio.wait_for(client.get_me(), TIMEOUT)
        except Exception:  # noqa: BLE001 - session ditolak Telegram
            me = None
        if not me:
            await _disconnect(client)
            await _mark_error(
                db, int(row["owner_id"]), str(row.get("phone") or ""), "Session tidak valid. Login ulang."
            )
            return
        try:
            client.me = me
        except Exception:  # noqa: BLE001 - atribut khusus Pyrogram
            pass
        await _initialize(client)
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


async def _drop_pending(owner_id: int) -> None:
    """Hentikan login sementara (termasuk QR) tanpa menyentuh session aktif."""

    key = int(owner_id)
    task = _qr_tasks.pop(key, None)
    if task is not None and not task.done() and task is not asyncio.current_task():
        task.cancel()
        try:
            await task
        except BaseException:  # noqa: BLE001 - task yang dibatalkan boleh diam
            pass
    client = _pending.pop(key, None)
    _pending_phone.pop(key, None)
    _pending_hash.pop(key, None)
    _pending_bot.pop(key, None)
    if client is not None:
        await _disconnect(client)


async def _qr_notify(bot, owner_id: int, text: str) -> None:
    """Kirim kabar login QR ke chat owner; diam bila bot tidak tersedia."""

    if bot is None:
        return
    try:
        await bot.send_message(int(owner_id), str(text)[:3500])
    except Exception:  # noqa: BLE001 - notifikasi tidak boleh menggagalkan login
        logger.warning("Notifikasi login QR userbot gagal dikirim.", exc_info=True)


async def request_qr(db, owner_id: int, bot=None) -> "tuple[bool, str]":
    """Mulai login lewat QR/link ``tg://login``, tanpa kode OTP.

    Telegram memblokir kode OTP yang dianggap dibagikan (mis. diketik di chat),
    jadi QR adalah cara yang dianjurkan. Hasil ``(berhasil, url)``.
    """

    global _client
    key = int(owner_id)
    api_id, api_hash = await get_credentials(db)
    if not (api_id and api_hash):
        return False, "USERBOT_API_ID / USERBOT_API_HASH belum diatur. Buka Admin → Userbot → 🔑 API ID & Hash."
    if not pyrogram_available():
        return False, "Paket Pyrogram belum terpasang. Jalankan pip install -r requirements.txt."
    await _drop_pending(key)
    suspended = _client
    if suspended is not None:
        await _disconnect(suspended)
        _client = None
    try:
        client = _new_client("", api_id, api_hash)
        await asyncio.wait_for(client.connect(), TIMEOUT)
        await _initialize(client)
        token = await asyncio.wait_for(client.sign_in_qrcode(), TIMEOUT)
        url = _qr_url(token)
        if not url:
            raise RuntimeError("Telegram tidak memberi token QR.")
    except Exception as exc:  # noqa: BLE001 - pesan ke admin
        logger.warning("Gagal memulai login QR userbot: %s", exc)
        if suspended is not None:
            try:
                await asyncio.wait_for(suspended.connect(), TIMEOUT)
                _client = suspended
            except Exception:  # noqa: BLE001 - biarkan resume berikutnya mencoba
                logger.warning("Session userbot lama belum bisa disambungkan.")
        return False, _friendly_error(exc)
    _pending[key] = client
    _pending_phone[key] = ""
    _pending_hash[key] = ""
    _pending_bot[key] = bot
    _qr_tasks[key] = asyncio.create_task(_watch_qr(db, key, client, token))
    return True, url


async def _wait_qr_update(client: Any, timeout: int) -> None:
    """Tunggu Telegram mengirim UpdateLoginToken setelah QR dipindai."""

    waiter = getattr(client, "_wait_for_update_login_token", None)
    if not callable(waiter):
        raise asyncio.TimeoutError
    result = waiter()
    if inspect.isawaitable(result):
        await asyncio.wait_for(result, timeout)


async def _watch_qr(db, owner_id: int, client: Any, token: Any) -> None:
    """Tunggu persetujuan QR. Kirim tautan baru bila token kedaluwarsa."""

    key = int(owner_id)
    bot = _pending_bot.get(key)
    try:
        for _ in range(QR_ROUNDS):
            try:
                await _wait_qr_update(client, QR_WAIT)
                result = await client.sign_in_qrcode()
            except (asyncio.TimeoutError, TimeoutError):
                try:
                    result = await client.sign_in_qrcode()
                except Exception as exc:  # noqa: BLE001 - QR tidak bisa dibuat lagi
                    logger.warning("QR userbot gagal dibuat ulang: %s", exc)
                    await _qr_notify(
                        bot,
                        key,
                        "❌ Login QR berhenti: " + _friendly_error(exc)
                        + "\nBuka Admin → Userbot untuk mencoba lagi.",
                    )
                    await _drop_pending(key)
                    return
                url = _qr_url(result)
                if url:
                    await _qr_notify(
                        bot, key, "🔄 QR lama kedaluwarsa. Ini tautan baru:\n" + url
                    )
                else:
                    activated, message = await _activate(db, key, client, "", bot)
                    await _qr_notify(bot, key, message)
                    return
                continue
            except Exception as exc:  # noqa: BLE001 - termasuk 2FA
                name = type(exc).__name__.lower()
                if "password" in name or "sessionpassword" in name:
                    await _qr_notify(
                        bot,
                        key,
                        "🔐 QR disetujui, tetapi akun memakai password 2FA. "
                        "Buka Admin → Userbot → 🔐 Password 2FA, lalu kirim password.",
                    )
                    return
                logger.warning("Login QR userbot gagal: %s", exc)
                await _qr_notify(
                    bot, key, "❌ Login QR gagal: " + _friendly_error(exc)
                )
                await _drop_pending(key)
                return
            # Masih berupa token berarti QR belum disetujui; tampilkan tautan baru.
            if getattr(result, "token", None):
                url = _qr_url(result)
                if url:
                    await _qr_notify(
                        bot, key, "🔄 QR diperbarui. Ini tautan baru:\n" + url
                    )
                continue
            # QR disetujui: simpan session.
            activated, message = await _activate(db, key, client, "", bot)
            await _qr_notify(bot, key, message)
            if not activated:
                return
            return
        await _qr_notify(
            bot, key, "⌛ QR tidak disetujui. Buka Admin → Userbot untuk mencoba lagi."
        )
        await _drop_pending(key)
    finally:
        if _qr_tasks.get(key) is asyncio.current_task():
            _qr_tasks.pop(key, None)


async def request_code(db, owner_id: int, phone: str) -> "tuple[bool, str]":
    """Minta kode OTP Telegram dikirim ke aplikasi pemilik nomor.

    Klien aktif lama diputus lebih dulu: login ulang menggantikan session lama,
    jadi dua klien tidak boleh memakai akun yang sama bersamaan.
    """

    global _client
    api_id, api_hash = await get_credentials(db)
    if not (api_id and api_hash):
        return False, "USERBOT_API_ID / USERBOT_API_HASH belum diatur. Buka Admin → Userbot → 🔑 API ID & Hash."
    if not pyrogram_available():
        return False, "Paket Pyrogram belum terpasang. Jalankan pip install -r requirements.txt."
    await _drop_pending(int(owner_id))
    suspended = _client
    if suspended is not None:
        await _disconnect(suspended)
        _client = None
    try:
        client = _new_client("", api_id, api_hash)
        await asyncio.wait_for(client.connect(), TIMEOUT)
        sent = await asyncio.wait_for(client.send_code(phone), TIMEOUT)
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
            client.sign_in(
                phone_number=phone, phone_code=code, phone_code_hash=code_hash
            ),
            TIMEOUT,
        )
    except Exception as exc:  # noqa: BLE001 - termasuk SessionPasswordNeeded
        name = type(exc).__name__
        if name in ("SessionPasswordNeeded", "SessionPasswordNeededError"):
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
    if client is None:
        return "error", "Sesi login tidak ditemukan. Tekan JADI USERBOT atau 📷 Login QR lagi."
    try:
        await asyncio.wait_for(client.check_password(password), TIMEOUT)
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
        if not phone:
            raw_phone = str(getattr(me, "phone", "") or "")
            phone = ("+" + raw_phone) if raw_phone else ""
        name = " ".join(
            part for part in (getattr(me, "first_name", "") or "", getattr(me, "last_name", "") or "") if part
        )
        username = getattr(me, "username", "") or ""
        device = name or "Tanpa nama"
        if username:
            device += f" (@{username})"
        session = await _export_session(client)
        if not session:
            raise ValueError("Session kosong.")
        await _save_active(db, int(owner_id), phone, session, device[:120])
        try:
            client.me = me
        except Exception:  # noqa: BLE001 - atribut khusus Pyrogram
            pass
        await _initialize(client)
        if _client is not None and _client is not client:
            await _disconnect(_client)
        _client = client
        _pending.pop(int(owner_id), None)
        _pending_phone.pop(int(owner_id), None)
        _pending_hash.pop(int(owner_id), None)
        _pending_bot.pop(int(owner_id), None)
        await db.audit(int(owner_id), "userbot_login", device[:120])
        # Menu perintah §6.4 langsung tersedia setelah login, termasuk login QR
        # yang tidak membawa objek bot utama.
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
    if not _is_online(client):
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
    if not _is_online(client):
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

    await _drop_pending(int(owner_id))
    if _client is None:
        await resume(bot, db)
    return await status(db)


async def logout(db, owner_id: int) -> "tuple[bool, str]":
    """Putuskan userbot dan hapus session dari database."""

    global _client
    await _drop_pending(int(owner_id))
    client = _client
    _client = None
    note = ""
    for item in (client,):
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
    for task in list(_qr_tasks.values()):
        if not task.done():
            task.cancel()
    _qr_tasks.clear()
    for item in list(_pending.values()):
        await _disconnect(item)
    _pending.clear()
    _pending_phone.clear()
    _pending_hash.clear()
    _pending_bot.clear()


def _friendly_error(exc: Exception) -> str:
    """Pesan aman untuk admin; tidak pernah memuat session atau password."""

    name = type(exc).__name__
    mapping = {
        "PhoneNumberInvalid": "Nomor telepon tidak valid. Pakai format +628xxxxxxxxxx.",
        "PhoneNumberBanned": "Nomor ini diblokir Telegram.",
        "PhoneCodeInvalid": "Kode OTP salah. Coba lagi.",
        "PhoneCodeExpired": (
            "Kode OTP kedaluwarsa atau ditolak Telegram karena kode dianggap "
            "dibagikan. Pakai 📷 Login QR (tanpa OTP)."
        ),
        "PhoneCodeEmpty": "Kode OTP kosong. Minta kode baru.",
        "SessionPasswordNeeded": (
            "Akun ini memakai verifikasi dua langkah. Kirim password 2FA."
        ),
        "PasswordHashInvalid": "Password 2FA salah.",
        "PasswordMissmatch": "Password 2FA salah.",
        "FloodWait": "Terlalu banyak percobaan. Tunggu beberapa menit.",
        "ApiIdInvalid": "USERBOT_API_ID / USERBOT_API_HASH tidak cocok. Periksa lagi di Admin → Userbot.",
        "AuthKeyUnregistered": "Session tidak valid. Login ulang.",
        "AuthKeyInvalid": "Session tidak valid. Login ulang.",
        "SessionRevoked": "Session dicabut Telegram. Login ulang.",
        "UserDeactivated": "Akun ini dinonaktifkan Telegram.",
        "UserDeactivatedBan": "Akun ini diblokir Telegram.",
    }
    if name in mapping:
        return mapping[name]
    text = str(exc).strip() or name
    upper = text.upper()
    if "SESSION_PASSWORD_NEEDED" in upper:
        return "Akun ini memakai verifikasi dua langkah. Kirim password 2FA."
    if "PHONE_CODE_INVALID" in upper:
        return "Kode OTP salah. Coba lagi."
    if "PHONE_CODE_EXPIRED" in upper:
        return (
            "Kode OTP kedaluwarsa atau ditolak Telegram karena kode dianggap "
            "dibagikan. Pakai 📷 Login QR (tanpa OTP)."
        )
    if "PASSWORD_HASH_INVALID" in upper:
        return "Password 2FA salah."
    if "API_ID_INVALID" in upper:
        return "USERBOT_API_ID / USERBOT_API_HASH tidak cocok. Periksa lagi di Admin → Userbot."
    if "AUTH_KEY_UNREGISTERED" in upper or "AUTH_KEY_INVALID" in upper:
        return "Session tidak valid. Login ulang."
    if "FLOOD_WAIT" in upper:
        return "Terlalu banyak percobaan. Tunggu beberapa menit."
    low = text.lower()
    if "previously shared" in low or "sign in was not allowed" in low:
        return (
            "Telegram menolak login ini karena kode OTP dianggap dibagikan. "
            "Pakai 📷 Login QR (tanpa OTP)."
        )
    return text[:200]


__all__ = [
    "STATUS_ACTIVE",
    "STATUS_ERROR",
    "STATUS_INACTIVE",
    "STATUS_OFFLINE",
    "NOTIFY_SETTING",
    "API_HASH_SETTING",
    "API_ID_SETTING",
    "OWNER_SETTING",
    "cancel_login",
    "get_owner_id",
    "get_saved_owner",
    "owner_candidate",
    "load_owner",
    "reset_owner",
    "set_owner",
    "configured",
    "get_credentials",
    "set_api_hash",
    "set_api_id",
    "notifications_enabled",
    "notify_message",
    "notify_owner",
    "has_pending_login",
    "get_row",
    "logout",
    "request_code",
    "request_qr",
    "resume",
    "status",
    "stop",
    "submit_code",
    "submit_password",
    "pyrogram_available",
]
