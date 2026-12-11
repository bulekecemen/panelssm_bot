"""Endpoint webhook pembayaran gateway (Flask).

Jalankan terpisah dari bot:
    python webhook.py
Variabel env: WEBHOOK_LISTEN, WEBHOOK_PORT.

Endpoint:

* ``POST /webhook/pay/<provider>`` -- webhook pembayaran gateway
  (dipakai mis. ZANNPAY di ``/webhook/pay/zannpay``)

Signature diperiksa oleh masing-masing provider. Respons 200 berarti event
diterima atau duplikat, 4xx payload/signature salah, 500 database/API gagal
(provider boleh mengulang).
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, request, jsonify
from telegram import Bot

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

from config import BOT_TOKEN, PAY_WEBHOOK_SECRET, WEBHOOK_LISTEN  # noqa: E402
from database import open_database  # noqa: E402
from services import pay_webhook  # noqa: E402

logger = logging.getLogger("pay_webhook")
logging.basicConfig(level=logging.INFO)

app = Flask(__name__)


def _payload() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


async def _ingest_pay(provider: str, raw: str) -> "tuple[int, int, str]":
    """Buka database lalu proses webhook pembayaran generik."""

    db = await open_database()
    try:
        bot = Bot(BOT_TOKEN) if BOT_TOKEN else None
        return await pay_webhook.ingest(
            db,
            bot,
            provider,
            _payload(),
            raw,
            PAY_WEBHOOK_SECRET,
            pay_webhook.signature_from_headers(request.headers),
        )
    finally:
        await db.close()


@app.route("/webhook/pay", methods=["POST"], defaults={"provider": "generic"})
@app.route("/webhook/pay/<provider>", methods=["POST"])
def pay_webhook_endpoint(provider: str):
    raw = request.get_data(as_text=True)[:4000]
    try:
        status, log_id, message = asyncio.run(_ingest_pay(provider, raw))
    except Exception:  # noqa: BLE001 - jangan mengaku sukses bila DB gagal
        logger.exception("Webhook pembayaran %s gagal diproses.", provider)
        return jsonify({"status": False, "message": "internal error"}), 500
    logger.info(
        "Webhook pembayaran %s: http=%s log=%s pesan=%s",
        provider,
        status,
        log_id,
        message,
    )
    return jsonify({"status": status == 200, "message": message}), status


@app.route("/", methods=["GET"])
def health():
    return "Payment webhook OK", 200


if __name__ == "__main__":
    port = int(os.getenv("WEBHOOK_PORT", "8444"))
    app.run(host=WEBHOOK_LISTEN or "0.0.0.0", port=port)
