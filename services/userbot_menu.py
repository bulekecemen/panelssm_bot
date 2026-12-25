"""Menu perintah userbot owner (§6.4): layanan, saldo, dan stok.

Perintah diketik di Saved Messages akun userbot, selalu diawali titik:

    .layanan [kata]        daftar layanan
    .harga <id> <nominal>  harga manual layanan ("-" = reset)
    .aktif <id>            aktifkan layanan
    .nonaktif <id>         nonaktifkan layanan
    .saldo [@user|id]      saldo satu pengguna / total saldo beredar
    .addsaldo <user> <nominal> [alasan]
    .stok [kata|<id> <jml>] stok katalog SekaliPay

Semua perubahan memakai jalur yang sama dengan bot utama (wallet.add, audit
log), jadi harga dan saldo tetap konsisten.
"""

from __future__ import annotations

import asyncio
import html
import logging
from typing import Any

from config import ADMIN_IDS
from services import banners, notify, orders as order_service, pricing, wallet
from utils.helpers import format_rupiah, utc_iso

logger = logging.getLogger(__name__)

HELP_TEXT = (
    "🤖 Menu userbot owner\n\n"
    ".status — ringkasan bot\n"
    ".layanan [kata] — daftar layanan\n"
    ".harga <id> <nominal> — harga manual ( - = reset )\n"
    ".aktif <id> / .nonaktif <id> — status layanan\n"
    ".saldo [@user|id] — saldo pengguna / total\n"
    ".addsaldo <user> <nominal> [alasan]\n"
    ".stok [kata] — daftar stok SekaliPay\n"
    ".stok <id> <jumlah> — ubah stok ( -1 = tanpa batas )\n"
    ".pesanan [filter] — pesanan terbaru\n"
    "   filter: proses, selesai, gagal, batal\n"
    ".selesai <id> — tandai pesanan selesai\n"
    ".gagal <id> [alasan] — tandai gagal (saldo dikembalikan)\n"
    ".pesan <@user|id> <teks> — kirim pesan ke pengguna\n"
    ".broadcast <teks> — kirim pesan ke semua pengguna aktif\n"
    ".notif — status notifikasi pesanan (on/off)\n"
    ".admin — daftar admin bot\n"
    ".provider [id] — daftar / pilih API SMM utama\n"
    ".deposit — deposit menunggu verifikasi\n"
    ".banner <id> — buat ulang banner layanan\n"
    ".help — menu ini"
)

ORDER_FILTERS = {
    "": "1 = 1",
    "all": "1 = 1",
    "semua": "1 = 1",
    "proses": "order_status IN ('pending','queued','submitting','processing')",
    "selesai": "order_status = 'completed'",
    "gagal": "order_status = 'failed'",
    "batal": "order_status = 'canceled'",
    "pending": "order_status = 'pending'",
    "processing": "order_status = 'processing'",
    "completed": "order_status = 'completed'",
    "failed": "order_status = 'failed'",
    "canceled": "order_status = 'canceled'",
}
DEFAULT_NOTE = "Tambah saldo manual oleh admin"


def register(client: Any, db, bot, owner_id: int) -> bool:
    """Pasang handler perintah pada klien Pyrogram (sekali per klien)."""

    if getattr(client, "_penelssm_menu", False):
        return True
    add_handler = getattr(client, "add_handler", None)
    if not callable(add_handler):
        return False
    from pyrogram import filters
    from pyrogram.handlers import MessageHandler

    async def _handler(_client: Any, message: Any) -> None:
        try:
            text = str(message.text or "").strip()
            if not text.startswith("."):
                return
            sender = getattr(message, "from_user", None)
            sender_id = int(getattr(sender, "id", 0) or 0)
            chat_id = int(getattr(getattr(message, "chat", None), "id", 0) or 0)
            outgoing = bool(getattr(message, "outgoing", False))
            # Hanya pesan keluar di Saved Messages akun userbot itu sendiri,
            # bukan chat dengan orang lain dan bukan pesan masuk. ID akun
            # userbot boleh berbeda dari ID admin yang menekan login.
            if not outgoing or not sender_id or chat_id != sender_id:
                return
            reply = await dispatch(db, bot, int(owner_id), text)
        except Exception:  # noqa: BLE001 - userbot tidak boleh mati karena satu perintah
            logger.exception("Perintah userbot gagal diproses.")
            reply = "❌ Perintah gagal diproses. Detail tercatat di log bot."
        try:
            await message.reply_text(reply)
        except Exception:  # noqa: BLE001 - kiriman dibatasi Telegram
            logger.warning("Balasan userbot tidak terkirim.", exc_info=True)

    handler = MessageHandler(_handler, filters.me & filters.text & filters.private)
    add_handler(handler)
    client._penelssm_menu = True  # noqa: SLF001 - penanda klien kita sendiri
    return True


