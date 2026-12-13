"""Perintah ``/addsaldo``: tambah saldo manual oleh admin/owner.

Tiga bentuk yang diterima:

* ``/addsaldo @username 50000``
* ``/addsaldo 123456789 25000 Bonus``
* ``/addsaldo`` lalu bot menanyakan user, nominal, dan alasan satu per satu.

Saldo hanya berubah lewat ``services.wallet.add`` (satu transaksi database dan
satu baris ``balance_logs``). Setiap aksi dicatat di ``audit_log``.
"""

from __future__ import annotations

import logging
from typing import Any

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import is_admin
from keyboards import admin_kb
from keyboards.menus import btn, kb
from services import admins as admins_service, notify, wallet
from utils.helpers import esc, format_rupiah

logger = logging.getLogger(__name__)

DRAFT_KEY = "addsaldo_draft"
STEPS = ("addsaldo_target", "addsaldo_amount", "addsaldo_note")
DEFAULT_NOTE = "Tambah saldo manual oleh admin"


async def _resolve_user(db, raw: str) -> "dict[str, Any] | None":
    """Cari pengguna dari ID numerik atau username (dengan/tanpa ``@``)."""

    text = str(raw or "").strip()
    if text.startswith("@"):
        text = text[1:].strip()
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


def _label(user: "dict[str, Any]") -> str:
    username = str(user.get("username") or "").strip()
    name = str(user.get("full_name") or "").strip() or "Tanpa nama"
    tag = f"@{username.lstrip('@')}" if username else "tanpa username"
    return f"{esc(name)} ({tag}, ID <code>{int(user['telegram_id'])}</code>)"


def _confirm_view(user: "dict[str, Any]", amount: int, note: str) -> str:
    current = int(user.get("balance") or 0)
    lines = [
        "➕ <b>Konfirmasi Tambah Saldo</b>",
        "",
        f"Pengguna: {_label(user)}",
        f"Nominal: <b>{format_rupiah(amount)}</b>",
        f"Alasan: {esc(note)}",
        "",
        f"Saldo sekarang: {format_rupiah(current)}",
        f"Saldo setelah: <b>{format_rupiah(current + amount)}</b>",
        "",
        "Lanjutkan penambahan saldo?",
    ]
    return "\n".join(lines)


def _keyboard() -> Any:
    return kb(
        [
            [btn("✅ Ya, Tambah Saldo", "asl:ok", style="success")],
            [btn("❌ Batal", "asl:no", style="danger")],
        ]
    )


async def _show_confirm(
    message, context: ContextTypes.DEFAULT_TYPE, user: "dict[str, Any]"
) -> None:
    draft = context.user_data.get(DRAFT_KEY) or {}
    amount = int(draft.get("amount") or 0)
    note = str(draft.get("note") or DEFAULT_NOTE)
    await message.reply_text(
        _confirm_view(user, amount, note),
        reply_markup=_keyboard(),
        parse_mode=ParseMode.HTML,
    )


