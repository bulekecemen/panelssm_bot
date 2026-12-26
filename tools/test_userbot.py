"""Uji layanan userbot tanpa koneksi Telegram (database, enkripsi, menu)."""

import asyncio
import os
import tempfile

from config import is_admin, is_owner, owner_id as effective_owner
from database import Database
from services import nokos as nokos_service
from services import orders as order_service, userbot, userbot_menu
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


class FakeLoginClientBatal:
    async def disconnect(self):
        return None


class FakeClient:
    session = FakeSession()

    def __init__(self):
        self.disconnected = False
        self.logged_out = False
        self.connected = True
        self.sent = []

    async def send_message(self, target, text):
        self.sent.append((target, text))
        return None

    def is_connected(self):
        return self.connected

    async def connect(self):
        self.connected = True

    async def get_me(self):
        return FakeMe()

    async def disconnect(self):
        self.connected = False
        self.disconnected = True

    async def log_out(self):
        self.logged_out = True

    async def export_session_string(self):
        return "session-rahasia-123"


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

    # Kredensial API diisi dari bot (bukan .env) dan hash disimpan tersegel.
    ok, _ = await userbot.set_api_hash(db, 111, "bukan-hash")
    check("API hash tidak valid ditolak", not ok)
    ok, _ = await userbot.set_api_id(db, 111, "12ab")
    check("API ID tidak valid ditolak", not ok)
    ok, _ = await userbot.set_api_id(db, 111, "123456")
    check("API ID tersimpan dari bot", ok)
    ok, _ = await userbot.set_api_hash(db, 111, "0123456789abcdef" * 2)
    check("API hash tersimpan dari bot", ok)
    data = await userbot.status(db)
    check("status configured setelah kredensial diisi", data["configured"] and data["has_hash"])
    check("API ID tampil di status", data["api_id"] == 123456)
    check("API hash tidak bocor di status", "0123456789abcdef" not in str(data))
    check(
        "API hash terenkripsi di settings",
        secretbox.is_sealed(await db.get_setting(userbot.API_HASH_SETTING)),
    )
    await db.execute(
        "DELETE FROM settings WHERE key IN (?, ?)",
        (userbot.API_ID_SETTING, userbot.API_HASH_SETTING),
    )
    check("kredensial kosong lagi", not await userbot.configured(db))

    # ID owner diatur dari bot dan langsung berlaku tanpa restart.
    original_owner = effective_owner()
    ok, _ = await userbot.set_owner(db, 111, "12")
    check("ID owner tidak valid ditolak", not ok)
    ok, _ = await userbot.set_owner(db, 111, "555000111")
    check("ID owner tak dikenal ditolak", not ok)
    await db.execute(
        "INSERT INTO users(telegram_id, full_name, username, created_at) "
        "VALUES(?, ?, ?, ?)",
        (987654321, "Budi Tes", "budi_tes", utc_iso()),
    )
    candidate, error = await userbot.owner_candidate(db, "987654321")
    check(
        "kandidat owner menampilkan nama & username",
        candidate is not None
        and candidate["full_name"] == "Budi Tes"
        and candidate["username"] == "budi_tes",
    )
    check("kandidat owner siap dikonfirmasi", not error)
    candidate, error = await userbot.owner_candidate(db, "555000111")
    check("kandidat owner tak dikenal ditolak", candidate is None and bool(error))
    candidate, _ = await userbot.owner_candidate(db, "0")
    check("kandidat reset bernilai 0", candidate is not None and candidate["id"] == 0)
    ok, _ = await userbot.set_owner(db, 111, "987654321")
    check("ID owner tersimpan dari bot", ok)
    check("ID owner langsung berlaku", effective_owner() == 987654321)
    check("owner baru dapat akses admin", is_admin(987654321) and is_owner(987654321))
    check("status menampilkan owner", (await userbot.status(db))["owner"] == 987654321)
    check("owner tersimpan terbaca", await userbot.get_saved_owner(db) == 987654321)
    ok, _ = await userbot.reset_owner(db, 111)
    check("ID owner dapat direset", ok and effective_owner() == original_owner)
    ok, _ = await userbot.reset_owner(db, 111)
    check("reset kedua ditolak", not ok)
    check("owner reset bukan admin lagi", not is_admin(987654321))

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
    userbot._client = None
    data = await userbot.status(db)
    check("status jujur saat klien terputus", data["status"] == userbot.STATUS_OFFLINE)
    userbot._client = client
    check("status kembali aktif", (await userbot.status(db))["status"] == "active")

    # Batal login: pending dibuang dan session lama disambungkan lagi.
    resumed = []

    async def fake_resume(db_arg, bot_arg):
        resumed.append(True)
        userbot._client = FakeClient()

    original_resume = userbot.resume
    userbot.resume = fake_resume
    try:
        userbot._client = None
        userbot._pending[111] = FakeLoginClientBatal()
        data = await userbot.cancel_login(db, None, 111)
        check("batal login menyambung ulang session", bool(resumed))
        check("status aktif setelah batal login", data["status"] == "active")
        check("pending login dibersihkan", not userbot.has_pending_login(111))
    finally:
        userbot.resume = original_resume
        await userbot.stop()
    userbot._client = client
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

        async def send_code(self, phone):
            return FakeSent()

        async def disconnect(self):
            return None

    old = FakeClient()
    userbot._client = old
    original = (
        userbot.configured,
        userbot.get_credentials,
        userbot.pyrogram_available,
        userbot._new_client,
    )
    async def fake_credentials(db=None):
        return 123456, "0123456789abcdef" * 2

    userbot.get_credentials = fake_credentials
    userbot.pyrogram_available = lambda: True
    userbot._new_client = lambda session="", api_id=0, api_hash="": FakeLoginClient()
    try:
        ok, message = await userbot.request_code(db, 111, "+628123456789")
        check("login ulang memutus klien lama", old.disconnected)
        check("kode OTP diminta", ok and "OTP" in message)
    finally:
        (
            userbot.configured,
            userbot.get_credentials,
            userbot.pyrogram_available,
            userbot._new_client,
        ) = original
        await userbot.stop()

    # Kode OTP dengan spasi (mis. "1 2 3 4 5") harus diterima dan spasi dibuang.
    class FakeOtpClient:
        def __init__(self):
            self.sign_in_args = None

        async def connect(self):
            return None

        async def send_code(self, phone):
            return FakeSent()

        async def sign_in(self, *args, **kwargs):
            self.sign_in_args = (args, kwargs)
            return FakeMe()

        async def get_me(self):
            return FakeMe()

        async def export_session_string(self):
            return "session-rahasia-123"

        async def disconnect(self):
            return None

    otp_client = FakeOtpClient()
    original_login = (
        userbot.get_credentials,
        userbot.pyrogram_available,
        userbot._new_client,
        userbot._client,
    )
    userbot.get_credentials = fake_credentials
    userbot.pyrogram_available = lambda: True
    userbot._new_client = lambda session="", api_id=0, api_hash="": otp_client
    userbot._client = None
    try:
        ok, _ = await userbot.request_code(db, 111, "+628123456789")
        check("kode OTP siap dimasukkan", ok)
        state, _ = await userbot.submit_code(db, 111, "1 2 3 4 5", None)
        check("kode OTP dengan spasi diterima", state == "active")
        args, _ = otp_client.sign_in_args or ((), {})
        check(
            "spasi dibuang sebelum sign_in",
            len(args) == 3 and args[2] == "12345",
        )
        check("normalisasi kode hanya angka", userbot._normalize_code("1 2-3 4 5") == "12345")
    finally:
        (
            userbot.get_credentials,
            userbot.pyrogram_available,
            userbot._new_client,
            userbot._client,
        ) = original_login
        await userbot.stop()

    # Login hanya lewat OTP; opsi QR sudah dihapus dari layanan dan menu.
    import keyboards.admin_kb as admin_kb

    check("layanan login QR sudah dihapus", not hasattr(userbot, "request_qr"))
    rules = admin_kb.userbot_rules().inline_keyboard
    rules_data = [button.callback_data for row in rules for button in row]
    check("menu syarat userbot tanpa tombol QR", "adm:ub:qr" not in rules_data)
    step = admin_kb.userbot_phone_step().inline_keyboard
    step_data = [button.callback_data for row in step for button in row]
    check("langkah nomor userbot hanya Batal", step_data == ["adm:ub"])
    check("keyboard QR dihapus", not hasattr(admin_kb, "userbot_qr"))

    if not await userbot.configured(db):
        ok, message = await userbot.request_code(db, 111, "+628123456789")
        check("login ditolak bila kredensial kosong", not ok)
        check("pesan menyebut menu API", "USERBOT_API" in message)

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

    # ------------------------------------------------- pesanan (§6.4)
    user_row = await db.fetchone("SELECT id FROM users WHERE telegram_id = 222")
    await db.execute(
        "INSERT INTO orders(invoice, user_id, user_telegram_id, service_id, "
        "provider_id, provider_service_id, service_name, target, quantity, "
        "provider_rate, unit_price, total_price, payment_status, order_status, "
        "created_at, updated_at) VALUES('INV-T1', ?, 222, 1, 1, '100', "
        "'Followers Test', '@target', 1000, '10000', '15000', 15000, 'paid', "
        "'processing', ?, ?)",
        (int(user_row["id"]), now, now),
    )
    await db.execute(
        "INSERT INTO orders(invoice, user_id, user_telegram_id, service_id, "
        "provider_id, provider_service_id, service_name, target, quantity, "
        "provider_rate, unit_price, total_price, payment_status, order_status, "
        "created_at, updated_at) VALUES('INV-T2', ?, 222, 1, 1, '100', "
        "'Followers Test', '@target2', 500, '10000', '15000', 7500, 'paid', "
        "'completed', ?, ?)",
        (int(user_row["id"]), now, now),
    )
    out = await userbot_menu.dispatch(db, None, 111, ".pesanan")
    check("menu pesanan menampilkan daftar", "INV-T1" in out and "INV-T2" in out)
    out = await userbot_menu.dispatch(db, None, 111, ".pesanan selesai")
    check(
        "filter pesanan selesai",
        "INV-T2" in out and "INV-T1" not in out,
    )
    out = await userbot_menu.dispatch(db, None, 111, ".pesanan ngawur")
    check("filter pesanan tidak dikenal ditolak", "Filter tidak dikenal" in out)

    original_set = order_service.set_order_status

    async def fake_set(bot, db_arg, order_id, status, admin_id):
        await db_arg.execute(
            "UPDATE orders SET order_status = ? WHERE id = ?", (status, order_id)
        )
        return True, f"Status diubah menjadi {status}."

    order_service.set_order_status = fake_set
    try:
        out = await userbot_menu.dispatch(
            db, object(), 111, ".gagal 1 stok kosong"
        )
    finally:
        order_service.set_order_status = original_set
    row = await db.fetchone("SELECT order_status, admin_note FROM orders WHERE id = 1")
    check("menu gagal mengubah status", row["order_status"] == "failed")
    check("menu gagal menyimpan alasan", row["admin_note"] == "stok kosong")

    order_service.set_order_status = fake_set
    try:
        out = await userbot_menu.dispatch(db, object(), 111, ".selesai 1")
    finally:
        order_service.set_order_status = original_set
    row = await db.fetchone("SELECT order_status FROM orders WHERE id = 1")
    check("menu selesai mengubah status", row["order_status"] == "completed")

    # -------------------------------------- notifikasi pesanan ke userbot
    check(
        "default notifikasi userbot aktif",
        str(await db.get_setting("userbot_notify")) == "1",
    )
    userbot._client = None
    check(
        "notifikasi diam bila userbot mati",
        not await userbot.notify_owner(db, "new", {"id": 1}),
    )
    userbot._client = client
    sample = {
        "id": 99,
        "invoice": "INV-N99",
        "service_name": "Followers Test",
        "target": "@t",
        "quantity": 1000,
        "total_price": 15000,
        "user_telegram_id": 222,
    }
    check("notifikasi pesanan terkirim", await userbot.notify_owner(db, "new", sample))
    check("notifikasi ke Saved Messages", client.sent[-1][0] == "me")
    check("notifikasi memuat invoice", "INV-N99" in client.sent[-1][1])
    check(
        "notifikasi ganda ditolak",
        not await userbot.notify_owner(db, "new", sample),
    )
    await db.set_setting("userbot_notify", "0")
    check("mute mematikan notifikasi", not await userbot.notify_owner(db, "paid", sample))
    check("status mute terbaca", not await userbot.notifications_enabled(db))
    await db.set_setting("userbot_notify", "1")
    check("notifikasi aktif kembali", await userbot.notifications_enabled(db))

    # Pesanan baru dari alur order ikut mengirim notifikasi.
    settings = await db.get_settings()
    service_row = await db.fetchone("SELECT * FROM services WHERE id = 1")
    user_row_full = await db.fetchone("SELECT * FROM users WHERE telegram_id = 222")
    before = len(client.sent)
    await order_service.create_order(
        db, user_row_full, service_row, 1000, "@baru", settings
    )
    check("order baru memicu notifikasi userbot", len(client.sent) == before + 1)
    check("isi notifikasi order baru", "PESANAN BARU" in client.sent[-1][1])

    # Pesanan nokos memakai jalur notifikasi yang sama (kunci terpisah).
    n_before = len(client.sent)
    nokos_order = await nokos_service.create_order(
        db,
        user_row_full,
        country="id",
        country_text="Indonesia",
        operator="any",
        product="wa",
        product_text="WhatsApp",
        cost_usd="0.10",
        settings=settings,
    )
    check("order nokos baru memicu notifikasi", len(client.sent) == n_before + 1)
    check("judul notifikasi nokos", "PESANAN NOKOS BARU" in client.sent[-1][1])
    check("invoice nokos di notifikasi", str(nokos_order["invoice"]) in client.sent[-1][1])
    nokos_row = nokos_service._notify_row(nokos_order)
    check("notifikasi nokos lunas", await userbot.notify_owner(db, "nokos_paid", nokos_row))
    check("judul nokos lunas", "PEMBAYARAN NOKOS SUKSES" in client.sent[-1][1])
    check(
        "notifikasi nokos gagal",
        await userbot.notify_owner(db, "nokos_failed", nokos_row, "stok habis"),
    )
    check("alasan gagal nokos tampil", "stok habis" in client.sent[-1][1])
    check(
        "id sama beda jenis tidak bentrok",
        "PEMBELIAN NOMOR GAGAL" in client.sent[-1][1],
    )

    out = await userbot_menu.dispatch(db, None, 111, ".status")
    check("menu status menampilkan ringkasan", "Saldo beredar" in out)
    out = await userbot_menu.dispatch(db, None, 111, ".help")
    check("menu help berisi daftar perintah", ".addsaldo" in out)
    out = await userbot_menu.dispatch(db, None, 111, ".tidakada")
    check("perintah tidak dikenal ditolak", "tidak dikenal" in out)

    # -------------------------------------- handler menu di Saved Messages
    from types import SimpleNamespace

    from pyrogram.enums import ChatType

    class FakeHandlerClient:
        def __init__(self):
            self.handlers = []

        def add_handler(self, handler):
            self.handlers.append(handler)

    handler_client = FakeHandlerClient()
    check(
        "handler menu terpasang di klien Pyrogram",
        userbot_menu.register(handler_client, db, None, 111) is True
        and len(handler_client.handlers) == 1,
    )
    userbot_menu.register(handler_client, db, None, 111)
    check("handler menu tidak dipasang dua kali", len(handler_client.handlers) == 1)
    handler = handler_client.handlers[0]
    check(
        "handler menu memakai MessageHandler",
        type(handler).__name__ == "MessageHandler",
    )

    def make_message(
        text,
        sender=111,
        chat_id=111,
        chat_type=ChatType.PRIVATE,
        outgoing=True,
    ):
        replies = []
        message = SimpleNamespace(
            text=text,
            from_user=SimpleNamespace(id=sender, is_self=sender == chat_id),
            chat=SimpleNamespace(id=chat_id, type=chat_type),
            outgoing=outgoing,
        )

        async def reply_text(body):
            replies.append(body)
            return None

        message.reply_text = reply_text
        message.replies = replies
        return message

    saved = make_message(".status")
    check(
        "filter lolos untuk perintah di Saved Messages",
        bool(await handler.filters(handler_client, saved)),
    )
    check(
        "filter menolak pesan grup",
        not await handler.filters(
            handler_client, make_message(".status", chat_type=ChatType.SUPERGROUP)
        ),
    )
    check(
        "filter menolak pesan tanpa teks",
        not await handler.filters(handler_client, make_message(None)),
    )
    check(
        "filter menolak pesan masuk dari orang lain",
        not await handler.filters(
            handler_client,
            make_message(".status", sender=222, chat_id=111, outgoing=False),
        ),
    )
    await handler.original_callback(handler_client, saved)
    check(
        "handler menjawab .status di Saved Messages",
        bool(saved.replies) and "Status bot" in saved.replies[-1],
    )
    help_msg = make_message(".help")
    await handler.original_callback(handler_client, help_msg)
    check(
        "handler menjawab .help di Saved Messages",
        bool(help_msg.replies) and ".addsaldo" in help_msg.replies[-1],
    )

    account_msg = make_message(".status", sender=999, chat_id=999)
    await handler.original_callback(handler_client, account_msg)
    check(
        "handler menjawab dari akun userbot yang beda dari ID admin",
        bool(account_msg.replies) and "Status bot" in account_msg.replies[-1],
    )

    no_dot = make_message("status")
    await handler.original_callback(handler_client, no_dot)
    check("handler diam untuk teks tanpa titik", not no_dot.replies)

    outgoing_other = make_message(".status", sender=111, chat_id=222)
    await handler.original_callback(handler_client, outgoing_other)
    check("handler diam untuk chat dengan orang lain", not outgoing_other.replies)

    other_chat = make_message(".status", sender=111, chat_id=222)
    await handler.original_callback(handler_client, other_chat)
    check("handler diam di chat orang lain", not other_chat.replies)

    other_user = make_message(".status", sender=222, chat_id=111, outgoing=False)
    await handler.original_callback(handler_client, other_user)
    check("handler diam untuk pengirim lain", not other_user.replies)

    original_dispatch = userbot_menu.dispatch

    async def broken_dispatch(*args, **kwargs):
        raise RuntimeError("uji error")

    userbot_menu.dispatch = broken_dispatch
    try:
        broken = make_message(".status")
        await handler.original_callback(handler_client, broken)
        check(
            "handler membalas saat perintah gagal",
            bool(broken.replies) and "gagal diproses" in broken.replies[-1],
        )
    finally:
        userbot_menu.dispatch = original_dispatch

    class SilentMessage:
        text = ".status"
        from_user = SimpleNamespace(id=111)
        chat = SimpleNamespace(id=111, type=ChatType.PRIVATE)
        outgoing = True

        async def reply_text(self, body):
            raise RuntimeError("dibatasi Telegram")

    await handler.original_callback(handler_client, SilentMessage())
    check("handler tidak crash saat balasan ditolak", True)

    class FakeInvokeClient:
        def __init__(self):
            self.requests = []

        async def invoke(self, request):
            self.requests.append(type(request).__name__)
            return None

    invoke_client = FakeInvokeClient()
    await userbot._request_update_state(invoke_client)
    check(
        "state update diminta setelah connect",
        invoke_client.requests == ["GetState"],
    )

    await db.close()

    if FAILS:
        print("\nGAGAL:", len(FAILS))
        raise SystemExit(1)
    print("\nSEMUA UJI USERBOT LULUS")


if __name__ == "__main__":
    asyncio.run(main())
