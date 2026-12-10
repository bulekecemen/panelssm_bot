"""Helper QRIS: konversi base64 dan masking rahasia."""

from __future__ import annotations

import base64
import binascii


class QrisError(ValueError):
    """Data QRIS tidak valid."""


def qris_png_bytes(value: str) -> bytes:
    """Ubah ``qr_image`` (base64 dari API) menjadi byte PNG.

    Modul ini tidak mengubah gambar sama sekali; data hanya diteruskan.
    """

    raw = str(value or "").strip()
    if not raw:
        raise QrisError("Data QRIS kosong.")
    if raw.startswith("data:") and "," in raw:
        raw = raw.split(",", 1)[1]
    try:
        data = base64.b64decode(raw, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise QrisError("Data QRIS bukan base64 yang valid.") from exc
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise QrisError("Data QRIS bukan gambar PNG.")
    return data


def mask_secret(value: str) -> str:
    """Tampilkan sebagian kecil rahasia untuk log; jangan pernah nilai penuh."""

    text = str(value or "")
    if not text:
        return "-"
    if len(text) <= 8:
        return "*" * len(text)
    return f"{text[:4]}****{text[-2:]}"


__all__ = ["QrisError", "mask_secret", "qris_png_bytes"]
