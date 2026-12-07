"""Panel admin: PENGATURAN CHANNEL TELEGRAM & KELOLA CHAT BOT."""

from __future__ import annotations

import logging

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from database import Database
from keyboards import channel_kb
from services import channel, chatlog
from utils import helpers
from utils.helpers import esc, fmt_dt

logger = logging.getLogger(__name__)

TOGGLE_KEYS = {
    "rcpt": ("channel_receipts_enabled", "Kirim struk ke channel"),
    "orders": ("channel_orders_enabled", "Notifikasi pesanan"),
    "pay": ("channel_payments_enabled", "Notifikasi pembayaran"),
}

MAX_CAPTION_LEN = 900


def get_db(context: ContextTypes.DEFAULT_TYPE) -> Database:
    return context.application.bot_data["db"]


async def _reply(update: Update, text: str, kb=None) -> None:
    await update.effective_message.reply_text(
        text,
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def _show(update: Update, text: str, kb=None) -> None:
    """Tampilkan layar dari callback maupun dari pesan teks admin."""

    if update.callback_query is not None:
        await helpers.render(update.callback_query, text, kb)
    else:
        await _reply(update, text, kb)


# ---------------------------------------------------------- pengaturan channel
def _flag(value: object) -> str:
    return "✅ Aktif" if str(value or "").strip() == "1" else "⛔ Nonaktif"


async def _show_channel(
    update: Update, context: ContextTypes.DEFAULT_TYPE, note: str = ""
) -> None:
    db = get_db(context)
    settings = await db.get_settings()
    ref = channel.channel_ref(settings)
    receipts = channel.group_enabled(settings, "receipts")
    orders = channel.group_enabled(settings, "orders")
    payments = channel.group_enabled(settings, "payments")
    stats = await db.fetchone(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN channel_status = 'sent' THEN 1 ELSE 0 END) AS sent, "
        "SUM(CASE WHEN channel_status IN ('pending', 'failed') THEN 1 ELSE 0 END) "
        "AS waiting FROM receipts"
    )
    data = dict(stats or {})
    lines = ["📢 <b>PENGATURAN CHANNEL TELEGRAM</b>", ""]
    if note:
        lines.extend([note, ""])
    if ref:
        lines.extend(
            [
                f"Channel aktif: <code>{esc(ref)}</code>",
                f"🟢 Kirim struk: <b>{_flag(settings.get('channel_receipts_enabled'))}</b>",
                f"🟢 Notifikasi pesanan: <b>{_flag(settings.get('channel_orders_enabled'))}</b>",
                f"🟢 Notifikasi pembayaran: <b>{_flag(settings.get('channel_payments_enabled'))}</b>",
                "",
                "📤 Struk terkirim ke channel: "
                f"<b>{int(data.get('sent') or 0)}</b> dari {int(data.get('total') or 0)}",
                f"⏳ Menunggu/gagal: <b>{int(data.get('waiting') or 0)}</b>",
            ]
        )
    else:
        lines.extend(
            [
                "Channel: <b>Belum diatur</b>",
                "",
                "Tambahkan channel agar struk pembelian dan notifikasi toko "
                "dikirim otomatis. Bot harus menjadi <b>admin channel</b> dengan "
                "izin <i>Post Messages</i>.",
            ]
        )

    template = channel.caption_template(settings)
    lines.extend(
        [
            "",
            "✏️ <b>Format caption channel</b> (placeholder: "
            "<code>{receipt_no}</code>, <code>{invoice}</code>, "
            "<code>{buyer}</code>, <code>{service}</code>, "
            "<code>{total}</code>, <code>{date}</code>):",
            f"<pre>{esc(helpers.clip(template, 500))}</pre>",
            "",
            "Perubahan channel langsung berlaku untuk transaksi berikutnya.",
        ]
    )
    await _show(
        update,
        "\n".join(lines),
        channel_kb.channel_menu(bool(ref), receipts, orders, payments),
    )


