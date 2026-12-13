"""Deposit saldo manual: layar pengguna dan persetujuan admin.

Saldo TIDAK bertambah saat pengguna mengirim bukti. Saldo hanya bertambah
setelah admin menekan Setujui, lewat satu transaksi database di
``services.deposits.approve`` (idempoten, tercatat di ``balance_logs``).
"""

from __future__ import annotations

import logging
from typing import Any, Mapping

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import ADMIN_IDS, is_admin
from keyboards import menus
from services import (
    admins as admins_service,
    deposit_pay,
    deposits,
    notify,
    userbot as userbot_service,
    wallet,
)
from utils import helpers, i18n
from utils.helpers import esc, format_rupiah

logger = logging.getLogger(__name__)

PRESETS = (10_000, 25_000, 50_000, 100_000, 250_000, 500_000, 1_000_000)
_STEPS = {
    deposits.STATUS_PENDING: "dep_st_pending",
    deposits.STATUS_APPROVED: "dep_st_approved",
    deposits.STATUS_REJECTED: "dep_st_rejected",
    deposits.STATUS_CANCELED: "dep_st_canceled",
    deposits.STATUS_EXPIRED: "dep_st_expired",
}


def _get_db(context: ContextTypes.DEFAULT_TYPE):
    return context.application.bot_data["db"]


async def _lang_for(db, telegram_id: int) -> str:
    row = await db.fetchone(
        "SELECT lang FROM users WHERE telegram_id = ?", (int(telegram_id),)
    )
    return i18n.normalize((row or {}).get("lang"))


def _limits(settings: Mapping[str, Any]) -> "tuple[int, int]":
    def read(key: str, default: int) -> int:
        try:
            value = int(str(settings.get(key) or default))
        except (TypeError, ValueError):
            return default
        return value

    low = max(deposits.MIN_AMOUNT, read("deposit_min", 10_000))
    high = min(deposits.MAX_AMOUNT, read("deposit_max", 10_000_000))
    return low, max(low, high)


def _expire_minutes(settings: Mapping[str, Any]) -> int:
    """Batas waktu deposit terbuka dalam menit. 0 = tanpa batas."""

    try:
        value = int(str(settings.get("deposit_expire_minutes") or 60))
    except (TypeError, ValueError):
        return 60
    return max(0, min(1_440, value))


def _max_open(settings: Mapping[str, Any]) -> int:
    """Jumlah deposit terbuka yang boleh dimiliki satu pengguna."""

    try:
        value = int(str(settings.get("deposit_max_open") or 2))
    except (TypeError, ValueError):
        return 2
    return max(1, min(10, value))


def _presets(low: int, high: int) -> "list[int]":
    values = [value for value in PRESETS if low <= value <= high]
    return values or [low]


def _instructions(settings: Mapping[str, Any], code: str) -> str:
    custom = str(settings.get("deposit_instructions") or "").strip()
    if custom:
        return custom.replace("{code}", code)
    bank = str(settings.get("bank_name") or "-").strip()
    number = str(settings.get("bank_account_number") or "-").strip()
    holder = str(settings.get("bank_account_holder") or "-").strip()
    return (
        f"🏦 <b>{esc(bank)}</b>\n"
        f"<code>{esc(number)}</code>\n"
        f"a/n <b>{esc(holder)}</b>\n\n"
        f"Ref: <code>{esc(code)}</code>"
    )


async def _screen(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
    kb,
    photo=None,
) -> None:
    """Tampilkan layar di pesan aktif (edit) atau kirim baru bila perlu."""

    query = getattr(update, "callback_query", None)
    if query is not None:
        await helpers.render(query, text, kb, photo=photo)
        return
    chat = getattr(update, "effective_chat", None)
    chat_id = getattr(chat, "id", None)
    if chat_id:
        message_id = helpers.active_message_id(int(chat_id))
        if message_id:
            try:
                await helpers.render_to(
                    context.bot, int(chat_id), message_id, text, kb, photo=photo
                )
                return
            except Exception:  # noqa: BLE001 - pesan lama boleh hilang
                logger.debug("Layar deposit tidak bisa mengedit pesan lama.")
    message = getattr(update, "effective_message", None)
    if message is not None:
        await message.reply_text(
            text,
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )


