"""Menu Info Bot: tabel dua kolom dari data database.

Tabel dibungkus ``<pre>`` oleh pemanggil agar tampil monospace. Garis memakai
karakter ASCII supaya tetap sejajar di semua font Telegram. Semua nilai
berasal dari database; tidak ada angka contoh yang ditanam di kode.
"""

from __future__ import annotations

import unicodedata
from typing import Any, Mapping, Sequence

LEFT_HEADER = "INFORMASI"
RIGHT_HEADER = "DETAIL"
MAX_LEFT = 16
MAX_RIGHT = 22


def display_width(text: str) -> int:
    """Lebar tampilan monospace: karakter lebar (CJK/emoji) dihitung 2."""

    width = 0
    for char in str(text):
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def clip_width(text: Any, limit: int) -> str:
    """Potong teks menurut lebar tampilan, bukan jumlah karakter."""

    out: "list[str]" = []
    used = 0
    for char in str(text):
        width = 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
        if used + width > limit:
            break
        out.append(char)
        used += width
    return "".join(out)


def _pad(text: Any, limit: int) -> str:
    value = clip_width(text, limit)
    return value + " " * max(0, limit - display_width(value))


def build_table(
    rows: Sequence["tuple[Any, Any]"],
    left_header: str = LEFT_HEADER,
    right_header: str = RIGHT_HEADER,
) -> str:
    """Tabel dua kolom dengan garis ASCII siap dimasukkan ke ``<pre>``."""

    pairs = [(str(label), str(value)) for label, value in rows]
    left_width = min(
        MAX_LEFT,
        max([display_width(left_header)] + [display_width(k) for k, _ in pairs]),
    )
    right_width = min(
        MAX_RIGHT,
        max([display_width(right_header)] + [display_width(v) for _, v in pairs]),
    )

    border = f"+-{'-' * left_width}-+-{'-' * right_width}-+"

    def row(left: Any, right: Any) -> str:
        return f"| {_pad(left, left_width)} | {_pad(right, right_width)} |"

    lines = [border, row(left_header, right_header), border]
    for label, value in pairs:
        lines.append(row(label, value))
    lines.append(border)
    return "\n".join(lines)


async def snapshot(
    db: Any,
    user: Mapping[str, Any],
    settings: Mapping[str, Any],
    access_label: str,
    version: str,
    commit: str = "",
    online: bool = True,
) -> "list[tuple[str, str]]":
    """Baris tabel dari database. Angka kosong tampil sebagai ``0``/``-``."""

    row = await db.fetchone(
        "SELECT "
        "(SELECT COUNT(*) FROM users) AS total_users, "
        "(SELECT COUNT(*) FROM orders) + "
        "(SELECT COUNT(*) FROM nokos_orders) AS total_orders, "
        "(SELECT COUNT(*) FROM orders WHERE payment_status = 'paid') + "
        "(SELECT COUNT(*) FROM nokos_orders WHERE payment_status = 'paid') "
        "AS paid_orders, "
        "(SELECT COALESCE(SUM(total_price), 0) FROM orders "
        " WHERE payment_status = 'paid') + "
        "(SELECT COALESCE(SUM(total_price), 0) FROM nokos_orders "
        " WHERE payment_status = 'paid') AS revenue, "
        "(SELECT COUNT(*) FROM favorites WHERE telegram_id = ?) AS favorites",
        (int(user.get("telegram_id") or 0),),
    )
    total_users = int((row or {}).get("total_users") or 0)
    total_orders = int((row or {}).get("total_orders") or 0)
    paid_orders = int((row or {}).get("paid_orders") or 0)
    revenue = int((row or {}).get("revenue") or 0)

    owner = str(
        settings.get("contact_admin") or settings.get("owner") or "-"
    ).strip() or "-"
    channel_ref = str(settings.get("channel_id") or "").strip()

    from utils.helpers import format_rupiah  # impor lokal: hindari siklus

    return [
        ("Owner", owner),
        ("Versi", version or "-"),
        ("Commit", commit or "tidak diketahui"),
        ("Status bot", "Online" if online else "Offline"),
        ("Total pengguna", f"{total_users:,}".replace(",", ".")),
        ("Total pesanan", f"{total_orders:,}".replace(",", ".")),
        ("Pesanan lunas", f"{paid_orders:,}".replace(",", ".")),
        ("Total transaksi", format_rupiah(revenue)),  # pesanan SMM + nokos lunas
        ("Channel toko", channel_ref or "Belum diatur"),
        ("Status akses", access_label or "-"),
    ]
