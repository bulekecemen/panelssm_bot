"""Panel admin untuk layanan Nokos (nomor virtual)."""

from __future__ import annotations

import logging
import math

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from database import Database
from keyboards import admin_kb
from services import history as history_service
from services import nokos as nokos_service
from services.nokos_api import mask_key
from utils import helpers, validators
from utils.helpers import esc, fmt_dt, format_rupiah

logger = logging.getLogger(__name__)

PER_PAGE = 6

NOKOS_KINDS = {
    "nokos_api_key",
    "nokos_kurs",
    "nokos_markup",
    "nks_reject_reason",
    "nks_resend_reason",
    "nks_cancel_reason",
    "nks_provider_fill",
}


def get_db(context: ContextTypes.DEFAULT_TYPE) -> Database:
    return context.application.bot_data["db"]


async def _reply(update: Update, text: str, kb=None) -> None:
    await update.effective_message.reply_text(
        text,
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


# ---------------------------------------------------------------- ringkasan
async def _show_overview(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    page: int = 0,
    note: str = "",
) -> None:
    db = get_db(context)
    settings = await db.get_settings()
    stats = await nokos_service.stats(db)

    pages = max(1, math.ceil(stats["total"] / PER_PAGE)) if stats["total"] else 1
    page = max(0, min(int(page), pages - 1))
    rows = await db.fetchall(
        "SELECT * FROM nokos_orders ORDER BY created_at DESC LIMIT ? OFFSET ?",
        (PER_PAGE, page * PER_PAGE),
    )

    enabled = nokos_service.is_enabled(settings)
    configured = nokos_service.is_configured(settings)
    lines = ["📱 <b>Pesanan Nokos</b>", ""]
    if note:
        lines.insert(0, note + "\n")
    lines.extend(
        [
            f"Status layanan: <b>{'Aktif ✅' if enabled else 'Nonaktif ⛔'}</b>"
            + ("" if configured else " • API key belum diatur ⚠️"),
            f"Total pesanan: <b>{stats['total']}</b>",
            f"Menunggu verifikasi: <b>{stats['pending_verify']}</b>",
            f"Nomor aktif: <b>{stats['active']}</b>",
            f"Pendapatan terverifikasi: <b>{format_rupiah(stats['revenue'])}</b>",
            "",
            "Pilih invoice di bawah untuk melihat detail, verifikasi pembayaran, "
            "atau membeli ulang nomor.",
        ]
    )
    data = [
        {
            "id": row["id"],
            "invoice": row["invoice"],
            "headline": (
                f"{format_rupiah(row['total_price'])} • "
                f"{nokos_service.order_label(row['order_status'])[:18]}"
            ),
        }
        for row in rows
    ]
    kb = admin_kb.nokos_menu(data, page, pages)
    if update.callback_query:
        await helpers.render(update.callback_query, "\n".join(lines), kb)
    else:
        await _reply(update, "\n".join(lines), kb)


# -------------------------------------------------------------------- detail
async def _show_order(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    order_id: int,
    note: str = "",
    query: bool = True,
) -> None:
    db = get_db(context)
    order = await db.fetchone(
        "SELECT o.*, u.full_name AS user_name, u.username AS user_username "
        "FROM nokos_orders o LEFT JOIN users u ON u.id = o.user_id WHERE o.id = ?",
        (order_id,),
    )
    if not order:
        if query and update.callback_query:
            await helpers.render(
                update.callback_query, "Pesanan nokos tidak ditemukan.", admin_kb.back_admin()
            )
        else:
            await _reply(update, "Pesanan nokos tidak ditemukan.", admin_kb.back_admin())
        return

    lines = [
        "📱 <b>Detail Pesanan Nokos</b>",
        "",
        f"Invoice: <code>{esc(order['invoice'])}</code>",
        f"Pelanggan: {esc(order.get('user_name') or '-')} "
        f"(@{esc(order.get('user_username') or '-')}) — <code>{order['user_telegram_id']}</code>",
        f"Layanan: {esc(order['product_text'])} — {esc(order['country_text'])}",
        f"Operator: {esc(order['operator'])}",
        f"Harga Provider: <b>${esc(order['provider_price'])}</b>",
        f"Modal: {format_rupiah(order['provider_cost'])}",
        f"Total Bayar: <b>{format_rupiah(order['total_price'])}</b>",
        "",
        f"Status Pembayaran: <b>{nokos_service.payment_label(order['payment_status'])}</b>",
        f"Status Pesanan: <b>{nokos_service.order_label(order['order_status'])}</b>",
        f"Dibuat: {fmt_dt(order['created_at'])}",
    ]
    if order.get("payment_deadline"):
        lines.append(f"Batas Bayar: {fmt_dt(order['payment_deadline'])}")
    if order.get("paid_at"):
        lines.append(f"Dibayar: {fmt_dt(order['paid_at'])}")
    if order.get("phone"):
        lines.append(f"Nomor: <code>{esc(order['phone'])}</code>")
    if order.get("expires_at"):
        lines.append(f"Aktif Sampai: {fmt_dt(order['expires_at'])}")
    if order.get("provider_order_id"):
        lines.append(f"ID Provider: <code>{esc(order['provider_order_id'])}</code>")
    if order.get("sms_code"):
        lines.append(f"Kode SMS: <b>{esc(order['sms_code'])}</b>")
    if order.get("sms_text"):
        lines.append(f"Pesan SMS: {helpers.clip_html(order['sms_text'], 300)}")
    if order.get("provider_message"):
        lines.append(f"Pesan Provider: {helpers.clip_html(order['provider_message'], 200)}")
    if order.get("admin_note"):
        lines.append(f"Catatan Admin: {helpers.clip_html(order['admin_note'], 200)}")
    if order.get("method_label"):
        lines.append(f"Metode: {esc(order['method_label'])}")

    proofs = await history_service.proofs(db, "nokos", order_id)
    if proofs:
        lines.append(f"💳 Riwayat bukti: <b>{len(proofs)}</b> pengiriman")
        for row in proofs:
            lines.append(
                f"  • ke-{int(row.get('attempt') or 1)} "
                f"{fmt_dt(row.get('submitted_at'))} "
                f"{esc(row.get('status') or '-')}"
            )

    status_rows = await history_service.recent(db, "nokos", order_id, 6)
    if status_rows:
        lines.append("")
        lines.append("🕘 Riwayat status:")
        for row in status_rows:
            lines.append(
                f"  • {fmt_dt(row.get('created_at'))} "
                f"{esc(row.get('old_payment') or '-')} → "
                f"{esc(row.get('new_payment') or '-')}"
            )

    if note:
        lines.insert(0, note + "\n")

    # Salin bukti transfer terbaru bila ada.
    if order.get("proof_chat_id") and order.get("proof_message_id"):
        try:
            await context.bot.copy_message(
                chat_id=update.effective_chat.id,
                from_chat_id=int(order["proof_chat_id"]),
                message_id=int(order["proof_message_id"]),
            )
        except Exception:  # noqa: BLE001 - bukti lama bisa tak tersedia
            logger.info("Bukti nokos %s tidak dapat disalin.", order_id)

    kb = admin_kb.nokos_actions(order)
    if query and update.callback_query:
        await helpers.render(update.callback_query, "\n".join(lines), kb)
    else:
        await _reply(update, "\n".join(lines), kb)


# ----------------------------------------------------------------- pengaturan
async def _show_settings(
    update: Update, context: ContextTypes.DEFAULT_TYPE, note: str = ""
) -> None:
    db = get_db(context)
    settings = await db.get_settings()
    key = nokos_service.api_key(settings)
    enabled = nokos_service.is_enabled(settings)
    lines = [
        "⚙️ <b>Pengaturan Nokos</b>",
        "",
    ]
    if note:
        lines.insert(0, note + "\n")
    lines.extend(
        [
            f"Status layanan: <b>{'Aktif ✅' if enabled else 'Nonaktif ⛔'}</b>",
            f"API Key: <code>{esc(mask_key(key)) if key else 'belum diatur'}</code>",
            f"Kurs USD → IDR: <b>{esc(settings.get('nokos_kurs') or '16000')}</b>",
            f"Markup: <b>{esc(settings.get('nokos_markup_percent') or '0')}%</b>",
            "",
            "Contoh perhitungan: harga provider $0,05 × kurs 16.000 = Rp 800 modal. "
            "Dengan markup 35%, harga jual menjadi Rp 1.080.",
            "",
            "Dapatkan API key dari akun penyedia nomor virtual yang dipakai. "
            "Pastikan saldo akun provider mencukupi sebelum menerima pesanan.",
        ]
    )
    kb = admin_kb.nokos_settings(enabled)
    if update.callback_query:
        await helpers.render(update.callback_query, "\n".join(lines), kb)
    else:
        await _reply(update, "\n".join(lines), kb)


async def _test_connection(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    db = get_db(context)
    settings = await db.get_settings()
    if not nokos_service.is_configured(settings):
        await _show_settings(
            update, context, "⚠️ Isi API key provider terlebih dahulu."
        )
        return
    try:
        report = await nokos_service.get_client(settings).test_connection()
    except Exception as exc:  # noqa: BLE001 - tampilkan kegagalan apa adanya
        await _show_settings(update, context, f"❌ Tes koneksi gagal: {esc(exc)}")
        return
    if report.get("profile_error"):
        await _show_settings(
            update, context, f"❌ {esc(report['profile_error'])}"
        )
        return
    balance = report.get("balance")
    lines = [
        f"✅ Koneksi provider berhasil. Saldo: <b>{esc(balance)}</b> • "
        f"Rating: {esc(report.get('rating') or '-')}",
    ]
    if report.get("countries"):
        lines.append(f"Negara tersedia: {report['countries']}")
    await _show_settings(update, context, "\n".join(lines))


# ------------------------------------------------------------------- router
async def _show_proof_history(
    update: Update, context: ContextTypes.DEFAULT_TYPE, order_id: int
) -> None:
    """Riwayat seluruh bukti pembayaran satu pesanan nokos."""

    db = get_db(context)
    order = await db.fetchone("SELECT * FROM nokos_orders WHERE id = ?", (order_id,))
    rows = await history_service.proofs(db, "nokos", order_id)
    back = admin_kb.back_admin(f"adm:nks:d:{order_id}", "⬅️ Detail Pesanan")
    if not rows:
        await helpers.render(
            update.callback_query,
            "🖼️ <b>Riwayat Bukti Nokos</b>\n\nBelum ada bukti pembayaran.",
            back,
        )
        return

    lines = [
        "🖼️ <b>Riwayat Bukti Pembayaran Nokos</b>",
        "",
        f"Invoice: <code>{esc((order or {}).get('invoice') or '-')}</code>",
        f"Jumlah pengiriman: <b>{len(rows)}</b>",
        "",
    ]
    for row in rows:
        lines.append(
            f"Bukti ke-{int(row.get('attempt') or 1)} • "
            f"{fmt_dt(row.get('submitted_at'))} • "
            f"{esc(row.get('status') or '-')} • "
            f"{format_rupiah(row.get('amount'))}"
        )
    lines.append("")
    lines.append("Setiap foto dikirim terpisah di bawah ini.")
    await helpers.render(update.callback_query, "\n".join(lines), back)

    for row in rows:
        if not row.get("proof_file_id"):
            continue
        caption = (
            f"Bukti ke-{int(row.get('attempt') or 1)} • {esc(row.get('status') or '-')}\n"
            f"Nominal: {format_rupiah(row.get('amount'))}\n"
            f"Dikirim: {fmt_dt(row.get('submitted_at'))}"
        )
        try:
            await context.bot.send_photo(
                chat_id=update.effective_chat.id,
                photo=str(row["proof_file_id"]),
                caption=helpers.clip_html_text(caption, 1000),
                parse_mode=ParseMode.HTML,
            )
        except Exception:  # noqa: BLE001 - file lama bisa tidak tersedia
            logger.info("Bukti nokos %s/%s tidak dapat dikirim.", order_id, row.get("id"))


async def route(
    update: Update, context: ContextTypes.DEFAULT_TYPE, args: "list[str]"
) -> None:
    db = get_db(context)
    uid = int(update.effective_user.id)

    if not args:
        await _show_overview(update, context, 0)
        return

    head = args[0]
    if head.isdigit():
        await _show_overview(update, context, int(head))
        return

    if head == "d" and len(args) > 1 and args[1].isdigit():
        await _show_order(update, context, int(args[1]))
        return

    if head == "ok" and len(args) > 1 and args[1].isdigit():
        order_id = int(args[1])
        ok, message = await nokos_service.approve_payment(
            context.bot, db, order_id, uid
        )
        await _show_order(
            update, context, order_id, note=("✅ " if ok else "⚠️ ") + message
        )
        return

    if head == "rs" and len(args) > 1 and args[1].isdigit():
        order_id = int(args[1])
        context.user_data["admin_input"] = {
            "kind": "nks_resend_reason",
            "order_id": order_id,
        }
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            "🔁 <b>Minta Kirim Ulang Bukti Nokos</b>\n\n"
            "Kirim catatan untuk pelanggan (contoh: <i>Foto bukti buram</i>).\n"
            "Kirim <b>-</b> untuk catatan bawaan.\n\n"
            "Nomor belum dibeli; pesanan menunggu bukti baru pada invoice yang sama.",
            admin_kb.back_admin(f"adm:nks:d:{order_id}", "⬅️ Detail Pesanan"),
        )
        return

    if head == "hist" and len(args) > 1 and args[1].isdigit():
        await _show_proof_history(update, context, int(args[1]))
        return

    if head == "no" and len(args) > 1 and args[1].isdigit():
        order_id = int(args[1])
        context.user_data["admin_input"] = {
            "kind": "nks_reject_reason",
            "order_id": order_id,
        }
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            "❌ <b>Tolak Pembayaran Nokos</b>\n\n"
            "Kirim alasan penolakan (contoh: <i>Bukti tidak sesuai / dana tidak masuk</i>).\n"
            "Kirim <b>-</b> untuk alasan default.\n\n"
            "Nomor TIDAK akan dibeli setelah ditolak.",
            admin_kb.back_admin(f"adm:nks:d:{order_id}", "⬅️ Detail Pesanan"),
        )
        return

    if head == "fillid" and len(args) > 1 and args[1].isdigit():
        order_id = int(args[1])
        context.user_data["admin_input"] = {
            "kind": "nks_provider_fill",
            "order_id": order_id,
        }
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            "🔵 <b>Isi ID Provider & Nomor</b>\n\n"
            "Pakai aksi ini bila nomor ternyata SUDAH terbeli di provider (hasil "
            "pemulihan pembelian macet). Data yang disimpan membuat nomor tidak "
            "bisa dibeli ulang, jadi tidak ada pembelian dobel.\n\n"
            "Kirim dengan format <code>ID|NOMOR</code>, contoh: "
            "<code>12345|+628123456789</code>.\n"
            "Ketik <b>batal</b> untuk membatalkan.",
            admin_kb.back_admin(f"adm:nks:d:{order_id}", "⬅️ Detail Pesanan"),
        )
        return

    if head == "retry" and len(args) > 1 and args[1].isdigit():
        order_id = int(args[1])
        ok, message = await nokos_service.buy_number(context.bot, db, order_id)
        await _show_order(
            update, context, order_id, note=("✅ " if ok else "❌ ") + message
        )
        return

    if head == "sync" and len(args) > 1 and args[1].isdigit():
        order_id = int(args[1])
        ok, message = await nokos_service.refresh_order(context.bot, db, order_id)
        await _show_order(
            update, context, order_id, note=("✅ " if ok else "⚠️ ") + message
        )
        return

    if head == "fin" and len(args) > 1 and args[1].isdigit():
        order_id = int(args[1])
        ok, message = await nokos_service.finish_order(context.bot, db, order_id)
        await _show_order(
            update, context, order_id, note=("✅ " if ok else "⚠️ ") + message
        )
        return

    if head == "cnl" and len(args) > 1 and args[1].isdigit():
        order_id = int(args[1])
        context.user_data["admin_input"] = {
            "kind": "nks_cancel_reason",
            "order_id": order_id,
        }
        context.user_data["state"] = "admin_input"
        await helpers.render(
            update.callback_query,
            "⛔ <b>Batalkan Pesanan Nokos</b>\n\n"
            "Kirim alasan pembatalan. Nomor (bila sudah dibeli) akan dicoba "
            "dibatalkan di provider.\n"
            "Kirim <b>-</b> untuk alasan default.",
            admin_kb.back_admin(f"adm:nks:d:{order_id}", "⬅️ Detail Pesanan"),
        )
        return

    if head == "set":
        if len(args) > 2 and args[1] == "k":
            key = args[2]
            prompts = {
                "nokos_api_key": (
                    "🔑 <b>API Key Provider</b>\n\n"
                    "Kirim token API dari akun penyedia nomor virtual.\n"
                    "Pesan berisi key akan dihapus otomatis setelah disimpan.\n"
                    "Kirim <b>-</b> untuk mengosongkan."
                ),
                "nokos_kurs": (
                    "💱 <b>Kurs USD → IDR</b>\n\n"
                    "Kirim kurs rupiah per 1 USD. Contoh: <code>16000</code>"
                ),
                "nokos_markup": (
                    "％ <b>Markup Nokos</b>\n\n"
                    "Kirim persen markup di atas modal. Contoh: <code>35</code>"
                ),
            }
            prompt = prompts.get(key)
            if prompt is None:
                await _show_settings(update, context, "⚠️ Pengaturan tidak dikenal.")
                return
            context.user_data["admin_input"] = {"kind": key}
            context.user_data["state"] = "admin_input"
            await helpers.render(
                update.callback_query,
                prompt,
                admin_kb.back_admin("adm:nks:set", "⚙️ Pengaturan"),
            )
            return
        if len(args) > 1 and args[1] == "toggle":
            settings = await db.get_settings()
            new_value = "0" if nokos_service.is_enabled(settings) else "1"
            await db.set_setting("nokos_enabled", new_value)
            await db.audit(uid, "nokos_toggle", new_value)
            await _show_overview(
                update,
                context,
                0,
                note=f"✅ Layanan nokos {'diaktifkan' if new_value == '1' else 'dinonaktifkan'}.",
            )
            return
        if len(args) > 1 and args[1] == "test":
            await _test_connection(update, context)
            return
        await _show_settings(update, context)
        return

    await _show_overview(update, context, 0)


