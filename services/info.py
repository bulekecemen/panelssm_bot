"""Menu Info Bot: baris data dari database.

Setiap baris tampil satu per satu ("Label: nilai"), bukan tabel berkolom.
Telegram di sebagian HP memakai font proporsional, jadi spasi untuk
menyejajarkan kolom tidak pernah rapi. Semua nilai berasal dari database;
tidak ada angka contoh yang ditanam di kode.
"""

from __future__ import annotations

from typing import Any, Mapping


async def snapshot(
    db: Any,
    user: Mapping[str, Any],
    settings: Mapping[str, Any],
    access_label: str,
    version: str,
    commit: str = "",
    online: bool = True,
) -> "list[tuple[str, str]]":
    """Baris info bot dari database. Angka kosong tampil sebagai ``0``/``-``."""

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
