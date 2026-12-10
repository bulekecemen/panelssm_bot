"""Polling status QRIS TOKOSHOPP (tidak ada webhook; polling sumber kebenaran)."""

from __future__ import annotations

import time
from typing import Callable

from .client import TokoshoppClient
from .exceptions import PaymentCancelled, PaymentExpired
from .models import PaymentStatus

DEFAULT_INTERVAL = 7.0
DEFAULT_MAX_WAIT = 300.0


def poll_payment(
    client: TokoshoppClient,
    transaction_id: str,
    interval: float = DEFAULT_INTERVAL,
    max_wait: float = DEFAULT_MAX_WAIT,
    on_tick: "Callable[[PaymentStatus], None] | None" = None,
) -> PaymentStatus:
    """Pantau status sampai tidak lagi ``pending``.

    Kembalian: ``PaymentStatus`` berstatus ``paid``.
    Melempar ``PaymentExpired`` atau ``PaymentCancelled`` untuk status akhir lain.
    ``on_tick`` dipanggil pada setiap putaran, termasuk hasil akhir.
    """

    interval = max(1.0, float(interval))
    deadline = time.monotonic() + max(1.0, float(max_wait))
    last: "PaymentStatus | None" = None
    while True:
        status = client.get_payment_status(transaction_id)
        last = status
        if on_tick is not None:
            on_tick(status)
        current = str(status.status or "").lower()
        if current == "paid":
            return status
        if current == "expired":
            raise PaymentExpired(
                "QRIS sudah kedaluwarsa.", code="EXPIRED", payload=status.raw
            )
        if current == "cancelled":
            raise PaymentCancelled(
                "QRIS sudah dibatalkan.", code="CANCELLED", payload=status.raw
            )
        if time.monotonic() + interval > deadline:
            # Lewat batas pantau: kembalikan status terakhir apa adanya.
            return last
        time.sleep(interval)


__all__ = ["DEFAULT_INTERVAL", "DEFAULT_MAX_WAIT", "poll_payment"]