async def show_deposit(
    update: Update, context: ContextTypes.DEFAULT_TYPE, note: str = ""
) -> None:
    """Layar Deposit: saldo, nominal, dan riwayat deposit."""

    db = _get_db(context)
    tg_id = int(update.effective_user.id)
    lang = await _lang_for(db, tg_id)
    settings = await db.get_settings()
    manual = str(settings.get("deposit_manual_enabled") or "0").strip() == "1"
    auto_kinds = _auto_kinds(settings)
    enabled = manual or bool(auto_kinds)
    balance = await wallet.balance(db, tg_id)
    lines = [i18n.t(lang, "dep_title"), ""]
    if note:
        lines.extend([note, ""])
    lines.append(i18n.t(lang, "bal_amount", amount=format_rupiah(balance)))
    lines.append("")

    if not enabled:
        lines.extend(
            [
                i18n.t(lang, "dep_disabled"),
                "",
                f"<i>{i18n.t(lang, 'dep_pending_note')}</i>",
            ]
        )
        await _screen(
            update,
            context,
            "\n".join(lines),
            menus.back_menu(i18n.t(lang, "menu_home"), "m:home"),
        )
        return

    low, high = _limits(settings)
    intro = "dep_intro" if manual else "dep_auto_intro"
    if manual and auto_kinds:
        intro = "dep_intro_auto"
    lines.extend(
        [
            i18n.t(lang, intro),
            "",
            i18n.t(lang, "dep_minmax", min=format_rupiah(low), max=format_rupiah(high)),
            "",
            i18n.t(lang, "dep_choose"),
        ]
    )
    rows = await deposits.list_user(db, tg_id, 5)
    if rows:
        lines.extend(["", i18n.t(lang, "dep_history")])
        for row in rows:
            state = i18n.t(lang, _STEPS.get(str(row["status"]), "dep_st_pending"))
            lines.append(
                f"• <code>{esc(row['code'])}</code> — {format_rupiah(row['amount'])}"
                f" — {state}"
            )
    else:
        lines.extend(["", i18n.t(lang, "dep_none")])
    lines.extend(["", f"<i>{i18n.t(lang, 'dep_pending_note')}</i>"])
    await _screen(
        update,
        context,
        "\n".join(lines),
        menus.deposit_menu(lang, _presets(low, high), rows),
    )


async def _show_request(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    deposit: Mapping[str, Any],
    lang: str,
    note: str = "",
) -> None:
    db = _get_db(context)
    settings = await db.get_settings()
    text = i18n.t(lang, "dep_title") + "\n\n"
    if note:
        text += f"{note}\n\n"
    text += i18n.t(
        lang,
        "dep_created",
        code=esc(deposit["code"]),
        amount=format_rupiah(deposit["amount"]),
        instructions=_instructions(settings, str(deposit["code"])),
    )
    minutes = _expire_minutes(settings)
    if minutes > 0:
        text += "\n\n" + i18n.t(lang, "dep_deadline", minutes=minutes)
    await _screen(
        update,
        context,
        text,
        menus.deposit_request(lang, int(deposit["id"]), i18n.t(lang, "dep_cancel")),
    )


def _auto_kinds(settings: Mapping[str, Any]) -> "list[str]":
    """Gateway otomatis yang boleh tampil untuk deposit."""

    if str(settings.get("deposit_auto_enabled") or "0").strip() != "1":
        return []
    return deposit_pay.ready_kinds(settings)


