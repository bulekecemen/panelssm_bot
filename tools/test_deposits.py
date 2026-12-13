"""Uji sementara deposit + pengendali laju Telegram (dihapus setelah dipakai)."""

import asyncio
import os
import tempfile
import time

from database import Database
from services import deposit_pay, deposits, orders as order_service, wallet
from utils import i18n
from utils.helpers import utc_iso
from utils.telegram_request import ThrottledRequest, block_for, pace

FAILS = []


def check(name, condition):
    if condition:
        print("OK   ", name)
    else:
        FAILS.append(name)
        print("FAIL ", name)


async def main():
    path = os.path.join(tempfile.mkdtemp(), "test.db")
    db = Database(path)
    await db.connect()

    # Migrasi kolom ledger ada di database baru maupun lama.
    cols = {r["name"] for r in await db.fetchall("PRAGMA table_info(balance_logs)")}
    check("balance_logs punya ref & kind", {"ref", "kind"} <= cols)
    cols = {r["name"] for r in await db.fetchall("PRAGMA table_info(deposits)")}
    check("tabel deposits lengkap", {"code", "telegram_id", "amount", "status"} <= cols)
    cols = {
        r["name"] for r in await db.fetchall("PRAGMA table_info(deposit_payments)")
    }
    check(
        "tabel deposit_payments lengkap",
        {"deposit_id", "provider", "reference", "status", "expires_at"} <= cols,
    )

    now = utc_iso()
    await db.execute(
        "INSERT INTO users(telegram_id, full_name, created_at, balance, lang) "
        "VALUES(?, ?, ?, 0, 'en')",
        (111, "Tes", now),
    )

    dep = await deposits.create(db, 111, 50_000)
    check("deposit baru pending", dep["status"] == "pending")
    check("saldo belum bertambah", await wallet.balance(db, 111) == 0)
    check("belum ada kredit ledger", (await db.scalar(
        "SELECT COUNT(*) FROM balance_logs WHERE telegram_id = 111")) == 0)

    check("bukti tersimpan", await deposits.set_proof(db, dep["id"], 111, "FILEID"))
    check("bukti orang lain ditolak", not await deposits.set_proof(db, dep["id"], 999, "X"))
    check("saldo tetap 0 setelah bukti", await wallet.balance(db, 111) == 0)

    result = await deposits.approve(db, dep["id"], 7)
    check("approve mengkredit sekali", bool(result) and result["balance"] == 50_000)
    check("saldo jadi 50.000", await wallet.balance(db, 111) == 50_000)
    check("approve kedua ditolak", await deposits.approve(db, dep["id"], 7) is None)
    check("saldo tidak dobel", await wallet.balance(db, 111) == 50_000)
    check("reject setelah approve ditolak", await deposits.reject(db, dep["id"], 7) is None)
    ref = await db.scalar(
        "SELECT COUNT(*) FROM balance_logs WHERE ref = ?", (f"deposit:{dep['id']}",)
    )
    check("ledger satu baris ber-ref", ref == 1)

    # Dua admin menyetujui bersamaan: hanya satu kredit.
    dep2 = await deposits.create(db, 111, 20_000)
    results = await asyncio.gather(
        deposits.approve(db, dep2["id"], 1),
        deposits.approve(db, dep2["id"], 2),
        return_exceptions=True,
    )
    ok_count = sum(1 for r in results if isinstance(r, dict))
    check("dua approve bersamaan: satu kredit", ok_count == 1)
    check("saldo 70.000", await wallet.balance(db, 111) == 70_000)

    # Deposit dibatalkan tidak bisa disetujui.
    dep3 = await deposits.create(db, 111, 10_000)
    check("batal milik sendiri", await deposits.cancel(db, dep3["id"], 111))
    check("batal orang lain ditolak", not await deposits.cancel(db, dep3["id"], 222))
    check("approve deposit batal ditolak", await deposits.approve(db, dep3["id"], 1) is None)
    check("saldo tetap 70.000", await wallet.balance(db, 111) == 70_000)

    # Idempotensi ledger: ref sama tidak bisa dicatat dua kali.
    try:
        async with db.transaction() as conn:
            await wallet.apply(conn, 111, 1000, ref="uji:1")
            await wallet.apply(conn, 111, 1000, ref="uji:1")
        check("ref ganda ditolak", False)
    except ValueError:
        check("ref ganda ditolak", True)
    check("saldo tetap 70.000 setelah rollback", await wallet.balance(db, 111) == 70_000)

    # Deposit otomatis: tagihan lunas menambah saldo tepat sekali.
    dep4 = await deposits.create(db, 111, 30_000, method="zannpay")
    await db.execute(
        "INSERT INTO deposit_payments(deposit_id, provider, reference, amount, "
        "pay_amount, status, created_at, updated_at) "
        "VALUES(?, 'zannpay', ?, 30000, 30000, 'pending', ?, ?)",
        (dep4["id"], "DEP-TEST-1", utc_iso(), utc_iso()),
    )
    payment = await deposit_pay.get_payment(db, dep4["id"])
    check("tagihan otomatis tersimpan", bool(payment) and payment["status"] == "pending")
    check("referensi tak dikenal bukan deposit",
          await deposit_pay.settle_reference(db, None, "zannpay", "NOPE", "paid", 0) is None)
    check("lunas pertama menambah saldo", await deposit_pay.settle(db, None, payment, 30_000))
    check("saldo 100.000", await wallet.balance(db, 111) == 100_000)
    payment = await deposit_pay.get_payment(db, dep4["id"])
    check("lunas kedua tidak menambah saldo", not await deposit_pay.settle(db, None, payment, 30_000))
    check("saldo tetap 100.000", await wallet.balance(db, 111) == 100_000)

    # Tagihan yang ditutup membatalkan depositnya.
    dep5 = await deposits.create(db, 111, 10_000, method="sekalipay")
    await db.execute(
        "INSERT INTO deposit_payments(deposit_id, provider, reference, amount, "
        "pay_amount, status, created_at, updated_at) "
        "VALUES(?, 'sekalipay', ?, 10000, 10000, 'pending', ?, ?)",
        (dep5["id"], "DEP-TEST-2", utc_iso(), utc_iso()),
    )
    await deposit_pay.close(db, dep5["id"])
    closed = await deposits.get(db, dep5["id"])
    check("tagihan tutup membatalkan deposit", closed["status"] == "canceled")

    # Pesanan yang dibayar dengan saldo dikembalikan tepat sekali.
    # Uji ini hanya mengisi kolom wajib; relasi layanan/provider dilewati.
    await db.execute("PRAGMA foreign_keys = OFF")
    now = utc_iso()
    await db.execute(
        "INSERT INTO orders(invoice, user_id, user_telegram_id, service_id, provider_id, "
        "provider_service_id, service_name, target, quantity, provider_rate, unit_price, "
        "total_price, payment_status, order_status, created_at, updated_at) "
        "VALUES('INV-TEST-REFUND', 1, 111, 1, 1, '1', 'Tes', 'x', 1, '1', '1000', "
        "20000, 'paid', 'processing', ?, ?)",
        (now, now),
    )
    order_id = int(
        await db.scalar("SELECT id FROM orders WHERE invoice = 'INV-TEST-REFUND'")
    )
    await db.execute("UPDATE users SET balance = 0 WHERE telegram_id = 111")
    await db.execute(
        "INSERT INTO balance_logs(telegram_id, amount, note, admin_id, created_at, ref, kind) "
        "VALUES(111, -20000, 'Bayar invoice INV-TEST-REFUND', NULL, ?, ?, 'order')",
        (now, f"order:{order_id}"),
    )
    check("pesanan saldo terdeteksi", await order_service.paid_with_balance(db, order_id))
    ok, _ = await order_service.refund_balance(None, db, order_id, 1, "Uji")
    check("refund pertama berhasil", ok)
    check("saldo kembali 20.000", await wallet.balance(db, 111) == 20_000)
    ok2, _ = await order_service.refund_balance(None, db, order_id, 1, "Uji")
    check("refund kedua ditolak", not ok2)
    check("saldo tidak dobel", await wallet.balance(db, 111) == 20_000)
    await db.execute(
        "UPDATE orders SET order_status = 'completed' WHERE id = ?", (order_id,)
    )
    ok3, _ = await order_service.refund_balance(None, db, order_id, 1, "Uji")
    check("pesanan selesai tidak direfund", not ok3)

    # Batas deposit terbuka per pengguna.
    await db.execute(
        "INSERT INTO users(telegram_id, full_name, created_at, balance, lang) "
        "VALUES(?, ?, ?, 0, 'en')",
        (222, "Batas", utc_iso()),
    )
    open1 = await deposits.create(db, 222, 10_000, max_open=1)
    try:
        await deposits.create(db, 222, 10_000, max_open=1)
        check("batas deposit terbuka ditolak", False)
    except deposits.OpenLimitError as exc:
        check("batas deposit terbuka ditolak", exc.max_open == 1)
    check("hitung deposit terbuka", await deposits.count_open(db, 222) == 1)

    # Deposit tanpa bukti kedaluwarsa; deposit berbuksi tidak disentuh.
    old = "2020-01-01T00:00:00+00:00"
    await db.execute(
        "UPDATE deposits SET created_at = ? WHERE id = ?", (old, open1["id"])
    )
    fresh = await deposits.create(db, 222, 10_000)
    await deposits.set_proof(db, fresh["id"], 222, "FILEID")
    await db.execute(
        "UPDATE deposits SET created_at = ? WHERE id = ?", (old, fresh["id"])
    )
    expired_rows = await deposits.expire_stale(db, 60)
    check(
        "deposit lama kedaluwarsa",
        any(int(row["id"]) == int(open1["id"]) for row in expired_rows),
    )
    check(
        "deposit berbuksi tidak kedaluwarsa",
        (await deposits.get(db, fresh["id"]))["status"] == "pending",
    )
    check(
        "status jadi expired",
        (await deposits.get(db, open1["id"]))["status"] == "expired",
    )
    check(
        "deposit kedaluwarsa tak bisa disetujui",
        await deposits.approve(db, open1["id"], 1) is None,
    )
    check("expired tidak dihitung terbuka", await deposits.count_open(db, 222) == 1)
    check("TTL 0 tidak mengubah apa pun", await deposits.expire_stale(db, 0) == [])

    # Nominal tidak sah.
    check("nominal nol ditolak", deposits.clean_amount("0") is None)
    check("nominal teks ditolak", deposits.clean_amount("abc") is None)
    check("nominal titik dibaca", deposits.clean_amount("50.000") == 50_000)

    # Semua kunci terjemahan deposit ada di 4 bahasa.
    keys = [k for k in i18n.STRINGS if k.startswith("dep_")]
    missing = [
        (key, code)
        for key in keys
        for code in i18n.LANGS
        if not i18n.STRINGS[key].get(code)
    ]
    check(f"{len(keys)} kunci deposit lengkap 4 bahasa", not missing)

    # Pengendali laju: satu chat diberi jeda, larangan global dihormati.
    started = time.monotonic()
    for _ in range(4):
        await pace(
            "https://api.telegram.org/bot123/sendMessage",
            type("D", (), {"parameters": {"chat_id": 5}})(),
        )
    elapsed = time.monotonic() - started
    check("empat kiriman satu chat dijeda", elapsed >= 0.85)

    block_for(0.4)
    started = time.monotonic()
    await pace(
        "https://api.telegram.org/bot123/sendMessage",
        type("D", (), {"parameters": {"chat_id": 6}})(),
    )
    check("larangan global ditunggu", time.monotonic() - started >= 0.35)

    req = ThrottledRequest(connection_pool_size=4)
    check("kelas request siap dipakai", hasattr(req, "do_request"))
    await db.close()

    print()
    if FAILS:
        print("GAGAL:", FAILS)
        raise SystemExit(1)
    print("SEMUA UJI DEPOSIT & LAJU LULUS")


asyncio.run(main())
