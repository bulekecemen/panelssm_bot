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
from flask import Flask, request, jsonify, send_from_directory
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

MINIAPP_DIR = BASE_DIR / "miniapp"


async def _miniapp_catalog() -> dict:
    """Katalog publik Mini App: produk aktif beserta harga jual terendah."""

    from services import skp

    db = await open_database()
    try:
        settings = await db.get_settings()
        rows = await db.fetchall(
            "SELECT p.id, p.name, p.image, c.name AS category, c.emoji, "
            "c.markup_percent AS cat_markup_percent, "
            "c.markup_fixed AS cat_markup_fixed, "
            "MIN(v.price) AS min_price, "
            "SUM(CASE WHEN v.stock <> 0 THEN 1 ELSE 0 END) AS ready "
            "FROM skp_products p "
            "JOIN skp_variants v ON v.product_id = p.id AND v.status = 'active' "
            "LEFT JOIN skp_categories c ON c.api_id = p.category_key "
            "WHERE p.is_active = 1 "
            "GROUP BY p.id ORDER BY c.sort_order, p.name LIMIT 200"
        )
        items = []
        for row in rows:
            items.append(
                {
                    "name": row["name"],
                    "category": row["category"] or "Lainnya",
                    "emoji": row["emoji"] or "📦",
                    "image": row["image"] or "",
                    "price": int(
                        skp.sell_price(row["min_price"], row, settings) or 0
                    ),
                    "ready": int(row["ready"] or 0) > 0,
                }
            )
        return {
            "store": str(settings.get("bot_name") or "PENELSSMSTORE"),
            "info": str(settings.get("store_info") or ""),
            "items": items,
        }
    finally:
        await db.close()


@app.route("/miniapp", methods=["GET"])
@app.route("/miniapp/", methods=["GET"])
def miniapp_page():
    """Halaman Mini App (dibuka tombol WebApp di menu utama)."""

    return send_from_directory(MINIAPP_DIR, "index.html")


@app.route("/miniapp/catalog.json", methods=["GET"])
def miniapp_catalog():
    try:
        data = asyncio.run(_miniapp_catalog())
    except Exception:  # noqa: BLE001 - halaman tetap tampil dengan pesan error
        logger.exception("Katalog Mini App gagal dimuat.")
        return jsonify({"store": "", "info": "", "items": []}), 500
    return jsonify(data)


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
    # Jangan potong body: HMAC harus dihitung dari body mentah lengkap.
    raw = request.get_data(as_text=True)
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


async def _ingest_skp(payload: dict) -> "tuple[int, str]":
    """Proses webhook SekaliPay Reseller (katalog & order)."""

    from services import skp

    db = await open_database()
    try:
        bot = Bot(BOT_TOKEN) if BOT_TOKEN else None
        return await skp.ingest_webhook(db, bot, payload)
    finally:
        await db.close()


@app.route("/webhook/sekalipay/orders", methods=["POST"])
def skp_webhook_endpoint():
    """Webhook Reseller API: order.paid/completed/canceled/item.sent/test.

    Endpoint ini wajib terautentikasi: HMAC body (X-Signature) atau token
    X-Webhook-Token yang sama dengan PAY_WEBHOOK_SECRET / secret provider
    ``sekalipay`` di PAY_WEBHOOK_SECRETS. Tanpa secret, endpoint menolak (503).
    """

    raw = request.get_data(as_text=True)
    secret = PAY_WEBHOOK_SECRETS.get("sekalipay") or PAY_WEBHOOK_SECRET
    if not secret:
        return (
            jsonify(
                {
                    "status": False,
                    "message": "PAY_WEBHOOK_SECRET belum diatur",
                }
            ),
            503,
        )
    signature = pay_webhook.signature_from_headers(request.headers)
    if not (
        pay_webhook.signature_matches(secret, signature, raw.encode())
        or pay_webhook.token_matches(secret, _token())
    ):
        logger.warning("Webhook SekaliPay Reseller ditolak: autentikasi tidak valid.")
        return jsonify({"status": False, "message": "autentikasi tidak valid"}), 401

    try:
        status, message = asyncio.run(_ingest_skp(_payload()))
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
