"""Pemulihan pesanan yang macet saat memanggil API provider.

Layanan SMM dan nokos memakai alur yang sama: status diklaim tepat sebelum API
provider dipanggil, sehingga proses bot yang berhenti di antaranya meninggalkan
pesanan tertahan di status klaim selamanya. Modul ini menyatukan mekanismenya:
cari pesanan yang melewati masa tenggang, klaim dengan UPDATE bersyarat (CAS)
supaya hanya satu proses yang berhasil, catat audit, lalu beri tahu admin dan
channel.

TIDAK ada pengiriman/beli ulang otomatis: provider mungkin sudah menerima
pesanan pertama. Admin harus memeriksa dashboard provider lebih dulu dan, bila
pesanan ternyata sudah ada, mengisi ID provider lewat Menu Admin agar pesanan
tidak dikirim ulang.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Callable, Mapping

from telegram import Bot

from database import Database
from services import channel, notify
from utils.helpers import esc, now_utc, utc_iso

logger = logging.getLogger(__name__)

# Nama tabel tidak bisa diparameterkan lewat SQL, jadi hanya tabel di daftar
# ini yang boleh dipakai (semua nilainya konstanta di dalam proyek).
ALLOWED_TABLES = {"orders", "nokos_orders"}


@dataclass(frozen=True)
class StuckOrder:
    """Konfigurasi pemulihan untuk satu jenis pesanan."""

    table: str
    stuck_status: str
    failed_status: str
    audit_action: str
    admin_title: str
    channel_title: str
    event_key_prefix: str
    failed_message: str
    status_label: str
    details: Callable[[Mapping[str, Any]], "list[str]"]
    instructions: str
    provider_guard: str = "provider_order_id IS NULL"
    log_label: str = "pesanan"


def stuck_cutoff(grace_minutes: int) -> str:
    """Batas waktu paling baru yang masih dianggap macet."""

    return utc_iso(now_utc() - timedelta(minutes=max(1, int(grace_minutes))))


async def recover_stuck(
    bot: Bot,
    db: Database,
    spec: StuckOrder,
    grace_minutes: int,
) -> int:
    """Tandai pesanan yang tertahan di status klaim sebagai gagal-kirim.

    ``grace_minutes`` menjaga pesanan yang masih dikirim proses lain tetap
    utuh. Klaim memakai UPDATE bersyarat + cek rowcount sehingga dua proses
    tidak bisa memulihkan pesanan yang sama.
    """

    if spec.table not in ALLOWED_TABLES:
        raise ValueError(f"Tabel pemulihan tidak dikenal: {spec.table}")

    cutoff = stuck_cutoff(grace_minutes)
    guard = spec.provider_guard
    rows = await db.fetchall(
        f"SELECT * FROM {spec.table} WHERE order_status = ? AND {guard} "
        "AND submitted_at IS NULL AND updated_at <= ? ORDER BY id ASC",
        (spec.stuck_status, cutoff),
    )
    recovered = 0
    for order in rows:
        changed = await db.execute(
            f"UPDATE {spec.table} SET order_status = ?, provider_message = ?, "
            f"updated_at = ? WHERE id = ? AND order_status = ? AND {guard} "
            "AND submitted_at IS NULL AND updated_at <= ?",
            (
                spec.failed_status,
                spec.failed_message,
                utc_iso(),
                order["id"],
                spec.stuck_status,
                cutoff,
            ),
        )
        if changed != 1:
            # Proses lain sudah menyelesaikan pesanan ini; jangan sentuh.
            continue
        recovered += 1
        await db.audit(
            None,
            spec.audit_action,
            f"{order['invoice']}: macet di status {spec.stuck_status}",
        )
        details = "\n".join(spec.details(order))
        await notify.notify_admins(
            bot,
            f"♻️ <b>{spec.admin_title}</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"{details}\n"
            f"Status: <b>{spec.status_label}</b>\n\n"
            f"{spec.instructions}",
        )
        await channel.notify(
            bot,
            db,
            "orders",
            f"♻️ <b>{spec.channel_title}</b>\n\n"
            f"Invoice: <code>{esc(order['invoice'])}</code>\n"
            f"Status: {spec.status_label} (perlu dicek admin)",
            event_key=f"{spec.event_key_prefix}{order['invoice']}",
        )
    if recovered:
        logger.info("%s %s macet dipulihkan.", recovered, spec.log_label)
    return recovered
