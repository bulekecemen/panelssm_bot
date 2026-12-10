"""Endpoint webhook Atlantic Pedia (Flask).

Jalankan terpisah dari bot:
    python webhook.py
Variabel env: WEBHOOK_LISTEN, WEBHOOK_PORT (atau WEBHOOK_PORT_ATLANTIC).

Empat endpoint resmi:

* ``POST /webhook/atlantic/prabayar``   → event ``transaksi``
* ``POST /webhook/atlantic/pascabayar`` → event ``transaksi.pascabayar``
* ``POST /webhook/atlantic/deposit``    → event ``deposit`` / ``deposit.fast``
* ``POST /webhook/atlantic/transfer``   → event ``transfer``

Header ``X-ATL-Signature`` wajib sama dengan ``md5(username Atlantic)``.
Signature salah ditolak (403) dan payload tidak diproses. Isi payload asli
disimpan di ``atlantic_webhooks`` untuk audit, tanpa API key.

Dokumentasi resmi tidak mencantumkan format acknowledgement JSON, jadi server
memakai kode HTTP yang sesuai secara teknis: 200 diproses/duplikat dan 200 untuk
prabayar/pascabayar yang tidak cocok (agar tidak diulang), 400 payload tidak
valid, 403 signature salah, 404 deposit/transfer tidak ditemukan, 500 database
atau API gagal (Atlantic boleh mengulang).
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
from services import atlantic, atlantic_webhook, pay_webhook  # noqa: E402

logger = logging.getLogger("atlantic_webhook")
logging.basicConfig(level=logging.INFO)

app = Flask(__name__)

SIGNATURE_HEADER = "X-ATL-Signature"


def _payload() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


async def _ingest(kind: str, raw: str) -> "tuple[int, int, str]":
    """Buka database, validasi signature, lalu proses webhook."""

    db = await open_database()
    try:
        username = await db.get_setting("atlantic_username", default="")
        signature = request.headers.get(SIGNATURE_HEADER, "")
        valid = atlantic.signature_matches(username, signature)
        bot = Bot(BOT_TOKEN) if BOT_TOKEN else None
        return await atlantic_webhook.ingest(
            db, bot, kind, _payload(), raw, valid
        )
    finally:
        await db.close()


def _handle(kind: str):
    raw = request.get_data(as_text=True)[:4000]
    try:
        status, log_id, message = asyncio.run(_ingest(kind, raw))
    except Exception:  # noqa: BLE001 - jangan mengaku sukses bila DB gagal
        logger.exception("Webhook Atlantic %s gagal diproses.", kind)
        return jsonify({"status": False, "message": "internal error"}), 500
    logger.info(
        "Webhook Atlantic %s: http=%s log=%s pesan=%s",
        kind,
        status,
        log_id,
        message,
    )
    return jsonify({"status": status == 200, "message": message}), status


@app.route("/webhook/atlantic/prabayar", methods=["POST"])
def atlantic_prabayar_webhook():
    return _handle("prabayar")


@app.route("/webhook/atlantic/pascabayar", methods=["POST"])
def atlantic_pascabayar_webhook():
    return _handle("pascabayar")


@app.route("/webhook/atlantic/deposit", methods=["POST"])
def atlantic_deposit_webhook():
    return _handle("deposit")


@app.route("/webhook/atlantic/transfer", methods=["POST"])
def atlantic_transfer_webhook():
    return _handle("transfer")


# Alamat lama tetap dilayani agar konfigurasi yang sudah terpasang tidak putus.
@app.route("/webhook/atlantic", methods=["POST"])
@app.route("/webhook/deposit", methods=["POST"])
def atlantic_webhook_legacy():
    return _handle("deposit")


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
    return "Atlantic & payment webhook OK", 200


if __name__ == "__main__":
    port = int(os.getenv("WEBHOOK_PORT_ATLANTIC", os.getenv("WEBHOOK_PORT", "8444")))
    app.run(host=WEBHOOK_LISTEN or "0.0.0.0", port=port)
