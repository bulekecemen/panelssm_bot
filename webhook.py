"""Endpoint webhook Atlantic Pedia (Flask).

Jalankan terpisah dari bot:
    python webhook.py
Variabel env: WEBHOOK_LISTEN, WEBHOOK_PORT (atau WEBHOOK_PORT_ATLANTIC),
ATLANTIC_WEBHOOK_SECRET (opsional, dicocokkan dengan query ?secret= atau
header X-Webhook-Secret).

Format notifikasi deposit Atlantic belum terdokumentasi resmi, jadi endpoint
ini hanya menerima, mencatat, dan menghilangkan duplikasi. Status pembayaran
tetap diverifikasi lewat API Atlantic (polling bot), bukan dari payload.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, request

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

from config import WEBHOOK_LISTEN
from database import open_database

logger = logging.getLogger("atlantic_webhook")
logging.basicConfig(level=logging.INFO)

app = Flask(__name__)

SECRET = os.getenv("ATLANTIC_WEBHOOK_SECRET", "").strip()


def _extract_id(payload) -> str:
    if isinstance(payload, dict):
        for key in ("id", "transaction_id", "deposit_id"):
            val = payload.get(key)
            if val:
                return str(val)
        data = payload.get("data")
        if isinstance(data, dict):
            for key in ("id", "transaction_id", "deposit_id"):
                val = data.get(key)
                if val:
                    return str(val)
        reff = payload.get("reff_id") or (data.get("reff_id") if isinstance(data, dict) else None)
        if reff:
            return f"reff:{reff}"
    return ""


@app.route("/webhook/atlantic", methods=["POST"])
@app.route("/webhook/deposit", methods=["POST"])
def atlantic_webhook():
    raw = request.get_data(as_text=True)
    try:
        payload = request.get_json(silent=True)
    except Exception:  # noqa: BLE001
        payload = None
    if payload is None:
        try:
            payload = request.form.to_dict()
        except Exception:  # noqa: BLE001
            payload = {}

    # Validasi rahasia opsional (dokumentasi resmi belum menetapkan skema).
    secret = request.args.get("secret") or request.headers.get("X-Webhook-Secret", "")
    if SECRET and secret != SECRET:
        logger.warning("Webhook Atlantic ditolak: secret tidak cocok.")
        return "forbidden", 403

    tx_id = _extract_id(payload)
    logger.info("Webhook Atlantic diterima: id=%s payload=%s", tx_id, raw[:500])

    # Idempotency + audit dicatat oleh bot process? Kita tulis langsung ke DB.
    import asyncio

    async def _record():
        db = await open_database()
        try:
            key = f"atlantic_webhook:{tx_id or raw[:80]}"
            claimed = await db.claim_event(key)
            if not claimed:
                logger.info("Webhook duplikat diabaikan: %s", tx_id)
                return
            await db.audit(None, "atlantic_webhook", f"{tx_id} {raw[:500]}")
        finally:
            await db.close()

    try:
        asyncio.run(_record())
    except Exception:  # noqa: BLE001
        logger.exception("Gagal mencatat webhook Atlantic.")

    # Selalu 200 agar provider tidak mengulang tanpa henti.
    return "OK", 200


@app.route("/", methods=["GET"])
def health():
    return "Atlantic webhook OK", 200


if __name__ == "__main__":
    port = int(os.getenv("WEBHOOK_PORT_ATLANTIC", os.getenv("WEBHOOK_PORT", "8444")))
    app.run(host=WEBHOOK_LISTEN or "0.0.0.0", port=port)