async def _show_auto(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    deposit: Mapping[str, Any],
    payment: Mapping[str, Any],
    lang: str,
) -> None:
    """Layar tagihan deposit otomatis (QRIS/link + tombol cek)."""

    amount = int(payment.get("amount") or deposit["amount"])
    total = int(payment.get("pay_amount") or 0)
    text = i18n.t(
        lang,
        "dep_auto_created",
        gateway=esc(deposit_pay.label(str(payment.get("provider")))),
        code=esc(deposit["code"]),
        amount=format_rupiah(amount),
        deadline=helpers.fmt_deadline(payment.get("expires_at")),
    )
    if total and total != amount:
        text += "\n" + i18n.t(
            lang, "dep_total_fee", total=format_rupiah(total)
        )
    link = str(payment.get("payment_link") or payment.get("checkout_url") or "")
    if link:
        text += f"\n\n🔗 {esc(link)}"
    photo = deposit_pay.qr_path(deposit["code"], payment)
    await _screen(
        update,
        context,
        text,
        menus.deposit_payment(lang, int(deposit["id"])),
        photo=photo,
    )


async def _start_auto(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    amount: int,
    kind: str,
) -> None:
    """Buat deposit lalu tagihan gateway-nya."""

    db = _get_db(context)
    tg_id = int(update.effective_user.id)
    lang = await _lang_for(db, tg_id)
    settings = await db.get_settings()
    low, high = _limits(settings)
    if amount < low or amount > high or kind not in _auto_kinds(settings):
        await helpers.safe_answer(
            getattr(update, "callback_query", None) or _Noop(),
            i18n.t(
                lang,
                "dep_amount_invalid",
                min=format_rupiah(low),
                max=format_rupiah(high),
            ),
            True,
        )
        return
    try:
        deposit = await deposits.create(
            db, tg_id, amount, method=kind, max_open=_max_open(settings)
        )
    except deposits.OpenLimitError as exc:
        await show_deposit(
            update,
            context,
            i18n.t(lang, "dep_open_limit", max=exc.max_open),
        )
        return
    except Exception:  # noqa: BLE001 - tampilkan pesan jelas, bukan error umum
        logger.exception("Gagal membuat deposit otomatis untuk %s", tg_id)
        await _fail_create(update, context, lang)
        return
    try:
        payment = await deposit_pay.create_payment(db, deposit, kind, settings)
    except deposit_pay.DepositPayError as exc:
        await deposits.cancel(db, int(deposit["id"]), tg_id)
        await _screen(
            update,
            context,
            i18n.t(lang, "dep_auto_failed", error=esc(str(exc)))
            + "\n\n"
            + i18n.t(lang, "dep_methods_title"),
            menus.deposit_methods(
                lang, amount, _auto_kinds(settings), _manual_on(settings)
            ),
        )
        return
    await _show_auto(update, context, deposit, payment, lang)


def _manual_on(settings: Mapping[str, Any]) -> bool:
    return str(settings.get("deposit_manual_enabled") or "0").strip() == "1"


async def _choose_method(
    update: Update, context: ContextTypes.DEFAULT_TYPE, amount: int
) -> None:
    """Pilih gateway otomatis atau transfer manual untuk satu nominal."""

    db = _get_db(context)
    tg_id = int(update.effective_user.id)
    lang = await _lang_for(db, tg_id)
    settings = await db.get_settings()
    low, high = _limits(settings)
    if amount < low or amount > high:
        await helpers.safe_answer(
            getattr(update, "callback_query", None) or _Noop(),
            i18n.t(
                lang,
                "dep_amount_invalid",
                min=format_rupiah(low),
                max=format_rupiah(high),
            ),
            True,
        )
        return
    kinds = _auto_kinds(settings)
    manual = _manual_on(settings)
    if not kinds and not manual:
        await show_deposit(update, context, i18n.t(lang, "dep_disabled"))
        return
    # Layar pilihan SELALU tampil: otomatis (bila gateway siap) dan/atau
    # transfer manual (bila admin membukanya). Metode yang belum aktif tetap
    # tampil sebagai tombol keterangan supaya pengguna tahu alasannya.
    intro = i18n.t(lang, "dep_intro_auto") if kinds else i18n.t(lang, "dep_auto_off")
    await _screen(
        update,
        context,
        i18n.t(lang, "dep_title")
        + "\n\n"
        + i18n.t(lang, "dep_manual_amount", amount=format_rupiah(amount))
        + "\n\n"
        + intro
        + "\n\n"
        + i18n.t(lang, "dep_methods_title"),
        menus.deposit_methods(lang, amount, kinds, manual),
    )


