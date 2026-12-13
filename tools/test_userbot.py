"""Uji layanan userbot tanpa koneksi Telegram (database & enkripsi saja)."""

import asyncio
import os
import tempfile

from database import Database
from services import userbot
from utils import secretbox
from utils.helpers import utc_iso

FAILS = []


def check(name, condition):
    if condition:
        print("OK   ", name)
    else:
        FAILS.append(name)
        print("FAIL ", name)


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

    now = utc_iso()
    await db.execute(
        "INSERT INTO userbot_session(id, owner_id, phone, session_enc, status, "
        "device, last_error, created_at, updated_at) "
        "VALUES(1, 111, '+628123456789', ?, 'inactive', 'Tes', '', ?, ?)",
        (sealed, now, now),
    )
    data = await userbot.status(db)
    check("session terdeteksi", data["has_session"])
    check("status tidak membocorkan session", "session-rahasia" not in str(data))
    check("status tidak memuat session_enc", "session_enc" not in data)

    # Fitur belum dikonfigurasi di lingkungan uji: login harus ditolak rapi.
    if not userbot.configured():
        ok, message = await userbot.request_code(db, 111, "+628123456789")
        check("login ditolak bila kredensial kosong", not ok)
        check("pesan menyebut variabel .env", "USERBOT_API" in message)

    ok, message = await userbot.logout(db, 111)
    check("logout berhasil", ok)
    check("baris session dihapus", await userbot.get_row(db) is None)
    check("status kembali nonaktif", (await userbot.status(db))["status"] == "inactive")

    await db.close()

    if FAILS:
        print("\nGAGAL:", len(FAILS))
        raise SystemExit(1)
    print("\nSEMUA UJI USERBOT LULUS")


if __name__ == "__main__":
    asyncio.run(main())
