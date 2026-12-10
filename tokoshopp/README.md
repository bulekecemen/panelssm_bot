# TOKOSHOPP Python Client

Modul integrasi payment gateway TOKOSHOPP (`https://tokoshopp.web.id`).
Framework-agnostic: tidak mengimpor library bot. Hanya butuh `httpx`.

```bash
pip install httpx
export TOKOSHOPP_API_KEY="..."
```

## Endpoint yang dibungkus

| Method | Path | Fungsi klien |
|---|---|---|
| POST | `/api/payment/create` | `create_payment(order_id, amount)` |
| POST | `/api/payment/status` | `get_payment_status(transaction_id)` |
| POST | `/api/payment/cancel` | `cancel_payment(transaction_id=..., order_id=...)` |
| GET | `/api/v1/deposit/history` | `list_deposit_history(...)` |
| GET | `/api/v1/deposit/{id}` | `get_deposit_detail(id)` |
| GET | `/api/watermark` | `get_watermark()` |
| GET | `/api/v1/withdraw/balance` | `get_balance()` |
| GET | `/api/v1/withdraw/automatic/services` | `list_wd_services()` |
| POST | `/api/v1/withdraw/automatic` | `create_wd_automatic(code, nomor)` |
| GET | `/api/v1/withdraw/automatic/{id}/status` | `get_wd_automatic_status(id)` |
| POST | `/api/v1/withdraw/manual` | `create_wd_manual(...)` |
| GET | `/api/v1/withdraw/history` | `list_wd_history(...)` |
| GET | `/api/v1/withdraw/manual/{id}/status` | `get_wd_manual_status(id)` |
| GET | `/api/v1/withdraw/manual/holiday` | `get_manual_holiday()` |
| POST | `/login` | `DashboardClient.login()` |
| GET | `/api/topup/list` | `DashboardClient.list_topup_services(group)` |
| POST | `/topup` | `DashboardClient.create_topup(code, nomor)` |
| POST | `/topup/check-status` | `DashboardClient.check_topup(id)` |
| POST | `/withdraw` | `DashboardClient.withdraw(...)` |

Klien API Key mengirim `x-api-key` + `X-API-Version: v2`.
Klien dashboard mengirim `token` dari `/login`. Kredensial tidak pernah dicampur.

## Alur QRIS

1. Buat `order_id` unik (1–64 karakter: `A-Z a-z 0-9 . _ -`).
2. `create_payment(order_id, amount)` → simpan `transaction_id` dan `qr_image`.
3. Tampilkan `qr_image` apa adanya (PNG base64, lebar minimal 320 px, 1:1).
4. `poll_payment(client, transaction_id)` tiap 7 detik sampai `paid`.
5. `paid` = saldo masuk. `expired`/`cancelled` = lempar exception.

```python
from tokoshopp import TokoshoppClient, qris_png_bytes

client = TokoshoppClient("API_KEY")
trx = client.create_payment("INV-001", 25_000)
with open("qris.png", "wb") as f:
    f.write(qris_png_bytes(trx.qr_image))
```

## Error

| HTTP | Exception |
|---|---|
| 400 | `ValidationError` / `InsufficientBalance` |
| 401 | `AuthenticationError` |
| 403 | `ForbiddenError` |
| 404 | `NotFoundError` |
| 409 | `ConflictError` (`PendingQrisExists`, `OrderInProgress`, `OrderAlreadyUsed`, `AlreadyPaid`, `IdempotencyConflict`) |
| 423 | `HolidayError` |
| 426 | `VersionRequiredError` |
| 429 | `RateLimited` (punya `retry_after`) |
| 502 | `ProviderError` |
| 503 | `QueueFullError` |
| 200 + `success:false` | `ApiError` atau sub-kelasnya |

## Aturan yang sudah diterapkan

- Field `success` selalu dicek, bukan hanya HTTP status.
- `create_payment` retry maksimal 3 kali dengan `order_id` dan `amount` yang sama.
  Tanpa retry untuk 400, 403, 426, dan `PENDING_QRIS_EXISTS`.
- `409 ORDER_IN_PROGRESS` → tunggu 3 detik, ulangi `order_id` yang sama.
- Rate limit dijaga per path: create 20/menit, status/cancel 30/menit,
  baca 60/menit, WD otomatis 15/menit, WD manual 10/menit.
- Withdraw memakai `Idempotency-Key` otomatis (`wd-auto-<uuid>`,
  `wd-manual-<uuid>`).
- `get_manual_holiday()` dicek sebelum WD manual; `locked: true` = jangan kirim.
- Fee manual: e-wallet 500/1.000/2.500, bank 1.000/2.500/3.500 sesuai nominal.
- API key dan token dimasking di log (`mask_secret`), tidak pernah dicetak utuh.

## Catatan

- QRIS berlaku 5 menit. Pembayaran telat sampai 24 jam tetap bisa jadi `paid`.
- Maksimal 3 QRIS pending per akun (website + API digabung).
- Jangan mengedit, memotong, atau menimpa `qr_image`.
- Simpan API key/token hanya di backend. Jangan commit ke repo publik.
- Modul memakai `httpx` karena project bot ini sudah memakainya;
  `requests` tidak diperlukan.