async def _new_deposit(
    update: Update, context: ContextTypes.DEFAULT_TYPE, amount: int
) -> None:
    db = _get_db(context)
    tg_id = int(update.effective_user.id)
    lang = await _lang_for(db, tg_id)
    settings = await db.get_settings()
    low, high = _limits(settings)
    if amount < low or amount > high:
        await helpers.safe_answer(
            getattr(update, "callback_query", None) or _Noop(),
            i18n.t(
                lang,
                "dep_amount_invalid",
                min=format_rupiah(low),
                max=format_rupiah(high),
            ),
            True,
        )
        return
    try:
        deposit = await deposits.create(db, tg_id, amount, max_open=_max_open(settings))
    except deposits.OpenLimitError as exc:
        await show_deposit(
            update,
            context,
            i18n.t(lang, "dep_open_limit", max=exc.max_open),
        )
        return
    except Exception:  # noqa: BLE001 - tampilkan pesan jelas, bukan error umum
        logger.exception("Gagal membuat deposit untuk %s", tg_id)
        await _fail_create(update, context, lang)
        return
    await _show_request(update, context, deposit, lang)


async def _fail_create(
    update: Update, context: ContextTypes.DEFAULT_TYPE, lang: str
) -> None:
    """Beri tahu pengguna saat pembuatan deposit gagal (mis. database sibuk)."""

    text = i18n.t(lang, "dep_error")
    query = getattr(update, "callback_query", None)
    if query is not None:
        await helpers.render(
            query, text, menus.back_menu(i18n.t(lang, "menu_home"), "m:home")
        )
        return
    message = getattr(update, "effective_message", None)
    if message is not None:
        await message.reply_text(text, parse_mode=ParseMode.HTML)


class _Noop:
    """Callback pengganti saat layar dipicu dari pesan teks."""

    async def answer(self, *args: Any, **kwargs: Any) -> None:
        return None


async def handle_amount_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Baca nominal deposit yang diketik pengguna (state ``dep_amount``)."""

    message = update.effective_message
    if message is None:
        return False
    text = str(message.text or "").strip()
    db = _get_db(context)
    tg_id = int(update.effective_user.id)
    lang = await _lang_for(db, tg_id)
    settings = await db.get_settings()
    low, high = _limits(settings)

    if text.lower() in ("batal", "cancel"):
        context.user_data.pop("state", None)
        await show_deposit(update, context)
        return True

    amount = deposits.clean_amount(text)
    if amount is None or amount < low or amount > high:
        await message.reply_text(
            "⚠️ "
            + i18n.t(
                lang,
                "dep_amount_invalid",
                min=format_rupiah(low),
                max=format_rupiah(high),
            ),
            parse_mode=ParseMode.HTML,
        )
        return True

    context.user_data.pop("state", None)
    context.user_data.pop("dep_amount", None)
    await _choose_method(update, context, amount)
    return True


async def handle_proof_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Simpan foto bukti deposit dan kirim ke admin. Saldo belum bertambah."""

    message = update.effective_message
    deposit_id = context.user_data.get("deposit_proof_id")
    if message is None or not deposit_id:
        return False
    db = _get_db(context)
    tg_id = int(update.effective_user.id)
    lang = await _lang_for(db, tg_id)
    deposit = await deposits.get(db, int(deposit_id))
    context.user_data.pop("deposit_proof_id", None)

    if deposit is None or int(deposit["telegram_id"]) != tg_id:
        await message.reply_text(i18n.t(lang, "dep_taken"))
        return True
    if str(deposit["status"]) != deposits.STATUS_PENDING:
        await message.reply_text(i18n.t(lang, "dep_taken"))
        return True

    file_id = None
    proof_type = "none"
    if message.photo:
        file_id = message.photo[-1].file_id
        proof_type = "photo"
    elif message.document:
        file_id = message.document.file_id
        proof_type = "document"

    ok = await deposits.set_proof(db, int(deposit["id"]), tg_id, file_id, proof_type)
    if not ok:
        await message.reply_text(i18n.t(lang, "dep_taken"))
        return True

    await _notify_admins(context, deposit, message.chat_id, message.message_id)
    await _screen(
        update,
        context,
        i18n.t(lang, "dep_title")
        + "\n\n"
        + i18n.t(lang, "dep_proof_received", code=esc(deposit["code"])),
        menus.back_menu(i18n.t(lang, "menu_home"), "m:home"),
    )
    return True


