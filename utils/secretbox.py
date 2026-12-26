"""Penyimpanan rahasia (API key) di database dengan enkripsi AES-256-GCM.

Format token::

    enc:v2:<nonce_b64>:<cipher_b64>

Token lama ``enc:v1:...`` (format stream HMAC kustom) masih bisa dibuka agar
API key yang sudah tersimpan tetap berfungsi, tetapi semua data baru ditulis
dengan AES-GCM dari pustaka ``cryptography``. Teks tanpa awalan ``enc:``
dianggap data lama yang belum terenkripsi dan dikembalikan apa adanya.

Kunci induk dibaca dari env ``PAYMENT_KEY_SECRET``; bila kosong, kunci acak
32 byte dibuat sekali di ``data/.secretbox.key`` (mode 0600) di samping
database. Tidak ada kunci cadangan deterministik: bila kunci tidak dapat
dibaca, operasi enkripsi gagal dengan error yang jelas.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
from pathlib import Path

from config import DB_PATH

logger = logging.getLogger(__name__)

PREFIX = "enc:v2:"
LEGACY_PREFIX = "enc:v1:"
KEY_FILE = Path(DB_PATH).expanduser().parent / ".secretbox.key"
_KEY_CACHE: "bytes | None" = None
_AAD = b"penelssmstore-secretbox-v2"


class SecretBoxError(RuntimeError):
    """Kunci atau pustaka enkripsi tidak tersedia."""


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text.encode("ascii"))


def _master_key() -> bytes:
    """Kunci induk dari env, atau file kunci yang dibuat sekali."""

    global _KEY_CACHE
    if _KEY_CACHE is not None:
        return _KEY_CACHE
    secret = os.getenv("PAYMENT_KEY_SECRET", "").strip()
    if secret:
        _KEY_CACHE = hashlib.sha256(secret.encode("utf-8")).digest()
        return _KEY_CACHE
    try:
        if KEY_FILE.exists():
            raw = _unb64(KEY_FILE.read_text(encoding="ascii").strip())
            if len(raw) != 32:
                raise ValueError("panjang kunci bukan 32 byte")
            _KEY_CACHE = raw
        else:
            KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
            _KEY_CACHE = os.urandom(32)
            KEY_FILE.write_text(_b64(_KEY_CACHE), encoding="ascii")
            try:
                KEY_FILE.chmod(0o600)
            except OSError:  # pragma: no cover - filesystem tanpa izin unix
                logger.warning("Tidak bisa mengunci izin file kunci rahasia.")
            logger.info("Kunci enkripsi rahasia dibuat: %s", KEY_FILE)
    except (OSError, ValueError) as exc:
        logger.error("Kunci enkripsi rahasia tidak dapat dibaca: %s", exc)
        raise SecretBoxError(
            "Kunci enkripsi rahasia tidak tersedia. Periksa izin "
            f"{KEY_FILE} atau isi PAYMENT_KEY_SECRET."
        ) from exc
    return _KEY_CACHE


def _aesgcm(key: bytes):
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as exc:  # pragma: no cover - dependensi wajib
        logger.error("Pustaka cryptography belum terpasang: %s", exc)
        raise SecretBoxError(
            "Paket cryptography belum terpasang. Jalankan: pip install cryptography"
        ) from exc
    return AESGCM(key)


def _legacy_stream(key: bytes, nonce: bytes, length: int) -> bytes:
    """Stream lama (khusus membuka token enc:v1). Jangan dipakai untuk data baru."""

    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(
            key, b"secretbox-stream" + nonce + counter.to_bytes(8, "big"), hashlib.sha256
        ).digest()
        out += block
        counter += 1
    return bytes(out[:length])


def _unseal_v1(text: str) -> str:
    """Buka token format lama; dipakai hanya untuk migrasi data tersimpan."""

    nonce_b64, cipher_b64, tag_b64 = text[len(LEGACY_PREFIX) :].split(":", 2)
    nonce, cipher, tag = _unb64(nonce_b64), _unb64(cipher_b64), _unb64(tag_b64)
    key = _master_key()
    expect = hmac.new(key, b"secretbox-tag" + nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expect):
        raise ValueError("tag tidak cocok")
    return bytes(a ^ b for a, b in zip(cipher, _legacy_stream(key, nonce, len(cipher)))).decode(
        "utf-8"
    )


def is_sealed(token: object) -> bool:
    text = str(token or "")
    return text.startswith(PREFIX) or text.startswith(LEGACY_PREFIX)


def seal(text: str) -> str:
    """Enkripsi teks dengan AES-256-GCM; hasilnya token siap disimpan."""

    plain = str(text or "")
    if not plain:
        return ""
    key = _master_key()
    nonce = os.urandom(12)
    cipher = _aesgcm(key).encrypt(nonce, plain.encode("utf-8"), _AAD)
    return f"{PREFIX}{_b64(nonce)}:{_b64(cipher)}"


def unseal(token: object) -> str:
    """Buka token enkripsi; teks biasa dikembalikan apa adanya."""

    text = str(token or "")
    if not text:
        return ""
    if text.startswith(PREFIX):
        try:
            nonce_b64, cipher_b64 = text[len(PREFIX) :].split(":", 1)
            nonce, cipher = _unb64(nonce_b64), _unb64(cipher_b64)
            return _aesgcm(_master_key()).decrypt(nonce, cipher, _AAD).decode("utf-8")
        except SecretBoxError:
            return ""
        except Exception:  # noqa: BLE001 - token rusak/tidak cocok
            logger.warning("Rahasia tersimpan tidak dapat dibuka. Isi ulang API key.")
            return ""
    if text.startswith(LEGACY_PREFIX):
        try:
            return _unseal_v1(text)
        except SecretBoxError:
            return ""
        except Exception:  # noqa: BLE001
            logger.warning("Rahasia tersimpan tidak dapat dibuka. Isi ulang API key.")
            return ""
    return text


def mask(secret: object) -> str:
    """Tampilan aman untuk admin: hanya awal dan akhir key."""

    text = str(secret or "")
    if not text:
        return "Belum diisi"
    if len(text) <= 12:
        return "Tersimpan ✅"
    return f"{text[:8]}…{text[-4:]}"