async def dispatch(db, bot, owner_id: int, text: str) -> str:
    parts = text.split()
    command = parts[0].lower().lstrip(".")
    args = parts[1:]
    settings = await db.get_settings()

    if command in ("help", "start", "menu"):
        return HELP_TEXT

    if command == "status":
        users = await db.scalar("SELECT COUNT(*) FROM users", default=0)
        balance = await db.scalar(
            "SELECT COALESCE(SUM(balance), 0) FROM users", default=0
        )
        services = await db.scalar(
            "SELECT COUNT(*) FROM services WHERE is_active = 1", default=0
        )
        pending = await db.scalar(
            "SELECT COUNT(*) FROM orders WHERE order_status NOT IN "
            "('completed','partial','canceled','failed')",
            default=0,
        )
        return (
            "📊 Status bot\n\n"
            f"Pengguna: {int(users)}\n"
            f"Saldo beredar: {format_rupiah(balance)}\n"
            f"Layanan aktif: {int(services)}\n"
            f"Pesanan berjalan: {int(pending)}"
        )

    if command == "layanan":
        return await _services(db, settings, " ".join(args).strip())

    if command == "harga":
        return await _set_price(db, owner_id, args)

    if command in ("aktif", "nonaktif"):
        return await _toggle_service(
            db, owner_id, args, active=command == "aktif"
        )

    if command == "saldo":
        return await _balance(db, " ".join(args).strip())

    if command == "addsaldo":
        return await _add_balance(db, bot, owner_id, args)

    if command == "stok":
        return await _stock(db, owner_id, args)

    if command == "pesanan":
        return await _orders(db, " ".join(args).strip().lower())

    if command in ("selesai", "gagal"):
        return await _set_order(db, bot, owner_id, command, args)

    if command == "notif":
        current = str(settings.get("userbot_notify", "1")) != "0"
        if args and args[0].lower() in ("on", "off"):
            new_value = "1" if args[0].lower() == "on" else "0"
            await db.set_setting("userbot_notify", new_value)
            await db.audit(int(owner_id), "userbot_notify", new_value)
            current = new_value == "1"
        return (
            f"🔔 Notifikasi pesanan: {'AKTIF' if current else 'MATI'}\n\n"
            "Ubah: .notif on atau .notif off"
        )

    if command == "admin":
        if not ADMIN_IDS:
            return "Belum ada admin terdaftar di ADMIN_IDS."
        lines = ["👥 Admin bot"]
        for admin_id in ADMIN_IDS:
            row = await db.fetchone(
                "SELECT full_name, username FROM users WHERE telegram_id = ?",
                (int(admin_id),),
            )
            name = (
                str(row["full_name"] or row["username"]) if row else "belum pernah chat"
            )
            lines.append(f"• {int(admin_id)} — {name}")
        return "\n".join(lines)

    if command == "provider":
        return await _providers(db, owner_id, args)

    if command == "deposit":
        rows = await db.fetchall(
            "SELECT id, code, telegram_id, amount, created_at FROM deposits "
            "WHERE status = 'pending' ORDER BY id DESC LIMIT 10"
        )
        if not rows:
            return "💳 Tidak ada deposit menunggu verifikasi."
        lines = [f"💳 Deposit menunggu verifikasi ({len(rows)} terbaru)"]
        for row in rows:
            lines.append(
                f"• #{int(row['id'])} {format_rupiah(row['amount'])} — "
                f"{int(row['telegram_id'])} • {row['code']}"
            )
        lines.append("\nBuka menu Admin → Deposit Masuk untuk memverifikasi.")
        return "\n".join(lines)

    if command == "pesan":
        return await _message_user(db, bot, owner_id, args)

    if command == "broadcast":
        return await _broadcast(db, bot, owner_id, " ".join(args).strip())

    if command == "banner":
        return await _banner(db, owner_id, args)

    return f"❓ Perintah tidak dikenal: .{command}\n\n{HELP_TEXT}"


