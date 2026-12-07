"""Klien DOKU Direct API (Jokul, non-SNAP).

Alur yang dipakai bot:
1. ``create_online_payment()`` membuat nomor Virtual Account BRI langsung
   (BRIVA Direct API) sehingga nomor VA bisa dikirim di chat tanpa link. Bila
   layanan itu belum aktif di akun merchant, bot otomatis membuat link DOKU
   Checkout sebagai cadangan.
2. Pelanggan membayar lewat VA BRI atau halaman DOKU.
3. ``check_payment()`` menanyakan status transaksi ke Check Status API.

Karena status diambil dengan polling, bot tidak membutuhkan domain publik,
webhook, atau port yang terbuka — aman dijalankan di Termux/Pterodactyl.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Mapping

import httpx

from config import HTTP_TIMEOUT
from utils.helpers import now_utc, parse_dt, utc_iso

logger = logging.getLogger(__name__)

# Bot hanya memakai endpoint produksi DOKU; tidak ada mode sandbox.
BASE_URL = "https://api.doku.com"
CHECKOUT_PATH = "/checkout/v1/payment"
STATUS_PATH = "/orders/v1/status/{reference}"
# BRIVA Direct API: membuat nomor Virtual Account BRI tanpa halaman Checkout.
BRI_VA_PATH = "/bri-virtual-account/v2/payment-code"
BRI_VA_CHANNEL = "BRI VA"
# Kanal yang ditawarkan di halaman Checkout DOKU. Nilai ini dikirim di
# ``payment.payment_method_types`` agar kanal lain yang aktif di akun tidak
# ikut ditampilkan. QRIS jadi pilihan utama, ditambah Virtual Account BRI.
PAYMENT_METHOD_TYPES = ["QRIS", "VIRTUAL_ACCOUNT_BRI"]
# Dipakai bila DOKU menolak karena salah satu kanal di daftar utama belum aktif
# (misalnya QRIS masih berstatus UPDATING di dashboard). Request diulang sekali
# hanya dengan kanal ini supaya pembayaran tetap bisa dibuat.
FALLBACK_PAYMENT_METHOD_TYPES = ["VIRTUAL_ACCOUNT_BRI"]

# Selisih jam perangkat terhadap jam server DOKU (detik). DOKU menolak
# ``Request-Timestamp`` di luar ±60 detik, jadi nilai ini dihitung ulang dari
# header ``Date`` pada setiap balasan dan dipakai untuk mengoreksi timestamp.
_CLOCK_OFFSET = 0.0

# Status transaksi DOKU yang dianggap lunas.
PAID_STATUSES = {"SUCCESS"}


class DokuError(Exception):
    """Kesalahan DOKU dengan pesan yang aman ditampilkan ke pengguna."""


def is_enabled(settings: Mapping[str, Any]) -> bool:
    """True jika pembayaran online DOKU aktif dan kredensialnya lengkap."""

    return (
        str(settings.get("doku_enabled") or "0") == "1"
        and bool(str(settings.get("doku_client_id") or "").strip())
        and bool(str(settings.get("doku_secret_key") or "").strip())
    )


def payment_reference(invoice: str) -> str:
    """Nomor invoice yang dikirim ke DOKU.

    DOKU membatasi 64 karakter dan tidak mengizinkan simbol untuk kanal Kartu
    Kredit Indonesia, jadi hanya huruf/angka yang dipakai.
    """

    reference = "".join(char for char in str(invoice) if char.isalnum())
    return reference[:64] or uuid.uuid4().hex[:20]


def signature(
    client_id: str,
    request_id: str,
    timestamp: str,
    target: str,
    secret_key: str,
    digest: "str | None" = None,
) -> str:
    """Signature non-SNAP: HMAC-SHA256 base64 dari komponen header."""

    components = [
        f"Client-Id:{client_id}",
        f"Request-Id:{request_id}",
        f"Request-Timestamp:{timestamp}",
        f"Request-Target:{target}",
    ]
    if digest is not None:
        components.append(f"Digest:{digest}")
    raw = "\n".join(components)
    mac = hmac.new(
        secret_key.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256
    ).digest()
    return "HMACSHA256=" + base64.b64encode(mac).decode("ascii")


def _digest(body: str) -> str:
    return base64.b64encode(
        hashlib.sha256(body.encode("utf-8")).digest()
    ).decode("ascii")


def clock_offset() -> float:
    """Selisih jam perangkat terhadap jam DOKU dalam detik."""

    return _CLOCK_OFFSET


def reset_clock() -> None:
    """Hapus koreksi jam yang tersimpan (dipakai oleh pengujian)."""

    global _CLOCK_OFFSET
    _CLOCK_OFFSET = 0.0


def _timestamp() -> str:
    now = datetime.now(timezone.utc) + timedelta(seconds=_CLOCK_OFFSET)
    return now.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_http_date(value: str) -> "datetime | None":
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _sync_clock(response: Any) -> float:
    """Koreksi timestamp dari header ``Date`` balasan DOKU.

    Header itu memakai jam server DOKU, sehingga selisihnya tetap terbaca
    walau request ditolak karena ``Request-Timestamp``. Bila header tidak ada,
    koreksi sebelumnya dibiarkan apa adanya.
    """

    global _CLOCK_OFFSET
    headers = getattr(response, "headers", None)
    server = _parse_http_date(str((headers or {}).get("date") or ""))
    if server is None:
        return _CLOCK_OFFSET
    skew = (server - datetime.now(timezone.utc)).total_seconds()
    _CLOCK_OFFSET = skew if abs(skew) > 1 else 0.0
    return _CLOCK_OFFSET


def _read_payload(response: Any) -> "dict[str, Any]":
    try:
        payload = response.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _parse_expired(value: Any) -> "str | None":
    """Ubah ``expired_date`` DOKU (yyyyMMddHHmmss WIB) menjadi ISO UTC."""

    raw = str(value or "").strip()
    if len(raw) < 14 or not raw[:14].isdigit():
        return None
    try:
        wib = datetime.strptime(raw[:14], "%Y%m%d%H%M%S").replace(
            tzinfo=timezone(timedelta(hours=7))
        )
    except ValueError:
        return None
    return utc_iso(wib.astimezone(timezone.utc))


def _parse_iso(value: Any) -> "str | None":
    """Ubah tanggal ISO (mis. ``expired_date_utc``) menjadi ISO UTC."""

    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return utc_iso(parsed.astimezone(timezone.utc))


CREDENTIAL_ERROR_WORDS = (
    "signature",
    "client id",
    "clientid",
    "api key",
    "apikey",
    "unauthorized",
    "unauthenticated",
    "credential",
)


def _normalized(message: str) -> str:
    """Huruf kecil, tanpa tanda hubung/garis bawah, spasi dirapikan."""

    return " ".join(
        str(message or "").lower().replace("-", " ").replace("_", " ").split()
    )


def is_timestamp_error(message: str) -> bool:
    """True bila DOKU menolak request karena ``Request-Timestamp`` melenceng.

    Kesalahan ini terjadi sebelum signature diperiksa, jadi TIDAK boleh
    dianggap sebagai bukti bahwa Client ID/Secret Key valid.
    """

    normalized = _normalized(message)
    return (
        "request timestamp" in normalized
        or "timestamp is not in" in normalized
        or "not in +- 60 second" in normalized
    )


def credentials_accepted(status_code: int, message: str) -> bool:
    """Tafsirkan balasan DOKU saat tes kredensial.

    Hanya 401/403 atau pesan yang menyebut Client ID/signature/API key yang
    dianggap kredensial ditolak. HTTP 400 lain (misalnya format invoice uji
    tidak dikenal) berarti signature sudah diterima, dan 404 hanya berarti
    invoice uji tidak ada. Penolakan karena ``Request-Timestamp`` di luar
    ±60 detik juga dianggap belum lolos: DOKU berhenti di pemeriksaan waktu,
    sehingga signature belum diverifikasi. Tanda hubung dinormalisasi lebih
    dulu supaya ``Invalid Client-Id`` terbaca sama dengan ``invalid client id``.
    """

    if status_code in (401, 403):
        return False
    if is_timestamp_error(message):
        return False
    normalized = _normalized(message)
    if any(word in normalized for word in CREDENTIAL_ERROR_WORDS):
        return False
    return True


def is_channel_inactive(message: str) -> bool:
    """True bila DOKU menolak karena kanal pembayaran belum aktif di akun merchant."""

    normalized = _normalized(message)
    return (
        "payment channel is inactive" in normalized
        or "channel is inactive" in normalized
        or "belum aktif di akun doku" in normalized
    )


def is_client_id_error(message: str) -> bool:
    """True bila pesan DOKU menunjuk Client ID yang tidak dikenali."""

    normalized = _normalized(message)
    return "client id" in normalized or "clientid" in normalized


def credential_hint(message: str) -> str:
    """Saran perbaikan saat DOKU menolak Client ID atau signature."""

    normalized = _normalized(message)
    if is_timestamp_error(message):
        return (
            "Jam server/perangkat bot melenceng lebih dari 60 detik dari jam "
            "DOKU. Bot sudah mencoba menyelaraskan timestamp dari jam server "
            "DOKU dan mengulang request, tetapi masih ditolak. Sinkronkan jam "
            "perangkat (Android: Set time automatically; VPS: timedatectl "
            "set-ntp true), lalu tekan ✅ Tes Kredensial DOKU lagi."
        )
    if is_channel_inactive(message):
        return (
            "Kanal pembayaran online (QRIS / Virtual Account BRI) belum aktif "
            "di akun DOKU merchant, jadi DOKU menolak pembuatan pembayaran. "
            "Buka DOKU Dashboard → aktifkan layanan QRIS dan/atau Virtual "
            "Account BRI (panduan: https://docs.doku.com/get-started/"
            "manage-business/activate-services). Aktivasi QRIS butuh "
            "persetujuan akuisisi dan bisa memakan waktu; setelah aktif, tekan "
            "✅ Tes Kredensial DOKU lalu coba ⚡ Bayar Online lagi. Sementara "
            "itu pelanggan tetap bisa memakai transfer manual."
        )
    if is_client_id_error(message):
        return (
            "Client ID tidak dikenali DOKU. Bot memakai endpoint produksi "
            "(api.doku.com), jadi salin ulang Client ID akun produksi dari "
            "dashboard.doku.com: Panel Admin → ⚙️ Pengaturan Bot → "
            "🆔 Client ID DOKU, lalu tekan ✅ Tes Kredensial DOKU."
        )
    if "signature" in normalized:
        return (
            "Signature ditolak: Secret Key tidak cocok dengan Client ID. Pastikan "
            "keduanya berasal dari akun DOKU produksi yang sama."
        )
    return ""


CLIENT_ID_RE = re.compile(r"^(?:BRN|MCH)-[0-9A-Za-z]+(?:-[0-9A-Za-z]+)*$")
SECRET_KEY_RE = re.compile(r"^SK-[0-9A-Za-z_-]{8,}$")
MASK_MARKERS = ("*", "…", "•", "...")


def _looks_like_public_key(value: str) -> bool:
    upper = value.upper()
    return "PUBLIC KEY" in upper or "PRIVATE KEY" in upper


def credential_mismatch(kind: str, value: str) -> "str | None":
    """Pesan singkat bila nilai jelas bukan untuk kolom ``kind``.

    ``kind`` bernilai ``"client_id"`` atau ``"secret_key"``. Pemeriksaan ini
    sengaja longgar: tujuannya menangkap salah tempel yang jelas (Secret Key,
    API Key, atau public key di kolom yang keliru, serta nilai tersamarkan),
    bukan memvalidasi kredensial ke DOKU.
    """

    text = str(value or "").strip()
    if kind == "client_id":
        if _looks_like_public_key(text):
            return (
                "Itu public key DOKU, bukan Client ID, dan bot tidak memakainya. "
                "Isi Client ID (BRN-…) lewat tombol 🆔 Client ID DOKU."
            )
        if text.lower().startswith("doku_key_"):
            return (
                "Itu API Key (doku_key_…) yang tidak dipakai DOKU Checkout. "
                "Isi Client ID (BRN-…) lewat tombol 🆔 Client ID DOKU."
            )
        if text.upper().startswith("SK-"):
            return (
                "Itu Secret Key. Tempel lewat tombol 🗝️ Secret Key DOKU, lalu "
                "isi Client ID (BRN-…) di tombol 🆔 Client ID DOKU."
            )
        if not CLIENT_ID_RE.match(text):
            return (
                "Client ID DOKU berbentuk BRN-… (mis. BRN-0239-1736742088036). "
                "Tekan tombol 🆔 Client ID DOKU lalu tempel ulang."
            )
        return None

    if _looks_like_public_key(text):
        return (
            "Itu public key DOKU, bukan Secret Key, dan bot tidak memakainya. "
            "Isi Secret Key (SK-…) lewat tombol 🗝️ Secret Key DOKU."
        )
    if text.lower().startswith("doku_key_"):
        return (
            "Itu API Key (doku_key_…) yang tidak dipakai DOKU Checkout. Isi "
            "Secret Key (SK-…) lewat tombol 🗝️ Secret Key DOKU."
        )
    if text.upper().startswith(("BRN-", "MCH-")):
        return (
            "Itu Client ID. Tempel lewat tombol 🆔 Client ID DOKU, lalu isi "
            "Secret Key (SK-…) di tombol 🗝️ Secret Key DOKU."
        )
    if any(marker in text for marker in MASK_MARKERS):
        return (
            "Itu Secret Key versi tersamarkan, bukan nilai lengkapnya. Klik "
            "Reveal Key + OTP, lalu Copy Secret Key dan tempel lagi."
        )
    if not SECRET_KEY_RE.match(text):
        return (
            "Secret Key DOKU diawali SK-… dan panjangnya puluhan karakter. "
            "Tekan tombol 🗝️ Secret Key DOKU lalu tempel nilai lengkapnya."
        )
    return None


def _error_message(payload: Any, fallback: str) -> str:
    """Ambil alasan penolakan dari bentuk respons DOKU yang didokumentasikan.

    Respons sukses memakai ``message`` (daftar), sedangkan respons gagal
    (HTTP 400) memakai ``error_messages``. Keduanya dibaca supaya pesan asli
    DOKU seperti ``Invalid Client-Id`` tetap tampil di panel dan petunjuk
    perbaikannya bisa dipilih.
    """

    if isinstance(payload, Mapping):
        message = payload.get("message")
        if isinstance(message, list):
            text = "; ".join(str(item) for item in message if str(item).strip())
            if text:
                return text
        errors = payload.get("error_messages")
        if isinstance(errors, list):
            text = "; ".join(str(item) for item in errors if str(item).strip())
            if text:
                return text
        error = payload.get("error")
        if isinstance(error, Mapping):
            text = str(error.get("message") or "").strip()
            if text:
                return text
    return fallback


class DokuClient:
    """Pembungkus tipis dua endpoint DOKU yang dipakai bot."""

    def __init__(
        self,
        client_id: str,
        secret_key: str,
        timeout: float = HTTP_TIMEOUT,
    ) -> None:
        self.client_id = client_id.strip()
        self.secret_key = secret_key.strip()
        self.base_url = BASE_URL
        self.timeout = timeout
        self.clock_corrected = False

    def _headers(
        self, request_id: str, timestamp: str, target: str, digest: "str | None" = None
    ) -> "dict[str, str]":
        headers = {
            "Client-Id": self.client_id,
            "Request-Id": request_id,
            "Request-Timestamp": timestamp,
            "Signature": signature(
                self.client_id,
                request_id,
                timestamp,
                target,
                self.secret_key,
                digest,
            ),
        }
        if digest is not None:
            headers["Digest"] = digest
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        body: "str | None",
        network_error: str,
    ) -> httpx.Response:
        """Kirim request bertanda tangan, ulangi sekali bila jam melenceng.

        DOKU menolak ``Request-Timestamp`` di luar ±60 detik dari jamnya sebelum
        memeriksa signature. Header ``Date`` pada balasan dipakai untuk mengukur
        selisih jam perangkat, lalu request diulang dengan timestamp terkoreksi.
        """

        for attempt in (1, 2):
            offset_before = clock_offset()
            request_id = str(uuid.uuid4())
            timestamp = _timestamp()
            digest = _digest(body) if body is not None else None
            headers = self._headers(request_id, timestamp, path, digest)
            if body is not None:
                headers["Content-Type"] = "application/json"
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    if method == "POST":
                        response = await client.post(
                            self.base_url + path,
                            content=(body or "").encode("utf-8"),
                            headers=headers,
                        )
                    else:
                        response = await client.get(
                            self.base_url + path, headers=headers
                        )
            except httpx.HTTPError as exc:
                logger.warning("Gagal menghubungi DOKU: %s", exc)
                raise DokuError(network_error) from exc
            _sync_clock(response)
            try:
                payload = _read_payload(response)
            except httpx.HTTPError as exc:
                # Koneksi bisa terputus saat body balasan sedang dibaca.
                logger.warning("Gagal membaca balasan DOKU: %s", exc)
                raise DokuError(network_error) from exc
            if attempt == 1:
                message = _error_message(payload, "")
                if is_timestamp_error(message) and abs(clock_offset() - offset_before) > 1:
                    logger.warning(
                        "Jam perangkat melenceng %.0f detik; request DOKU diulang",
                        clock_offset(),
                    )
                    self.clock_corrected = True
                    continue
            return response
        raise DokuError(network_error)

    async def create_payment(
        self,
        reference: str,
        amount: int,
        minutes: int = 60,
    ) -> "dict[str, Any]":
        """Buat sesi DOKU Checkout dan kembalikan URL pembayarannya."""

        network_error = (
            "Tidak dapat menghubungi DOKU. Periksa koneksi server lalu coba lagi."
        )
        candidates = [PAYMENT_METHOD_TYPES]
        if FALLBACK_PAYMENT_METHOD_TYPES != PAYMENT_METHOD_TYPES:
            candidates.append(FALLBACK_PAYMENT_METHOD_TYPES)

        response = None
        payload: "dict[str, Any]" = {}
        message = ""
        for index, methods in enumerate(candidates):
            body = {
                "order": {
                    "amount": int(amount),
                    "invoice_number": reference,
                },
                "payment": {
                    "payment_due_date": max(1, min(int(minutes), 10080)),
                    "payment_method_types": list(methods),
                },
            }
            raw_body = json.dumps(body, separators=(",", ":"))
            response = await self._request(
                "POST", CHECKOUT_PATH, raw_body, network_error
            )
            payload = _read_payload(response)
            if response.status_code < 400:
                break
            message = _error_message(
                payload, f"DOKU menolak permintaan (HTTP {response.status_code})."
            )
            logger.warning(
                "DOKU create payment gagal (%s): %s", ", ".join(methods), message
            )
            if not is_channel_inactive(message) or index == len(candidates) - 1:
                break
            logger.warning(
                "Kanal %s belum aktif; request diulang dengan %s",
                ", ".join(methods),
                ", ".join(FALLBACK_PAYMENT_METHOD_TYPES),
            )

        if response is None:
            raise DokuError(network_error)

        if response.status_code >= 400:
            if is_channel_inactive(message):
                message = (
                    "Kanal pembayaran online (QRIS / Virtual Account BRI) belum "
                    f"aktif di akun DOKU merchant. (DOKU: {message})"
                )
            raise DokuError(message)

        payment = (payload.get("response") or {}).get("payment") or {}
        url = str(payment.get("url") or "").strip()
        if not url:
            raise DokuError(
                _error_message(payload, "DOKU tidak mengembalikan URL pembayaran.")
            )
        return {
            "url": url,
            "token_id": str(payment.get("token_id") or ""),
            "expires_at": _parse_expired(payment.get("expired_date")),
        }

    async def create_bri_va(
        self,
        reference: str,
        amount: int,
        minutes: int = 60,
        customer_name: str = "",
    ) -> "dict[str, Any]":
        """Buat nomor Virtual Account BRI lewat BRIVA Direct API.

        Berbeda dari Checkout, respons endpoint ini berisi
        ``virtual_account_info.virtual_account_number`` sehingga nomornya bisa
        ditampilkan langsung di chat tanpa link.
        """

        network_error = (
            "Tidak dapat menghubungi DOKU. Periksa koneksi server lalu coba lagi."
        )
        body: "dict[str, Any]" = {
            "order": {
                "invoice_number": reference,
                "amount": int(amount),
            },
            "virtual_account_info": {
                "billing_type": "FIX_BILL",
                "expired_time": max(1, min(int(minutes), 10080)),
                "reusable_status": False,
                "info1": "PENELSSMSTORE",
                # info1/info2 dibatasi DOKU 20 karakter.
                "info2": reference[:20],
            },
        }
        name = " ".join(str(customer_name or "").split())[:20]
        if name:
            body["customer"] = {"name": name}
        raw_body = json.dumps(body, separators=(",", ":"))
        response = await self._request("POST", BRI_VA_PATH, raw_body, network_error)
        payload = _read_payload(response)
        if response.status_code >= 400:
            raise DokuError(
                _error_message(
                    payload,
                    "DOKU menolak pembuatan Virtual Account BRI "
                    f"(HTTP {response.status_code}).",
                )
            )
        info = payload.get("virtual_account_info") or (
            (payload.get("response") or {}).get("virtual_account_info") or {}
        )
        number = str(info.get("virtual_account_number") or "").strip()
        if not number:
            raise DokuError(
                _error_message(
                    payload, "DOKU tidak mengembalikan nomor Virtual Account BRI."
                )
            )
        return {
            "va_number": number,
            "channel": BRI_VA_CHANNEL,
            "url": str(info.get("how_to_pay_page") or "").strip(),
            "reference": reference,
            "expires_at": _parse_iso(info.get("expired_date_utc"))
            or _parse_expired(info.get("expired_date")),
        }

    async def check_credentials(self) -> "dict[str, Any]":
        """Uji Client ID + Secret Key tanpa membuat transaksi.

        Check Status API dipanggil dengan nomor invoice acak: signature yang
        salah ditolak dengan HTTP 401/403, sedangkan kredensial yang benar
        berujung pada 404 "not found" karena invoice tersebut tidak ada.
        Pesan DOKU dikembalikan apa adanya agar bisa ditampilkan di panel.
        """

        reference = "CREDTEST" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        target = STATUS_PATH.format(reference=reference)
        response = await self._request(
            "GET",
            target,
            None,
            "Tidak dapat menghubungi DOKU. Periksa koneksi server lalu coba lagi.",
        )
        payload = _read_payload(response)

        code = int(response.status_code)
        message = _error_message(payload, f"DOKU membalas HTTP {code} tanpa pesan.")
        return {
            "ok": credentials_accepted(code, message),
            "status_code": code,
            "message": message,
            "base_url": self.base_url,
            "clock_corrected": self.clock_corrected,
            "clock_offset": clock_offset(),
        }

    async def check_status(self, reference: str) -> "dict[str, Any]":
        """Ambil status transaksi berdasarkan nomor invoice DOKU."""

        target = STATUS_PATH.format(reference=reference)
        response = await self._request(
            "GET",
            target,
            None,
            "Tidak dapat menghubungi DOKU untuk cek status.",
        )
        payload = _read_payload(response)

        if response.status_code >= 400:
            raise DokuError(
                _error_message(
                    payload, f"DOKU menolak cek status (HTTP {response.status_code})."
                )
            )

        transaction = payload.get("transaction") or {}
        order = payload.get("order") or {}
        amount_raw = order.get("amount")
        try:
            amount = int(float(amount_raw))
        except (TypeError, ValueError):
            amount = None
        return {
            "status": str(transaction.get("status") or "").upper(),
            "order_status": str(order.get("status") or "").upper(),
            "amount": amount,
            "channel": str((payload.get("channel") or {}).get("id") or ""),
            "raw": payload,
        }


def client_from_settings(settings: Mapping[str, Any]) -> DokuClient:
    """Bangun klien dari pengaturan panel admin; lempar DokuError bila kosong."""

    if not is_enabled(settings):
        raise DokuError(
            "Pembayaran online DOKU belum diaktifkan admin. "
            "Gunakan transfer manual atau hubungi admin."
        )
    return DokuClient(
        str(settings.get("doku_client_id") or ""),
        str(settings.get("doku_secret_key") or ""),
    )


def _remaining_minutes(order: Mapping[str, Any]) -> int:
    deadline = parse_dt(order.get("payment_deadline"))
    if deadline is None:
        return 60
    seconds = (deadline - now_utc()).total_seconds()
    return max(1, min(int(seconds // 60) or 1, 1440))


async def create_payment_for(
    db, table: str, order: Mapping[str, Any]
) -> "dict[str, Any]":
    """Buat (atau pakai ulang) link pembayaran DOKU untuk satu pesanan.

    ``table`` hanya boleh ``orders`` atau ``nokos_orders`` (konstanta internal,
    bukan input pengguna).
    """

    if table not in ("orders", "nokos_orders"):
        raise DokuError("Tabel pesanan tidak dikenal.")

    existing_url = str(order.get("payment_url") or "").strip()
    existing_expiry = parse_dt(order.get("payment_expires_at"))
    if existing_url and (existing_expiry is None or existing_expiry > now_utc()):
        return {
            "url": existing_url,
            "expires_at": existing_expiry,
            "reference": str(order.get("payment_ref") or ""),
            "reused": True,
        }

    settings = await db.get_settings()
    client = client_from_settings(settings)
    reference = payment_reference(str(order["invoice"]))
    # Kunci idempotensi per pembuatan sesi pembayaran (untuk audit/retry).
    idempotency_key = str(uuid.uuid4())
    result = await client.create_payment(
        reference, int(order["total_price"]), _remaining_minutes(order)
    )
    await db.execute(
        f"UPDATE {table} SET payment_url = ?, payment_ref = ?, "
        "payment_expires_at = ?, idempotency_key = ?, updated_at = ? "
        "WHERE id = ? AND payment_status = 'pending_payment'",
        (
            result["url"],
            reference,
            result.get("expires_at"),
            idempotency_key,
            utc_iso(),
            int(order["id"]),
        ),
    )
    await db.audit(
        None,
        "doku_payment_created",
        f"{order['invoice']} ref={reference} total={order['total_price']}",
    )
    result["reference"] = reference
    result["reused"] = False
    return result


async def create_online_payment(
    db, table: str, order: Mapping[str, Any]
) -> "dict[str, Any]":
    """Buat pembayaran online: nomor VA BRI langsung, atau link Checkout.

    Nomor Virtual Account BRI dikirim langsung di chat supaya pelanggan tidak
    perlu membuka link DOKU. Bila layanan BRIVA Direct API belum aktif di akun
    merchant (atau DOKU menolaknya karena alasan lain), bot otomatis membuat
    link DOKU Checkout supaya pembayaran tetap bisa diselesaikan.

    ``table`` hanya boleh ``orders`` atau ``nokos_orders`` (konstanta internal,
    bukan input pengguna).
    """

    if table not in ("orders", "nokos_orders"):
        raise DokuError("Tabel pesanan tidak dikenal.")

    existing_expiry = parse_dt(order.get("payment_expires_at"))
    if existing_expiry is None or existing_expiry > now_utc():
        existing_va = str(order.get("payment_va") or "").strip()
        if existing_va:
            return {
                "va_number": existing_va,
                "channel": str(order.get("payment_channel") or BRI_VA_CHANNEL),
                "url": str(order.get("payment_url") or ""),
                "expires_at": existing_expiry,
                "reference": str(order.get("payment_ref") or ""),
                "reused": True,
            }
        existing_url = str(order.get("payment_url") or "").strip()
        if existing_url:
            return {
                "va_number": "",
                "channel": str(order.get("payment_channel") or "DOKU Checkout"),
                "url": existing_url,
                "expires_at": existing_expiry,
                "reference": str(order.get("payment_ref") or ""),
                "reused": True,
            }

    settings = await db.get_settings()
    client = client_from_settings(settings)
    reference = payment_reference(str(order["invoice"]))
    minutes = _remaining_minutes(order)
    amount = int(order["total_price"])

    va_error = ""
    try:
        result = await client.create_bri_va(
            reference, amount, minutes, str(order.get("customer_name") or "")
        )
    except DokuError as exc:
        # Layanan BRIVA Direct API belum aktif/ditolak: pakai link Checkout.
        va_error = str(exc)
        logger.warning(
            "Virtual Account BRI langsung gagal untuk %s: %s", reference, va_error
        )
        result = await client.create_payment(reference, amount, minutes)
        result["va_number"] = ""
        result["channel"] = "DOKU Checkout"

    idempotency_key = str(uuid.uuid4())
    if result.get("va_number"):
        await db.execute(
            f"UPDATE {table} SET payment_va = ?, payment_channel = ?, "
            "payment_ref = ?, payment_expires_at = ?, idempotency_key = ?, "
            "updated_at = ? WHERE id = ? AND payment_status = 'pending_payment'",
            (
                result["va_number"],
                result.get("channel") or BRI_VA_CHANNEL,
                reference,
                result.get("expires_at"),
                idempotency_key,
                utc_iso(),
                int(order["id"]),
            ),
        )
        await db.audit(
            None,
            "doku_va_created",
            f"{order['invoice']} ref={reference} va={result['va_number']} "
            f"total={amount}",
        )
    else:
        await db.execute(
            f"UPDATE {table} SET payment_url = ?, payment_channel = ?, "
            "payment_ref = ?, payment_expires_at = ?, idempotency_key = ?, "
            "updated_at = ? WHERE id = ? AND payment_status = 'pending_payment'",
            (
                result["url"],
                "DOKU Checkout",
                reference,
                result.get("expires_at"),
                idempotency_key,
                utc_iso(),
                int(order["id"]),
            ),
        )
        await db.audit(
            None,
            "doku_payment_created",
            f"{order['invoice']} ref={reference} total={amount}",
        )

    result["reference"] = reference
    result["reused"] = False
    if va_error:
        result["va_error"] = va_error
    return result


async def check_payment(db, order: Mapping[str, Any]) -> "dict[str, Any]":
    """Cek status transaksi DOKU untuk satu pesanan."""

    reference = str(order.get("payment_ref") or "").strip() or payment_reference(
        str(order["invoice"])
    )
    settings = await db.get_settings()
    client = client_from_settings(settings)
    result = await client.check_status(reference)
    result["reference"] = reference
    return result
