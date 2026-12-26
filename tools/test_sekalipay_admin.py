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

# Uji berjalan mandiri: pakai database sementara dan admin uji, jangan menyentuh
# data/ maupun .env server.
_TMP = tempfile.TemporaryDirectory()
os.environ.setdefault("ADMIN_IDS", "12345")
os.environ.setdefault("PAYMENT_KEY_SECRET", "uji")
os.environ.setdefault("DB_PATH", os.path.join(_TMP.name, "data", "panel.db"))
os.environ.setdefault("WEBHOOK_URL", "")

from database import Database  # noqa: E402
from utils import helpers, secretbox  # noqa: E402
from utils.helpers import utc_iso  # noqa: E402

from admin import panel as admin_panel  # noqa: E402
from handlers import user as user_handlers  # noqa: E402
from keyboards import admin_kb, menus  # noqa: E402
from services import animations, sekalipay_flow, sekalipay_pay  # noqa: E402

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
            ("📖 Cara Mendapatkan API Key Reseller", "adm:slp:cara") in flat(kb),
            "tombol cara tampil saat belum dikonfigurasi",
        )
        check(
            not any(cb in ("adm:slp:secret", "adm:slp:return") for _, cb in flat(kb)),
            "tombol secret key dan return URL merchant sudah hilang",
        )
        check(
            not any(cb == "adm:slp:add" for _, cb in flat(kb)),
            "tombol aktivasi belum tampil sebelum kredensial lengkap",
        )

        print("2) Aktivasi sebelum kredensial ditolak")
        text, _ = await admin_click(ctx, "adm:slp:add")
        check("Isi API Key Reseller SekaliPay lebih dulu" in text, "aktivasi dini ditolak")
        rows = await db.fetchall("SELECT * FROM payment_methods")
        check(len(rows) == 0, "belum ada metode SekaliPay di database")

        print("3) Simpan API key Reseller lewat input admin")
        check(
            sekalipay_pay.payment_code({}) == "QRIS_CUSTOM"
            and sekalipay_pay.payment_code(await db.get_settings()) == "QRIS_CUSTOM",
            "kode channel bawaan QRIS_CUSTOM",
        )
        check(
            sekalipay_pay.base_url({"sekalipay_base_url": "https://sekalipay.com"})
            == "https://sekalipay.com/api",
            "base URL dinormalisasi ke /api",
        )
        text, kb = await admin_click(ctx, "adm:slp:key")
        check("API Key Reseller SekaliPay" in text, "prompt API key reseller tampil")
        check(ctx.user_data.get("admin_input", {}).get("kind") == "sekalipay_key", "state input API key diset")

        text, kb = await admin_text(ctx, "sk_live_test_key_123456")
        settings = await db.get_settings()
        raw_key = settings.get("sekalipay_api_key", "")
        check(secretbox.is_sealed(raw_key), "API key tersimpan terenkripsi")
        check(
            secretbox.unseal(raw_key) == "sk_live_test_key_123456",
            "API key bisa dibuka kembali oleh gateway",
        )
        check(bool(settings.get("sekalipay_api_key_updated_at")), "waktu update API key tercatat")
        check("API key Reseller SEKALIPAY" in text and "disimpan" in text, "konfirmasi simpan API key tampil")
        check(not ctx.user_data.get("admin_input"), "state input dibersihkan setelah simpan")
        check(ctx.bot.sent and "API key Reseller SEKALIPAY" in ctx.bot.sent[-1], "pesan konfirmasi dikirim")
        check(sekalipay_pay.is_configured(settings), "gateway siap hanya dengan API key Reseller")
        check(not settings.get("sekalipay_secret_key"), "secret key tidak lagi diminta")

        # Input tidak valid tidak menimpa kredensial.
        await admin_click(ctx, "adm:slp:key")
        text, kb = await admin_text(ctx, "bad key!")
        settings = await db.get_settings()
        check(
            secretbox.unseal(settings.get("sekalipay_api_key", ""))
            == "sk_live_test_key_123456",
            "API key tidak valid tidak menimpa nilai lama",
        )
        check("tidak valid" in text.lower(), "pesan tolak API key tidak valid tampil")
        check(
            sekalipay_pay.api_key({"skp_api_key": "sk_live_fallback_123456"})
            == "sk_live_fallback_123456",
            "API key jatuh ke setelan SekaliPay Reseller katalog bila gateway kosong",
        )

        print("4) Kode channel QRIS")
        await admin_click(ctx, "adm:slp:code")
        text, _ = await admin_text(ctx, "qris_custom")
        settings = await db.get_settings()
        check(settings.get("sekalipay_payment_code") == "QRIS_CUSTOM", "kode channel disimpan kapital")
        check(sekalipay_pay.payment_code(settings) == "QRIS_CUSTOM", "gateway membaca kode QRIS_CUSTOM")

        await admin_click(ctx, "adm:slp:code")
        text, _ = await admin_text(ctx, "bad code!")
        check(
            sekalipay_pay.payment_code(await db.get_settings()) == "QRIS_CUSTOM",
            "kode channel tidak valid ditolak",
        )

        print("5) Menu terkonfigurasi tidak membocorkan rahasia")
        text, kb = await admin_click(ctx, "adm:slp")
        check(
            "sk_live_test_key_123456" not in text and "Reseller API" in text,
            "nilai penuh API key tidak tampil dan layar memakai Reseller API",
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

        print("10) Alur QRIS SekaliPay Reseller (top up + mutasi kredit)")
        settings = await db.get_settings()
        orig_channel = sekalipay_pay.resolve_channel
        orig_topup = sekalipay_pay.topup_sync
        orig_credit = sekalipay_pay.credit_for
        orig_credits = sekalipay_pay.credits_sync
        calls: "list[tuple[str, str, int]]" = []
        topup_link = {"value": "https://pay.test/qris"}

        def fake_channel(_settings):
            return {
                "service": "QRIS_CUSTOM",
                "name": "QRIS",
                "type": "QRIS",
                "status": "on",
                "minimum": 1000,
                "maximum": 10000000,
            }

        def fake_topup(_settings, ref, code, amount):
            calls.append((str(ref), str(code), int(amount)))
            return {
                "invoice": "INV-TOPUP-1",
                "ref_id": ref,
                "amount": int(amount) + 700,
                "price": int(amount),
                "fees": 700,
                "payment_code": code,
                "status": "pending",
                "payment_link": topup_link["value"],
                "qr_link": "https://qr.test/1",
                "expired_at": "2099-01-01T00:00:00+00:00",
            }

        credit: "dict[str, object]" = {}

        def fake_credit(_settings, ref_id="", invoice=""):
            if not credit:
                return None
            if credit.get("ref_id") == ref_id or credit.get("invoice") == invoice:
                return dict(credit)
            return None

        def fake_credits(_settings):
            return [dict(credit)] if credit else []

        sekalipay_pay.resolve_channel = fake_channel
        sekalipay_pay.topup_sync = fake_topup
        sekalipay_pay.credit_for = fake_credit
        sekalipay_pay.credits_sync = fake_credits
        try:
            order_row = await db.fetchone("SELECT * FROM orders WHERE id = ?", (order_id,))
            tx = await sekalipay_flow.ensure_transaction(
                db, "smm", dict(order_row), settings, dict(method)
            )
            ref = str(tx["gateway_ref"])
            check(ref.startswith("PSSM-") and len(ref) <= 50, "ref_id top up berawalan PSSM- dan maks 50 karakter")
            check(calls == [(ref, "QRIS_CUSTOM", 10000)], "top up dibuat dengan channel QRIS dan nominal pesanan")
            check(int(tx["base_amount"]) == 10000, "base_amount = nominal yang masuk saldo")
            check(int(tx["total_amount"]) == 10700, "total_amount = amount dari respons (termasuk biaya)")
            check(tx["payment_link"] == "https://pay.test/qris", "link pembayaran tersimpan")
            check(tx["checkout_url"] == "https://pay.test/qris", "checkout_url diisi link agar QR lokal tidak diminta")
            tx_again = await sekalipay_flow.ensure_transaction(
                db, "smm", dict(order_row), settings, dict(method)
            )
            check(
                tx_again["gateway_ref"] == ref and len(calls) == 1,
                "membuka ulang tagihan memakai ref_id yang sama",
            )

            text = sekalipay_flow.payment_text(dict(order_row), dict(tx), "Toko Uji")
            check("10.700" in text and "Total Bayar" in text, "teks tagihan menampilkan total termasuk biaya")
            check("https://pay.test/qris" in text, "teks tagihan menampilkan link QRIS")

            # Link belum terbit: baris lama dilengkapi dengan ref_id yang sama.
            await db.execute(
                "UPDATE sekalipay_orders SET payment_link = '', qr_url = '', checkout_url = '', invoice = '' WHERE id = ?",
                (int(tx["id"]),),
            )
            ok, msg, refreshed = await sekalipay_flow.check_and_settle(
                ctx.bot, db, settings, "smm", order_id
            )
            check(not ok and "belum terdeteksi" in msg.lower(), "tagihan belum lunas dilaporkan menunggu")
            check(
                refreshed and refreshed.get("payment_link") == "https://pay.test/qris"
                and calls[-1][0] == ref,
                "link yang belum terbit dilengkapi ulang dengan ref_id sama",
            )

            # Pembayaran kurang dari nominal tidak melunasi pesanan.
            credit.update({"ref_id": ref, "invoice": "INV-TOPUP-1", "amount": 9000, "direction": "credit", "type": "topup"})
            ok, msg, row_min = await sekalipay_flow.check_and_settle(
                ctx.bot, db, settings, "smm", order_id
            )
            check(not ok and row_min and row_min["status"] == "mismatch", "saldo masuk kurang ditandai mismatch")
            await db.execute(
                "UPDATE sekalipay_orders SET status = 'pending', gateway_status = 'pending' WHERE id = ?",
                (int(tx["id"]),),
            )

            # Mutasi kredit penuh melunasi sekali saja.
            credit["amount"] = 10000
            ok, msg, row_paid = await sekalipay_flow.check_and_settle(
                ctx.bot, db, settings, "smm", order_id
            )
            check(row_paid is not None and row_paid["status"] == "paid", "kredit penuh menandai tagihan lunas")
            pays = await db.fetchall("SELECT * FROM payments WHERE order_id = ?", (order_id,))
            check(len(pays) == 1 and int(pays[0]["amount"]) == 10700, "pembayaran tercatat sekali sebesar total bayar")
            oh = await db.fetchone("SELECT * FROM orders WHERE id = ?", (order_id,))
            check(oh["payment_status"] in ("awaiting_verification", "paid"), "pesanan dilanjutkan ke verifikasi otomatis")
            ok2, msg2, row2 = await sekalipay_flow.check_and_settle(
                ctx.bot, db, settings, "smm", order_id
            )
            check(not ok2 and "sudah lunas" in msg2.lower(), "cek ulang setelah lunas tidak memproses ganda")
            pays = await db.fetchall("SELECT * FROM payments WHERE order_id = ?", (order_id,))
            check(len(pays) == 1, "tidak ada pembayaran ganda")

            # Polling memakai mutasi kredit yang sama.
            await db.execute(
                "UPDATE orders SET payment_status = 'pending_payment', order_status = 'pending' WHERE id = ?",
                (order_id,),
            )
            await db.execute(
                "UPDATE sekalipay_orders SET status = 'pending', gateway_status = 'pending', order_id = ? WHERE id = ?",
                (order_id + 500, int(tx["id"])),
            )
            await db.execute("PRAGMA foreign_keys = OFF")
            await db.execute(
                "INSERT INTO orders(invoice, user_id, user_telegram_id, service_id, provider_id, "
                "provider_service_id, service_name, target, quantity, provider_rate, unit_price, "
                "total_price, unique_code, pay_amount, payment_status, order_status, "
                "created_at, updated_at, payment_deadline) "
                "VALUES('INV-SLP-POLL', 1, ?, 1, 1, '1', 'Layanan Uji', 'target', 1, '1000', "
                "'10000', 10000, 123, 10123, 'pending_payment', 'pending', ?, ?, ?)",
                (BUYER_ID, now, now, "2099-01-01T00:00:00+00:00"),
            )
            poll_order = await db.fetchone("SELECT * FROM orders WHERE invoice = 'INV-SLP-POLL'")
            await db.execute(
                "UPDATE sekalipay_orders SET order_id = ? WHERE id = ?",
                (int(poll_order["id"]), int(tx["id"])),
            )
            settled = await sekalipay_flow.poll_pending(ctx.bot, db, limit=5)
            check(settled == 1, "polling job melunasi tagihan dari mutasi kredit")
        finally:
            sekalipay_pay.resolve_channel = orig_channel
            sekalipay_pay.topup_sync = orig_topup
            sekalipay_pay.credit_for = orig_credit
            sekalipay_pay.credits_sync = orig_credits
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
