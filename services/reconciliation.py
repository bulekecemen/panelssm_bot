"""Rekonsiliasi pembayaran DOKU vs. data internal.

Dipakai oleh job berkala dan (opsional) perintah admin. Semua perubahan
ditulis lewat ``orders.confirm_online_payment`` / ``nokos`` yang idempoten,
sehingga aman dijalankan berulang.
"""

from __future__ import annotations

import logging

from services import doku, nokos as nokos_service, orders as order_service

logger = logging.getLogger(__name__)


async def reconcile_doku(db, bot) -> dict[str, int]:
    """Cocokkan status DOKU dengan order internal.

    Mengembalikan ringkasan jumlah yang diperiksa/dikonfirmasi/ditemukan
    selisih. Notifikasi admin dikirim bila ada selisih nominal atau status
    yang tidak cocok.
    """

    summary = {
        "checked": 0,
        "confirmed": 0,
        "amount_mismatch": 0,
        "status_mismatch": 0,
    }

    settings = await db.get_settings()
    if not doku.is_enabled(settings):
        return summary

    for table, service in (
        ("orders", order_service),
        ("nokos_orders", nokos_service),
    ):
        # 1) pending_payment yang punya link/VA DOKU -> cek & konfirmasi bila lunas.
        rows = await db.fetchall(
            f"SELECT * FROM {table} WHERE payment_status = 'pending_payment' "
            "AND ((payment_url IS NOT NULL AND payment_url <> '') "
            "OR (payment_va IS NOT NULL AND payment_va <> ''))"
        )
        for row in rows:
            summary["checked"] += 1
            try:
                result = await doku.check_payment(db, row)
            except doku.DokuError as exc:
                logger.info("Rekonsiliasi DOKU %s: %s", row["invoice"], exc)
                continue
            except Exception:  # noqa: BLE001
                logger.exception("Rekonsiliasi DOKU %s gagal.", row["invoice"])
                continue

            status = result.get("status")
            if status in doku.PAID_STATUSES:
                paid_amount = result.get("amount")
                if paid_amount is not None and int(paid_amount) != int(
                    row["total_price"]
                ):
                    summary["amount_mismatch"] += 1
                    await db.audit(
                        None,
                        "doku_amount_mismatch",
                        f"{row['invoice']} doku={paid_amount} order={row['total_price']}",
                    )
                    continue
                try:
                    ok, _ = await service.confirm_online_payment(
                        bot, db, int(row["id"]), "DOKU Checkout (reconcile)"
                    )
                    if ok:
                        summary["confirmed"] += 1
                except Exception:  # noqa: BLE001
                    logger.exception(
                        "Gagal konfirmasi online %s saat rekonsiliasi.", row["invoice"]
                    )
            else:
                # DOKU belum lunas; tidak ada tindakan.
                pass

        # 2) awaiting_verification -> jika DOKU sudah lunas, auto-konfirmasi.
        rows = await db.fetchall(
            f"SELECT * FROM {table} WHERE payment_status = 'awaiting_verification' "
            "AND ((payment_url IS NOT NULL AND payment_url <> '') "
            "OR (payment_va IS NOT NULL AND payment_va <> ''))"
        )
        for row in rows:
            summary["checked"] += 1
            try:
                result = await doku.check_payment(db, row)
            except Exception:  # noqa: BLE001
                logger.exception("Rekonsiliasi DOKU %s gagal.", row["invoice"])
                continue
            if result.get("status") in doku.PAID_STATUSES:
                paid_amount = result.get("amount")
                if paid_amount is not None and int(paid_amount) != int(
                    row["total_price"]
                ):
                    summary["amount_mismatch"] += 1
                    continue
                try:
                    ok, _ = await service.confirm_online_payment(
                        bot, db, int(row["id"]), "DOKU Checkout (reconcile)"
                    )
                    if ok:
                        summary["confirmed"] += 1
                except Exception:  # noqa: BLE001
                    logger.exception(
                        "Gagal konfirmasi online %s saat rekonsiliasi.", row["invoice"]
                    )

        # 3) paid -> verifikasi DOKU masih SUCCESS; bila tidak, catat selisih.
        rows = await db.fetchall(
            f"SELECT * FROM {table} WHERE payment_status = 'paid' "
            "AND payment_ref IS NOT NULL AND payment_ref <> ''"
        )
        for row in rows[:50]:
            summary["checked"] += 1
            try:
                result = await doku.check_payment(db, row)
            except Exception:  # noqa: BLE001
                logger.exception("Rekonsiliasi DOKU %s gagal.", row["invoice"])
                continue
            status = result.get("status")
            if status and status not in doku.PAID_STATUSES and status != "PENDING":
                summary["status_mismatch"] += 1
                await db.audit(
                    None,
                    "doku_status_mismatch",
                    f"{row['invoice']} internal=paid doku={status}",
                )

    # Notifikasi admin bila ada selisih.
    if summary["amount_mismatch"] or summary["status_mismatch"]:
        try:
            from services import notify as notify_service

            await notify_service.notify_admins(
                bot,
                "⚠️ <b>Rekonsiliasi DOKU</b>\n\n"
                f"Diperiksa: {summary['checked']}\n"
                f"Selisih nominal: {summary['amount_mismatch']}\n"
                f"Selisih status: {summary['status_mismatch']}\n"
                "Cek Panel Admin → Daftar Pesanan.",
            )
        except Exception:  # noqa: BLE001
            logger.debug("Gagal kirim notifikasi rekonsiliasi.", exc_info=True)

    return summary