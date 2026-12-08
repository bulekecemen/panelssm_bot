"""Endpoint HTTP kecil untuk mutasi bank (webhook aggregator / SMS forwarder).

Bot berjalan sebagai polling Telegram tanpa web framework, jadi server ini
memakai ``http.server`` dari pustaka standar: tidak ada dependensi baru dan
aman di Termux/Pterodactyl. Endpoint hanya menerima request dengan token yang
sama dengan ``WEBHOOK_TOKEN`` di ``.env``.

Jalur:

- ``POST /mutasi?token=...``  -> payload JSON aggregator (Moota dan sejenisnya)
- ``POST /sms?token=...``     -> teks SMS (body mentah, form, atau JSON)
- ``GET  /sms?token=...&text=...`` -> alternatif mudah untuk Tasker

Semua payload diteruskan ke ``services.mutations.ingest`` sehingga aturan
pencocokan nominalnya sama dengan CSV.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from services import mutations

logger = logging.getLogger(__name__)


class MutationServer:
    """Server HTTP daemon yang menjembatani request ke event loop bot."""

    def __init__(
        self,
        db,
        bot,
        loop: asyncio.AbstractEventLoop,
        token: str,
        port: int,
        host: str = "0.0.0.0",
        buatqris_enabled: bool = False,
    ) -> None:
        self.db = db
        self.bot = bot
        self.loop = loop
        self.token = token
        self.port = int(port)
        self.host = host
        self.buatqris_enabled = bool(buatqris_enabled)
        self._httpd: "ThreadingHTTPServer | None" = None
        self._thread: "threading.Thread | None" = None

    # --------------------------------------------------------------- lifecycle
    def start(self) -> bool:
        if not self.token and not self.buatqris_enabled:
            logger.error(
                "Endpoint HTTP butuh WEBHOOK_TOKEN atau integrasi BuatQris aktif. "
                "Server tidak dijalankan."
            )
            return False
        if self._thread is not None:
            return True
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
                logger.debug("mutasi-http: " + fmt, *args)

            def _answer(self, code: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _authorized(self, query: dict[str, list[str]]) -> bool:
                supplied = (query.get("token") or [""])[0] or self.headers.get(
                    "X-Webhook-Token", ""
                )
                return bool(supplied) and hmac.compare_digest(
                    str(supplied), server.token
                )

            def do_GET(self) -> None:  # noqa: N802
                parts = urlsplit(self.path)
                query = parse_qs(parts.query)
                if not self._authorized(query):
                    self._answer(403, {"ok": False, "error": "token tidak valid"})
                    return
                if parts.path.rstrip("/") not in ("/sms", "/mutasi"):
                    self._answer(404, {"ok": False, "error": "endpoint tidak dikenal"})
                    return
                text = (query.get("text") or query.get("message") or [""])[0]
                if not text:
                    self._answer(400, {"ok": False, "error": "text kosong"})
                    return
                self._handle_sms(text)

            def do_POST(self) -> None:  # noqa: N802
                parts = urlsplit(self.path)
                path = parts.path.rstrip("/") or "/"
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(min(length, 1_000_000)) if length else b""
                text = raw.decode("utf-8", errors="replace")
                if path == "/buatqris":
                    # Webhook BuatQris diautentikasi HMAC (bukan token URL).
                    self._handle_buatqris(
                        raw,
                        self.headers.get("X-BuatQris-Signature", ""),
                        self.headers.get("X-BuatQris-Event", ""),
                    )
                    return
                query = parse_qs(parts.query)
                if not self._authorized(query):
                    self._answer(403, {"ok": False, "error": "token tidak valid"})
                    return
                if path not in ("/sms", "/mutasi", "/webhook"):
                    self._answer(404, {"ok": False, "error": "endpoint tidak dikenal"})
                    return
                if path in ("/sms", "/webhook"):
                    try:
                        payload = json.loads(text) if text.strip() else {}
                    except json.JSONDecodeError:
                        payload = None
                    if isinstance(payload, dict):
                        sms = str(
                            payload.get("text")
                            or payload.get("message")
                            or payload.get("sms")
                            or ""
                        )
                        if sms:
                            self._handle_sms(sms)
                            return
                    elif path == "/sms":
                        self._handle_sms(text)
                        return
                self._handle_webhook(text)

            # ------------------------------------------------------ dispatch
            def _run(self, coro) -> None:
                future = asyncio.run_coroutine_threadsafe(coro, server.loop)
                try:
                    future.result(timeout=60)
                except Exception:  # noqa: BLE001 - jangan hentikan server
                    logger.exception("Gagal memproses mutasi dari endpoint HTTP.")

            def _handle_buatqris(
                self, raw: bytes, signature: str, event_header: str
            ) -> None:
                """Verifikasi tanda tangan lalu proses event pembayaran QRIS."""

                future = asyncio.run_coroutine_threadsafe(
                    server.process_buatqris(raw, signature, event_header),
                    server.loop,
                )
                try:
                    ok, code = future.result(timeout=5)
                except Exception:  # noqa: BLE001 - server tidak boleh mati
                    logger.exception("Gagal memproses webhook BuatQris.")
                    ok, code = False, 500
                self._answer(int(code), {"ok": bool(ok)})

            def _handle_sms(self, text: str) -> None:
                items = mutations.parse_mutation_sms(text)
                if not items:
                    self._answer(422, {"ok": False, "error": "SMS tidak dikenali"})
                    return
                self._run(mutations.ingest(server.db, server.bot, items, "sms_forwarder"))
                self._answer(200, {"ok": True, "source": "sms_forwarder"})

            def _handle_webhook(self, text: str) -> None:
                try:
                    payload = json.loads(text)
                except json.JSONDecodeError:
                    self._answer(400, {"ok": False, "error": "payload bukan JSON"})
                    return
                items = mutations.parse_mutation_webhook(payload)
                if not items:
                    self._answer(422, {"ok": False, "error": "tidak ada mutasi valid"})
                    return
                self._run(
                    mutations.ingest(server.db, server.bot, items, "webhook_aggregator")
                )
                self._answer(200, {"ok": True, "source": "webhook_aggregator"})

        self._httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, name="mutation-http", daemon=True
        )
        self._thread.start()
        logger.info(
            "Endpoint mutasi aktif di http://%s:%s/{mutasi,sms} (provider webhook/SMS).",
            self.host,
            self.port,
        )
        return True

    async def process_buatqris(
        self, raw: bytes, signature: str, event_header: str = ""
    ) -> "tuple[bool, int]":
        """Verifikasi HMAC body mentah lalu terapkan status transaksi."""

        from services import buatqris

        settings = await self.db.get_settings()
        cfg = buatqris.buatqris_config(settings)
        if not cfg["signing_secret"]:
            logger.error(
                "Webhook BuatQris ditolak: signing secret belum diisi di panel."
            )
            return False, 503
        if not buatqris.verify_signature(cfg["signing_secret"], raw, signature):
            logger.warning("Webhook BuatQris dengan tanda tangan tidak valid ditolak.")
            return False, 401
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return False, 400
        event, transaction_id, status = buatqris.parse_event(payload)
        if event.startswith("withdrawal") or not transaction_id:
            # Penarikan saldo bukan bagian dari alur pesanan; balas 2xx saja.
            return True, 200
        try:
            ok, message = await buatqris.apply_status(
                self.bot, self.db, transaction_id, status
            )
        except Exception:  # noqa: BLE001 - log lalu minta retry
            logger.exception("Gagal menerapkan status QRIS %s.", transaction_id)
            return False, 500
        logger.info(
            "Webhook BuatQris %s (%s) → %s: %s",
            transaction_id,
            event_header or event or status,
            ok,
            message,
        )
        return True, 200

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        self._thread = None