async def _set_channel(
    update: Update, context: ContextTypes.DEFAULT_TYPE, ref: str
) -> None:
    db = get_db(context)
    uid = int(update.effective_user.id)
    await db.set_setting("channel_id", ref)
    await db.audit(uid, "channel_set", ref)
    note = (
        "✅ Channel disimpan.\n\n"
        "Sekarang periksa izin bot dengan tombol <b>🧪 Tes Koneksi</b>."
    )
    try:
        info = await channel.check_rights(context.bot, ref)
    except channel.ChannelError as exc:
        note = (
            "⚠️ Channel disimpan, tetapi belum bisa dipakai:\n"
            f"{esc(str(exc))}"
        )
    else:
        icon = "✅" if info["ok"] else "⚠️"
        note = (
            "✅ Channel disimpan.\n\n"
            f"{icon} {esc(info['detail'])}\n"
            f"Channel: <b>{esc(info['title'])}</b>"
        )
    await _show_channel(update, context, note=note)


async def _route_channel(
    update: Update, context: ContextTypes.DEFAULT_TYPE, args: "list[str]"
) -> None:
    db = get_db(context)
    uid = int(update.effective_user.id)
    if not args:
        await _show_channel(update, context)
        return

    action = args[0]

    if action == "set":
        context.user_data["admin_input"] = {"kind": "channel_set"}
        context.user_data["state"] = "admin_input"
        await _show(
            update,
            "📢 <b>Channel Telegram</b>\n\n"
            "Kirim username channel (<code>@namachannel</code>) atau ID channel "
            "(<code>-100…</code>).\n\n"
            "Tambahkan bot sebagai <b>admin channel</b> dan aktifkan izin "
            "<i>Post Messages</i> sebelum menyimpan.",
            channel_kb.input_cancel("adm:ch"),
        )
        return

    if action == "del":
        if not channel.channel_ref(await db.get_settings()):
            await _show_channel(update, context, note="Channel belum diatur.")
            return
        await _show(
            update,
            "🗑️ <b>Hapus Channel</b>\n\n"
            "Struk dan notifikasi tidak akan dikirim ke channel sampai channel "
            "baru diatur. Data struk yang sudah tersimpan tidak dihapus.\n\n"
            "Lanjutkan?",
            channel_kb.channel_delete_confirm(),
        )
        return

    if action == "del_yes":
        await db.set_setting("channel_id", "")
        await db.audit(uid, "channel_removed", "channel_id dikosongkan")
        await _show_channel(update, context, note="✅ Channel dihapus dari konfigurasi.")
        return

    if action == "t" and len(args) >= 2 and args[1] in TOGGLE_KEYS:
        key, label = TOGGLE_KEYS[args[1]]
        settings = await db.get_settings()
        current = str(settings.get(key) or "0").strip()
        new_value = "0" if current == "1" else "1"
        await db.set_setting(key, new_value)
        await db.audit(uid, f"channel_toggle_{args[1]}", new_value)
        state = "diaktifkan ✅" if new_value == "1" else "dinonaktifkan ⛔"
        await _show_channel(update, context, note=f"{label} {state}.")
        return

    if action == "cap":
        context.user_data["admin_input"] = {"kind": "channel_caption"}
        context.user_data["state"] = "admin_input"
        await _show(
            update,
            "✏️ <b>Format Caption Channel</b>\n\n"
            "Kirim teks caption dengan placeholder:\n"
            "<code>{receipt_no}</code> <code>{invoice}</code> "
            "<code>{buyer}</code> <code>{service}</code> "
            "<code>{total}</code> <code>{date}</code>\n\n"
            "HTML dasar seperti <code>&lt;b&gt;</code> dan "
            "<code>&lt;code&gt;</code> didukung. Maksimal 900 karakter.\n"
            "Kirim <b>-</b> untuk kembali ke format bawaan.",
            channel_kb.input_cancel("adm:ch"),
        )
        return

    if action in ("test", "perm"):
        ok, text = await channel.test_connection(context.bot, db)
        if action == "perm":
            ok, text = await channel.permission_text(context.bot, db)
        await _show(
            update,
            text,
            channel_kb.input_cancel("adm:ch", "⬅️ Kembali"),
        )
        return

    await _show_channel(update, context)


