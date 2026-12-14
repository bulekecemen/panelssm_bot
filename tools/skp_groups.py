"""Periksa pemetaan kategori katalog SekaliPay ke kelompok katalog.

Jalankan di server (database bot yang sedang dipakai):

    PYTHONPATH=. python tools/skp_groups.py
    PYTHONPATH=. python tools/skp_groups.py /path/lain/penelssmstore.db

Skrip ini hanya membaca database, tidak mengubah data. Kategori yang belum
masuk kelompok ditandai LAINNYA. Kirim daftar tersebut ke pengembang agar kata
kunci kelompok ditambah.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

from config import DB_PATH
from services import skp


def main() -> int:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else DB_PATH)
    if not path.exists():
        print(f"Database tidak ditemukan: {path}")
        return 1
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
    if "skp_categories" not in tables:
        print(
            "Tabel katalog SekaliPay belum ada di database ini. "
            "Buka bot, lalu Menu Admin → SekaliPay Reseller → Sinkronkan Katalog."
        )
        return 1

    columns = {row[1] for row in conn.execute("PRAGMA table_info(skp_categories)")}
    group_sql = "c.group_key" if "group_key" in columns else "''"
    rows = conn.execute(
        "SELECT c.name, " + group_sql + " AS group_key, COUNT(v.id) AS total "
        "FROM skp_categories c "
        "LEFT JOIN skp_products p ON p.category_key = c.api_id AND p.is_active = 1 "
        "LEFT JOIN skp_variants v ON v.product_id = p.id AND v.status = 'active' "
        "GROUP BY c.id ORDER BY c.group_key, c.name"
    ).fetchall()

    if not rows:
        print("Tabel skp_categories kosong. Tekan Sinkronkan Katalog di menu admin.")
        return 1

    totals = {key: 0 for key in skp.GROUP_ORDER}
    unmapped: "list[str]" = []
    print(f"Database: {path}")
    print(f"Kategori API: {len(rows)}\n")
    for row in rows:
        key = str(row["group_key"] or "")
        info = skp.group_info(key)
        total = int(row["total"] or 0)
        if info:
            totals[key] += total
            print(f"  ✅ {row['name']} -> {info['label']} ({total} varian)")
        else:
            unmapped.append(str(row["name"]))
            print(f"  ❗ {row['name']} -> LAINNYA ({total} varian)")

    print("\nRingkasan kelompok:")
    for key in skp.GROUP_ORDER:
        print(f"  {skp.CATALOG_GROUPS[key]['label']}: {totals[key]} varian")
    if unmapped:
        print(f"\n{len(unmapped)} kategori belum dipetakan:")
        for name in unmapped:
            print(f"  - {name}")
        return 2
    print(f"\nSemua kategori sudah masuk {len(skp.CATALOG_GROUPS)} kelompok.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