async def _banner(db, owner_id: int, args: "list[str]") -> str:
    """Buat ulang banner 16:9 satu layanan (hapus cache lama)."""

    if not args or not args[0].isdigit():
        return "Format: .banner <id layanan>"
    service_id = int(args[0])
    row = await db.fetchone(
        "SELECT name FROM services WHERE id = ?", (service_id,)
    )
    if not row:
        return "Layanan tidak ditemukan."
    removed = 0
    for path in banners.BANNER_DIR.glob(f"svc_{service_id}_*.png"):
        try:
            path.unlink()
            removed += 1
        except OSError:
            logger.debug("Banner lama gagal dihapus: %s", path)
    await db.audit(
        int(owner_id), "userbot_banner", f"{service_id} removed={removed}"
    )
    return (
        f"✅ Banner layanan {service_id} akan dibuat ulang saat dibuka.\n"
        f"{row['name']}\n"
        f"File lama dihapus: {removed}"
    )


async def _providers(db, owner_id: int, args: "list[str]") -> str:
    """Daftar API SMM; ``.provider <id>`` memilih provider utama."""

    if args and args[0].isdigit():
        provider_id = int(args[0])
        row = await db.fetchone(
            "SELECT name FROM providers WHERE id = ?", (provider_id,)
        )
        if not row:
            return "Provider tidak ditemukan."
        await db.execute("UPDATE providers SET is_default = 0")
        await db.execute(
            "UPDATE providers SET is_default = 1, is_active = 1 WHERE id = ?",
            (provider_id,),
        )
        await db.audit(
            int(owner_id), "userbot_provider_default", str(provider_id)
        )
        return f"✅ Provider utama sekarang: {provider_id} — {row['name']}"

    rows = await db.fetchall(
        "SELECT id, name, is_active, is_default, balance, currency FROM providers "
        "ORDER BY is_default DESC, id"
    )
    if not rows:
        return "Belum ada API SMM terdaftar."
    lines = ["🔗 API SMM"]
    for row in rows:
        marks = []
        if int(row["is_default"] or 0):
            marks.append("utama")
        if not int(row["is_active"] or 0):
            marks.append("nonaktif")
        suffix = f" ({', '.join(marks)})" if marks else ""
        balance = row.get("balance")
        saldo = f" • saldo {balance}" if balance else ""
        lines.append(f"• {int(row['id'])} {row['name']}{suffix}{saldo}")
    lines.append("\nPilih utama: .provider <id>")
    return "\n".join(lines)


async def _message_user(db, bot, owner_id: int, args: "list[str]") -> str:
    """Kirim satu pesan dari bot ke pengguna."""

    if len(args) < 2:
        return "Format: .pesan <@user|id> <teks>"
    user = await _resolve_user(db, args[0])
    if not user:
        return "Pengguna tidak ditemukan."
    if bot is None:
        return "Bot utama tidak tersedia."
    text = " ".join(args[1:]).strip()
    sent = await notify.notify_user(
        bot,
        int(user["telegram_id"]),
        "📩 <b>Pesan dari Admin</b>\n\n" + html.escape(text[:3500]),
    )
    await db.audit(
        int(owner_id),
        "userbot_message",
        f"to={int(user['telegram_id'])} sent={int(bool(sent))}",
    )
    return (
        f"{'✅ Pesan terkirim' if sent else '❌ Pesan gagal dikirim'}\n"
        f"Penerima: {int(user['telegram_id'])}"
    )