async def _notify_admins(
    context: ContextTypes.DEFAULT_TYPE,
    deposit: Mapping[str, Any],
    proof_chat_id: "int | None" = None,
    proof_message_id: "int | None" = None,
) -> None:
    """Kirim bukti + tombol Setujui/Tolak ke semua admin."""

    db = _get_db(context)
    user = await db.fetchone(
        "SELECT full_name, username FROM users WHERE telegram_id = ?",
        (int(deposit["telegram_id"]),),
    )
    name = (user or {}).get("full_name") or (user or {}).get("username") or "-"
    caption = i18n.t(
        "id",
        "dep_admin_new",
        code=esc(deposit["code"]),
        name=esc(name),
        user_id=int(deposit["telegram_id"]),
        amount=format_rupiah(deposit["amount"]),
    )
    kb = menus.deposit_admin(int(deposit["id"]))
    for admin_id in ADMIN_IDS:
        try:
            if proof_chat_id and proof_message_id:
                await context.bot.forward_message(
                    chat_id=admin_id,
                    from_chat_id=proof_chat_id,
                    message_id=proof_message_id,
                )
            await notify.send(context.bot, admin_id, caption, kb)
        except Exception:  # noqa: BLE001 - satu admin gagal tidak menghentikan
            logger.warning("Gagal mengirim deposit ke admin %s", admin_id, exc_info=True)
    # Salinan ringkas ke chat userbot owner (bila tersambung & tidak mute).
    try:
        await userbot_service.notify_message(
            db,
            "💳 DEPOSIT BARU\n\n"
            f"Kode: {deposit['code']}\n"
            f"Pengguna: {name} ({int(deposit['telegram_id'])})\n"
            f"Nominal: {format_rupiah(deposit['amount'])}\n"
            f"Status: menunggu verifikasi\nID deposit: {int(deposit['id'])}",
            key=f"deposit:{int(deposit['id'])}",
        )
    except Exception:  # noqa: BLE001 - notifikasi tidak boleh mengganggu deposit
        logger.debug("Notifikasi deposit ke userbot gagal.", exc_info=True)


async def _check_auto(
    update: Update, context: ContextTypes.DEFAULT_TYPE, deposit_id: int
) -> None:
    """Cek tagihan deposit otomatis sekarang."""

    query = update.callback_query
    db = _get_db(context)
    tg_id = int(update.effective_user.id)
    lang = await _lang_for(db, tg_id)
    deposit = await deposits.get(db, int(deposit_id))
    if deposit is None or int(deposit["telegram_id"]) != tg_id:
        await helpers.safe_answer(query, i18n.t(lang, "dep_taken"), True)
        return
    await helpers.safe_answer(query, "Memeriksa pembayaran…")
    ok, message = await deposit_pay.check(db, context.bot, int(deposit_id))
    deposit = await deposits.get(db, int(deposit_id))
    if deposit is None:
        await helpers.render(query, i18n.t(lang, "dep_taken"), None)
        return
    if str(deposit["status"]) == deposits.STATUS_APPROVED:
        balance = await wallet.balance(db, tg_id)
        await _screen(
            update,
            context,
            i18n.t(
                lang,
                "dep_user_approved",
                code=esc(deposit["code"]),
                balance=format_rupiah(balance),
            ),
            menus.back_menu(i18n.t(lang, "menu_home"), "m:home"),
        )
        return
    payment = await deposit_pay.get_payment(db, int(deposit_id))
    if payment is not None and str(payment["status"]) == "pending":
        await helpers.render(
            query,
            i18n.t(lang, "dep_title")
            + "\n\n"
            + (
                i18n.t(lang, "dep_auto_wait")
                if not ok
                else i18n.t(lang, "dep_st_approved")
            ),
            menus.deposit_payment(lang, int(deposit_id)),
        )
        return
    await show_deposit(update, context, message)


