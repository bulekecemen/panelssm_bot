"""Paket integrasi TOKOSHOPP untuk bot (framework-agnostic).

Contoh singkat::

    from tokoshopp import TokoshoppClient, qris_png_bytes

    client = TokoshoppClient("API_KEY")
    trx = client.create_payment("INV-123", 25_000)
    open("qris.png", "wb").write(qris_png_bytes(trx.qr_image))
"""

from __future__ import annotations

from .client import (
    DEFAULT_BASE_URL,
    MAX_AMOUNT,
    MIN_AMOUNT,
    TokoshoppClient,
    make_idempotency_key,
)
from .dashboard import DashboardClient
from .exceptions import (
    AlreadyPaid,
    ApiError,
    AuthenticationError,
    ConflictError,
    ForbiddenError,
    HolidayError,
    IdempotencyConflict,
    InsufficientBalance,
    NotFoundError,
    OrderAlreadyUsed,
    OrderInProgress,
    PaymentCancelled,
    PaymentExpired,
    PendingQrisExists,
    ProviderError,
    QueueFullError,
    RateLimited,
    TokoshoppError,
    ValidationError,
    VersionRequiredError,
)
from .fees import (
    BANKS,
    EWALLETS,
    FeeError,
    MAX_WITHDRAW,
    MIN_WITHDRAW,
    calc_manual_fee,
    normalize_bank,
    total_deducted,
    validate_amount,
)
from .models import (
    Balance,
    DepositHistory,
    DepositRecord,
    HolidayStatus,
    PaymentStatus,
    QrisTransaction,
    TopupProduct,
    TopupResult,
    Watermark,
    WithdrawHistory,
    WithdrawRecord,
    WithdrawResult,
    WithdrawService,
)
from .poller import poll_payment
from .qris import QrisError, mask_secret, qris_png_bytes

__all__ = [
    "BANKS",
    "DEFAULT_BASE_URL",
    "EWALLETS",
    "MAX_AMOUNT",
    "MAX_WITHDRAW",
    "MIN_AMOUNT",
    "MIN_WITHDRAW",
    "AlreadyPaid",
    "ApiError",
    "AuthenticationError",
    "Balance",
    "ConflictError",
    "DashboardClient",
    "DepositHistory",
    "DepositRecord",
    "FeeError",
    "ForbiddenError",
    "HolidayError",
    "HolidayStatus",
    "IdempotencyConflict",
    "InsufficientBalance",
    "NotFoundError",
    "OrderAlreadyUsed",
    "OrderInProgress",
    "PaymentCancelled",
    "PaymentExpired",
    "PaymentStatus",
    "PendingQrisExists",
    "ProviderError",
    "QrisError",
    "QrisTransaction",
    "QueueFullError",
    "RateLimited",
    "TokoshoppClient",
    "TokoshoppError",
    "TopupProduct",
    "TopupResult",
    "ValidationError",
    "VersionRequiredError",
    "Watermark",
    "WithdrawHistory",
    "WithdrawRecord",
    "WithdrawResult",
    "WithdrawService",
    "calc_manual_fee",
    "make_idempotency_key",
    "mask_secret",
    "normalize_bank",
    "poll_payment",
    "qris_png_bytes",
    "total_deducted",
    "validate_amount",
]
