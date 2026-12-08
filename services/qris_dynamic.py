"""QRIS dinamis per pesanan dari satu QRIS statis pribadi.

Alur:

1. Payload QRIS **statis** pribadi disimpan di server (``.env`` atau panel
   admin), bukan gambarnya.
2. Untuk setiap order, Tag ``01`` diubah dari ``11`` (statis) menjadi ``12``
   (dinamis), Tag ``54`` berisi nominal ``total + kode unik`` disisipkan tepat
   sebelum Tag ``58``, lalu CRC16-CCITT Tag ``63`` dihitung ulang.
3. Payload final diverifikasi ulang (parse + CRC + posisi tag) sebelum
   digambar menjadi PNG. Payload yang tidak lolos tidak pernah dirender.
4. QR hanya berlaku 30 menit; saat order kedaluwarsa kode dibebaskan dan file
   QR dihapus.

Catatan penting: QRIS statis pribadi **tidak** mengirim callback pembayaran.
Nominal yang tampil saat scan berasal dari Tag ``54``, tetapi status lunas
tetap ditentukan oleh mutasi rekening (CSV/webhook/SMS).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4

from config import (
    BASE_DIR,
    QR_IMAGE_DIR,
    QR_LOGO_PATH,
    QR_PIXEL_BOX,
    STATIC_QRIS_PAYMENT_STRING,
)
from utils.helpers import esc, fmt_dt, format_rupiah

logger = logging.getLogger(__name__)

CRC_TAG = "63"


class QRISError(ValueError):
    """Payload QRIS tidak valid / tidak bisa dijadikan QR dinamis."""


# ------------------------------------------------------------------- TLV dasar
def parse_tlv(payload: str) -> "list[tuple[str, str, str]]":
    """Pecah payload EMV menjadi ``(tag, value, raw)`` berurutan.

    ``raw`` adalah potongan asli ``tag + panjang + nilai`` sehingga payload
    bisa disusun ulang tanpa mengubah bagian yang tidak disentuh.
    """

    text = str(payload or "").strip()
    if not text:
        raise QRISError("Payload QRIS kosong.")
    entries: "list[tuple[str, str, str]]" = []
    index = 0
    while index < len(text):
        if index + 4 > len(text):
            raise QRISError(f"Tag terpotong pada posisi {index}.")
        tag = text[index : index + 2]
        length_text = text[index + 2 : index + 4]
        if not tag.isdigit() or not length_text.isdigit():
            raise QRISError(f"Format tag/length tidak valid pada posisi {index}.")
        length = int(length_text)
        start = index + 4
        end = start + length
        if end > len(text):
            raise QRISError(f"Nilai tag {tag} melebihi panjang payload.")
        entries.append((tag, text[start:end], text[index:end]))
        index = end
    if not entries:
        raise QRISError("Payload QRIS tidak memiliki tag.")
    return entries


def _tlv(tag: str, value: str) -> str:
    if len(value) > 99:
        raise QRISError(f"Nilai tag {tag} terlalu panjang ({len(value)} karakter).")
    return f"{tag}{len(value):02d}{value}"


def _as_mapping(payload: str) -> "dict[str, str]":
    return {tag: value for tag, value, _ in parse_tlv(payload)}


def crc16_ccitt(payload: str) -> str:
    """CRC16-CCITT (CCITT-FALSE): poly ``0x1021``, init ``0xFFFF``, 4 hex besar."""

    crc = 0xFFFF
    for byte in str(payload).encode("utf-8"):
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return f"{crc:04X}"


def _with_crc(payload: str) -> str:
    """Ganti/hitung Tag 63 dari isi payload tanpa Tag 63."""

    entries = [(tag, value) for tag, value, _ in parse_tlv(payload) if tag != CRC_TAG]
    body = "".join(_tlv(tag, value) for tag, value in entries) + "6304"
    return body + crc16_ccitt(body)


def _assert_crc(payload: str) -> None:
    text = str(payload or "").strip()
    if len(text) < 8 or text[-8:-4] != "6304":
        raise QRISError("Payload QRIS tidak diakhiri Tag 63 (CRC).")
    expected = text[-4:].upper()
    actual = crc16_ccitt(text[:-4])
    if expected != actual:
        raise QRISError(
            f"Checksum QRIS tidak valid (terbaca {expected}, seharusnya {actual})."
        )


def set_tag_value(payload: str, tag: str, value: str) -> str:
    """Set nilai tag; Tag 54 disisipkan tepat sebelum Tag 58.

    Bila payload sudah punya Tag 63, checksum dihitung ulang otomatis agar
    hasilnya tidak pernah memuat CRC lama.
    """

    tag = str(tag)
    if len(tag) != 2 or not tag.isdigit():
        raise QRISError("Tag harus dua digit angka.")
    value = str(value)
    entries = [(t, v) for t, v, _ in parse_tlv(payload) if t != CRC_TAG]
    had_crc = any(t == CRC_TAG for t, _, _ in parse_tlv(payload))
    replaced = False
    for index, (current, _) in enumerate(entries):
        if current == tag:
            entries[index] = (tag, value)
            replaced = True
            break
    if not replaced:
        position = len(entries)
        for index, (current, _) in enumerate(entries):
            if current.isdigit() and int(current) > int(tag):
                position = index
                break
        entries.insert(position, (tag, value))
    body = "".join(_tlv(t, v) for t, v in entries)
    if not had_crc:
        return body
    # Tag 63 selalu di akhir.
    body += "6304"
    return body + crc16_ccitt(body)


def validate_static_payload(payload: str) -> "dict[str, str]":
    """Pastikan payload adalah QRIS statis yang sah dan bisa didinamiskan."""

    text = str(payload or "").strip()
    if not text:
        raise QRISError("String QRIS statis belum diisi.")
    tags = _as_mapping(text)
    _assert_crc(text)
    indicator = tags.get("01")
    if indicator is None:
        raise QRISError("Payload tidak memiliki Tag 01 (metode QR).")
    if indicator == "12":
        raise QRISError(
            "Payload sumber sudah QR dinamis (Tag 01 = 12). QR seperti ini "
            "harus dibuat lewat API penyedia; jangan diubah manual."
        )
    if indicator != "11":
        raise QRISError(f"Tag 01 tidak dikenal ({indicator}); harus 11 (statis).")
    if tags.get("53") != "360":
        raise QRISError("Tag 53 (mata uang) harus 360 untuk IDR.")
    if tags.get("58") != "ID":
        raise QRISError("Tag 58 (negara) harus ID.")
    if "54" in tags:
        raise QRISError(
            "Payload sumber sudah memuat Tag 54 (nominal tetap). Gunakan QRIS "
            "statis murni tanpa nominal."
        )
    return tags


def build_dynamic_qris(static_payload: str, amount: int) -> str:
    """Ubah QRIS statis menjadi QR dinamis bernominal ``amount`` (rupiah)."""

    if isinstance(amount, bool) or not isinstance(amount, int):
        try:
            amount = int(amount)
        except (TypeError, ValueError) as exc:
            raise QRISError("Nominal QRIS harus angka bulat rupiah.") from exc
    if amount <= 0:
        raise QRISError("Nominal QRIS harus lebih besar dari nol.")
    tags = validate_static_payload(static_payload)
    if tags.get("01") == "12":  # dijaga juga oleh validate_static_payload
        raise QRISError("Payload sumber sudah dinamis.")

    payload = set_tag_value(static_payload.strip(), "01", "12")
    payload = set_tag_value(payload, "54", str(int(amount)))
    payload = _with_crc(payload)
    return _verify_dynamic(payload, int(amount))


def _verify_dynamic(payload: str, amount: int) -> str:
    """Decode ulang hasil build: tag wajib, urutan 54 sebelum 58, CRC benar."""

    entries = parse_tlv(payload)
    _assert_crc(payload)
    tags = {tag: value for tag, value, _ in entries}
    if tags.get("01") != "12":
        raise QRISError("Hasil QRIS bukan dinamis (Tag 01 bukan 12).")
    if tags.get("54") != str(int(amount)):
        raise QRISError("Hasil QRIS tidak memuat nominal yang diminta.")
    positions = {tag: index for index, (tag, _, _) in enumerate(entries)}
    if positions.get("54", -1) > positions.get("58", len(entries)):
        raise QRISError("Tag 54 harus berada sebelum Tag 58.")
    return payload


def is_valid_dynamic(payload: str, amount: "int | None" = None) -> bool:
    """True bila payload lolos decode + CRC (dan nominalnya cocok bila diberi)."""

    try:
        _assert_crc(payload)
        tags = _as_mapping(payload)
        if tags.get("01") != "12":
            return False
        if amount is not None and tags.get("54") != str(int(amount)):
            return False
        return True
    except QRISError:
        return False


# -------------------------------------------------------------------- gambar QR
def _resolve_path(raw: Any, default: Any) -> Path:
    path = Path(str(raw or default)).expanduser()
    if not path.is_absolute():
        path = BASE_DIR / path
    return path


def qris_config(settings: Mapping[str, Any]) -> "dict[str, Any]":
    """Konfigurasi efektif QRIS (panel admin menang atas ``.env``)."""

    # Nilai dari panel admin (termasuk kosong untuk mematikan) menang atas
    # `.env`; `.env` hanya dipakai bila pengaturan belum pernah disimpan.
    if "qris_static_payload" in settings:
        static_raw = settings.get("qris_static_payload") or ""
    else:
        static_raw = STATIC_QRIS_PAYMENT_STRING
    static = str(static_raw).strip()
    logo = _resolve_path(settings.get("qris_logo_path") or QR_LOGO_PATH, QR_LOGO_PATH)
    directory = _resolve_path(
        settings.get("qris_image_dir") or QR_IMAGE_DIR, QR_IMAGE_DIR
    )
    try:
        box = int(str(settings.get("qris_pixel_box") or QR_PIXEL_BOX))
    except (TypeError, ValueError):
        box = int(QR_PIXEL_BOX)
    box = max(4, min(30, box))
    error = ""
    if not static:
        error = "String QRIS statis belum diisi."
    else:
        try:
            validate_static_payload(static)
        except QRISError as exc:
            error = str(exc)
    return {
        "static": static,
        "logo": logo if str(logo) and logo.exists() else None,
        "dir": directory,
        "box": box,
        "enabled": bool(static) and not error,
        "error": error,
    }


def render_qr_png(
    payload: str,
    path: str,
    *,
    box_size: "int | None" = None,
    logo_path: "str | Path | None" = None,
    border: int = 4,
) -> str:
    """Gambar payload menjadi PNG. Menolak payload dengan CRC tidak valid."""

    _assert_crc(payload)
    # Termux: Pillow dari ``pkg install python-pillow`` ada di site-packages
    # sistem, sedangkan bot bisa berjalan di venv yang tidak mewarisinya.
    try:
        from services import receipts as _receipts

        _receipts.load_pillow()
    except Exception:  # noqa: BLE001 - pemuatan Pillow bersifat opsional
        pass
    try:
        import qrcode
    except ImportError as exc:
        raise QRISError(
            "Pustaka 'qrcode' belum terpasang. Jalankan: "
            "pip install -r requirements-termux.txt (Termux) atau "
            "pip install -r requirements.txt, lalu restart bot."
        ) from exc

    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    box = max(4, min(30, int(box_size or QR_PIXEL_BOX)))
    logo = Path(logo_path).expanduser() if logo_path else None
    use_logo = bool(logo and logo.exists())
    qr = qrcode.QRCode(
        version=None,
        error_correction=(
            qrcode.constants.ERROR_CORRECT_H if use_logo else qrcode.constants.ERROR_CORRECT_M
        ),
        box_size=box,
        border=max(2, int(border)),
    )
    qr.add_data(payload)
    qr.make(fit=True)
    try:
        image = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    except ImportError as exc:
        raise QRISError(
            "Pillow belum terpasang untuk membuat gambar QR. Termux: "
            "pkg install -y python-pillow; lainnya: pip install -r "
            "requirements.txt; lalu restart bot."
        ) from exc
    if use_logo:
        try:
            _paste_logo(image, logo)
        except Exception:  # noqa: BLE001 - logo opsional, QR tetap sah
            logger.warning("Logo QRIS gagal ditempel; QR dikirim tanpa logo.", exc_info=True)
    image.save(target, "PNG")
    return str(target)


def _paste_logo(image, logo_path: Path) -> None:
    """Tempel logo kecil dengan bantalan putih agar QR tetap terbaca."""

    from PIL import Image

    with Image.open(logo_path) as raw:
        logo = raw.convert("RGBA")
    side = max(12, int(image.width * 0.20))
    logo.thumbnail((side, side), Image.LANCZOS)
    pad = max(4, int(image.width * 0.02))
    canvas = Image.new(
        "RGB", (logo.width + pad * 2, logo.height + pad * 2), "white"
    )
    canvas.paste(logo, (pad, pad), logo)
    left = (image.width - canvas.width) // 2
    top = (image.height - canvas.height) // 2
    image.paste(canvas, (left, top))


# ------------------------------------------------------------------- per order
def prepare_order_qr(
    settings: Mapping[str, Any], amount: int, kind: str = "smm"
) -> "tuple[str | None, str | None]":
    """Bangun payload + gambar QR sementara untuk sebuah nominal.

    Mengembalikan ``(payload, path_sementara)`` atau ``(None, None)`` bila
    QRIS belum dikonfigurasi. Gambar sementara dipindahkan ke nama final
    setelah id order diketahui (``place_order_qr``).
    """

    cfg = qris_config(settings)
    if not cfg["enabled"]:
        return None, None
    payload = build_dynamic_qris(cfg["static"], int(amount))
    temp = Path(cfg["dir"]) / f".tmp-{kind}-{uuid4().hex}.png"
    try:
        render_qr_png(
            payload,
            str(temp),
            box_size=int(cfg["box"]),
            logo_path=cfg["logo"],
        )
    except Exception as exc:  # noqa: BLE001 - render gagal = order dibatalkan
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        if isinstance(exc, QRISError):
            raise
        raise QRISError(f"Gagal membuat gambar QR: {exc}") from exc
    return payload, str(temp)


def place_order_qr(temp_path: str, kind: str, order_id: int) -> str:
    """Pindahkan QR sementara ke ``qris/<kind>-<id>.png``."""

    temp = Path(temp_path)
    final = temp.parent / f"{kind}-{int(order_id)}.png"
    os.replace(temp, final)
    return str(final)


def discard_temp(temp_path: "str | None") -> None:
    if not temp_path:
        return
    try:
        Path(temp_path).unlink(missing_ok=True)
    except OSError:
        logger.debug("Gagal menghapus QR sementara %s", temp_path, exc_info=True)


def remove_qr_image(path: Any) -> None:
    """Hapus file QR lama (dipanggil saat order kedaluwarsa/dibatalkan)."""

    if not path:
        return
    try:
        Path(str(path)).unlink(missing_ok=True)
    except OSError:
        logger.debug("Gagal menghapus QR %s", path, exc_info=True)


# ------------------------------------------------------------------ teks kartu
def _rp(value: Any) -> str:
    return format_rupiah(value).replace("Rp ", "Rp")


def qris_card_text(order: Mapping[str, Any], *, kind: str = "smm") -> str:
    """Caption foto QR: nominal persis, batas waktu, dan instruksi scan."""

    amount = int(order.get("pay_amount") or order.get("total_price") or 0)
    title = "📱 <b>Pembayaran QRIS Nokos</b>" if kind == "nokos" else "💳 <b>Pembayaran QRIS</b>"
    return "\n".join(
        [
            title,
            "",
            f"Invoice: <code>{esc(order.get('invoice'))}</code>",
            f"Total Belanja: {_rp(order.get('total_price'))}",
            f"Kode Unik: <b>+{int(order.get('unique_code') or 0)}</b>",
            f"<b>Nominal Bayar: {_rp(amount)}</b>",
            "",
            f"Batas Bayar: {fmt_dt(order.get('payment_deadline'))}",
            "",
            "Scan QR di atas, lalu bayar <b>persis</b> sesuai nominal "
            "termasuk 3 digit terakhir. Jangan dibulatkan.",
            "",
            "QR ini hanya untuk pesanan ini. Setelah membayar, tekan "
            "<b>Saya sudah bayar</b>; bot mencocokkan mutasi secara otomatis.",
        ]
    )


def qris_payload_fallback_text(order: Mapping[str, Any]) -> str:
    """Teks cadangan bila gambar QR gagal dikirim."""

    payload = str(order.get("qris_payload") or "")
    return "\n".join(
        [
            "⚠️ <b>Gambar QR gagal dikirim</b>",
            "",
            "Gunakan nominal berikut saat membayar QRIS toko:",
            f"<b>{_rp(order.get('pay_amount') or order.get('total_price'))}</b>",
            "",
            "Payload QRIS pesanan ini:",
            f"<code>{esc(payload)}</code>",
            "",
            "Jika tetap gagal, hubungi admin dan sebutkan nomor invoice. "
            "Jangan mengubah nominal sendiri.",
        ]
    )