# ------------------------------------------------------------------ input teks
async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    pending = context.user_data.get("admin_input") or {}
    kind = str(pending.get("kind") or "")
    if kind not in NOKOS_KINDS:
        return False

    db = get_db(context)
    uid = int(update.effective_user.id)
    text = (update.effective_message.text or "").strip()

    async def done(message: str, kb=None) -> None:
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await _reply(update, f"✅ {message}", kb or admin_kb.back_admin("adm:nks:set", "⚙️ Pengaturan"))

    async def fail(message: str, kb=None) -> None:
        await _reply(update, f"❌ {message}", kb or admin_kb.back_admin("adm:nks:set", "⚙️ Pengaturan"))

    if kind == "nokos_api_key":
        if text == "-":
            await db.set_setting("nokos_api_key", "")
            await db.audit(uid, "nokos_api_key_reset")
            await done("API key provider dikosongkan.")
            return True
        if len(text) < 10 or any(ch.isspace() for ch in text):
            await fail("API key tidak valid. Tempel token penyedia tanpa spasi.")
            return True
        await db.set_setting("nokos_api_key", text)
        await db.audit(uid, "nokos_api_key_set", f"{text[:4]}***")
        # Jangan biarkan API key tertinggal di riwayat chat: pesan berisi key
        # dihapus, lalu konfirmasi dikirim sebagai pesan baru.
        from admin.panel import _finish_secret_input

        await _finish_secret_input(
            update,
            context,
            "API key provider",
            admin_kb.back_admin("adm:nks:set", "⚙️ Pengaturan"),
        )
        return True

    if kind == "nokos_kurs":
        value = validators.parse_positive_int(text, 1000, 100000)
        if value is None:
            await fail("Kurs harus angka 1.000 - 100.000. Contoh: 16000")
            return True
        await db.set_setting("nokos_kurs", str(value))
        await done("Kurs nokos disimpan.")
        return True

    if kind == "nokos_markup":
        value = validators.parse_percent(text)
        if value is None:
            await fail("Markup tidak valid. Contoh: 35")
            return True
        await db.set_setting("nokos_markup_percent", format(value, "f"))
        await done("Markup nokos disimpan.")
        return True

    if kind == "nks_provider_fill":
        order_id = int(pending.get("order_id") or 0)
        ok, message = await nokos_service.attach_provider_number(
            context.bot, db, order_id, text, uid
        )
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await _show_order(
            update,
            context,
            order_id,
            note=("✅ " if ok else "❌ ") + message,
            query=False,
        )
        return True

    if kind in ("nks_reject_reason", "nks_resend_reason", "nks_cancel_reason"):
        order_id = int(pending.get("order_id") or 0)
        reason = "" if text == "-" else text
        if kind == "nks_reject_reason":
            ok, message = await nokos_service.reject_payment(
                context.bot, db, order_id, uid, reason
            )
        elif kind == "nks_resend_reason":
            ok, message = await nokos_service.request_resend(
                context.bot, db, order_id, uid, reason
            )
        else:
            ok, message = await nokos_service.cancel_order(
                context.bot, db, order_id, uid, reason
            )
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await _show_order(
            update,
            context,
            order_id,
            note=("✅ " if ok else "⚠️ ") + message,
            query=False,
        )
        return True

    return False


__all__ = ["route", "handle_text", "NOKOS_KINDS", "get_db"]
