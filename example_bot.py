"""Contoh pemakaian paket TOKOSHOPP (jalankan dengan API key asli).

    TOKOSHOPP_API_KEY=... python example_bot.py

Alur: create QRIS -> simpan PNG -> polling -> paid / expired / cancelled.
"""

from __future__ import annotations

import os
import sys
import time
import uuid

from tokoshopp import (
    HolidayError,
    PaymentCancelled,
    PaymentExpired,
    TokoshoppClient,
    calc_manual_fee,
    mask_secret,
    poll_payment,
    qris_png_bytes,
)


def demo_qris(client: TokoshoppClient) -> None:
    order_id = f"INV-{int(time.time())}-{uuid.uuid4().hex[:6]}"
    trx = client.create_payment(order_id, 1_000)
    print(f"Order {trx.order_id} status {trx.status}")
    print(f"Total dibayar: Rp{trx.total:,}".replace(",", "."))
    print(f"Berlaku sampai: {trx.expires_at}")
    if trx.qr_image:
        path = f"qris-{order_id}.png"
        with open(path, "wb") as handle:
            handle.write(qris_png_bytes(trx.qr_image))
        print(f"QR tersimpan: {path} (tampilkan apa adanya, jangan diedit)")

        def on_tick(status) -> None:
            print(f"  cek: {status.status}")

        try:
            paid = poll_payment(
                client, trx.transaction_id, interval=7.0, max_wait=300.0, on_tick=on_tick
            )
            print(f"LUNAS pada {paid.paid_at}")
        except PaymentExpired:
            print("QRIS kedaluwarsa. Pembayaran telat masih bisa dicek 24 jam.")
        except PaymentCancelled:
            print("QRIS dibatalkan.")
    else:
        print("Gateway tidak memberi gambar QRIS; transaksi dibatalkan.")
        client.cancel_payment(transaction_id=trx.transaction_id)


def demo_withdraw_auto(client: TokoshoppClient) -> None:
    balance = client.get_balance()
    print(f"Saldo {balance.username}: Rp{balance.balance:,}".replace(",", "."))
    services = client.list_wd_services()
    if not services:
        print("Tidak ada layanan WD otomatis.")
        return
    service = services[0]
    print(f"Contoh layanan: {service.code} {service.name} (Rp{service.price})")
    result = client.create_wd_automatic(service.code, "081234567890")
    print(f"WD otomatis {result.transaction_id}: {result.status}")


def demo_withdraw_manual(client: TokoshoppClient) -> None:
    holiday = client.get_manual_holiday()
    if holiday.locked:
        print(f"WD manual ditutup: {holiday.title}. Buka lagi {holiday.reopen_at}")
        return
    fee = calc_manual_fee("ewallet", 50_000)
    print(f"Fee e-wallet Rp50.000 = Rp{fee}")
    result = client.create_wd_manual(
        "ewallet", "DANA", "081234567890", "Nama Penerima", 50_000
    )
    print(f"WD manual {result.transaction_id}: {result.status}")


def main() -> int:
    api_key = os.getenv("TOKOSHOPP_API_KEY", "")
    if not api_key:
        print("Set TOKOSHOPP_API_KEY lebih dulu.")
        return 2
    print(f"Memakai key {mask_secret(api_key)}")
    with TokoshoppClient(api_key) as client:
        try:
            demo_qris(client)
        except HolidayError as exc:
            print(f"Libur WD manual: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