# -------------------------------------------------------------- kelola chat
async def _show_chats(
    update: Update, context: ContextTypes.DEFAULT_TYPE, note: str = ""
) -> None:
    db = get_db(context)
    stats = await chatlog.stats(db)
    lines = [
        "🧹 <b>KELOLA CHAT BOT</b>",
        "",
        f"📨 Total riwayat tersimpan: <b>{stats['total']}</b>",
        f"👥 Pengguna unik: <b>{stats['users']}</b>",
        f"⬇️ Pesan masuk: {stats['incoming']} • ⬆️ Pesan keluar: {stats['outgoing']}",
        f"🕒 Terlama: {fmt_dt(stats['oldest'])}",
        f"🕒 Terbaru: {fmt_dt(stats['newest'])}",
        "",
        "Yang dibersihkan hanya <b>riwayat percakapan</b> di database bot. "
        "Pesanan, pembayaran, bukti transfer, dan struk <b>tidak dihapus</b>.",
        "",
        "Telegram tidak mengizinkan bot menghapus seluruh riwayat chat pribadi "
        "pengguna, jadi pembersihan ini berlaku untuk data yang disimpan bot.",
    ]
    if note:
        lines.insert(2, note)
    await _show(update, "\n".join(lines), channel_kb.chat_menu(stats["total"]))


