"""Periksa kesiapan QRIS dinamis tanpa menampilkan isi payload.

Jalankan di server/Termux dari folder proyek:

    python tools/qris_check.py

Alat ini mengecek setting QRIS, ketersediaan qrcode/Pillow, izin folder
gambar, lalu mencoba membuat QR nominal Rp1.000 sebagai uji. File uji langsung
dihapus dan isi payload tidak pernah dicetak.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import DB_PATH  # noqa: E402
from database import Database  # noqa: E402
from services import qris_dynamic, receipts  # noqa: E402


def _writable(path: Path) -> str:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return f"tidak ({exc})"
    return "ya" if os.access(path, os.W_OK) else "tidak"


def _hint(message: str, directory: Path) -> str:
    low = message.lower()
    if "pkg install" in low or "pip install" in low:
        # Pesan dari qris_dynamic sudah memuat perintah perbaikannya.
        return message
    if "pillow" in low or "no module named 'pil'" in low:
        return (
            "Pillow belum siap. Termux: pkg install -y python-pillow; "
            "lainnya: pip install -r requirements.txt; lalu restart bot."
        )
    if "qrcode" in low:
        return (
            "Pustaka qrcode belum terpasang. Jalankan: pip install -r "
            "requirements-termux.txt (Termux) atau requirements.txt, lalu restart bot."
        )
    if "permission" in low or "denied" in low or "read-only" in low:
        return f"Folder gambar QR tidak bisa ditulis: {directory}"
    return ""


async def main() -> int:
    db = Database(DB_PATH)
    await db.connect()
    try:
        settings = await db.get_settings()
        cfg = qris_dynamic.qris_config(settings)
        pillow_ok = receipts.load_pillow()
        try:
            import qrcode

            qrcode_text = str(getattr(qrcode, "__version__", "terpasang"))
        except Exception as exc:  # noqa: BLE001 - hanya untuk laporan
            qrcode_text = f"TIDAK terpasang ({exc})"

        print(f"Database : {DB_PATH}")
        print(f"Pillow   : {'siap' if pillow_ok else 'TIDAK siap'}")
        print(f"qrcode   : {qrcode_text}")
        print(f"QRIS     : {'aktif' if cfg['enabled'] else 'tidak aktif'}")
        if cfg["error"]:
            print(f"Alasan   : {cfg['error']}")
        print(f"Folder QR: {cfg['dir']} (bisa ditulis: {_writable(cfg['dir'])})")
        print(f"Logo     : {cfg['logo'] or '-'}")

        if not cfg["enabled"]:
            print(
                "\nIsi string QRIS statis lewat Panel Admin → 🏦 Rekening & "
                "Mutasi → 📱 String QRIS Statis."
            )
            return 1

        tags = qris_dynamic.validate_static_payload(cfg["static"])
        print(f"Merchant : {tags.get('59', '-')} ({tags.get('60', '-')})")

        target = Path(cfg["dir"]) / ".cek-qris.png"
        try:
            payload = qris_dynamic.build_dynamic_qris(cfg["static"], 1000)
            qris_dynamic.render_qr_png(
                payload,
                str(target),
                box_size=int(cfg["box"]),
                logo_path=cfg["logo"],
            )
            size = target.stat().st_size
            target.unlink(missing_ok=True)
        except Exception as exc:  # noqa: BLE001 - alasan apa pun perlu dilaporkan
            print(f"Render   : GAGAL — {exc}")
            hint = _hint(str(exc), Path(cfg["dir"]))
            if hint:
                print(f"\nPerbaiki : {hint}")
            print("\nDetail lengkap ada di log bot (logs/console.log).")
            return 1

        print(
            f"Render   : OK — QR nominal Rp1.000 berhasil dibuat "
            f"({size} byte, file uji dihapus)."
        )
        print("\nQRIS siap dipakai.")
        return 0
    finally:
        await db.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
