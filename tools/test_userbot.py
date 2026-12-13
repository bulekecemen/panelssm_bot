"""Uji layanan userbot tanpa koneksi Telegram (database, enkripsi, menu)."""

import asyncio
import os
import tempfile

from database import Database
from services import userbot, userbot_menu
from utils import secretbox
from utils.helpers import utc_iso

FAILS = []


def check(name, condition):
    if condition:
        print("OK   ", name)
    else:
        FAILS.append(name)
        print("FAIL ", name)


class FakeMe:
    first_name = "Owner"
    last_name = "Tes"
    username = "owner_tes"


class FakeSession:
    def save(self):
        return "session-rahasia-123"


class FakeClient:
    session = FakeSession()

    def __init__(self):
        self.disconnected = False
        self.logged_out = False

    async def get_me(self):
        return FakeMe()

    async def disconnect(self):
        self.disconnected = True

    async def log_out(self):
        self.logged_out = True


async def main():
    path = os.path.join(tempfile.mkdtemp(), "ub.db")
    db = Database(path)
    await db.connect()

    cols = {r["name"] for r in await db.fetchall("PRAGMA table_info(userbot_session)")}
    check(
        "tabel userbot_session lengkap",
        {"owner_id", "phone", "session_enc", "status", "device"} <= cols,
    )

    data = await userbot.status(db)
    check("status awal nonaktif", data["status"] == userbot.STATUS_INACTIVE)
    check("belum ada session", not data["has_session"])

    sealed = secretbox.seal("session-rahasia-123")
    check("session tersegel", secretbox.is_sealed(sealed))
    check("session bisa dibuka", secretbox.unseal(sealed) == "session-rahasia-123")
    check("session tidak terbaca tanpa kunci", "rahasia" not in sealed)

    # Simpan session lewat klien palsu: hasil harus eksplisit (bukan awalan emoji).
    client = FakeClient()
    ok, message = await userbot._activate(db, 111, client, "+628123456789", None)
    check("aktivasi mengembalikan True", ok is True)
    check("pesan aktivasi sukses", message.startswith("✅"))
    data = await userbot.status(db)
    check("status aktif setelah login", data["status"] == userbot.STATUS_ACTIVE)
    stored = await userbot.get_row(db)
    check("session tersimpan terenkripsi", secretbox.is_sealed(stored["session_enc"]))
    check("status tidak membocorkan session", "session-rahasia" not in str(data))
    check("status tidak memuat session_enc", "session_enc" not in data)

    # Login ulang: klien lama harus diputus sebelum meminta kode baru.
    class FakeSent:
        phone_code_hash = "hash"

    class FakeLoginClient:
        async def connect(self):
            return None

        async def send_code_request(self, phone):
            return FakeSent()

        async def disconnect(self):
            return None

    old = FakeClient()
    userbot._client = old
    original = (
        userbot.configured,
        userbot.telethon_available,
        userbot._new_client,
    )
    userbot.configured = lambda: True
    userbot.telethon_available = lambda: True
    userbot._new_client = lambda session="": FakeLoginClient()
    try:
        ok, message = await userbot.request_code(db, 111, "+628123456789")
        check("login ulang memutus klien lama", old.disconnected)
        check("kode OTP diminta", ok and "OTP" in message)
    finally:
        userbot.configured, userbot.telethon_available, userbot._new_client = original
        await userbot.stop()

    if not userbot.configured():
        ok, message = await userbot.request_code(db, 111, "+628123456789")
        check("login ditolak bila kredensial kosong", not ok)
        check("pesan menyebut variabel .env", "USERBOT_API" in message)

    ok, message = await userbot.logout(db, 111)
    check("logout berhasil", ok)
    check("baris session dihapus", await userbot.get_row(db) is None)
    check("status kembali nonaktif", (await userbot.status(db))["status"] == "inactive")

    # ------------------------------------------------ menu perintah §6.4
    now = utc_iso()
    await db.execute(
        "INSERT INTO providers(id, name, api_url, api_key, created_at) "
        "VALUES(1, 'P', 'https://x', 'k', ?)",
        (now,),
    )
    await db.execute(
        "INSERT INTO categories(id, provider_id, name, created_at) "
        "VALUES(1, 1, 'Instagram', ?)",
        (now,),
    )
    await db.execute(
        "INSERT INTO services(id, provider_id, category_id, provider_service_id, "
        "name, provider_rate, updated_at) VALUES(1, 1, 1, '100', 'Followers Test', "
        "'10000', ?)",
        (now,),
    )
    await db.execute(
        "INSERT INTO users(telegram_id, username, full_name, balance, created_at) "
        "VALUES(222, 'budi', 'Budi', 0, ?)",
        (now,),
    )
    await db.execute(
        "INSERT INTO skp_products(id, api_id, name, updated_at) "
        "VALUES(1, 'p1', 'Produk Tes', ?)",
        (now,),
    )
    await db.execute(
        "INSERT INTO skp_variants(id, api_id, product_id, name, price, stock, "
        "updated_at) VALUES(1, 'v1', 1, 'Varian Tes', 5000, 0, ?)",
        (now,),
    )

    out = await userbot_menu.dispatch(db, None, 111, ".layanan")
    check("menu layanan menampilkan layanan", "Followers Test" in out and "Rp" in out)
    out = await userbot_menu.dispatch(db, None, 111, ".harga 1 25000")
    row = await db.fetchone("SELECT manual_price FROM services WHERE id = 1")
    check("menu harga mengubah harga manual", row["manual_price"] == "25000")
    out = await userbot_menu.dispatch(db, None, 111, ".nonaktif 1")
    row = await db.fetchone("SELECT is_active FROM services WHERE id = 1")
    check("menu nonaktif mematikan layanan", int(row["is_active"]) == 0)
    out = await userbot_menu.dispatch(db, None, 111, ".aktif 1")
    row = await db.fetchone("SELECT is_active FROM services WHERE id = 1")
    check("menu aktif menyalakan layanan", int(row["is_active"]) == 1)

    out = await userbot_menu.dispatch(db, None, 111, ".saldo 222")
    check("menu saldo menampilkan pengguna", "Budi" in out)
    out = await userbot_menu.dispatch(db, None, 111, ".addsaldo budi 15000 Bonus uji")
    row = await db.fetchone("SELECT balance FROM users WHERE telegram_id = 222")
    check("menu addsaldo menambah saldo", int(row["balance"]) == 15000)
    logs = await db.scalar(
        "SELECT COUNT(*) FROM balance_logs WHERE telegram_id = 222 AND kind = 'adjust'"
    )
    check("menu addsaldo mencatat ledger", int(logs) == 1)
    audit = await db.scalar(
        "SELECT COUNT(*) FROM audit_log WHERE action = 'userbot_addsaldo'"
    )
    check("menu addsaldo mencatat audit", int(audit) == 1)

    out = await userbot_menu.dispatch(db, None, 111, ".stok")
    check("menu stok menampilkan varian", "Varian Tes" in out)
    out = await userbot_menu.dispatch(db, None, 111, ".stok 1 9")
    row = await db.fetchone("SELECT stock FROM skp_variants WHERE id = 1")
    check("menu stok mengubah jumlah", int(row["stock"]) == 9)

    out = await userbot_menu.dispatch(db, None, 111, ".status")
    check("menu status menampilkan ringkasan", "Saldo beredar" in out)
    out = await userbot_menu.dispatch(db, None, 111, ".help")
    check("menu help berisi daftar perintah", ".addsaldo" in out)
    out = await userbot_menu.dispatch(db, None, 111, ".tidakada")
    check("perintah tidak dikenal ditolak", "tidak dikenal" in out)

    await db.close()

    if FAILS:
        print("\nGAGAL:", len(FAILS))
        raise SystemExit(1)
    print("\nSEMUA UJI USERBOT LULUS")


if __name__ == "__main__":
    asyncio.run(main())