async def _broadcast(db, bot, owner_id: int, text: str) -> str:
    """Kirim pesan ke semua pengguna yang tidak diblokir."""

    if not text:
        return "Format: .broadcast <teks>"
    if bot is None:
        return "Bot utama tidak tersedia."
    rows = await db.fetchall(
        "SELECT telegram_id FROM users WHERE is_blocked = 0"
    )
    body = "📢 <b>Pengumuman</b>\n\n" + html.escape(text[:3000])
    sent = 0
    failed = 0
    for row in rows:
        ok = await notify.notify_user(bot, int(row["telegram_id"]), body)
        if ok:
            sent += 1
        else:
            failed += 1
        await asyncio.sleep(0.05)
    await db.audit(
        int(owner_id),
        "userbot_broadcast",
        f"sent={sent} failed={failed} total={len(rows)}",
    )
    return (
        "📢 Broadcast selesai\n\n"
        f"Terkirim: {sent}\n"
        f"Gagal: {failed}"
    )


async def _services(db, settings, keyword: str) -> str:
    params: "list[Any]" = []
    where = "1 = 1"
    if keyword:
        where = "s.name LIKE ?"
        params.append(f"%{keyword}%")
    rows = await db.fetchall(
        "SELECT s.*, c.markup_percent AS category_markup_percent, "
        "c.markup_fixed AS category_markup_fixed, c.name AS category_name "
        "FROM services s JOIN categories c ON c.id = s.category_id "
        f"WHERE {where} ORDER BY s.is_active DESC, s.name LIMIT 15",
        tuple(params),
    )
    if not rows:
        return "Layanan tidak ditemukan. Coba kata lain."
    lines = ["📦 Daftar layanan (15 maks)"]
    if keyword:
        lines[0] += f" — cari: {keyword}"
    for row in rows:
        price = pricing.service_unit_price(row, settings)
        state = "✅" if int(row.get("is_active") or 0) else "⛔"
        lines.append(
            f"{state} {int(row['id'])} • {str(row.get('name') or '')[:48]}\n"
            f"    {format_rupiah(price)} / 1K • {row.get('category_name') or '-'}"
        )
    lines.append("\nUbah: .harga <id> <nominal> • .aktif / .nonaktif <id>")
    return "\n".join(lines)


async def _set_price(db, owner_id: int, args: "list[str]") -> str:
    if len(args) < 2 or not args[0].isdigit():
        return "Format: .harga <id> <nominal>   ( - = reset markup )"
    service_id = int(args[0])
    row = await db.fetchone("SELECT * FROM services WHERE id = ?", (service_id,))
    if not row:
        return "Layanan tidak ditemukan."
    if args[1] == "-":
        await db.execute(
            "UPDATE services SET manual_price = NULL, updated_at = ? WHERE id = ?",
            (utc_iso(), service_id),
        )
        detail = "manual"
    else:
        amount = wallet.parse_amount(args[1])
        if amount is None or amount <= 0:
            return "Nominal harga tidak valid. Contoh: .harga 12 15000"
        await db.execute(
            "UPDATE services SET manual_price = ?, updated_at = ? WHERE id = ?",
            (str(amount), utc_iso(), service_id),
        )
        detail = str(amount)
    await db.audit(int(owner_id), "userbot_service_price", f"{service_id} {detail}")
    return f"✅ Harga layanan {service_id} diperbarui: {detail}"


async def _toggle_service(
    db, owner_id: int, args: "list[str]", active: bool
) -> str:
    if not args or not args[0].isdigit():
        return "Format: .aktif <id> atau .nonaktif <id>"
    service_id = int(args[0])
    row = await db.fetchone("SELECT name FROM services WHERE id = ?", (service_id,))
    if not row:
        return "Layanan tidak ditemukan."
    await db.execute(
        "UPDATE services SET is_active = ?, updated_at = ? WHERE id = ?",
        (1 if active else 0, utc_iso(), service_id),
    )
    await db.audit(
        int(owner_id), "userbot_service_toggle", f"{service_id} -> {int(active)}"
    )
    state = "aktif" if active else "nonaktif"
    return f"✅ Layanan {service_id} sekarang {state}.\n{row['name']}"


