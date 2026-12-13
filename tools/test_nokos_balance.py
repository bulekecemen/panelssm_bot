"""Uji pembayaran nokos memakai saldo (dihapus setelah dipakai).

Yang diperiksa:
- saldo hanya dipotong sebesar ``total_price`` (kode unik tidak ikut),
- satu baris ledger ``nokos:<id>`` per pesanan,
- pemanggilan kedua ditolak dan tidak memotong saldo lagi,
- pesanan milik pengguna lain tidak bisa dibayar.
"""

import asyncio
import os
import tempfile
from types import SimpleNamespace

from database import Database
from services import nokos as nokos_service, wallet
from utils.helpers import utc_iso

FAILS = []
CALLS = {"buy": 0}


def check(name, condition):
    if condition:
        print("OK   ", name)
    else:
        FAILS.append(name)
        print("FAIL ", name)


async def noop(*args, **kwargs):
    return None


async def fake_buy(bot, db, order_id):
    CALLS["buy"] += 1
    return True, "nomor dibeli"


async def main():
    path = os.path.join(tempfile.mkdtemp(), "test.db")
    db = Database(path)
    await db.connect()
    await db.execute("PRAGMA foreign_keys = OFF")

    nokos_service.notify = SimpleNamespace(
        notify_user=noop, notify_admins=noop
    )
    nokos_service.userbot_service = SimpleNamespace(notify_owner=noop)
    nokos_service.channel = SimpleNamespace(notify=noop)
    nokos_service._issue_receipt_safe = noop
    nokos_service.buy_number = fake_buy

    now = utc_iso()
    await db.execute(
        "INSERT INTO users(telegram_id, full_name, created_at, balance, lang) "
        "VALUES(?, ?, ?, 60000, 'id')",
        (111, "Tes", now),
    )
    await db.execute(
        "INSERT INTO users(telegram_id, full_name, created_at, balance, lang) "
        "VALUES(?, ?, ?, 0, 'id')",
        (222, "Lain", now),
    )

    async def make_order(invoice, telegram_id=111):
        await db.execute(
            "INSERT INTO nokos_orders(invoice, user_id, user_telegram_id, country, "
            "country_text, operator, product, product_text, provider_price, "
            "provider_cost, total_price, payment_status, order_status, created_at, "
            "payment_deadline, unique_code, pay_amount, updated_at) "
            "VALUES(?, 1, ?, 'id', 'Indonesia', 'any', 'wa', 'WhatsApp', '1000', "
            "1000, 50000, 'pending_payment', 'waiting_payment', ?, ?, 500, 50500, ?)",
            (invoice, telegram_id, now, "2099-01-01T00:00:00+00:00", now),
        )
        return int(
            await db.scalar("SELECT id FROM nokos_orders WHERE invoice = ?", (invoice,))
        )

    order_id = await make_order("NKS-TEST-1")

    # Pesanan milik orang lain tidak bisa dibayar.
    ok, message = await nokos_service.pay_with_balance(None, db, order_id, 222)
    check("pesanan orang lain ditolak", not ok)
    check("saldo pemilik utuh", await wallet.balance(db, 111) == 60000)

    ok, message = await nokos_service.pay_with_balance(None, db, order_id, 111)
    check("pembayaran saldo berhasil", ok)
    check("saldo memotong total_price saja", await wallet.balance(db, 111) == 10000)
    row = await db.fetchone("SELECT * FROM nokos_orders WHERE id = ?", (order_id,))
    check("pesanan ditandai lunas", row["payment_status"] == "paid")
    check("harga belanja tidak berubah", int(row["total_price"]) == 50000)
    check("kode unik tetap tersimpan", int(row["unique_code"] or 0) == 500)
    check(
        "ledger satu baris ber-ref",
        await db.scalar(
            "SELECT COUNT(*) FROM balance_logs WHERE ref = ?", (f"nokos:{order_id}",)
        )
        == 1,
    )
    check(
        "ledger mencatat total_price",
        int(
            await db.scalar(
                "SELECT amount FROM balance_logs WHERE ref = ?", (f"nokos:{order_id}",)
            )
        )
        == -50000,
    )
    check("nomor dibeli sekali", CALLS["buy"] == 1)

    # Panggilan kedua: ditolak tanpa memotong saldo dan tanpa membeli lagi.
    ok2, message2 = await nokos_service.pay_with_balance(None, db, order_id, 111)
    check("panggilan kedua ditolak", not ok2)
    check("saldo tetap 10.000", await wallet.balance(db, 111) == 10000)
    check(
        "ledger tetap satu baris",
        await db.scalar(
            "SELECT COUNT(*) FROM balance_logs WHERE ref = ?", (f"nokos:{order_id}",)
        )
        == 1,
    )
    check("nomor tetap dibeli sekali", CALLS["buy"] == 1)

    # Saldo kurang dari total_price tetapi cukup untuk total_price + kode unik
    # tetap tidak boleh (batas memakai total_price).
    order2 = await make_order("NKS-TEST-2")
    await db.execute("UPDATE users SET balance = 49999 WHERE telegram_id = 111")
    ok3, _ = await nokos_service.pay_with_balance(None, db, order2, 111)
    check("saldo kurang ditolak", not ok3)
    check("saldo tidak berubah", await wallet.balance(db, 111) == 49999)

    check("seluruh uji lulus", not FAILS)
    await db.close()
    print("\nRingkasan:", "LULUS" if not FAILS else f"{len(FAILS)} gagal")


if __name__ == "__main__":
    asyncio.run(main())