async def addsaldo_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Titik masuk ``/addsaldo`` (argumen langsung atau tanya-jawab)."""

    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return
    if not is_admin(user.id):
        await message.reply_text("⛔ Perintah ini khusus admin.")
        return
    db = context.application.bot_data["db"]
    if not await admins_service.has(db, user.id, "balance"):
        await message.reply_text(
            "⛔ Kamu tidak punya hak untuk mengubah saldo pengguna."
        )
        return

    args = list(context.args or [])
    context.user_data.pop("state", None)
    context.user_data.pop(DRAFT_KEY, None)

    if not args:
        context.user_data["state"] = "addsaldo_target"
        await message.reply_text(
            "➕ <b>Tambah Saldo</b>\n\n"
            "Kirim username atau ID pengguna.\n"
            "Contoh: <code>@budi123</code> atau <code>123456789</code>",
            reply_markup=admin_kb.back_admin("adm:home", "❌ Batal"),
            parse_mode=ParseMode.HTML,
        )
        return

    target_raw = args[0]
    db = context.application.bot_data["db"]
    target = await _resolve_user(db, target_raw)
    if not target:
        await message.reply_text(
            "❌ Pengguna tidak ditemukan.\n\n"
            "Minta pengguna membuka bot lewat tautan /start, lalu ulangi.",
            reply_markup=admin_kb.back_admin("adm:home", "❌ Batal"),
            parse_mode=ParseMode.HTML,
        )
        return

    if len(args) < 2:
        context.user_data[DRAFT_KEY] = {"target": int(target["telegram_id"])}
        context.user_data["state"] = "addsaldo_amount"
        await message.reply_text(
            "➕ <b>Tambah Saldo</b>\n\n"
            f"Pengguna: {_label(target)}\n\n"
            "Kirim nominal saldo (angka, contoh: <code>50000</code>).",
            reply_markup=admin_kb.back_admin("adm:home", "❌ Batal"),
            parse_mode=ParseMode.HTML,
        )
        return

    amount = wallet.parse_amount(args[1])
    if amount is None or amount <= 0:
        await message.reply_text(
            "❌ Nominal tidak valid. Kirim angka positif, contoh "
            "<code>50000</code>.",
            reply_markup=admin_kb.back_admin("adm:home", "❌ Batal"),
            parse_mode=ParseMode.HTML,
        )
        return

    note = " ".join(args[2:]).strip() or DEFAULT_NOTE
    context.user_data[DRAFT_KEY] = {
        "target": int(target["telegram_id"]),
        "amount": amount,
        "note": note[:200],
    }
    context.user_data.pop("state", None)
    await _show_confirm(message, context, target)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Lanjutkan alur tanya-jawab ``/addsaldo``. True bila teks dipakai."""

    state = str(context.user_data.get("state") or "")
    if state not in STEPS:
        return False
    message = update.effective_message
    user = update.effective_user
    if not message or not user or not is_admin(user.id):
        return False
    text = (message.text or "").strip()
    db = context.application.bot_data["db"]
    draft = context.user_data.get(DRAFT_KEY) or {}

    if state == "addsaldo_target":
        target = await _resolve_user(db, text)
        if not target:
            await message.reply_text(
                "❌ Pengguna tidak ditemukan. Kirim username atau ID lain, "
                "atau tekan Batal.",
                reply_markup=admin_kb.back_admin("adm:home", "❌ Batal"),
                parse_mode=ParseMode.HTML,
            )
            return True
        context.user_data[DRAFT_KEY] = {"target": int(target["telegram_id"])}
        context.user_data["state"] = "addsaldo_amount"
        await message.reply_text(
            f"Pengguna: {_label(target)}\n\n"
            "Kirim nominal saldo (angka, contoh: <code>50000</code>).",
            reply_markup=admin_kb.back_admin("adm:home", "❌ Batal"),
            parse_mode=ParseMode.HTML,
        )
        return True

    target = await db.fetchone(
        "SELECT * FROM users WHERE telegram_id = ?",
        (int(draft.get("target") or 0),),
    )
    if not target:
        context.user_data.pop(DRAFT_KEY, None)
        context.user_data.pop("state", None)
        await message.reply_text(
            "❌ Pengguna tidak ditemukan. Ulangi /addsaldo.",
            reply_markup=admin_kb.back_admin("adm:home", "⬅️ Menu Admin"),
            parse_mode=ParseMode.HTML,
        )
        return True

    if state == "addsaldo_amount":
        amount = wallet.parse_amount(text)
        if amount is None or amount <= 0:
            await message.reply_text(
                "❌ Nominal tidak valid. Kirim angka positif, contoh "
                "<code>50000</code>.",
                reply_markup=admin_kb.back_admin("adm:home", "❌ Batal"),
                parse_mode=ParseMode.HTML,
            )
            return True
        draft["amount"] = amount
        context.user_data[DRAFT_KEY] = draft
        context.user_data["state"] = "addsaldo_note"
        await message.reply_text(
            f"Nominal: <b>{format_rupiah(amount)}</b>\n\n"
            "Kirim keterangan/alasan. Ketik <code>-</code> untuk melewati.",
            reply_markup=admin_kb.back_admin("adm:home", "❌ Batal"),
            parse_mode=ParseMode.HTML,
        )
        return True

    note = "" if text == "-" else text
    draft["note"] = (note or DEFAULT_NOTE)[:200]
    context.user_data[DRAFT_KEY] = draft
    context.user_data.pop("state", None)
    await _show_confirm(message, context, target)
    return True


