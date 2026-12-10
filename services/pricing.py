"""Perhitungan harga jual & keuntungan.

Harga provider adalah harga per 1000 unit. Markup diterapkan berurutan:
persen lebih dulu, lalu nominal tetap. Semua memakai Decimal agar tidak ada
pembulatan floating point yang merugikan.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from typing import Any, Mapping

from utils.helpers import to_decimal

ZERO = Decimal("0")
ONE = Decimal("1")
THOUSAND = Decimal("1000")


def _first(*values: Any) -> Any:
    for value in values:
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None


def effective_markup(service: Mapping[str, Any], settings: Mapping[str, Any]) -> "tuple[Decimal, Decimal]":
    """Prioritas markup: layanan > kategori > global."""

    percent_raw = _first(
        service.get("markup_percent"),
        service.get("category_markup_percent"),
        settings.get("markup_percent"),
        "0",
    )
    fixed_raw = _first(
        service.get("markup_fixed"),
        service.get("category_markup_fixed"),
        settings.get("markup_fixed"),
        "0",
    )
    return to_decimal(percent_raw), to_decimal(fixed_raw)


def service_unit_price(service: Mapping[str, Any], settings: Mapping[str, Any]) -> Decimal:
    """Harga jual per 1000 unit (2 desimal)."""

    manual = service.get("manual_price")
    if manual not in (None, ""):
        manual_value = to_decimal(manual)
        if manual_value > ZERO:
            return manual_value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    provider_rate = to_decimal(service.get("provider_rate"))
    percent, fixed = effective_markup(service, settings)
    price = provider_rate * (ONE + percent / Decimal("100")) + fixed
    if price < ZERO:
        price = ZERO
    return price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def is_ppob(service: Mapping[str, Any]) -> bool:
    """True bila layanan adalah produk PPOB (harga per item, bukan per 1.000)."""

    return str(service.get("provider_adapter") or "") == "atlantic_ppob"


def ppob_total(
    cost: Any, service: Mapping[str, Any], settings: Mapping[str, Any]
) -> int:
    """Harga jual satu produk PPOB: modal + markup, dibulatkan ke atas."""

    percent, fixed = effective_markup(service, settings)
    price = to_decimal(cost) * (ONE + percent / Decimal("100")) + fixed
    if price < ZERO:
        price = ZERO
    return int(price.quantize(Decimal("1"), rounding=ROUND_CEILING))


def order_total(unit_price: Any, quantity: int) -> int:
    """Total bayar dalam rupiah, dibulatkan KE ATAS agar tidak merugikan penjual."""

    price = to_decimal(unit_price)
    amount = (price * Decimal(int(quantity)) / THOUSAND).quantize(
        Decimal("1"), rounding=ROUND_CEILING
    )
    return max(0, int(amount))


def provider_cost(provider_rate: Any, quantity: int) -> int:
    """Modal ke provider (rupiah, dibulatkan ke atas)."""

    rate = to_decimal(provider_rate)
    amount = (rate * Decimal(int(quantity)) / THOUSAND).quantize(
        Decimal("1"), rounding=ROUND_CEILING
    )
    return max(0, int(amount))


def profit(total_price: Any, cost: Any) -> int:
    return int(to_decimal(total_price) - to_decimal(cost))


def margin_percent(total_price: Any, cost: Any) -> Decimal:
    total = to_decimal(total_price)
    if total <= ZERO:
        return ZERO
    return ((total - to_decimal(cost)) / total * Decimal("100")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
