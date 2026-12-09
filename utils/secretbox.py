"""Penyimpanan rahasia (API key) di database dengan enkripsi.

Hanya memakai pustaka bawaan Python, jadi tetap jalan di VPS maupun Termux
tanpa paket kripto tambahan. Format token::

    enc:v1:<nonce_b64>:<cipher_b64>:<tag_b64>

Kunci induk dibaca dari env ``PAYMENT_KEY_SECRET``; bila kosong, kunci acak
32 byte dibuat sekali di ``data/.secretbox.key`` (mode 0600) di samping
database. Teks tanpa awalan ``enc:v1:`` dianggap data lama yang belum
terenkripsi dan dikembalikan apa adanya, sehingga API key yang sudah
tersimpan sebelum pembaruan ini tetap bisa dipakai.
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

PREFIX = "enc:v1:"
KEY_FILE = Path(DB_PATH).expanduser().parent / ".secretbox.key"
_KEY_CACHE: "bytes | None" = None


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
            _KEY_CACHE = _unb64(KEY_FILE.read_text(encoding="ascii").strip())
        else:
            KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
            _KEY_CACHE = os.urandom(32)
            KEY_FILE.write_text(_b64(_KEY_CACHE), encoding="ascii")
            try:
                KEY_FILE.chmod(0o600)
            except OSError:  # pragma: no cover - filesystem tanpa izin unix
                logger.warning("Tidak bisa mengunci izin file kunci rahasia.")
            logger.info("Kunci enkripsi rahasia dibuat: %s", KEY_FILE)
    except (OSError, ValueError):
        logger.exception("Kunci enkripsi rahasia tidak dapat dibaca.")
        _KEY_CACHE = hashlib.sha256(b"penelssmstore-fallback").digest()
    return _KEY_CACHE


def _stream(key: bytes, nonce: bytes, length: int) -> bytes:
    """Aliran kunci dari HMAC-SHA256 (pola CTR)."""

    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(
            key, b"secretbox-stream" + nonce + counter.to_bytes(8, "big"), hashlib.sha256
        ).digest()
        out += block
        counter += 1
    return bytes(out[:length])


def is_sealed(token: object) -> bool:
    return str(token or "").startswith(PREFIX)


def seal(text: str) -> str:
    """Enkripsi teks; hasilnya token siap disimpan di kolom settings."""

    plain = str(text or "")
    if not plain:
        return ""
    key = _master_key()
    nonce = os.urandom(12)
    raw = plain.encode("utf-8")
    cipher = bytes(a ^ b for a, b in zip(raw, _stream(key, nonce, len(raw))))
    tag = hmac.new(key, b"secretbox-tag" + nonce + cipher, hashlib.sha256).digest()
    return f"{PREFIX}{_b64(nonce)}:{_b64(cipher)}:{_b64(tag)}"


def unseal(token: object) -> str:
    """Buka token enkripsi; teks biasa dikembalikan apa adanya."""

    text = str(token or "")
    if not text:
        return ""
    if not is_sealed(text):
        return text
    try:
        nonce_b64, cipher_b64, tag_b64 = text[len(PREFIX) :].split(":", 2)
        nonce, cipher, tag = _unb64(nonce_b64), _unb64(cipher_b64), _unb64(tag_b64)
        key = _master_key()
        expect = hmac.new(key, b"secretbox-tag" + nonce + cipher, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expect):
            raise ValueError("tag tidak cocok")
        return bytes(a ^ b for a, b in zip(cipher, _stream(key, nonce, len(cipher)))).decode(
            "utf-8"
        )
    except (ValueError, TypeError):
        logger.warning("Rahasia tersimpan tidak dapat dibuka. Isi ulang API key.")
        return ""


def mask(secret: object) -> str:
    """Tampilan aman untuk admin: hanya awal dan akhir key."""

    text = str(secret or "")
    if not text:
        return "Belum diisi"
    if len(text) <= 12:
        return "Tersimpan ✅"
    return f"{text[:8]}…{text[-4:]}"