async def _resolve_user(db, raw: str) -> "dict[str, Any] | None":
    text = str(raw or "").strip()
    if text.startswith("@"):
        text = text[1:]
    if not text:
        return None
    if text.isdigit():
        return await db.fetchone(
            "SELECT * FROM users WHERE telegram_id = ?", (int(text),)
        )
    return await db.fetchone(
        "SELECT * FROM users WHERE lower(username) IN (?, ?)",
        (text.lower(), f"@{text.lower()}"),
    )


async def _balance(db, target: str) -> str:
    if not target:
        total = await db.scalar(
            "SELECT COALESCE(SUM(balance), 0) FROM users", default=0
        )
        count = await db.scalar(
            "SELECT COUNT(*) FROM users WHERE balance > 0", default=0
        )
        return (
            "💰 Saldo beredar total\n\n"
            f"Nominal: {format_rupiah(total)}\n"
            f"Pengguna bersaldo: {int(count)}\n\n"
            "Cek satu pengguna: .saldo @username atau .saldo <id>"
        )
    user = await _resolve_user(db, target)
    if not user:
        return "Pengguna tidak ditemukan."
    username = str(user.get("username") or "").strip()
    tag = f"@{username.lstrip('@')}" if username else "tanpa username"
    return (
        f"💰 Saldo pengguna\n\n"
        f"Nama: {user.get('full_name') or 'Tanpa nama'}\n"
        f"Akun: {tag}\n"
        f"ID: {int(user['telegram_id'])}\n"
        f"Saldo: {format_rupiah(user.get('balance') or 0)}"
    )


async def _add_balance(db, bot, owner_id: int, args: "list[str]") -> str:
    if len(args) < 2:
        return "Format: .addsaldo <@user|id> <nominal> [alasan]"
    user = await _resolve_user(db, args[0])
    if not user:
        return "Pengguna tidak ditemukan."
    amount = wallet.parse_amount(args[1])
    if amount is None or amount <= 0:
        return "Nominal tidak valid. Contoh: .addsaldo @budi 50000"
    note = " ".join(args[2:]).strip() or DEFAULT_NOTE
    try:
        new_balance = await wallet.add(
            db,
            int(user["telegram_id"]),
            amount,
            note[:200],
            admin_id=int(owner_id),
            kind="adjust",
        )
    except ValueError as exc:
        return f"❌ Gagal menambah saldo: {exc}"
    await db.audit(
        int(owner_id),
        "userbot_addsaldo",
        f"to={int(user['telegram_id'])} amount={amount} note={note[:120]}",
    )
    sent = False
    if bot is not None:
        sent = await notify.notify_user(
            bot,
            int(user["telegram_id"]),
            "💰 <b>Saldo kamu bertambah</b>\n\n"
            f"Nominal: <b>{format_rupiah(amount)}</b>\n"
            f"Keterangan: {note}\n"
            f"Saldo sekarang: <b>{format_rupiah(new_balance)}</b>",
        )
    return (
        f"✅ Saldo ditambahkan\n\n"
        f"Pengguna: {int(user['telegram_id'])}\n"
        f"Nominal: {format_rupiah(amount)}\n"
        f"Saldo baru: {format_rupiah(new_balance)}\n"
        f"Notifikasi: {'terkirim' if sent else 'gagal / tanpa bot'}"
    )


