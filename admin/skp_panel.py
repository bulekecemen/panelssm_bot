"""Panel admin SekaliPay Reseller (katalog, markup, saldo, pesanan, webhook)."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from telegram import Update
from telegram.ext import ContextTypes

from keyboards import admin_kb
from services import skp
from utils import helpers, secretbox
from utils.helpers import esc, format_rupiah, utc_iso

logger = logging.getLogger(__name__)


def _db(context: ContextTypes.DEFAULT_TYPE):
    return context.application.bot_data["db"]


def _menu() -> "Any":
    return admin_kb.kb(
        [
            [admin_kb.btn("🔑 API Key Reseller", "adm:skpc:key", style="primary")],
            [admin_kb.btn("🔗 Callback URL", "adm:skpc:callback", style="primary")],
            [admin_kb.btn("🧪 Tes Koneksi", "adm:skpc:test", style="success")],
            [admin_kb.btn("🔄 Sinkronkan Katalog", "adm:skpc:sync", style="success")],
            [admin_kb.btn("💲 Markup Harga", "adm:skpc:markup", style="primary")],
            [admin_kb.btn("📂 Kategori & Tombol", "adm:skpc:kat", style="primary")],
            [admin_kb.btn("🧩 Kelompok Katalog", "adm:skpc:grup", style="primary")],
            [admin_kb.btn("💰 Saldo & Mutasi", "adm:skpc:saldo", style="primary")],
            [admin_kb.btn("🧾 Pesanan SKP", "adm:skpc:o", style="primary")],
            [admin_kb.btn("🪝 Webhook API", "adm:skpc:web", style="primary")],
            [admin_kb.btn("📖 Cara Kerja", "adm:skpc:cara", style="primary")],
            [admin_kb.btn("⬅️ Admin", "adm:home", style="primary")],
        ]
    )


async def _status(db) -> str:
    configured = await skp.is_configured(db)
    summary = await skp.catalog_summary(db)
    key = await skp.api_key(db)
    settings = await db.get_settings()
    callback = await skp.callback_url(db, settings)
    last = str(await db.get_setting("skp_status", "") or "")
    lines = [
        "🛒 <b>SEKALIPAY RESELLER</b>",
        "",
        f"API key: {'✅ tersimpan' if key else '❌ belum diisi'}",
        f"Katalog: {summary['categories']} kategori, {summary['products']} produk, "
        f"{summary['variants']} varian",
        f"Sinkron terakhir: {esc(summary['synced_at'] or '-')}",
        f"Tes koneksi terakhir: {esc(last or '-')}",
        f"Callback URL: <code>{esc(callback or 'belum diatur')}</code>",
        "",
        "Pembeli membayar lewat channel top up reseller (QRIS/VA/e-wallet). "
        "Pesanan dikirim otomatis setelah kredit top up masuk.",
    ]
    if not configured:
        lines.append("\n⚠️ Isi API key reseller dulu, lalu tekan Tes Koneksi.")
    return "\n".join(lines)


async def route(update: Update, context: ContextTypes.DEFAULT_TYPE, args: "list[str]") -> None:
    db = _db(context)
    query = update.callback_query
    action = args[0] if args else "home"

    if action == "home":
        await helpers.render(query, await _status(db), _menu())
        return

    if action in ("key", "callback"):
        kinds = {
            "key": (
                "skp_key",
                "🔑 <b>API Key SekaliPay Reseller</b>\n\n"
                "Kirim API key dari dashboard reseller SekaliPay. Key disimpan "
                "terenkripsi dan tidak ditampilkan lagi.",
            ),
            "callback": (
                "skp_callback",
                "🔗 <b>Callback URL</b>\n\n"
                "Kirim URL publik, contoh "
                "<code>https://pay.domainanda.com/webhook/sekalipay/orders</code>.",
            ),
        }
        kind, text = kinds[action]
        context.user_data["admin_input"] = {"kind": kind}
        context.user_data["state"] = "admin_input"
        await helpers.render(
            query,
            text + "\n\nKetik /cancel untuk membatalkan.",
            admin_kb.back_admin("adm:skpc", "⬅️ SEKALIPAY RESELLER"),
        )
        return

    if action == "test":
        await helpers.safe_answer(query, "Menguji koneksi…")
        ok, message = await skp.check_connection(db)
        await helpers.render(
            query,
            ("✅ <b>Tes Koneksi Berhasil</b>\n\n" if ok else "❌ <b>Tes Koneksi Gagal</b>\n\n")
            + esc(message),
            admin_kb.back_admin("adm:skpc", "⬅️ SEKALIPAY RESELLER"),
        )
        return

    if action == "sync":
        await helpers.safe_answer(query, "Menyinkronkan katalog…")
        if not await skp.is_configured(db):
            await helpers.render(
                query,
                "❌ API key reseller belum diisi.",
                admin_kb.back_admin("adm:skpc", "⬅️ SEKALIPAY RESELLER"),
            )
            return
        try:
            result = await skp.sync_catalog(db, full=True)
        except Exception as exc:  # noqa: BLE001 - tampilkan pesan aman
            await helpers.render(
                query,
                "❌ <b>Sinkronisasi gagal</b>\n\n" + esc(skp.error_message(exc)),
                admin_kb.back_admin("adm:skpc", "⬅️ SEKALIPAY RESELLER"),
            )
            return
        await db.audit(int(update.effective_user.id), "skp_sync", str(result))
        await helpers.render(
            query,
            "✅ <b>Katalog disinkronkan</b>\n\n"
            f"Kategori: {result['categories']}\n"
            f"Produk: {result['products']}\n"
            f"Varian: {result['variants']}",
            admin_kb.back_admin("adm:skpc", "⬅️ SEKALIPAY RESELLER"),
        )
        return

    if action == "markup":
        settings = await db.get_settings()
        percent = settings.get("skp_markup_percent") or "0"
        fixed = settings.get("skp_markup_fixed") or "0"
        rows = [
            [admin_kb.btn("✏️ Markup Persen Global", "adm:skpc:pct", style="primary")],
            [admin_kb.btn("✏️ Markup Nominal Global", "adm:skpc:fixed", style="primary")],
            [admin_kb.btn("⬅️ SEKALIPAY RESELLER", "adm:skpc", style="primary")],
        ]
        await helpers.render(
            query,
            "💲 <b>Markup Harga Jual</b>\n\n"
            f"Persen global: <b>{esc(percent)}%</b>\n"
            f"Nominal global: <b>{format_rupiah(fixed)}</b>\n\n"
            "Harga jual = harga modal + markup. Markup kategori (bila diisi) "
            "mengalahkan markup global.",
            admin_kb.kb(rows),
        )
        return

    if action in ("pct", "fixed"):
        kind = "skp_pct" if action == "pct" else "skp_fixed"
        context.user_data["admin_input"] = {"kind": kind}
        context.user_data["state"] = "admin_input"
        hint = "persen, contoh 20" if action == "pct" else "nominal rupiah, contoh 500"
        await helpers.render(
            query,
            f"💲 Kirim markup {hint}.",
            admin_kb.back_admin("adm:skpc:markup", "⬅️ MARKUP"),
        )
        return

    if action == "grup":
        rows_data = await db.fetchall(
            "SELECT c.id, c.name, c.group_key, c.is_active, "
            "COUNT(v.id) AS total FROM skp_categories c "
            "LEFT JOIN skp_products p ON p.category_key = c.api_id "
            "LEFT JOIN skp_variants v ON v.product_id = p.id "
            "AND v.status = 'active' GROUP BY c.id "
            "ORDER BY CASE WHEN c.group_key = '' OR c.group_key IS NULL "
            "THEN 1 ELSE 0 END, c.group_key, c.name"
        )
        lines = ["🧩 <b>Kelompok Katalog</b>", ""]
        if not rows_data:
            lines.append("Belum ada kategori. Tekan Sinkronkan Katalog.")
        unmapped = 0
        for row in rows_data:
            info = skp.group_info(str(row.get("group_key") or ""))
            if info:
                lines.append(
                    f"✅ {esc(row['name'])} → {esc(info['label'])} "
                    f"({int(row.get('total') or 0)})"
                )
            else:
                unmapped += 1
                lines.append(
                    f"❗ {esc(row['name'])} → <b>LAINNYA</b> "
                    f"({int(row.get('total') or 0)})"
                )
        lines.append("")
        present = {
            str(row["key"]): int(row["total"] or 0) for row in await skp.catalog_groups(db)
        }
        lines.append("<b>Status kelompok:</b>")
        for key in skp.GROUP_ORDER:
            info = skp.group_info(key)
            if not info:
                continue
            total = present.get(key, 0)
            mark = "✅" if total else "⭕"
            lines.append(f"{mark} {esc(info['label'])}: {total} varian")
        lines.append("")
        if unmapped:
            lines.append(
                f"{unmapped} kategori belum terpetakan. Kirim daftar nama di atas "
                "agar kata kunci kelompok ditambah."
            )
        else:
            lines.append(f"Semua kategori sudah masuk {len(skp.CATALOG_GROUPS)} kelompok.")
        await helpers.render(
            query,
            "\n".join(lines)[:3900],
            admin_kb.kb(
                [
                    [admin_kb.btn("🔄 Sinkronkan", "adm:skpc:sync", style="success")],
                    [admin_kb.btn("⬅️ SEKALIPAY RESELLER", "adm:skpc", style="primary")],
                ]
            ),
        )
        return

    if action == "kat":
        rows_data = await db.fetchall(
            "SELECT * FROM skp_categories ORDER BY sort_order ASC, name ASC LIMIT 20"
        )
        buttons: "list[list[Any]]" = []
        for row in rows_data:
            mark = "✅" if row["is_active"] else "🚫"
            buttons.append(
                [
                    admin_kb.btn(
                        f"{mark} {row['emoji']} {row['button_label'] or row['name']}"[:60],
                        f"adm:skpc:kt:{row['id']}",
                        style="primary",
                    ),
                    admin_kb.btn("✏️", f"adm:skpc:kl:{row['id']}", style="success"),
                ]
            )
        buttons.append(
            [admin_kb.btn("⬅️ SEKALIPAY RESELLER", "adm:skpc", style="primary")]
        )
        await helpers.render(
            query,
            "📂 <b>Kategori & Tombol</b>\n\n"
            "Tekan nama untuk aktif/nonaktif. Tekan ✏️ untuk mengubah teks tombol.\n"
            "Urutan mengikuti 8 kelompok: Aplikasi Premium, Game, E-Wallet, "
            "Nokos / Nomor Virtual, Top Up & Digital Services, Voucher, SMM, "
            "Tagihan (PPOB).\n"
            "Lihat pemetaan di tombol 🧩 Kelompok Katalog.",
            admin_kb.kb(buttons),
        )
        return

    if action == "kt" and len(args) >= 2 and args[1].isdigit():
        await db.execute(
            "UPDATE skp_categories SET is_active = 1 - is_active, updated_at = ? WHERE id = ?",
            (utc_iso(), int(args[1])),
        )
        await route(update, context, ["kat"])
        return

    if action == "kl" and len(args) >= 2 and args[1].isdigit():
        context.user_data["admin_input"] = {"kind": "skp_label", "id": int(args[1])}
        context.user_data["state"] = "admin_input"
        await helpers.render(
            query,
            "✏️ Kirim teks tombol kategori, contoh <b>🎮 TOP UP GAME</b>.",
            admin_kb.back_admin("adm:skpc:kat", "⬅️ KATEGORI"),
        )
        return

    if action == "saldo":
        await helpers.safe_answer(query, "Mengambil saldo…")
        try:
            client = await skp.build_client(db)
            try:
                balance = await asyncio.to_thread(client.balance)
                channels = await asyncio.to_thread(client.channels)
                mutations = await asyncio.to_thread(client.mutations, 1, 5)
            finally:
                client.close()
        except Exception as exc:  # noqa: BLE001
            await helpers.render(
                query,
                "❌ <b>Saldo gagal dimuat</b>\n\n" + esc(skp.error_message(exc)),
                admin_kb.back_admin("adm:skpc", "⬅️ SEKALIPAY RESELLER"),
            )
            return
        lines = [
            "💰 <b>SALDO RESELLER</b>",
            "",
            f"Saldo: <b>{format_rupiah(balance)}</b>",
            "",
            f"Channel top up ({len(channels)}):",
        ]
        for row in channels[:15]:
            status = str(row.get("status") or "").lower()
            mark = "aktif" if status == "on" else "tidak tersedia"
            lines.append(
                f"• {esc(row.get('name'))} — {esc(row.get('service'))} "
                f"(min {format_rupiah(row.get('minimum') or 0)}, {mark})"
            )
        if not channels:
            lines.append("• (API tidak mengirim channel)")
        lines.append("")
        lines.append("Mutasi terakhir:")
        for row in mutations.get("data") or []:
            if not isinstance(row, dict):
                continue
            lines.append(
                f"• {esc(row.get('type'))} {esc(row.get('direction'))} "
                f"{format_rupiah(row.get('amount'))} → {format_rupiah(row.get('balance_after'))}"
            )
        pending = await db.fetchall(
            "SELECT ref_id, code, amount, price, status, created_at FROM skp_topups "
            "WHERE status IN ('pending', 'awaiting_payment') "
            "ORDER BY id DESC LIMIT 5"
        )
        rows: "list[list[Any]]" = []
        if pending:
            lines.append("")
            lines.append("Top up menunggu pembayaran:")
            for row in pending:
                ref_id = str(row.get("ref_id") or "")
                lines.append(
                    f"• <code>{esc(ref_id)}</code> — {esc(row.get('code'))} "
                    f"{format_rupiah(row.get('amount'))}"
                )
                rows.append(
                    [
                        admin_kb.btn(
                            f"🔄 Cek {row.get('code')} {format_rupiah(row.get('amount'))}"[:60],
                            f"adm:skpc:tus:{ref_id}",
                            style="primary",
                        )
                    ]
                )
        else:
            lines.append("")
            lines.append("Tidak ada top up yang menunggu pembayaran.")
        rows.append([admin_kb.btn("➕ Top Up Saldo Reseller", "adm:skpc:tu", style="success")])
        rows.append([admin_kb.btn("⬅️ SEKALIPAY RESELLER", "adm:skpc", style="primary")])
        await helpers.render(query, "\n".join(lines), admin_kb.kb(rows))
        return

    if action == "tu":
        await helpers.safe_answer(query, "Mengambil channel…")
        try:
            client = await skp.build_client(db)
            try:
                channels = await asyncio.to_thread(client.channels)
            finally:
                client.close()
        except Exception as exc:  # noqa: BLE001
            await helpers.render(
                query,
                "❌ Channel top up gagal dimuat: " + esc(skp.error_message(exc)),
                admin_kb.back_admin("adm:skpc:saldo", "⬅️ SALDO"),
            )
            return
        order_id = args[1] if len(args) > 1 and args[1].isdigit() else ""
        buttons: "list[list[Any]]" = []
        for row in channels:
            if str(row.get("status") or "").lower() != "on":
                continue
            data = f"adm:skpc:tuc:{row.get('service')}"
            if order_id:
                data += f":{order_id}"
            buttons.append(
                [
                    admin_kb.btn(
                        f"{row.get('name')} (min {format_rupiah(row.get('minimum') or 0)})"[:60],
                        data,
                        style="primary",
                    )
                ]
            )
        back = f"adm:skpc:od:{order_id}" if order_id else "adm:skpc:saldo"
        back_label = "⬅️ PESANAN" if order_id else "⬅️ SALDO"
        buttons.append([admin_kb.btn(back_label, back, style="primary")])
        text = "➕ <b>Top Up Saldo Reseller</b>\n\nPilih channel pembayaran yang aktif:"
        if order_id:
            text += (
                f"\n\nUntuk pesanan #{esc(order_id)}. Setelah saldo masuk, "
                "pesanan dikirim otomatis."
            )
        await helpers.render(query, text, admin_kb.kb(buttons))
        return

    if action == "tuc" and len(args) >= 2:
        code = args[1]
        order_id = args[2] if len(args) > 2 and args[2].isdigit() else ""
        context.user_data["admin_input"] = {
            "kind": "skp_topup",
            "code": code,
            "order_id": int(order_id) if order_id else None,
        }
        context.user_data["state"] = "admin_input"
        back = f"adm:skpc:tu:{order_id}" if order_id else "adm:skpc:saldo"
        await helpers.render(
            query,
            "➕ <b>Top Up Saldo Reseller</b>\n\n"
            f"Channel: <code>{esc(code)}</code>\n"
            "Kirim nominal top up rupiah, contoh <b>100000</b>.",
            admin_kb.back_admin(back, "⬅️ KEMBALI"),
        )
        return

    if action == "tus" and len(args) >= 2:
        await helpers.safe_answer(query, "Memeriksa pembayaran…")
        try:
            status, message = await skp.check_topup(db, args[1], context.bot)
        except Exception as exc:  # noqa: BLE001
            status, message = "error", skp.error_message(exc)
        icon = "✅" if status == "paid" else ("❌" if status != "pending" else "⏳")
        row = await skp.get_topup(db, args[1]) or {}
        link = str(row.get("payment_link") or "").strip()
        qr_link = str(row.get("qr_link") or "").strip()
        extra = ""
        if status == "pending":
            if link:
                extra = f"\n\nLink bayar:\n{esc(link)}"
            elif qr_link:
                extra = f"\n\nQR / Link:\n{esc(qr_link)}"
            else:
                extra = "\n\n⚠️ Link/QR belum siap. Coba lagi beberapa saat."
        photo = (qr_link or None) if status == "pending" else None
        await helpers.render(
            query,
            f"{icon} <b>Status Top Up</b>\n\nref_id: <code>{esc(args[1])}</code>\n"
            f"{esc(message)}{extra}",
            admin_kb.kb(
                [
                    [admin_kb.btn("🔄 Cek Lagi", f"adm:skpc:tus:{args[1]}", style="primary")],
                    [admin_kb.btn("⬅️ SALDO", "adm:skpc:saldo", style="primary")],
                ]
            ),
            photo=photo,
        )
        return

    if action == "web":
        await helpers.safe_answer(query, "Membaca konfigurasi…")
        try:
            client = await skp.build_client(db)
            try:
                config = await asyncio.to_thread(client.webhook_config)
            finally:
                client.close()
        except Exception as exc:  # noqa: BLE001
            config = {}
            text = "⚠️ " + esc(skp.error_message(exc)) + "\n\n"
        else:
            text = ""
        rows = [
            [admin_kb.btn("📤 Daftarkan Callback URL", "adm:skpc:webset", style="success")],
            [admin_kb.btn("🧪 Kirim Test Webhook", "adm:skpc:webtest", style="primary")],
            [admin_kb.btn("⬅️ SEKALIPAY RESELLER", "adm:skpc", style="primary")],
        ]
        await helpers.render(
            query,
            text
            + "🪝 <b>Webhook Reseller</b>\n\n"
            f"Konfigurasi SekaliPay:\n<code>{esc(json.dumps(config, ensure_ascii=False)[:900])}</code>",
            admin_kb.kb(rows),
        )
        return

    if action == "webset":
        settings = await db.get_settings()
        url = await skp.callback_url(db, settings)
        if not url:
            await helpers.render(
                query,
                "❌ Callback URL belum diatur. Isi lewat tombol Callback URL.",
                admin_kb.back_admin("adm:skpc", "⬅️ SEKALIPAY RESELLER"),
            )
            return
        try:
            client = await skp.build_client(db)
            try:
                await asyncio.to_thread(client.set_webhook, url, True)
            finally:
                client.close()
        except Exception as exc:  # noqa: BLE001
            await helpers.render(
                query,
                "❌ Gagal mendaftarkan webhook: " + esc(skp.error_message(exc)),
                admin_kb.back_admin("adm:skpc", "⬅️ SEKALIPAY RESELLER"),
            )
            return
        await helpers.render(
            query,
            f"✅ Callback URL didaftarkan:\n<code>{esc(url)}</code>",
            admin_kb.back_admin("adm:skpc", "⬅️ SEKALIPAY RESELLER"),
        )
        return

    if action == "webtest":
        try:
            client = await skp.build_client(db)
            try:
                result = await asyncio.to_thread(client.test_webhook)
            finally:
                client.close()
        except Exception as exc:  # noqa: BLE001
            await helpers.render(
                query,
                "❌ Test webhook gagal: " + esc(skp.error_message(exc)),
                admin_kb.back_admin("adm:skpc", "⬅️ SEKALIPAY RESELLER"),
            )
            return
        await helpers.render(
            query,
            "✅ Test webhook diminta.\n\n"
            f"<code>{esc(json.dumps(result, ensure_ascii=False)[:600])}</code>",
            admin_kb.back_admin("adm:skpc", "⬅️ SEKALIPAY RESELLER"),
        )
        return

    if action == "cara":
        await helpers.render(
            query,
            "📖 <b>Cara Kerja SekaliPay Reseller</b>\n\n"
            "1. Isi API key reseller (tanpa secret key / signature).\n"
            "2. Daftarkan callback lalu aktifkan webhook.\n"
            "3. Sinkronkan katalog.\n"
            "4. Atur markup harga jual.\n"
            "5. Pembeli memilih channel top up (QRIS/VA/e-wallet) di katalog.\n"
            "6. Bot membuat invoice POST /v1/balance sebesar harga pesanan. "
            "Job 25 detik memantau GET /v1/balance/mutations.\n"
            "7. Saat kredit topup masuk, pesanan langsung dikirim ke "
            "POST /v1/trx memakai saldo reseller. Transfer manual tetap bisa "
            "dipakai.\n"
            "8. Hasil (lisensi/SN/SMM) dikirim ke pembeli lewat webhook.\n\n"
            "Autentikasi hanya header X-APIKEY. Tidak ada secret key, "
            "signature, atau HMAC. API key gateway merchant (mk_...) tidak "
            "dipakai.\n\n"
            "IP publik server harus masuk whitelist di dashboard SekaliPay.",
            admin_kb.back_admin("adm:skpc", "⬅️ SEKALIPAY RESELLER"),
        )
        return

    if action == "o":
        rows_data = await db.fetchall(
            "SELECT * FROM skp_orders WHERE status NOT IN ('completed','canceled','failed','refunded') "
            "ORDER BY created_at DESC LIMIT 10"
        )
        buttons: "list[list[Any]]" = []
        for row in rows_data:
            buttons.append(
                [
                    admin_kb.btn(
                        f"{row['invoice']} — {row['status']}"[:64],
                        f"adm:skpc:od:{row['id']}",
                        style="primary",
                    )
                ]
            )
        buttons.append([admin_kb.btn("⬅️ SEKALIPAY RESELLER", "adm:skpc", style="primary")])
        await helpers.render(
            query,
            "🧾 <b>Pesanan SKP aktif</b>\n\nPilih pesanan untuk detail & tindakan.",
            admin_kb.kb(buttons),
        )
        return

    if action == "od" and len(args) >= 2 and args[1].isdigit():
        await _show_order(query, db, int(args[1]))
        return

    if action == "paid" and len(args) >= 2 and args[1].isdigit():
        await helpers.safe_answer(query, "Mengirim pesanan ke SekaliPay…")
        order_id = int(args[1])
        await db.execute(
            "UPDATE skp_orders SET status = 'paid', paid_at = ?, updated_at = ? WHERE id = ?",
            (utc_iso(), utc_iso(), order_id),
        )
        await db.audit(int(update.effective_user.id), "skp_paid", str(order_id))
        ok, message = await skp.submit_order(context.bot, db, order_id)
        await helpers.render(
            query,
            ("✅ " if ok else "⚠️ ") + esc(message),
            admin_kb.back_admin(f"adm:skpc:od:{order_id}", "⬅️ PESANAN"),
        )
        return

    if action == "kirim" and len(args) >= 2 and args[1].isdigit():
        await helpers.safe_answer(query, "Mengirim ulang…")
        ok, message = await skp.submit_order(context.bot, db, int(args[1]))
        await helpers.render(
            query,
            ("✅ " if ok else "⚠️ ") + esc(message),
            admin_kb.back_admin(f"adm:skpc:od:{args[1]}", "⬅️ PESANAN"),
        )
        return

    if action == "cek" and len(args) >= 2 and args[1].isdigit():
        await helpers.safe_answer(query, "Memeriksa status…")
        ok, message = await skp.refresh_order(context.bot, db, int(args[1]))
        await helpers.render(
            query,
            ("✅ " if ok else "⚠️ ") + esc(message),
            admin_kb.back_admin(f"adm:skpc:od:{args[1]}", "⬅️ PESANAN"),
        )
        return

    if action == "batal" and len(args) >= 2 and args[1].isdigit():
        message = await skp.cancel_order(db, int(args[1]), by_admin=True)
        await helpers.render(
            query,
            "ℹ️ " + esc(message),
            admin_kb.back_admin(f"adm:skpc:od:{args[1]}", "⬅️ PESANAN"),
        )
        return

    await helpers.render(query, await _status(db), _menu())


async def _show_order(query, db, order_id: int) -> None:
    order = await skp.get_order(db, order_id)
    if not order:
        await helpers.render(
            query, "❌ Pesanan tidak ditemukan.", admin_kb.back_admin("adm:skpc:o", "⬅️ PESANAN")
        )
        return
    target = json.loads(order.get("target") or "{}")
    topup = await db.fetchone(
        "SELECT * FROM skp_topups WHERE order_id = ? ORDER BY id DESC LIMIT 1",
        (int(order_id),),
    )
    lines = [
        "🧾 <b>DETAIL PESANAN SKP</b>",
        "",
        f"Invoice: <code>{esc(order['invoice'])}</code>",
        f"ref_id: <code>{esc(order['ref_id'])}</code>",
        f"Pembeli: <code>{order['user_telegram_id']}</code>",
        f"Produk: {esc(order['product_name'])}",
        f"Varian: {esc(order['variant_name'])}",
        f"Item ID: <code>{esc(order['item_id'])}</code>",
        f"Target: <code>{esc(json.dumps(target, ensure_ascii=False))}</code>",
        f"Modal: {format_rupiah(order['cost_price'])}",
        f"Harga jual: {format_rupiah(order['sell_price'])}",
        f"Status: <b>{esc(order['status'])}</b>",
        f"Status SekaliPay: {esc(order.get('trx_status') or '-')}",
        f"Invoice SekaliPay: {esc(order.get('sekalipay_invoice') or '-')}",
    ]
    if topup:
        lines.append(
            f"Top up: {esc(topup.get('code'))} "
            f"{format_rupiah(topup.get('amount'))} ({esc(topup.get('status'))})"
        )
    if order.get("result_text"):
        lines.extend(["", esc(order["result_text"])[:1500]])
    rows = []
    if order["status"] in ("waiting_payment", "waiting_verification"):
        rows.append(
            [admin_kb.btn("✅ Tandai Lunas & Kirim", f"adm:skpc:paid:{order_id}", style="success")]
        )
    if order["status"] in ("submit_failed", "processing", "submitting"):
        rows.append([admin_kb.btn("🔄 Cek Status", f"adm:skpc:cek:{order_id}", style="primary")])
    if order["status"] == "submit_failed":
        rows.append([admin_kb.btn("📤 Kirim Ulang", f"adm:skpc:kirim:{order_id}", style="success")])
    if order["status"] in ("waiting_payment", "submit_failed"):
        rows.append(
            [admin_kb.btn("💳 Top Up Saldo", f"adm:skpc:tu:{order_id}", style="primary")]
        )
    if order["status"] not in skp.FINAL_STATUSES:
        rows.append([admin_kb.btn("❌ Batalkan", f"adm:skpc:batal:{order_id}", style="danger")])
    rows.append([admin_kb.btn("⬅️ PESANAN", "adm:skpc:o", style="primary")])
    await helpers.render(query, "\n".join(lines), admin_kb.kb(rows))


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    pending = context.user_data.get("admin_input") or {}
    kind = str(pending.get("kind") or "")
    if not kind.startswith("skp_"):
        return False
    db = _db(context)
    text = (update.effective_message.text or "").strip()
    uid = int(update.effective_user.id)

    async def done(message: str, back: str = "adm:skpc") -> None:
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        await update.effective_message.reply_text(
            "✅ " + message,
            reply_markup=admin_kb.back_admin(back, "⬅️ KEMBALI"),
            parse_mode="HTML",
        )
        await db.audit(uid, kind, message[:200])

    if kind == "skp_key":
        if len(text) < 8 or " " in text:
            await update.effective_message.reply_text("❌ API key tidak valid.")
            return True
        await db.set_setting("skp_api_key", secretbox.seal(text))
        await db.set_setting("skp_status", "")
        await done("API key SekaliPay Reseller disimpan.")
        try:
            await update.effective_message.delete()
        except Exception:  # noqa: BLE001 - hapus pesan rahasia bila mungkin
            pass
        return True

    if kind == "skp_callback":
        if not text.startswith("https://"):
            await update.effective_message.reply_text("❌ URL harus memakai https.")
            return True
        await db.set_setting("skp_callback_url", text[:400])
        await done("Callback URL disimpan.")
        return True

    if kind in ("skp_pct", "skp_fixed"):
        try:
            value = float(text.replace(",", "."))
        except ValueError:
            await update.effective_message.reply_text("❌ Angka tidak valid.")
            return True
        if value < 0:
            await update.effective_message.reply_text("❌ Nilai tidak boleh negatif.")
            return True
        key = "skp_markup_percent" if kind == "skp_pct" else "skp_markup_fixed"
        await db.set_setting(key, str(value).rstrip("0").rstrip(".") or "0")
        await done("Markup disimpan.", "adm:skpc:markup")
        return True

    if kind == "skp_topup":
        try:
            amount = int(text.replace(".", "").replace(",", ""))
        except ValueError:
            await update.effective_message.reply_text("❌ Nominal tidak valid.")
            return True
        if amount <= 0:
            await update.effective_message.reply_text("❌ Nominal tidak valid.")
            return True
        # Batas minimum/maksimum dicek dari channel SekaliPay, bukan angka tetap.
        code = str(pending.get("code") or "")
        order_id = pending.get("order_id")
        try:
            data = await skp.create_topup(db, code, amount, order_id, uid)
        except Exception as exc:  # noqa: BLE001
            await update.effective_message.reply_text(
                "❌ Top up gagal: " + skp.error_message(exc)
            )
            return True
        context.user_data.pop("admin_input", None)
        context.user_data.pop("state", None)
        reference = str(data.get("ref_id") or "")
        lines = [
            "✅ <b>Tagihan top up dibuat</b>",
            "",
            f"ref_id: <code>{esc(reference)}</code>",
            f"Total bayar: <b>{format_rupiah(data.get('amount') or amount)}</b>",
            f"Masuk saldo: {format_rupiah(data.get('price') or amount)}",
            f"Biaya: {format_rupiah(data.get('fees') or 0)}",
            f"Kedaluwarsa: {esc(data.get('expired_at') or '-')}",
        ]
        link = (
            data.get("payment_link")
            or data.get("payment_url")
            or data.get("qr_link")
        )
        if link:
            lines.append(f"Link bayar: {esc(link)}")
        else:
            lines.append(
                "⚠️ Link/QR belum tersedia setelah beberapa kali coba. "
                "Invoice tetap pending dengan ref_id ini. Jangan buat invoice "
                "baru; tekan 🔄 Cek Pembayaran beberapa saat lagi."
            )
        if order_id:
            lines.append(
                f"Pesanan #{order_id} dikirim otomatis setelah saldo masuk."
            )
        rows = [[admin_kb.btn("🔄 Cek Pembayaran", f"adm:skpc:tus:{reference}", style="primary")]]
        back = f"adm:skpc:od:{order_id}" if order_id else "adm:skpc:saldo"
        rows.append([admin_kb.btn("⬅️ KEMBALI", back, style="primary")])
        await update.effective_message.reply_text(
            "\n".join(lines),
            reply_markup=admin_kb.kb(rows),
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
        return True

    if kind == "skp_label":
        category_id = int(pending.get("id") or 0)
        if not text or len(text) > 40:
            await update.effective_message.reply_text("❌ Teks 1 - 40 karakter.")
            return True
        await db.execute(
            "UPDATE skp_categories SET button_label = ?, updated_at = ? WHERE id = ?",
            (text, utc_iso(), category_id),
        )
        await done("Teks tombol kategori disimpan.", "adm:skpc:kat")
        return True

    return False