async def _route_chats(
    update: Update, context: ContextTypes.DEFAULT_TYPE, args: "list[str]"
) -> None:
    db = get_db(context)
    uid = int(update.effective_user.id)
    if not args:
        await _show_chats(update, context)
        return

    action = args[0]

    if action == "user":
        context.user_data["admin_input"] = {"kind": "chat_user"}
        context.user_data["state"] = "admin_input"
        await _show(
            update,
            "🗑️ <b>Hapus Chat Pengguna</b>\n\n"
            "Kirim <b>Telegram ID</b> (angka) atau <b>@username</b> pengguna yang "
            "riwayat chat-nya mau dihapus.\n\n"
            "Bot akan menghapus pesan bot sendiri di Telegram secara massal "
            "untuk pengguna itu (batas 48 jam / hak akses tetap berlaku dan "
            "dilaporkan). Data pesanan dan pembayaran pengguna tersebut tidak "
            "ikut terhapus.",
            channel_kb.input_cancel("adm:chat"),
        )
        return

    if action == "user_yes" and len(args) >= 2 and args[1].lstrip("-").isdigit():
        user_id = int(args[1])
        count = await chatlog.count_for_user(db, user_id)
        report = await chatlog.delete_bot_messages_for_user(
            context.bot, db, user_id
        )
        removed = await chatlog.delete_for_user(db, user_id)
        await db.audit(
            uid,
            "chat_deleted_user",
            f"{user_id}: {removed} pesan; telegram {report['deleted']}/"
            f"{report['attempted']} gagal {report['failed']}",
        )
        lines = [
            "✅ <b>Laporan Penghapusan</b>",
            f"Pengguna: <code>{user_id}</code>",
            f"Pesan dihapus dari database: <b>{removed}</b> dari {count}",
            f"Pesan bot dicoba hapus di Telegram: <b>{report['attempted']}</b> "
            f"(berhasil {report['deleted']}, gagal {report['failed']})",
        ]
        if report["skipped"]:
            lines.append(
                f"⚠️ {report['skipped']} pesan tidak dicoba karena batas "
                f"{chatlog.MAX_DELETE_MESSAGES} per proses."
            )
        for reason, total in sorted(
            report["errors"].items(), key=lambda item: item[1], reverse=True
        ):
            lines.append(f"• {esc(reason)}: <b>{total}</b>")
        lines.extend(
            [
                "Sisanya tidak bisa dihapus karena batas 48 jam / hak akses "
                "Telegram atau karena dikirim sebelum pencatatan pesan aktif.",
                "Data transaksi tetap utuh.",
            ]
        )
        await _show_chats(update, context, note="\n".join(lines))
        return

    if action == "clean":
        await _show(
            update,
            "🧹 <b>Bersihkan Riwayat Chat</b>\n\n"
            "Pilih rentang waktu. Pesan yang lebih lama dari batas tersebut akan "
            "dihapus, pesan terbaru tetap disimpan.",
            channel_kb.chat_clean_days(),
        )
        return

    if action == "clean_yes" and len(args) >= 2 and args[1].isdigit():
        days = max(1, int(args[1]))
        count = await chatlog.count_older_than(db, days)
        await _show(
            update,
            "🧹 <b>Konfirmasi Pembersihan</b>\n\n"
            f"Pesan lebih dari <b>{days} hari</b>: <b>{count}</b>\n\n"
            "Bot juga akan mencoba menghapus pesan bot sendiri di Telegram "
            "untuk pengguna terdampak (batas 48 jam / hak akses tetap berlaku "
            "dan dilaporkan). Data transaksi tidak ikut dihapus.",
            channel_kb.chat_clean_confirm(days),
        )
        return

    if action == "clean_do" and len(args) >= 2 and args[1].isdigit():
        days = max(1, int(args[1]))
        cutoff = chatlog.cutoff_iso(days)
        report = await chatlog.delete_bot_messages_older_than(
            context.bot, db, days, before=cutoff
        )
        removed = await chatlog.delete_older_than(db, days, before=cutoff)
        await db.audit(
            uid,
            "chat_cleaned",
            f"{days} hari: {removed} pesan; telegram {report['deleted']}/"
            f"{report['attempted']} gagal {report['failed']}",
        )
        lines = [
            "✅ <b>Laporan Pembersihan</b>",
            f"Rentang: lebih dari <b>{days} hari</b>",
            f"Pesan dihapus dari database: <b>{removed}</b>",
            f"Pesan bot dicoba hapus di Telegram: <b>{report['attempted']}</b> "
            f"(berhasil {report['deleted']}, gagal {report['failed']})",
        ]
        if report["skipped"]:
            lines.append(
                f"⚠️ {report['skipped']} pesan tidak dicoba karena batas "
                f"{chatlog.MAX_DELETE_MESSAGES} per proses."
            )
        for reason, total in sorted(
            report["errors"].items(), key=lambda item: item[1], reverse=True
        ):
            lines.append(f"• {esc(reason)}: <b>{total}</b>")
        lines.extend(
            [
                "Sisanya tidak bisa dihapus karena batas 48 jam / hak akses "
                "Telegram atau karena dikirim sebelum pencatatan pesan aktif.",
                "Data transaksi tetap utuh.",
            ]
        )
        await _show_chats(update, context, note="\n".join(lines))
        return

    if action == "all":
        total = int(
            await db.scalar("SELECT COUNT(*) FROM chat_logs", default=0)
        )
        await _show(
            update,
            "🗑️ <b>Hapus Semua Riwayat Chat</b>\n\n"
            f"Ada <b>{total}</b> pesan tersimpan.\n\n"
            "Sebelum menghapus, bot membuat <b>backup database</b> ke folder "
            "<code>backups/</code>, lalu mencoba menghapus pesan bot sendiri di "
            "Telegram untuk semua pengguna (batas 48 jam / hak akses tetap "
            "berlaku dan akan dilaporkan). Pesanan, pembayaran, bukti transfer, "
            "dan struk tidak dihapus.\n\n"
            "Lanjutkan?",
            channel_kb.chat_all_confirm(),
        )
        return

    if action == "all_yes":
        try:
            path = await db.backup()
            backup_note = f"Backup: <code>{esc(path.name)}</code>"
        except Exception as exc:  # noqa: BLE001
            logger.exception("Backup sebelum hapus chat gagal.")
            await _show_chats(
                update,
                context,
                note=(
                    "❌ Penghapusan dibatalkan karena backup gagal dibuat:\n"
                    f"{esc(str(exc))}"
                ),
            )
            return
        report = await chatlog.delete_bot_messages(context.bot, db)
        removed = await chatlog.delete_all(db)
        await db.audit(
            uid,
            "chat_deleted_all",
            f"{removed} pesan; telegram {report['deleted']}/{report['attempted']} "
            f"gagal {report['failed']}; {path.name}",
        )
        lines = [
            "✅ <b>Laporan Penghapusan</b>",
            f"Pesan dihapus dari database: <b>{removed}</b>",
            f"Pesan bot dicoba hapus di Telegram: <b>{report['attempted']}</b> "
            f"(berhasil {report['deleted']}, gagal {report['failed']})",
        ]
        if report["skipped"]:
            lines.append(
                f"⚠️ {report['skipped']} pesan tidak dicoba karena batas "
                f"{chatlog.MAX_DELETE_MESSAGES} per proses."
            )
        if report["failed_users"]:
            shown = ", ".join(str(x) for x in report["failed_users"][:5])
            more = len(report["failed_users"]) - 5
            lines.append(
                "Pengguna terdampak: "
                f"<code>{shown}</code>" + (f" (+{more} lain)" if more > 0 else "")
            )
        for reason, count in sorted(
            report["errors"].items(), key=lambda item: item[1], reverse=True
        ):
            lines.append(f"• {esc(reason)}: <b>{count}</b>")
        lines.extend([backup_note, "Data transaksi tetap utuh."])
        await _show_chats(update, context, note="\n".join(lines))
        return

    await _show_chats(update, context)