async def cb_addsaldo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Tombol konfirmasi/batal pada layar ``/addsaldo``."""

    query = update.callback_query
    user = update.effective_user
    if query is None or user is None:
        return
    await query.answer()
    if not is_admin(user.id):
        await query.edit_message_text(
            "⛔ Kamu tidak punya akses menu ini.",
            reply_markup=admin_kb.back_admin("m:home", "🏠 Menu Utama"),
            parse_mode=ParseMode.HTML,
        )
        return
    db = context.application.bot_data["db"]
    if not await admins_service.has(db, user.id, "balance"):
        await query.edit_message_text(
            "⛔ Kamu tidak punya hak untuk mengubah saldo pengguna.",
            reply_markup=admin_kb.back_admin("m:home", "🏠 Menu Utama"),
            parse_mode=ParseMode.HTML,
        )
        return

    draft = context.user_data.pop(DRAFT_KEY, None) or {}
    context.user_data.pop("state", None)
    data = str(query.data or "")

    if data == "asl:no" or not draft:
        await query.edit_message_text(
            "❌ Tambah saldo dibatalkan.",
            reply_markup=admin_kb.back_admin("adm:home", "⬅️ Menu Admin"),
            parse_mode=ParseMode.HTML,
        )
        return

    target = await db.fetchone(
        "SELECT * FROM users WHERE telegram_id = ?",
        (int(draft.get("target") or 0),),
    )
    amount = int(draft.get("amount") or 0)
    note = str(draft.get("note") or DEFAULT_NOTE)[:200]
    if not target or amount <= 0:
        await query.edit_message_text(
            "❌ Data tambah saldo tidak valid. Ulangi /addsaldo.",
            reply_markup=admin_kb.back_admin("adm:home", "⬅️ Menu Admin"),
            parse_mode=ParseMode.HTML,
        )
        return

    telegram_id = int(target["telegram_id"])
    try:
        new_balance = await wallet.add(
            db, telegram_id, amount, note, admin_id=int(user.id), kind="adjust"
        )
    except ValueError as exc:
        await query.edit_message_text(
            f"❌ Gagal menambah saldo: {esc(exc)}",
            reply_markup=admin_kb.back_admin("adm:home", "⬅️ Menu Admin"),
            parse_mode=ParseMode.HTML,
        )
        return

    await db.audit(
        int(user.id),
        "addsaldo",
        f"to={telegram_id} amount={amount} note={note}",
    )

    sent = await notify.notify_user(
        context.bot,
        telegram_id,
        "💰 <b>Saldo kamu bertambah</b>\n\n"
        f"Nominal: <b>{format_rupiah(amount)}</b>\n"
        f"Keterangan: {esc(note)}\n"
        f"Saldo sekarang: <b>{format_rupiah(new_balance)}</b>",
    )

    await query.edit_message_text(
        "✅ <b>Saldo ditambahkan</b>\n\n"
        f"Pengguna: {_label(target)}\n"
        f"Nominal: <b>{format_rupiah(amount)}</b>\n"
        f"Saldo baru: <b>{format_rupiah(new_balance)}</b>\n"
        f"Notifikasi ke pengguna: {'terkirim' if sent else 'gagal (mungkin memblokir bot)'}",
        reply_markup=admin_kb.back_admin("adm:home", "⬅️ Menu Admin"),
        parse_mode=ParseMode.HTML,
    )


__all__ = ["addsaldo_command", "cb_addsaldo", "handle_text"]