async def cb_deposit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Router tombol pengguna: ``dep:*``."""

    query = update.callback_query
    await helpers.safe_answer(query)
    db = _get_db(context)
    tg_id = int(update.effective_user.id)
    user = await db.fetchone("SELECT * FROM users WHERE telegram_id = ?", (tg_id,))
    if user is not None and user.get("is_blocked"):
        await helpers.render(
            query,
            "🚫 Akun kamu diblokir. Hubungi admin untuk informasi lebih lanjut.",
            None,
        )
        return
    lang = i18n.normalize((user or {}).get("lang"))
    parts = str(query.data or "").split(":")
    action = parts[1] if len(parts) > 1 else ""

    settings = await db.get_settings()
    kinds = _auto_kinds(settings)
    if not _manual_on(settings) and not kinds:
        await show_deposit(update, context, i18n.t(lang, "dep_disabled"))
        return

    if action == "amt" and len(parts) >= 3 and parts[2].isdigit():
        await _choose_method(update, context, int(parts[2]))
        return

    if action == "manual" and len(parts) >= 3 and parts[2].isdigit():
        await _new_deposit(update, context, int(parts[2]))
        return

    if action == "view" and len(parts) >= 3 and parts[2].isdigit():
        deposit = await deposits.get(db, int(parts[2]))
        if deposit is None or int(deposit["telegram_id"]) != tg_id:
            await show_deposit(update, context, i18n.t(lang, "dep_taken"))
            return
        minutes = _expire_minutes(settings)
        if (
            str(deposit["status"]) == deposits.STATUS_PENDING
            and not deposit.get("proof_file_id")
            and deposits.is_overdue(deposit, minutes)
        ):
            await deposits.expire_one(db, int(deposit["id"]))
            await show_deposit(update, context, i18n.t(lang, "dep_expired_note"))
            return
        if str(deposit["status"]) != deposits.STATUS_PENDING:
            state = i18n.t(
                lang, _STEPS.get(str(deposit["status"]), "dep_st_pending")
            )
            await show_deposit(update, context, state)
            return
        payment = await deposit_pay.get_payment(db, int(deposit["id"]))
        if payment is not None and str(payment["status"]) == "pending":
            await _show_auto(update, context, deposit, payment, lang)
            return
        await _show_request(update, context, deposit, lang)
        return

    if (
        action == "pay"
        and len(parts) >= 4
        and parts[2].isdigit()
        and parts[3] in kinds
    ):
        await _start_auto(update, context, int(parts[2]), parts[3])
        return

    if action == "check" and len(parts) >= 3 and parts[2].isdigit():
        await _check_auto(update, context, int(parts[2]))
        return

    if action == "custom":
        context.user_data["state"] = "dep_amount"
        low, high = _limits(settings)
        await helpers.render(
            query,
            i18n.t(lang, "dep_title")
            + "\n\n"
            + i18n.t(lang, "dep_custom_prompt")
            + "\n\n"
            + i18n.t(lang, "dep_minmax", min=format_rupiah(low), max=format_rupiah(high)),
            menus.back_menu(i18n.t(lang, "menu_home"), "m:home"),
        )
        return

    if action == "proof" and len(parts) >= 3 and parts[2].isdigit():
        deposit = await deposits.get(db, int(parts[2]))
        if deposit is None or int(deposit["telegram_id"]) != tg_id:
            await helpers.safe_answer(query, i18n.t(lang, "dep_taken"), True)
            return
        if str(deposit["status"]) != deposits.STATUS_PENDING:
            await helpers.safe_answer(query, i18n.t(lang, "dep_taken"), True)
            return
        context.user_data["deposit_proof_id"] = int(deposit["id"])
        context.user_data.pop("state", None)
        await helpers.render(
            query,
            i18n.t(lang, "dep_proof_prompt", code=esc(deposit["code"])),
            menus.deposit_request(lang, int(deposit["id"]), i18n.t(lang, "dep_cancel")),
        )
        return

    if action == "cancel" and len(parts) >= 3 and parts[2].isdigit():
        deposit_id = int(parts[2])
        target = await deposits.get(db, deposit_id)
        if target is None or int(target["telegram_id"]) != tg_id:
            await show_deposit(update, context, i18n.t(lang, "dep_taken"))
            return
        status = str(target["status"])
        if status == deposits.STATUS_CANCELED:
            await show_deposit(update, context, i18n.t(lang, "dep_canceled"))
            return
        if status != deposits.STATUS_PENDING:
            await show_deposit(
                update, context, i18n.t(lang, _STEPS.get(status, "dep_st_pending"))
            )
            return
        try:
            # Menutup tagihan gateway sekaligus membatalkan depositnya.
            await deposit_pay.close(db, deposit_id)
        except Exception:  # noqa: BLE001 - tagihan gateway boleh gagal ditutup
            logger.exception("Gagal menutup tagihan deposit %s", deposit_id)
        ok = await deposits.cancel(db, deposit_id, tg_id)
        if not ok:
            # Tagihan gateway mungkin sudah lebih dulu membatalkannya.
            current = await deposits.get(db, deposit_id)
            ok = str((current or {}).get("status") or "") == deposits.STATUS_CANCELED
        note = i18n.t(lang, "dep_canceled") if ok else i18n.t(lang, "dep_taken")
        await show_deposit(update, context, note)
        return

    if action in ("autooff", "manualoff"):
        key = "dep_auto_off" if action == "autooff" else "dep_manual_off"
        await _screen(
            update,
            context,
            i18n.t(lang, "dep_title") + "\n\n" + i18n.t(lang, key),
            menus.deposit_menu(
                lang,
                _presets(*_limits(settings)),
                await deposits.list_user(db, tg_id, 5),
            ),
        )
        return

    await show_deposit(update, context)


async def _render_admin_detail(query, db, deposit_id: int, note: str = "") -> None:
    """Tampilkan detail satu deposit untuk admin (dipakai view dan cek gateway)."""

    deposit = await deposits.get(db, int(deposit_id))
    if deposit is None:
        await helpers.render(
            query, "Deposit tidak ditemukan.", menus.back_admin_deposit()
        )
        return
    proof = "✅ ada" if deposit.get("proof_file_id") else "❌ belum ada"
    method = str(deposit.get("method") or "manual")
    method_text = "manual (transfer)" if method == "manual" else f"otomatis {method.upper()}"
    payment = await deposit_pay.get_payment(db, int(deposit["id"]))
    gateway_line = ""
    if payment is not None:
        gateway_line = (
            f"\nStatus gateway: <b>{esc(payment['status'])}</b>"
            f"{'/' + esc(payment.get('gateway_status')) if payment.get('gateway_status') else ''}"
        )
    head = f"✅ <b>{esc(note)}</b>\n\n" if note else ""
    await helpers.render(
        query,
        head
        + "💳 <b>Detail Deposit</b>\n\n"
        f"Kode: <code>{esc(deposit['code'])}</code>\n"
        f"Pengguna: <code>{int(deposit['telegram_id'])}</code>\n"
        f"Nominal: <b>{format_rupiah(deposit['amount'])}</b>\n"
        f"Metode: {esc(method_text)}\n"
        f"Status: <b>{esc(deposit['status'])}</b>\n"
        f"Bukti: {proof}{gateway_line}\n"
        f"Dibuat: {helpers.fmt_dt(deposit.get('created_at'))}",
        menus.deposit_admin(
            int(deposit["id"]),
            pending=str(deposit["status"]) == deposits.STATUS_PENDING,
            auto=payment is not None,
        ),
    )


async def cb_admin_deposit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Router admin: daftar deposit masuk dan persetujuan."""

    query = update.callback_query
    user_id = int(update.effective_user.id) if update.effective_user else 0
    if not is_admin(user_id):
        await helpers.safe_answer(query, "Akses ditolak. Menu ini hanya untuk admin.", True)
        return
    db = _get_db(context)
    if not await admins_service.has(db, user_id, "balance"):
        await helpers.safe_answer(
            query, "Akses ditolak. Kamu tidak punya hak untuk mengelola deposit.", True
        )
        return
    await helpers.safe_answer(query)
    parts = str(query.data or "").split(":")
    action = parts[1] if len(parts) > 1 else "list"

    if action == "check" and len(parts) >= 3 and parts[2].isdigit():
        deposit_id = int(parts[2])
        ok, message = await deposit_pay.check(db, context.bot, deposit_id)
        await _render_admin_detail(
            query, db, deposit_id, ("✅ " if ok else "⏳ ") + message
        )
        return

    if action in ("ok", "no") and len(parts) >= 3 and parts[2].isdigit():
        deposit_id = int(parts[2])
        if action == "ok":
            try:
                result = await deposits.approve(db, deposit_id, user_id)
            except Exception:  # noqa: BLE001 - tampilkan pesan yang jelas
                logger.exception("Persetujuan deposit %s gagal", deposit_id)
                result = None
            if result is None:
                await helpers.render(
                    query,
                    i18n.t("id", "dep_taken"),
                    menus.back_admin_deposit(),
                )
                return
            lang = await _lang_for(db, int(result["telegram_id"]))
            await notify.send(
                context.bot,
                int(result["telegram_id"]),
                i18n.t(
                    lang,
                    "dep_user_approved",
                    code=esc(result["code"]),
                    balance=format_rupiah(result.get("balance") or 0),
                ),
            )
            await db.audit(user_id, "deposit_approve", f"{deposit_id} {result['code']}")
            await helpers.render(
                query,
                "✅ Deposit disetujui.\n\n"
                f"Kode: <code>{esc(result['code'])}</code>\n"
                f"Pengguna: <code>{int(result['telegram_id'])}</code>\n"
                f"Nominal: <b>{format_rupiah(result['amount'])}</b>\n"
                f"Saldo baru: <b>{format_rupiah(result.get('balance') or 0)}</b>",
                menus.back_admin_deposit(),
            )
            return

        try:
            result = await deposits.reject(db, deposit_id, user_id)
        except Exception:  # noqa: BLE001
            logger.exception("Penolakan deposit %s gagal", deposit_id)
            result = None
        if result is None:
            await helpers.render(
                query, i18n.t("id", "dep_taken"), menus.back_admin_deposit()
            )
            return
        lang = await _lang_for(db, int(result["telegram_id"]))
        await notify.send(
            context.bot,
            int(result["telegram_id"]),
            i18n.t(lang, "dep_user_rejected", code=esc(result["code"])),
        )
        await db.audit(user_id, "deposit_reject", f"{deposit_id} {result['code']}")
        await helpers.render(
            query,
            "❌ Deposit ditolak. Saldo pengguna tidak berubah.\n\n"
            f"Kode: <code>{esc(result['code'])}</code>\n"
            f"Pengguna: <code>{int(result['telegram_id'])}</code>",
            menus.back_admin_deposit(),
        )
        return

    if action == "view" and len(parts) >= 3 and parts[2].isdigit():
        await _render_admin_detail(query, db, int(parts[2]))
        return

    rows = await deposits.list_pending(db, 10)
    if not rows:
        await helpers.render(
            query, "💳 <b>Deposit Masuk</b>\n\nTidak ada deposit yang menunggu.", menus.back_admin_deposit()
        )
        return
    lines = ["💳 <b>Deposit Masuk</b>", ""]
    for row in rows:
        method = str(row.get("method") or "manual")
        tag = "🏦" if method == "manual" else "⚡"
        lines.append(
            f"{tag} <code>{esc(row['code'])}</code> — {format_rupiah(row['amount'])}\n"
            f"  👤 <code>{int(row['telegram_id'])}</code> · {helpers.fmt_dt(row.get('created_at'))}"
        )
    lines.extend(["", "Pilih deposit untuk diperiksa bukti dan nominalnya."])
    await helpers.render(query, "\n".join(lines), menus.deposit_admin_list(rows))


__all__ = [
    "cb_admin_deposit",
    "cb_deposit",
    "handle_amount_text",
    "handle_proof_photo",
    "show_deposit",
]
