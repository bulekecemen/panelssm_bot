"""Uji alur admin SekaliPay: simpan kredensial -> aktivasi -> daftar pembeli.

Jalankan:  ADMIN_IDS=12345 PAYMENT_KEY_SECRET=uji python tools/test_sekalipay_admin.py
Tidak memanggil Telegram maupun API SekaliPay.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database import Database  # noqa: E402
from utils import helpers, secretbox  # noqa: E402
from utils.helpers import utc_iso  # noqa: E402

from admin import panel as admin_panel  # noqa: E402
from handlers import user as user_handlers  # noqa: E402
from keyboards import admin_kb, menus  # noqa: E402
from services import animations, sekalipay_pay  # noqa: E402

ADMIN_ID = 12345
BUYER_ID = 777

PASSED = 0
FAILED: "list[str]" = []


def check(cond: bool, label: str) -> None:
    global PASSED
    if cond:
        PASSED += 1
        print(f"  OK   {label}")
    else:
        FAILED.append(label)
        print(f"  FAIL {label}")


def flat(kb) -> "list[tuple[str, str | None]]":
    if kb is None:
        return []
    rows = getattr(kb, "inline_keyboard", []) or []
    return [(b.text, getattr(b, "callback_data", None)) for row in rows for b in row]


class FakeChat:
    def __init__(self, chat_id: int) -> None:
        self.id = chat_id


class FakeMessage:
    def __init__(self, chat_id: int, text: str = "") -> None:
        self.chat_id = chat_id
        self.chat = FakeChat(chat_id)
        self.message_id = 100
        self.text = text
        self.photo = None
        self.caption = None
        self.replies: "list[tuple[str, object]]" = []
        self.deleted = False

    async def reply_text(self, text, reply_markup=None, **kwargs):
        self.replies.append((text, reply_markup))
        return self

    async def delete(self):
        self.deleted = True

    async def edit_text(self, text, **kwargs):
        return self


class FakeUser:
    def __init__(self, uid: int, name: str = "Uji") -> None:
        self.id = uid
        self.full_name = name
        self.username = "uji"


class FakeQuery:
    def __init__(self, data: str, user: FakeUser, chat_id: int) -> None:
        self.data = data
        self.from_user = user
        self.message = FakeMessage(chat_id)
        self.answers: "list[tuple[str, bool]]" = []

    async def answer(self, text="", show_alert=False, **kwargs):
        self.answers.append((text, bool(show_alert)))


class FakeUpdate:
    def __init__(self, user: FakeUser, chat_id: int, data: str = "", text: str = "") -> None:
        self.update_id = 1
        self.effective_user = user
        if data:
            self.callback_query = FakeQuery(data, user, chat_id)
            self.effective_message = self.callback_query.message
        else:
            self.callback_query = None
            self.effective_message = FakeMessage(chat_id, text)

    @property
    def effective_chat(self):
        return self.effective_message.chat


class FakeBot:
    def __init__(self) -> None:
        self.sent: "list[str]" = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append(text)
        return SimpleNamespace(message_id=1, chat_id=chat_id, text=text)

    async def delete_message(self, **kwargs):
        return True


class FakeContext:
    def __init__(self, db: Database) -> None:
        self.bot = FakeBot()
        self.user_data = {}
        self.chat_data = {}
        self.application = SimpleNamespace(bot_data={"db": db}, job_queue=None)


RENDERS: "list[tuple[str, object]]" = []


async def fake_render(query, text, kb=None, parse_mode=None, photo=None):
    RENDERS.append((str(text), kb))
    return None


async def fake_safe_answer(query, text="", show_alert=False):
    if query is not None:
        RENDERS.append((f"[answer] {text}", None))


async def noop(*args, **kwargs):
    return None


async def admin_click(ctx: FakeContext, data: str) -> "tuple[str, object]":
    RENDERS.clear()
    update = FakeUpdate(FakeUser(ADMIN_ID, "Admin"), ADMIN_ID, data=data)
    await admin_panel.cb_admin(update, ctx)
    check(bool(RENDERS), f"callback {data} menghasilkan layar")
    return RENDERS[-1]


async def admin_text(ctx: FakeContext, text: str) -> "tuple[str, object]":
    RENDERS.clear()
    sent_before = len(ctx.bot.sent)
    update = FakeUpdate(FakeUser(ADMIN_ID, "Admin"), ADMIN_ID, text=text)
    handled = await admin_panel.handle_admin_text(update, ctx)
    check(handled is True, f"input admin '{text[:12]}...' ditangani")
    replied = bool(update.effective_message.replies) or len(ctx.bot.sent) > sent_before
    check(replied, "admin menerima balasan")
    if update.effective_message.replies:
        return update.effective_message.replies[-1]
    return ctx.bot.sent[-1], None


async def buyer_click(ctx: FakeContext, data: str) -> "tuple[str, object]":
    RENDERS.clear()
    update = FakeUpdate(FakeUser(BUYER_ID, "Pembeli"), BUYER_ID, data=data)
    await user_handlers.cb_order(update, ctx)
    check(bool(RENDERS), f"callback pembeli {data} menghasilkan layar")
    return RENDERS[-1]


async def main() -> None:
    helpers.render = fake_render
    helpers.safe_answer = fake_safe_answer
    animations.loading = noop
    animations.success = noop
    admin_panel.animations_service.loading = noop
    admin_panel.animations_service.success = noop

    path = os.path.join(tempfile.mkdtemp(), "test.db")
    db = Database(path)
    await db.connect()
    ctx = FakeContext(db)

    try:
        print("1) Menu admin SekaliPay")
        text, kb = await admin_click(ctx, "adm:pk")
        check(
            ("⚡ SEKALIPAY", "adm:slp") in flat(kb),
            "tombol SEKALIPAY tampil di menu Payment Gateway",
        )
        text, kb = await admin_click(ctx, "adm:slp")
        check("Payment Gateway SEKALIPAY" in text, "layar SekaliPay terbuka")
        check(
            ("📖 Cara Mendapatkan Kredensial", "adm:slp:cara") in flat(kb),
            "tombol cara tampil saat belum dikonfigurasi",
        )
        check(
            not any(cb == "adm:slp:add" for _, cb in flat(kb)),
            "tombol aktivasi belum tampil sebelum kredensial lengkap",
        )

        print("2) Aktivasi sebelum kredensial ditolak")
        text, _ = await admin_click(ctx, "adm:slp:add")
        check("Isi API key dan Secret Key SekaliPay lebih dulu" in text, "aktivasi dini ditolak")
        rows = await db.fetchall("SELECT * FROM payment_methods")
        check(len(rows) == 0, "belum ada metode SekaliPay di database")

        print("3) Simpan API key dan Secret Key lewat input admin")
        text, kb = await admin_click(ctx, "adm:slp:key")
        check("API Key SekaliPay" in text, "prompt API key tampil")
        check(ctx.user_data.get("admin_input", {}).get("kind") == "sekalipay_key", "state input API key diset")

        text, kb = await admin_text(ctx, "mk_live_test_key_123456")
        settings = await db.get_settings()
        raw_key = settings.get("sekalipay_api_key", "")
        check(secretbox.is_sealed(raw_key), "API key tersimpan terenkripsi")
        check(
            secretbox.unseal(raw_key) == "mk_live_test_key_123456",
            "API key bisa dibuka kembali oleh gateway",
        )
        check(bool(settings.get("sekalipay_api_key_updated_at")), "waktu update API key tercatat")
        check("API key SEKALIPAY" in text and "disimpan" in text, "konfirmasi simpan API key tampil")
        check(not ctx.user_data.get("admin_input"), "state input dibersihkan setelah simpan")
        check(ctx.bot.sent and "API key SEKALIPAY" in ctx.bot.sent[-1], "pesan konfirmasi dikirim")

        # Input tidak valid tidak menimpa kredensial.
        await admin_click(ctx, "adm:slp:key")
        text, kb = await admin_text(ctx, "bad key!")
        settings = await db.get_settings()
        check(
            secretbox.unseal(settings.get("sekalipay_api_key", ""))
            == "mk_live_test_key_123456",
            "API key tidak valid tidak menimpa nilai lama",
        )
        check("tidak valid" in text.lower(), "pesan tolak API key tidak valid tampil")

        await admin_click(ctx, "adm:slp:secret")
        text, kb = await admin_text(ctx, "sec_live_test_secret_123456")
        settings = await db.get_settings()
        raw_secret = settings.get("sekalipay_secret_key", "")
        check(secretbox.is_sealed(raw_secret), "Secret key tersimpan terenkripsi")
        check(
            secretbox.unseal(raw_secret) == "sec_live_test_secret_123456",
            "Secret key bisa dibuka kembali oleh gateway",
        )
        check(sekalipay_pay.is_configured(settings), "gateway dianggap siap setelah key + secret")

        print("4) Kode metode dan Return URL")
        await admin_click(ctx, "adm:slp:code")
        text, _ = await admin_text(ctx, "qris_sp")
        settings = await db.get_settings()
        check(settings.get("sekalipay_payment_code") == "QRIS_SP", "kode metode disimpan kapital")
        check(sekalipay_pay.payment_code(settings) == "QRIS_SP", "gateway membaca kode QRIS_SP")

        await admin_click(ctx, "adm:slp:return")
        text, _ = await admin_text(ctx, "https://contoh.test/selesai")
        check(
            sekalipay_pay.return_url(await db.get_settings()) == "https://contoh.test/selesai",
            "Return URL tersimpan",
        )
        await admin_click(ctx, "adm:slp:return")
        text, _ = await admin_text(ctx, "bukan-url")
        check(
            sekalipay_pay.return_url(await db.get_settings()) == "https://contoh.test/selesai",
            "Return URL tidak valid ditolak",
        )

        print("5) Menu terkonfigurasi tidak membocorkan rahasia")
        text, kb = await admin_click(ctx, "adm:slp")
        check(
            "mk_live_test_key_123456" not in text and "sec_live_test_secret_123456" not in text,
            "nilai penuh rahasia tidak tampil di layar admin",
        )
        check(
            ("➕ Aktifkan Metode SekaliPay", "adm:slp:add") in flat(kb),
            "tombol aktivasi tampil setelah kredensial lengkap",
        )

        print("6) Aktivasi metode SekaliPay")
        text, kb = await admin_click(ctx, "adm:slp:add")
        check("Metode pembayaran aktif" in text, "konfirmasi aktivasi tampil")
        rows = await db.fetchall("SELECT * FROM payment_methods WHERE kind = 'sekalipay'")
        check(len(rows) == 1, "tepat satu metode SekaliPay dibuat")
        method = rows[0]
        check(method["label"] == "Pembayaran Otomatis (SEKALIPAY)", "label metode benar")
        check(int(method["is_active"]) == 1, "metode aktif")
        audits = await db.fetchall(
            "SELECT * FROM audit_log WHERE action = 'sekalipay_method'"
        )
        check(len(audits) == 1 and audits[0]["detail"] == "aktif", "audit aktivasi tercatat")

        print("7) Metode tampil di panel admin sebagai otomatis")
        text, kb = await admin_click(ctx, "adm:pm")
        check("⚡ <b>Pembayaran Otomatis</b>" in text, "metode masuk kelompok Pembayaran Otomatis")
        check("Pembayaran Otomatis (SEKALIPAY)" in text, "label SekaliPay tampil di daftar admin")
        check(
            any(d == f"adm:pm:d:{method['id']}" for _, d in flat(kb)),
            "tombol metode ada di daftar admin",
        )
        actions = flat(admin_kb.payment_method_actions(method))
        check(
            not any("Ganti Gambar QRIS" in label for label, _ in actions),
            "metode otomatis tidak menawarkan unggah gambar QRIS manual",
        )

        print("8) Aktivasi ulang idempoten")
        await admin_panel.cb_admin(
            FakeUpdate(FakeUser(ADMIN_ID, "Admin"), ADMIN_ID, data=f"adm:pm:t:{method['id']}"),
            ctx,
        )
        row = await db.fetchone("SELECT * FROM payment_methods WHERE id = ?", (method["id"],))
        check(int(row["is_active"]) == 0, "metode bisa dinonaktifkan")
        text, _ = await admin_click(ctx, "adm:slp:add")
        rows = await db.fetchall("SELECT * FROM payment_methods WHERE kind = 'sekalipay'")
        check(len(rows) == 1, "aktivasi ulang tidak membuat metode dobel")
        row = await db.fetchone("SELECT * FROM payment_methods WHERE id = ?", (method["id"],))
        check(int(row["is_active"]) == 1, "metode nonaktif diaktifkan kembali")

        print("9) Metode muncul di daftar pembayaran pembeli")
        now = utc_iso()
        # Tabel orders punya FK ke layanan/provider; uji daftar pembayaran tidak
        # membutuhkan baris katalog, jadi FK dimatikan seperti di test_deposits.
        await db.execute("PRAGMA foreign_keys = OFF")
        await db.execute(
            "INSERT INTO users(telegram_id, full_name, created_at, balance, lang) "
            "VALUES(?, 'Pembeli', ?, 0, 'id')",
            (BUYER_ID, now),
        )
        await db.execute(
            "INSERT INTO orders(invoice, user_id, user_telegram_id, service_id, provider_id, "
            "provider_service_id, service_name, target, quantity, provider_rate, unit_price, "
            "total_price, unique_code, pay_amount, payment_status, order_status, "
            "created_at, updated_at, payment_deadline) "
            "VALUES('INV-SLP-1', 1, ?, 1, 1, '1', 'Layanan Uji', 'target', 1, '1000', "
            "'10000', 10000, 123, 10123, 'pending_payment', 'pending', ?, ?, ?)",
            (BUYER_ID, now, now, "2099-01-01T00:00:00+00:00"),
        )
        order = await db.fetchone("SELECT * FROM orders WHERE invoice = 'INV-SLP-1'")
        order_id = int(order["id"])

        # Layar pilihan pembayaran pembeli menampilkan tombol Pembayaran Otomatis.
        text, kb = await buyer_click(ctx, f"pm:{order_id}")
        auto_btn = [b for b in flat(kb) if b[1] == f"pmo:{order_id}:a"]
        check(bool(auto_btn), "tombol Pembayaran Otomatis tampil untuk pembeli")

        # Keyboard daftar metode pembeli memuat metode SekaliPay.
        active = await user_handlers._active_methods(db)
        kb_all = menus.payment_methods(order_id, active)
        buttons = flat(kb_all)
        expected_cb = f"pm:{order_id}:{method['id']}"
        check(
            any("Pembayaran Otomatis (SEKALIPAY)" in label and cb == expected_cb for label, cb in buttons),
            "daftar metode pembeli memuat tombol Pembayaran Otomatis (SEKALIPAY)",
        )
        check(
            str(user_handlers.AUTO_FLOWS.get(method["kind"]).__name__).endswith("sekalipay_flow"),
            "SekaliPay dipetakan ke alur pembayaran otomatis",
        )

        # Kelompok Pembayaran Otomatis: tambah satu metode otomatis lain agar
        # daftar kelompok dirender (bukan langsung ke kartu tagihan).
        await db.execute(
            "INSERT INTO payment_methods(kind, label, details, instructions, is_active, "
            "sort_order, created_at) VALUES('zannpay', 'Uji Zannpay', '-', '', 1, 1, ?)",
            (now,),
        )
        text, kb = await buyer_click(ctx, f"pmo:{order_id}:a")
        buttons = flat(kb)
        check(
            any("Pembayaran Otomatis (SEKALIPAY)" in label and cb == expected_cb for label, cb in buttons),
            "metode SekaliPay tampil di kelompok Pembayaran Otomatis pembeli",
        )
        check(
            any("Uji Zannpay" in label for label, _ in buttons),
            "kelompok otomatis juga menampilkan metode otomatis lain",
        )
        await db.execute("DELETE FROM payment_methods WHERE kind = 'zannpay'")

        # Dengan satu metode otomatis, pilihan langsung diteruskan ke metode itu.
        captured = {}

        async def capture_card(update, context, order_row, method_row, payment_code=""):
            captured["method"] = dict(method_row)

        original = user_handlers._show_payment_card_method
        user_handlers._show_payment_card_method = capture_card
        try:
            RENDERS.clear()
            update = FakeUpdate(FakeUser(BUYER_ID, "Pembeli"), BUYER_ID, data=f"pmo:{order_id}:a")
            await user_handlers.cb_order(update, ctx)
        finally:
            user_handlers._show_payment_card_method = original
        check(
            captured.get("method", {}).get("kind") == "sekalipay"
            and int(captured.get("method", {}).get("id", 0)) == int(method["id"]),
            "pembeli diarahkan ke metode SekaliPay saat memilih Pembayaran Otomatis",
        )

        # Metode nonaktif tidak lagi muncul di daftar pembeli.
        await admin_panel.cb_admin(
            FakeUpdate(FakeUser(ADMIN_ID, "Admin"), ADMIN_ID, data=f"adm:pm:t:{method['id']}"),
            ctx,
        )
        active = await user_handlers._active_methods(db)
        check(
            not any(str(row["kind"]) == "sekalipay" for row in active),
            "metode SekaliPay nonaktif tidak muncul di daftar pembeli",
        )
    finally:
        close = getattr(db, "close", None)
        if close is not None:
            await close()

    print(f"\nPASSED={PASSED} FAILED={len(FAILED)}")
    if FAILED:
        for item in FAILED:
            print(" -", item)
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
