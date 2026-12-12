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

from config import (  # noqa: E402
    BOT_TOKEN,
    PAY_WEBHOOK_SECRET,
    PAY_WEBHOOK_SECRETS,
    WEBHOOK_LISTEN,
)
from database import open_database  # noqa: E402
from services import pay_webhook  # noqa: E402

logger = logging.getLogger("pay_webhook")
logging.basicConfig(level=logging.INFO)

app = Flask(__name__)


def _payload() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _token() -> str:
    """Token dari header ``X-Webhook-Token`` atau query ``?token=``/``?secret=``."""

    value = (
        request.headers.get("X-Webhook-Token")
        or request.args.get("token")
        or request.args.get("secret")
        or ""
    )
    return str(value).strip()


async def _ingest_pay(provider: str, raw: str) -> "tuple[int, int, str]":
    """Buka database lalu proses webhook pembayaran generik."""

    name = str(provider or "generic").strip().lower()
    secret = PAY_WEBHOOK_SECRETS.get(name) or PAY_WEBHOOK_SECRET
    db = await open_database()
    try:
        bot = Bot(BOT_TOKEN) if BOT_TOKEN else None
        return await pay_webhook.ingest(
            db,
            bot,
            name,
            _payload(),
            raw,
            secret,
            pay_webhook.signature_from_headers(request.headers),
            _token(),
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


async def _ingest_skp(payload: dict, signature: str) -> "tuple[int, str]":
    """Proses webhook SekaliPay Reseller (katalog & order)."""

    from services import skp

    db = await open_database()
    try:
        bot = Bot(BOT_TOKEN) if BOT_TOKEN else None
        return await skp.ingest_webhook(db, bot, payload, signature)
    finally:
        await db.close()


@app.route("/webhook/sekalipay/orders", methods=["POST"])
def skp_webhook_endpoint():
    """Webhook Reseller API: order.paid/completed/canceled/item.sent/test."""

    signature = (
        request.headers.get("X-Signature")
        or request.headers.get("X-Webhook-Signature")
        or ""
    )
    try:
        status, message = asyncio.run(_ingest_skp(_payload(), signature))
    except Exception:  # noqa: BLE001 - provider boleh mengulang bila 5xx
        logger.exception("Webhook SekaliPay Reseller gagal diproses.")
        return jsonify({"status": False, "message": "internal error"}), 500
    logger.info("Webhook SKP: http=%s pesan=%s", status, message)
    return jsonify({"status": 200 <= status < 300, "message": message}), status


@app.route("/", methods=["GET"])
def health():
    return "Payment webhook OK", 200


def run_server(host: str = "", port: int = 0) -> None:
    """Jalankan endpoint webhook pembayaran.

    Dipakai oleh ``webhook.py`` (proses sendiri) dan oleh ``main.py`` saat
    ``PAY_WEBHOOK_ENABLED=1`` (thread latar, port terpisah).
    """

    bind_host = host or WEBHOOK_LISTEN or "0.0.0.0"
    bind_port = int(port) or int(os.getenv("WEBHOOK_PORT", "8444"))
    logger.info("Webhook pembayaran mendengarkan di %s:%s", bind_host, bind_port)
    app.run(host=bind_host, port=bind_port, threaded=True)


if __name__ == "__main__":
    run_server()
