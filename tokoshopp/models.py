"""Dataclass untuk respons TOKOSHOPP (tanpa Pydantic).

Setiap model punya ``from_dict`` yang toleran terhadap nama field
``snake_case`` maupun ``camelCase`` dan nilai angka berbentuk string.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


def _pick(data: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        value = data.get(name)
        if value not in (None, ""):
            return value
    return None


def _text(data: Mapping[str, Any], *names: str) -> str:
    value = _pick(data, *names)
    return str(value).strip() if value is not None else ""


def _int(data: Mapping[str, Any], *names: str) -> int:
    value = _pick(data, *names)
    digits = "".join(ch for ch in str(value if value is not None else "") if ch.isdigit())
    return int(digits) if digits else 0


def _pay(dict_value: object) -> Mapping[str, Any]:
    return dict_value if isinstance(dict_value, Mapping) else {}


def _first(data: Mapping[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = data.get(key)
        if value not in (None, ""):
            return value
    return None


def payload_data(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    """Ambil objek ``data`` bila ada, jika tidak pakai objek utama."""

    inner = payload.get("data")
    if isinstance(inner, Mapping):
        merged = dict(inner)
        # Sebagian respons meletakkan status di level atas.
        for key in ("status", "message", "transaction_id"):
            if key not in merged and key in payload:
                merged[key] = payload[key]
        return merged
    return dict(payload)


@dataclass
class QrisTransaction:
    transaction_id: str = ""
    order_id: str = ""
    amount: int = 0
    nominal: int = 0
    admin_fee: int = 0
    unique_code: int = 0
    total: int = 0
    status: str = ""
    qr_string: str = ""
    qr_image: str = ""
    created_at: str = ""
    expires_at: str = ""
    replayed: bool = False
    branding: "dict[str, Any]" = field(default_factory=dict)
    raw: "dict[str, Any]" = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "QrisTransaction":
        return cls(
            transaction_id=_text(data, "transaction_id", "transactionId"),
            order_id=_text(data, "order_id", "orderId"),
            amount=_int(data, "amount"),
            nominal=_int(data, "nominal"),
            admin_fee=_int(data, "admin_fee", "adminFee"),
            unique_code=_int(data, "unique_code", "uniqueCode"),
            total=_int(data, "total"),
            status=_text(data, "status").lower(),
            qr_string=_text(data, "qr_string", "qrString"),
            qr_image=_text(data, "qr_image", "qrImage"),
            created_at=_text(data, "created_at", "createdAt"),
            expires_at=_text(data, "expires_at", "expiresAt"),
            replayed=bool(data.get("replayed")),
            branding=dict(_pay(data.get("branding"))),
            raw=dict(data),
        )


@dataclass
class PaymentStatus:
    transaction_id: str = ""
    status: str = ""
    paid_at: str = ""
    amount: int = 0
    nominal: int = 0
    created_at: str = ""
    expires_at: str = ""
    raw: "dict[str, Any]" = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "PaymentStatus":
        return cls(
            transaction_id=_text(data, "transaction_id", "transactionId"),
            status=_text(data, "status").lower(),
            paid_at=_text(data, "paid_at", "paidAt"),
            amount=_int(data, "amount"),
            nominal=_int(data, "nominal"),
            created_at=_text(data, "created_at", "createdAt"),
            expires_at=_text(data, "expires_at", "expiresAt"),
            raw=dict(data),
        )


@dataclass
class DepositRecord:
    transaction_id: str = ""
    order_id: str = ""
    source: str = ""
    status: str = ""
    amount: int = 0
    nominal: int = 0
    admin_fee: int = 0
    unique_code: int = 0
    created_at: str = ""
    expires_at: str = ""
    paid_at: str = ""
    raw: "dict[str, Any]" = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DepositRecord":
        return cls(
            transaction_id=_text(data, "transaction_id", "transactionId"),
            order_id=_text(data, "order_id", "orderId"),
            source=_text(data, "source"),
            status=_text(data, "status").lower(),
            amount=_int(data, "amount"),
            nominal=_int(data, "nominal"),
            admin_fee=_int(data, "admin_fee", "adminFee"),
            unique_code=_int(data, "unique_code", "uniqueCode"),
            created_at=_text(data, "created_at", "createdAt"),
            expires_at=_text(data, "expires_at", "expiresAt"),
            paid_at=_text(data, "paid_at", "paidAt"),
            raw=dict(data),
        )


@dataclass
class DepositHistory:
    total: int = 0
    count: int = 0
    items: "list[DepositRecord]" = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DepositHistory":
        rows = data.get("data")
        items = [DepositRecord.from_dict(_pay(row)) for row in rows] if isinstance(rows, list) else []
        return cls(
            total=_int(data, "total"),
            count=_int(data, "count") or len(items),
            items=items,
        )


@dataclass
class WithdrawService:
    code: str = ""
    brand: str = ""
    name: str = ""
    price: int = 0
    status: str = ""
    group: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "WithdrawService":
        return cls(
            code=_text(data, "code"),
            brand=_text(data, "brand"),
            name=_text(data, "name"),
            price=_int(data, "price"),
            status=_text(data, "status"),
            group=_text(data, "group", "grup"),
        )


@dataclass
class WithdrawResult:
    transaction_id: str = ""
    status: str = ""
    provider_status: str = ""
    amount: int = 0
    service: str = ""
    target: str = ""
    balance: int = 0
    fee: int = 0
    total_deducted: int = 0
    method: str = ""
    jenis: str = ""
    note: str = ""
    raw: "dict[str, Any]" = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "WithdrawResult":
        return cls(
            transaction_id=_text(data, "transactionId", "transaction_id"),
            status=_text(data, "status").lower(),
            provider_status=_text(data, "providerStatus", "provider_status"),
            amount=_int(data, "amount"),
            service=_text(data, "service"),
            target=_text(data, "target"),
            balance=_int(data, "balance"),
            fee=_int(data, "fee"),
            total_deducted=_int(data, "totalDeducted", "total_deducted"),
            method=_text(data, "method"),
            jenis=_text(data, "jenis"),
            note=_text(data, "note"),
            raw=dict(data),
        )


@dataclass
class WithdrawRecord:
    transaction_id: str = ""
    type: str = ""
    status: str = ""
    amount: int = 0
    fee: int = 0
    total_deducted: int = 0
    method: str = ""
    jenis: str = ""
    target: str = ""
    name: str = ""
    provider_status: str = ""
    created_at: str = ""
    processed_at: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "WithdrawRecord":
        return cls(
            transaction_id=_text(data, "transactionId", "transaction_id"),
            type=_text(data, "type"),
            status=_text(data, "status").lower(),
            amount=_int(data, "amount"),
            fee=_int(data, "fee"),
            total_deducted=_int(data, "totalDeducted", "total_deducted"),
            method=_text(data, "method"),
            jenis=_text(data, "jenis"),
            target=_text(data, "target"),
            name=_text(data, "name"),
            provider_status=_text(data, "providerStatus", "provider_status"),
            created_at=_text(data, "createdAt", "created_at"),
            processed_at=_text(data, "processedAt", "processed_at"),
        )


@dataclass
class WithdrawHistory:
    total: int = 0
    items: "list[WithdrawRecord]" = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "WithdrawHistory":
        rows = data.get("data")
        items = [WithdrawRecord.from_dict(_pay(row)) for row in rows] if isinstance(rows, list) else []
        return cls(total=_int(data, "total") or len(items), items=items)


@dataclass
class TopupProduct:
    code: str = ""
    brand: str = ""
    name: str = ""
    price: int = 0
    group: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "TopupProduct":
        return cls(
            code=_text(data, "code"),
            brand=_text(data, "brand"),
            name=_text(data, "name"),
            price=_int(data, "price"),
            group=_text(data, "group", "grup"),
        )


@dataclass
class TopupResult:
    transaction_id: str = ""
    status: str = ""
    note: str = ""
    raw: "dict[str, Any]" = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "TopupResult":
        return cls(
            transaction_id=_text(data, "transactionId", "transaction_id"),
            status=_text(data, "status").lower(),
            note=_text(data, "note"),
            raw=dict(data),
        )


@dataclass
class HolidayStatus:
    state: str = ""
    locked: bool = False
    title: str = ""
    start_at: str = ""
    reopen_at: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "HolidayStatus":
        inner = data.get("data") if isinstance(data.get("data"), Mapping) else data
        return cls(
            state=_text(inner, "state").lower(),
            locked=bool(inner.get("locked")),
            title=_text(inner, "title"),
            start_at=_text(inner, "startAt", "start_at"),
            reopen_at=_text(inner, "reopenAt", "reopen_at"),
        )


@dataclass
class Balance:
    username: str = ""
    balance: int = 0
    currency: str = "IDR"

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Balance":
        inner = data.get("data") if isinstance(data.get("data"), Mapping) else data
        return cls(
            username=_text(inner, "username"),
            balance=_int(inner, "balance"),
            currency=_text(inner, "currency") or "IDR",
        )


@dataclass
class Watermark:
    enabled: bool = False
    provider_name: str = ""
    badge_text: str = ""
    caption_text: str = ""
    logo_url: str = ""

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Watermark":
        inner = data.get("watermark") if isinstance(data.get("watermark"), Mapping) else data
        return cls(
            enabled=bool(inner.get("enabled")),
            provider_name=_text(inner, "providerName", "provider_name"),
            badge_text=_text(inner, "badgeText", "badge_text"),
            caption_text=_text(inner, "captionText", "caption_text"),
            logo_url=_text(inner, "logoUrl", "logo_url"),
        )


__all__ = [
    "Balance",
    "DepositHistory",
    "DepositRecord",
    "HolidayStatus",
    "PaymentStatus",
    "QrisTransaction",
    "TopupProduct",
    "TopupResult",
    "Watermark",
    "WithdrawHistory",
    "WithdrawRecord",
    "WithdrawResult",
    "WithdrawService",
    "payload_data",
]