async def route(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    section: str,
    args: "list[str]",
) -> None:
    if section == "ch":
        await _route_channel(update, context, args)
    else:
        await _route_chats(update, context, args)


# ------------------------------------------------------------ input admin
async def handle_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> bool:
    pending = context.user_data.get("admin_input") or {}
    kind = str(pending.get("kind") or "")
    if kind not in ("channel_set", "channel_caption", "chat_user"):
        return False
    db = get_db(context)
    uid = int(update.effective_user.id)
    text = (update.effective_message.text or "").strip()

    if kind == "channel_set":
        ref = channel.parse_ref(text)
        if ref is None:
            await _reply(
                update,
                "❌ Format channel tidak valid.\n\n"
                "Kirim <code>@namachannel</code>, <code>t.me/namachannel</code>, "
                "atau ID <code>-100…</code>.",
                channel_kb.input_cancel("adm:ch"),
            )
            return True
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await _set_channel(update, context, ref)
        return True

    if kind == "channel_caption":
        if text in ("-", "reset", "hapus"):
            await db.set_setting("channel_caption", "")
            await db.audit(uid, "channel_caption_reset")
            context.user_data.pop("admin_input", None)
            context.user_data.pop("state", None)
            await _show_channel(
                update, context, note="✅ Caption kembali ke format bawaan."
            )
            return True
        if len(text) < 10 or len(text) > MAX_CAPTION_LEN:
            await _reply(
                update,
                f"❌ Caption harus 10 - {MAX_CAPTION_LEN} karakter.",
                channel_kb.input_cancel("adm:ch"),
            )
            return True
        await db.set_setting("channel_caption", text)
        await db.audit(uid, "channel_caption_set", "diperbarui")
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await _show_channel(update, context, note="✅ Format caption disimpan.")
        return True

    # chat_user
    telegram_id: "int | None" = None
    if text.startswith("@") or text.isalnum():
        row = await db.fetchone(
            "SELECT telegram_id FROM users WHERE username = ?",
            (text.lstrip("@")[:64],),
        )
        if row:
            telegram_id = int(row["telegram_id"])
    digits = text.replace(" ", "").lstrip("+")
    if telegram_id is None and digits.lstrip("-").isdigit():
        telegram_id = int(digits)
    if telegram_id is None:
        await _reply(
            update,
            "❌ Pengguna tidak ditemukan. Kirim Telegram ID (angka) atau "
            "@username yang pernah memakai bot.",
            channel_kb.input_cancel("adm:chat"),
        )
        return True
    count = await chatlog.count_for_user(db, telegram_id)
    context.user_data.pop("admin_input", None)
    context.user_data.pop("state", None)
    if count == 0:
        await _show_chats(
            update,
            context,
            note=(
                "ℹ️ Tidak ada riwayat chat tersimpan untuk "
                f"<code>{telegram_id}</code>."
            ),
        )
        return True
    await _show(
        update,
        "🗑️ <b>Konfirmasi Hapus Chat Pengguna</b>\n\n"
        f"Pengguna: <code>{telegram_id}</code>\n"
        f"Pesan yang akan dihapus: <b>{count}</b>\n\n"
        "Pesanan dan bukti pembayaran pengguna ini tidak ikut dihapus.",
        channel_kb.chat_user_confirm(telegram_id),
    )
    return True