async def _stock(db, owner_id: int, args: "list[str]") -> str:
    if len(args) >= 2 and args[0].isdigit():
        variant_id = int(args[0])
        try:
            value = int(args[1])
        except ValueError:
            return "Jumlah stok harus angka. -1 = tanpa batas."
        row = await db.fetchone(
            "SELECT name FROM skp_variants WHERE id = ?", (variant_id,)
        )
        if not row:
            return "Varian tidak ditemukan."
        await db.execute(
            "UPDATE skp_variants SET stock = ?, updated_at = ? WHERE id = ?",
            (value, utc_iso(), variant_id),
        )
        await db.audit(int(owner_id), "userbot_stock", f"{variant_id} -> {value}")
        return f"✅ Stok varian {variant_id} diubah menjadi {value}.\n{row['name']}"

    if len(args) == 1 and args[0].isdigit():
        row = await db.fetchone(
            "SELECT v.*, p.name AS product_name FROM skp_variants v "
            "JOIN skp_products p ON p.id = v.product_id WHERE v.id = ?",
            (int(args[0]),),
        )
        if not row:
            return "Varian tidak ditemukan."
        stock = "tanpa batas" if int(row.get("stock") or 0) < 0 else str(int(row["stock"]))
        return (
            f"📦 Varian {int(row['id'])}\n\n"
            f"Produk: {row.get('product_name') or '-'}\n"
            f"Nama: {row.get('name') or '-'}\n"
            f"Stok: {stock}\n"
            f"Harga: {format_rupiah(row.get('price') or 0)}\n"
            f"Status: {row.get('status') or '-'}"
        )

    keyword = " ".join(args).strip()
    params: "list[Any]" = []
    where = "1 = 1"
    if keyword:
        where = "v.name LIKE ?"
        params.append(f"%{keyword}%")
    rows = await db.fetchall(
        "SELECT v.id, v.name, v.stock, v.price, p.name AS product_name "
        "FROM skp_variants v JOIN skp_products p ON p.id = v.product_id "
        f"WHERE {where} ORDER BY v.stock ASC, v.name LIMIT 15",
        tuple(params),
    )
    if not rows:
        return "Stok tidak ditemukan. Coba kata lain."
    lines = ["📦 Stok katalog SekaliPay (15 maks)"]
    for row in rows:
        stock = "∞" if int(row.get("stock") or 0) < 0 else str(int(row["stock"]))
        lines.append(
            f"{int(row['id'])} • {str(row.get('name') or '')[:44]}\n"
            f"    stok {stock} • {format_rupiah(row.get('price') or 0)}"
        )
    lines.append("\nUbah: .stok <id> <jumlah>")
    return "\n".join(lines)


async def _orders(db, keyword: str) -> str:
    where = ORDER_FILTERS.get(keyword)
    if where is None:
        return (
            "Filter tidak dikenal. Pakai: .pesanan, .pesanan proses, "
            ".pesanan selesai, .pesanan gagal, .pesanan batal"
        )
    rows = await db.fetchall(
        "SELECT id, invoice, service_name, target, quantity, total_price, "
        "order_status, created_at FROM orders "
        f"WHERE {where} ORDER BY id DESC LIMIT 15"
    )
    if not rows:
        return "Tidak ada pesanan untuk filter ini."
    title = f"🧾 Pesanan terbaru{f' — {keyword}' if keyword else ''}"
    lines = [title]
    for row in rows:
        lines.append(
            f"#{int(row['id'])} • {order_service.order_label(row.get('order_status'))}\n"
            f"    {str(row.get('invoice') or '-')}\n"
            f"    {str(row.get('service_name') or '-')[:40]}\n"
            f"    {int(row.get('quantity') or 0)} • "
            f"{format_rupiah(row.get('total_price') or 0)}\n"
            f"    target: {str(row.get('target') or '-')[:32]}"
        )
    lines.append(
        "\nUbah: .selesai <id> atau .gagal <id> [alasan]"
    )
    return "\n".join(lines)


async def _set_order(
    db, bot, owner_id: int, command: str, args: "list[str]"
) -> str:
    if not args or not args[0].isdigit():
        return f"Format: .{command} <id>"
    if bot is None:
        return "Bot utama tidak tersedia; status tidak diubah."
    order_id = int(args[0])
    order = await db.fetchone(
        "SELECT * FROM orders WHERE id = ?", (order_id,)
    )
    if not order:
        return "Pesanan tidak ditemukan."
    status = "completed" if command == "selesai" else "failed"
    if str(order.get("order_status")) == status:
        return f"Pesanan #{order_id} sudah berstatus {order_service.order_label(status)}."
    note = " ".join(args[1:]).strip()
    ok, message = await order_service.set_order_status(
        bot, db, order_id, status, int(owner_id)
    )
    if not ok:
        return f"❌ {message}"
    if note:
        await db.execute(
            "UPDATE orders SET admin_note = ? WHERE id = ?",
            (note[:400], order_id),
        )
    return (
        f"✅ Pesanan #{order_id} ({order.get('invoice')}) "
        f"ditetapkan {order_service.order_label(status)}.\n{message}"
    )


__all__ = ["HELP_TEXT", "dispatch", "register"]
