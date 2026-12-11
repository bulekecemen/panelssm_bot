"""Pemeriksaan mandiri PENELSSMSTORE (tanpa Telegram / internet).

Menjalankan skenario nyata pada database SQLite sementara dengan adapter
provider palsu, untuk memastikan:

1. Perhitungan markup & pembulatan benar.
2. Pesanan TIDAK dikirim ke provider sebelum pembayaran diverifikasi.
3. Verifikasi pembayaran mengirim pesanan tepat satu kali (idempoten).
4. Pembayaran yang ditolak/kedaluwarsa tidak pernah diproses.
5. Bukti ganda, invoice unik, sinkronisasi katalog, dan backup bekerja.

Jalankan:  python tools/selfcheck.py
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database import Database  # noqa: E402
from services import (  # noqa: E402
    catalog,
    channel,
    chatlog,
    mutations,
    nokos as nokos_service,
    notify as notify_service,
    orders as order_service,
    atlantic as atlantic_service,
    atlantic_webhook as atlantic_webhook_service,
    pay_webhook as pay_webhook_service,
    ppob as ppob_service,
    pricing,
    receipts,
    smm_api,
    jobs as jobs_service,
    tokoshopp_flow as tokoshopp_flow_service,
    tokoshopp_pay as tokoshopp_service,
    zannpay_flow as zannpay_flow_service,
    zannpay_pay as zannpay_service,
)
import zannpay  # noqa: E402
from tokoshopp.models import PaymentStatus, QrisTransaction  # noqa: E402
from admin import panel as admin_panel  # noqa: E402
from keyboards import admin_kb, menus, nokos_kb  # noqa: E402
from telegram.error import Forbidden, TelegramError  # noqa: E402
from utils import flags, helpers, secretbox, throttle, validators  # noqa: E402
from utils.helpers import utc_iso  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
KEYBOARD_DIR = ROOT / "keyboards"

# Pembuat tombol di keyboards/*.py (btn + pembungkus warna di keyboards.menus).
BUTTON_FACTORY_NAMES = {"btn", "primary", "success", "danger", "neutral"}
BUTTON_STYLE_ALLOWED = {"success", "primary", "danger"}
# Penanda warna lama pada label; warna kini diatur lewat ``style`` tombol.
LEGACY_DOT_PREFIXES = ("🔵 ", "🟡 ", "🟢 ", "🔴 ")

PASSED = 0
FAILED: "list[str]" = []


def check(condition: bool, label: str) -> None:
    global PASSED
    if condition:
        PASSED += 1
        print(f"  ✅ {label}")
    else:
        FAILED.append(label)
        print(f"  ❌ {label}")


# ------------------------------------------------- audit callback keyboard
def _handler_source(path: Path, name: str) -> str:
    """Ambil source satu fungsi handler (sampai def berikutnya)."""

    text = path.read_text(encoding="utf-8")
    match = re.search(
        rf"(?:async )?def {re.escape(name)}\(.*?(?=\n(?:async )?def |\Z)",
        text,
        re.S,
    )
    return match.group(0) if match else ""


def _actions_in(text: str, var: str = "action") -> "set[str]":
    """Aksi yang dibandingkan handler: `action == "x"` / `action in ("x", …)`."""

    found = set(re.findall(rf'\b{var}\s*==\s*"([a-z0-9_]+)"', text))
    for block in re.findall(rf"\b{var}\s+in\s+\(([^)]*)\)", text):
        found.update(re.findall(r'"([a-z0-9_]+)"', block))
    return found


def _router_prefixes(text: str) -> "set[str]":
    """Prefix dari `CallbackQueryHandler(pattern=r"^…")` di main.py."""

    prefixes: "set[str]" = set()
    for raw in re.findall(r'pattern=r?"([^"]+)"', text):
        body = raw.strip("^$").rstrip(":")
        if body.startswith("(") and body.endswith(")"):
            prefixes.update(p.strip() for p in body[1:-1].split("|") if p.strip())
        elif body:
            prefixes.add(body)
    return prefixes


def _static_callback(node: ast.AST) -> "str | None":
    """Teks callback yang bisa ditentukan statis; f-string jadi ``{}``."""

    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts: "list[str]" = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            else:
                parts.append("{}")
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _static_callback(node.left)
        right = _static_callback(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _looks_like_callback(text: str) -> bool:
    """Bentuk ``prefix:isi`` tanpa spasi — ciri callback_data."""

    return bool(re.fullmatch(r"[a-z][a-z0-9_]{0,15}:[A-Za-z0-9_:{}]*", text))


def _keyboard_callbacks(directory: Path = KEYBOARD_DIR) -> "set[str]":
    """Semua callback_data di keyboards/*.py, termasuk f-string dan default."""

    callbacks: "set[str]" = set()
    for path in sorted(directory.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            data: "ast.AST | None" = None
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", None) or getattr(
                    node.func, "attr", None
                )
                if name in BUTTON_FACTORY_NAMES and len(node.args) >= 2:
                    data = node.args[1]
                elif name == "InlineKeyboardButton":
                    for keyword in node.keywords:
                        if keyword.arg == "callback_data":
                            data = keyword.value
            elif (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and _looks_like_callback(node.value)
            ):
                callbacks.add(node.value)
            if data is not None:
                text = _static_callback(data)
                if text and ":" in text:
                    callbacks.add(text)
    return callbacks


def _button_specs(directory: Path = KEYBOARD_DIR) -> "list[tuple[str, str | None]]":
    """(label, style) setiap tombol di keyboards/*.py; label kosong bila dinamis."""

    specs: "list[tuple[str, str | None]]" = []
    for path in sorted(directory.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name not in BUTTON_FACTORY_NAMES or not node.args:
                continue
            label = ""
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                label = first.value
            style = None
            for keyword in node.keywords:
                if keyword.arg == "style" and isinstance(keyword.value, ast.Constant):
                    style = keyword.value.value
            specs.append((label, style))
    return specs


def _static_text(node: "ast.AST | None") -> "str | None":
    """Nilai string harfiah saja; ``None`` bila label/callback dinamis."""

    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


# Callback data berada di argumen ke berapa untuk tiap pembuat tombol.
BUTTON_CALLBACK_ARG = {name: 1 for name in BUTTON_FACTORY_NAMES}
BUTTON_CALLBACK_ARG["_toggle"] = 2  # sakelar channel: (aktif, label, callback)


def _block_terminates(stmts: "list[ast.stmt]") -> bool:
    """True bila blok selalu berhenti sendiri (return/raise/break/continue)."""

    if not stmts:
        return False
    last = stmts[-1]
    if isinstance(last, (ast.Return, ast.Raise, ast.Continue, ast.Break)):
        return True
    if isinstance(last, ast.If):
        return _block_terminates(last.body) and _block_terminates(last.orelse)
    return False


def _same_screen_buttons(source: str) -> "list[tuple[str, str, str, tuple]]":
    """Tombol ber-callback tetap beserta cabang if/else tempat ia dirender.

    Tiap rekaman: ``(fungsi, label, callback, cabang)``; ``cabang`` memetakan
    ``id(node if) -> nomor cabang`` (0 = body, 1 = else). Dua tombol hanya bisa
    tampil bersamaan bila cabangnya tidak saling bertentangan.
    """

    records: "list[tuple[str, str, str, tuple]]" = []

    def walk(
        stmts: "list[ast.stmt]", branch: "dict[int, int]", func: str
    ) -> None:
        current = branch
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue  # fungsi bersarang diperiksa saat gilirannya sendiri
            if isinstance(stmt, ast.If):
                walk(stmt.body, {**current, id(stmt): 0}, func)
                walk(stmt.orelse, {**current, id(stmt): 1}, func)
                body_ends = _block_terminates(stmt.body)
                else_ends = _block_terminates(stmt.orelse)
                if body_ends and not else_ends:
                    # Body berhenti (return/raise); sisanya hanya jalan saat
                    # kondisinya salah, jadi setara cabang else.
                    current = {**current, id(stmt): 1}
                elif else_ends and not body_ends:
                    current = {**current, id(stmt): 0}
                elif body_ends and else_ends:
                    return  # sisa blok tidak terjangkau
                continue
            if isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
                # Isi loop tetap diperiksa: satu tombol statis di dalam loop
                # memang dirender berulang dan itu duplikat sungguhan.
                walk(stmt.body, current, func)
                walk(stmt.orelse, current, func)
                continue
            if isinstance(stmt, (ast.With, ast.AsyncWith)):
                walk(stmt.body, current, func)
                continue
            if isinstance(stmt, ast.Try):
                walk(stmt.body, current, func)
                for handler in stmt.handlers:
                    walk(handler.body, current, func)
                walk(stmt.orelse, current, func)
                walk(stmt.finalbody, current, func)
                continue
            for call in ast.walk(stmt):
                if not isinstance(call, ast.Call):
                    continue
                name = getattr(call.func, "id", None) or getattr(
                    call.func, "attr", None
                )
                index = BUTTON_CALLBACK_ARG.get(name or "")
                if index is None or len(call.args) <= index:
                    continue
                callback = _static_text(call.args[index])
                if not callback:
                    continue
                label = _static_text(call.args[0]) or "<dinamis>"
                records.append(
                    (func, label, callback, tuple(sorted(current.items())))
                )

    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            walk(node.body, {}, node.name)
    return records


def _same_screen_duplicates(source: str) -> "list[tuple[str, str, str, str]]":
    """Pasangan tombol ber-callback sama yang bisa tampil di layar yang sama."""

    records = _same_screen_buttons(source)
    duplicates: "list[tuple[str, str, str, str]]" = []
    for position, (func, label, callback, branch) in enumerate(records):
        for other_func, other_label, other_callback, other_branch in records[
            position + 1 :
        ]:
            if other_func != func or other_callback != callback:
                continue
            branches = dict(branch)
            if any(
                key in branches and branches[key] != value
                for key, value in other_branch
            ):
                continue  # dua cabang if/else: tidak pernah tampil bersamaan
            duplicates.append((func, callback, label, other_label))
    return duplicates


def _keyboard_duplicates(
    directory: Path = KEYBOARD_DIR,
) -> "list[tuple[str, str, str, str]]":
    """Aksi ganda per keyboard, dengan nama file dan fungsinya."""

    found: "list[tuple[str, str, str, str]]" = []
    for path in sorted(directory.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        for func, callback, label, other in _same_screen_duplicates(source):
            found.append((f"{path.name}::{func}", callback, label, other))
    return found


def _markup_callbacks(markup) -> "set[str]":
    """Callback_data dari satu ``InlineKeyboardMarkup`` yang benar-benar dirender."""

    return {
        str(button["callback_data"])
        for row in markup.to_dict()["inline_keyboard"]
        for button in row
        if button.get("callback_data")
    }


def _unrouted_callbacks(root: Path = ROOT) -> "list[tuple[str, str]]":
    """Callback keyboard yang tidak punya cabang handler mana pun."""

    prefixes = _router_prefixes((root / "main.py").read_text(encoding="utf-8"))
    admin_sections = _actions_in(
        _handler_source(root / "admin/panel.py", "_route"), "section"
    )
    nokos_heads = _actions_in(
        _handler_source(root / "admin/nokos_panel.py", "route"), "head"
    )
    user_source = root / "handlers/user.py"
    nokos_source = root / "handlers/nokos.py"
    menu_actions = _actions_in(_handler_source(user_source, "cb_menu"))
    catalog_actions = _actions_in(_handler_source(user_source, "cb_catalog"))
    order_actions = _actions_in(_handler_source(user_source, "cb_order"))
    nokos_actions = _actions_in(_handler_source(nokos_source, "cb_nokos"))
    catalog_prefixes = {"cat", "ig", "c", "s", "d", "buy", "srch"}
    order_prefixes = {
        "co",
        "pm",
        "pmo",
        "pkc",
        "payproof",
        "ck",
        "od",
        "h",
        "pay",
        "paydone",
        "paycancel",
        "pk",
        "atlm",
    }

    missing: "list[tuple[str, str]]" = []
    for callback in sorted(_keyboard_callbacks(root / "keyboards")):
        parts = callback.split(":")
        prefix = parts[0]
        if prefix not in prefixes:
            missing.append((callback, "tidak ada CallbackQueryHandler di main.py"))
        elif prefix == "adm":
            section = parts[1] if len(parts) > 1 else ""
            if section == "nks":
                head = parts[2] if len(parts) > 2 else ""
                # ``{}`` = segmen dinamis (mis. nomor halaman) yang dicek
                # oleh ``head.isdigit()`` di panel nokos.
                if head and head != "{}" and not head.isdigit() and head not in nokos_heads:
                    missing.append((callback, "aksi panel nokos tidak dikenali"))
            elif section and section not in admin_sections:
                missing.append((callback, "section _route admin tidak dikenali"))
        elif prefix == "nks":
            action = parts[1] if len(parts) > 1 else ""
            if action and action != "{}" and action not in nokos_actions:
                missing.append((callback, "aksi cb_nokos tidak dikenali"))
        elif prefix == "m":
            action = parts[1] if len(parts) > 1 else ""
            if action and action != "{}" and action not in menu_actions:
                missing.append((callback, "aksi cb_menu tidak dikenali"))
        elif prefix in catalog_prefixes and prefix not in catalog_actions:
            missing.append((callback, "aksi cb_catalog tidak dikenali"))
        elif prefix in order_prefixes and prefix not in order_actions:
            missing.append((callback, "aksi cb_order tidak dikenali"))
    return missing


class FakeBot:
    def __init__(self) -> None:
        self.id = 424242
        self.sent: "list[dict]" = []
        self.photos: "list[dict]" = []
        self.deleted_messages: "list[tuple[int, int]]" = []
        self.rejected_message_ids: "set[int]" = set()

    async def send_message(self, **kwargs):
        self.sent.append(kwargs)
        return True

    async def send_photo(self, **kwargs):
        self.photos.append(kwargs)
        return SimpleNamespace(
            message_id=len(self.photos),
            photo=[SimpleNamespace(file_id=f"photo-file-{len(self.photos)}")],
        )

    async def copy_message(self, **kwargs):
        return True

    async def delete_messages(self, chat_id, message_ids):
        ids = [int(value) for value in message_ids]
        self.deleted_messages.extend(
            (int(chat_id), mid) for mid in ids if mid not in self.rejected_message_ids
        )
        return [
            SimpleNamespace(message_id=mid)
            for mid in ids
            if mid in self.rejected_message_ids
        ]

    async def get_chat(self, chat_id):
        return SimpleNamespace(
            id=-1001234567890,
            title="Penelssmstore Official",
            username="penelssmstore",
            type="channel",
        )

    async def get_chat_member(self, chat_id, user_id):
        return SimpleNamespace(status="administrator", can_post_messages=True)


class FakeProviderAdapter:
    """Adapter palsu yang mencatat setiap pengiriman pesanan."""

    calls: "list[tuple]" = []
    status_result = "completed"

    def __init__(self, provider, timeout=None) -> None:
        self.provider = provider

    async def create_order(self, service_id, link, quantity, reff_id=""):
        FakeProviderAdapter.calls.append((service_id, link, quantity))
        return {"order_id": "PRV-1001", "status": "pending", "raw": {}}

    async def order_status(self, provider_order_id):
        return {
            "status": FakeProviderAdapter.status_result,
            "start_count": 10,
            "remains": 990,
            "raw": {},
        }

    async def balance(self):
        return {"balance": "500000", "currency": "IDR", "raw": {}}

    async def fetch_services(self):
        return []


class FakeCatalogAdapter:
    services: "list[dict]" = []

    def __init__(self, provider, timeout=None) -> None:
        self.provider = provider

    async def fetch_services(self):
        return list(FakeCatalogAdapter.services)


class FakeHTTPResponse:
    def __init__(self, payload: dict) -> None:
        self._payload = payload
        self.status_code = 200
        self.text = json.dumps(payload)

    def json(self) -> dict:
        return self._payload


class FakeAsyncClient:
    """Pengganti httpx.AsyncClient untuk menguji adapter PusatPanelSMM."""

    payloads: "dict[str, dict]" = {}
    calls: "list[dict]" = []

    def __init__(self, *args, **kwargs) -> None:
        pass

    async def __aenter__(self) -> "FakeAsyncClient":
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    async def post(self, url, data=None, headers=None):
        payload = dict(data or {})
        FakeAsyncClient.calls.append(
            {"url": url, "data": payload, "headers": dict(headers or {})}
        )
        action = str(payload.get("action") or "")
        return FakeHTTPResponse(
            FakeAsyncClient.payloads.get(
                action, {"status": False, "data": {"msg": f"aksi {action} tidak dikenal"}}
            )
        )

    async def get(self, url, params=None, headers=None):
        return await self.post(url, data=params, headers=headers)


class CloudflareResponse:
    """Balasan Atlantic berupa halaman HTML proteksi Cloudflare."""

    status_code = 403
    text = (
        "<!DOCTYPE html><html><head><title>Just a moment...</title></head>"
        "<body><div id=\"cf-challenge\">Cloudflare</div></body></html>"
    )

    def json(self) -> dict:
        raise ValueError("Expecting value: line 1 column 1 (char 0)")


class CloudflareAsyncClient:
    """Pengganti httpx.AsyncClient yang meniru blokir Cloudflare."""

    def __init__(self, *args, **kwargs) -> None:
        pass

    async def __aenter__(self) -> "CloudflareAsyncClient":
        return self

    async def __aexit__(self, *exc) -> bool:
        return False

    async def request(self, method, url, data=None, headers=None):
        return CloudflareResponse()


async def seed(db: Database) -> "dict[str, int]":
    now = utc_iso()
    await db.execute(
        "INSERT INTO providers(name, api_url, api_key, adapter, extra_config, "
        "is_active, is_default, created_at) VALUES(?, ?, ?, 'standard', '{}', 1, 1, ?)",
        ("TestPanel", "https://panel.example.com/api", "secret-key", now),
    )
    provider_id = int(await db.scalar("SELECT id FROM providers LIMIT 1"))

    await db.execute(
        "INSERT INTO categories(provider_id, name, markup_percent, is_active, created_at) "
        "VALUES(?, ?, ?, 1, ?)",
        (provider_id, "Instagram", "10", now),
    )
    category_id = int(await db.scalar("SELECT id FROM categories LIMIT 1"))

    await db.execute(
        "INSERT INTO services(provider_id, category_id, provider_service_id, name, type, "
        "description, provider_rate, min_order, max_order, avg_time, markup_percent, "
        "is_active, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
        (
            provider_id,
            category_id,
            "101",
            "Instagram Followers Test",
            "Default",
            "Layanan uji",
            "10000",
            10,
            100000,
            "0-1 jam",
            "5",
            now,
        ),
    )
    service_id = int(await db.scalar("SELECT id FROM services LIMIT 1"))

    await db.execute(
        "INSERT INTO users(telegram_id, username, full_name, created_at, last_seen) "
        "VALUES(?, ?, ?, ?, ?)",
        (555001, "tester", "Tester", now, now),
    )
    user_id = int(await db.scalar("SELECT id FROM users LIMIT 1"))

    await db.execute(
        "INSERT INTO payment_methods(kind, label, details, is_active, sort_order, created_at) "
        "VALUES('bank', 'BCA Test', '1234567890 a.n. Test', 1, 0, ?)",
        (now,),
    )
    method_id = int(await db.scalar("SELECT id FROM payment_methods LIMIT 1"))

    return {
        "provider_id": provider_id,
        "category_id": category_id,
        "service_id": service_id,
        "user_id": user_id,
        "method_id": method_id,
    }


async def run() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(str(Path(tmp) / "test.db"))
        await db.connect()
        bot = FakeBot()
        ids = await seed(db)

        await db.set_setting("markup_percent", "20")
        await db.set_setting("markup_fixed", "750")
        await db.set_setting("payment_timeout_minutes", "60")
        settings = await db.get_settings()

        service = await db.fetchone(
            "SELECT s.*, c.markup_percent AS category_markup_percent, "
            "c.markup_fixed AS category_markup_fixed FROM services s "
            "JOIN categories c ON c.id = s.category_id WHERE s.id = ?",
            (ids["service_id"],),
        )

        print("\n[1] Perhitungan harga")
        # Prioritas: markup layanan 5% menang atas kategori 10% & global 20%,
        # nominal tetap layanan kosong -> pakai kategori (kosong) -> global 750.
        unit = pricing.service_unit_price(service, settings)
        check(unit == Decimal("11250.00"), f"harga/1K = {unit} (harus 11250.00)")
        check(pricing.order_total(unit, 1000) == 11250, "total 1000 unit = 11250")
        check(pricing.order_total(unit, 2500) == 28125, "total 2500 unit = 28125")
        check(pricing.provider_cost(Decimal("10000"), 2500) == 25000, "modal provider = 25000")
        check(
            pricing.profit(28125, 25000) == 3125,
            "keuntungan total 2500 unit = 3125",
        )
        # Harga manual menimpa semua markup.
        service_manual = dict(service)
        service_manual["manual_price"] = "9000"
        check(
            pricing.service_unit_price(service_manual, settings) == Decimal("9000.00"),
            "harga manual menimpa markup",
        )
        # Pembulatan ke atas: 11111.11/1000 * 3 = 33.33 -> 34.
        check(pricing.order_total(Decimal("11111.11"), 3) == 34, "pembulatan ke atas")
        check(validators.validate_target("https://instagram.com/user") is not None, "URL valid diterima")
        check(validators.validate_target("bukan url dengan spasi") is None, "URL tidak valid ditolak")
        check(validators.parse_quantity("1.000", 10, 5000)[0] == 1000, "jumlah '1.000' = 1000")
        check(validators.parse_quantity("5", 10, 5000)[0] is None, "jumlah di bawah minimum ditolak")

        user = await db.fetchone("SELECT * FROM users WHERE id = ?", (ids["user_id"],))
        method = await db.fetchone(
            "SELECT * FROM payment_methods WHERE id = ?", (ids["method_id"],)
        )

        print("\n[2] Pesanan belum boleh dikirim sebelum pembayaran diverifikasi")
        smm_api.ADAPTERS["standard"] = FakeProviderAdapter
        FakeProviderAdapter.calls = []

        order = await order_service.create_order(
            db, user, service, 2500, "https://instagram.com/test", settings
        )
        check(order["invoice"].startswith("INV-"), f"invoice dibuat: {order['invoice']}")
        check(int(order["total_price"]) == 28125, "total tersimpan 28125")
        check(int(order["provider_cost"]) == 25000, "modal tersimpan 25000")
        check(order["payment_status"] == "pending_payment", "status awal menunggu pembayaran")

        ok, message = await order_service.submit_to_provider(bot, db, int(order["id"]))
        check(not ok, "pengiriman tanpa pembayaran ditolak")
        check(len(FakeProviderAdapter.calls) == 0, "provider tidak dipanggil sama sekali")

        print("\n[3] Bukti pembayaran & verifikasi admin")
        ok, _, updated = await order_service.attach_proof(
            db, int(order["id"]), method, "file-id", 555001, 42, "photo"
        )
        check(ok and updated is not None, "bukti pembayaran disimpan")
        refreshed = await db.fetchone("SELECT * FROM orders WHERE id = ?", (order["id"],))
        check(
            refreshed["payment_status"] == "awaiting_verification",
            "status menjadi menunggu verifikasi",
        )
        ok_dup, _, _ = await order_service.attach_proof(
            db, int(order["id"]), method, "file-id-2", 555001, 43, "photo"
        )
        check(not ok_dup, "bukti ganda untuk invoice yang sama ditolak")

        result, message = await order_service.approve_payment(
            bot, db, int(order["id"]), 999
        )
        check(result, f"verifikasi admin berhasil: {message}")
        check(len(FakeProviderAdapter.calls) == 1, "provider dipanggil tepat sekali")
        check(
            FakeProviderAdapter.calls[0] == ("101", "https://instagram.com/test", 2500),
            "data pesanan ke provider benar",
        )
        refreshed = await db.fetchone("SELECT * FROM orders WHERE id = ?", (order["id"],))
        check(refreshed["payment_status"] == "paid", "status pembayaran paid")
        check(refreshed["provider_order_id"] == "PRV-1001", "ID provider tersimpan")

        result, _ = await order_service.approve_payment(bot, db, int(order["id"]), 999)
        check(not result, "verifikasi kedua ditolak")
        ok, _ = await order_service.submit_to_provider(bot, db, int(order["id"]))
        check(not ok, "pengiriman ulang ditolak")
        check(len(FakeProviderAdapter.calls) == 1, "provider tetap dipanggil sekali")

        print("\n[4] Sinkronisasi status pesanan")
        ok, message = await order_service.refresh_status(bot, db, int(order["id"]))
        refreshed = await db.fetchone("SELECT * FROM orders WHERE id = ?", (order["id"],))
        check(ok, f"cek status berhasil: {message}")
        check(refreshed["order_status"] == "completed", "status provider completed tersimpan")

        print("\n[5] Pembayaran ditolak tidak diproses")
        FakeProviderAdapter.calls = []
        rejected_order = await order_service.create_order(
            db, user, service, 1000, "https://tiktok.com/@test", settings
        )
        await order_service.attach_proof(
            db, int(rejected_order["id"]), method, "file-reject", 555001, 50, "photo"
        )
        ok, message = await order_service.reject_payment(
            bot, db, int(rejected_order["id"]), 999, "Dana tidak masuk"
        )
        check(ok, f"penolakan pembayaran: {message}")
        refreshed = await db.fetchone(
            "SELECT * FROM orders WHERE id = ?", (rejected_order["id"],)
        )
        check(refreshed["payment_status"] == "rejected", "status pembayaran rejected")
        ok, _ = await order_service.submit_to_provider(
            bot, db, int(rejected_order["id"])
        )
        check(not ok, "pesanan ditolak tidak bisa dikirim ke provider")
        check(len(FakeProviderAdapter.calls) == 0, "provider tidak dipanggil untuk pesanan ditolak")

        print("\n[5b] Kirim ulang bukti pada invoice yang sama")
        ok, message, _ = await order_service.attach_proof(
            db, int(rejected_order["id"]), method, "file-reject-2", 555001, 51, "photo"
        )
        check(ok, f"bukti bisa dikirim ulang setelah ditolak: {message}")
        proof_rows = await db.fetchall(
            "SELECT * FROM payments WHERE order_id = ? ORDER BY id",
            (int(rejected_order["id"]),),
        )
        check(
            len(proof_rows) == 2
            and int(proof_rows[0]["attempt"]) == 1
            and int(proof_rows[1]["attempt"]) == 2,
            "bukti lama tetap tersimpan & bukti baru bernomor ke-2",
        )
        refreshed = await db.fetchone(
            "SELECT * FROM orders WHERE id = ?", (rejected_order["id"],)
        )
        check(
            refreshed["payment_status"] == "awaiting_verification",
            "kirim ulang mengembalikan status ke menunggu verifikasi",
        )

        print("\n[5c] Admin minta kirim ulang bukti")
        ok, message = await order_service.request_resend(
            bot, db, int(rejected_order["id"]), 999, "Foto buram, mohon kirim ulang"
        )
        check(ok, f"permintaan kirim ulang tercatat: {message}")
        refreshed = await db.fetchone(
            "SELECT * FROM orders WHERE id = ?", (rejected_order["id"],)
        )
        check(
            refreshed["payment_status"] == "resend_requested"
            and refreshed["order_status"] == "waiting_resend",
            "status menjadi menunggu pengiriman ulang",
        )
        ok, message, _ = await order_service.attach_proof(
            db, int(rejected_order["id"]), method, "file-reject-3", 555001, 52, "photo"
        )
        check(ok, f"bukti ketiga diterima setelah permintaan admin: {message}")
        status_rows = await db.fetchall(
            "SELECT * FROM order_status_history WHERE order_kind = 'smm' "
            "AND order_id = ? ORDER BY id",
            (int(rejected_order["id"]),),
        )
        check(
            any(row["new_payment"] == "resend_requested" for row in status_rows)
            and any(row["new_payment"] == "awaiting_verification" for row in status_rows),
            "riwayat status mencatat permintaan kirim ulang & bukti baru",
        )
        check(
            "instructions" in method,
            "metode pembayaran punya kolom instruksi",
        )

        print("\n[6] Invoice kedaluwarsa")
        expired_order = await order_service.create_order(
            db, user, service, 1000, "https://youtube.com/@test", settings
        )
        await db.execute(
            "UPDATE orders SET payment_deadline = ? WHERE id = ?",
            ("2000-01-01T00:00:00+00:00", expired_order["id"]),
        )
        expired_order = await db.fetchone(
            "SELECT * FROM orders WHERE id = ?", (expired_order["id"],)
        )
        ok, message, _ = await order_service.attach_proof(
            db, int(expired_order["id"]), method, "file-expired", 555001, 60, "photo"
        )
        check(not ok, f"bukti untuk invoice kedaluwarsa ditolak: {message}")
        refreshed = await db.fetchone(
            "SELECT * FROM orders WHERE id = ?", (expired_order["id"],)
        )
        check(refreshed["payment_status"] == "expired", "status pembayaran expired")

        print("\n[7] Invoice unik & backup")
        invoices = set()
        for _ in range(3):
            extra = await order_service.create_order(
                db, user, service, 100, "https://x.com/test", settings
            )
            invoices.add(extra["invoice"])
        check(len(invoices) == 3, "tiga invoice dibuat dengan nomor berbeda")

        backup_path = await db.backup(Path(tmp) / "backups")
        check(backup_path.exists() and backup_path.stat().st_size > 0, "backup database dibuat")
        backup_db = Database(str(backup_path))
        await backup_db.connect()
        count = await backup_db.scalar("SELECT COUNT(*) FROM orders", default=0)
        check(int(count) >= 5, f"backup berisi {count} pesanan")
        await backup_db.close()

        print("\n[8] Sinkronisasi katalog provider")
        smm_api.ADAPTERS["standard"] = FakeCatalogAdapter
        FakeCatalogAdapter.services = [
            {
                "provider_service_id": "201",
                "name": "TikTok Views",
                "category": "TikTok",
                "type": "Default",
                "description": "Views test",
                "provider_rate": "500",
                "min_order": 100,
                "max_order": 100000,
                "avg_time": "1 jam",
            },
            {
                "provider_service_id": "202",
                "name": "TikTok Likes",
                "category": "TikTok",
                "type": "Default",
                "description": "",
                "provider_rate": "2000",
                "min_order": 10,
                "max_order": 5000,
                "avg_time": "0-2 jam",
            },
        ]
        result = await catalog.sync_provider_services(db, ids["provider_id"])
        check(result["created"] == 2, f"2 layanan baru tersinkron ({result})")
        check(
            int(await db.scalar("SELECT COUNT(*) FROM categories", default=0)) == 2,
            "kategori baru dibuat",
        )
        FakeCatalogAdapter.services = [FakeCatalogAdapter.services[0]]
        result = await catalog.sync_provider_services(db, ids["provider_id"])
        check(
            int(
                await db.scalar(
                    "SELECT is_active FROM services WHERE provider_service_id = '202'",
                    default=1,
                )
            )
            == 0,
            "layanan yang hilang dari API dinonaktifkan",
        )

        print("\n[9] Status webhook/adapter tidak mengirim ganda (guard DB)")
        # Simulasi dua admin menekan verifikasi bersamaan pada pesanan baru.
        smm_api.ADAPTERS["standard"] = FakeProviderAdapter
        FakeProviderAdapter.calls = []
        race_order = await order_service.create_order(
            db, user, service, 1000, "https://x.com/race", settings
        )
        await order_service.attach_proof(
            db, int(race_order["id"]), method, "file-race", 555001, 70, "photo"
        )
        results = await asyncio.gather(
            order_service.approve_payment(bot, db, int(race_order["id"]), 1),
            order_service.approve_payment(bot, db, int(race_order["id"]), 2),
        )
        successes = sum(1 for ok, _ in results if ok)
        check(successes == 1, "hanya satu verifikasi yang berhasil")
        check(len(FakeProviderAdapter.calls) == 1, "provider dipanggil sekali pada race condition")

        print("\n[10] Adapter PusatPanelSMM (api_key + secret_key)")
        columns = {
            row["name"] for row in await db.fetchall("PRAGMA table_info(providers)")
        }
        check("api_secret" in columns, "kolom providers.api_secret tersedia")

        provider = {
            "id": 999,
            "name": "PusatPanel",
            "api_url": "https://pusatpanelsmm.com/api/json.php",
            "api_key": "APIKEY123",
            "api_secret": "SECRET456",
            "adapter": "pusatpanel",
            "extra_config": "{}",
        }
        adapter = smm_api.get_adapter(provider)
        check(isinstance(adapter, smm_api.PusatPanelAdapter), "adapter pusatpanel dipilih")
        FakeAsyncClient.payloads = {
            "profile": {
                "status": True,
                "data": {
                    "email": "a@b.c",
                    "username": "toko",
                    "full_name": "Toko",
                    "balance": "777777",
                },
            },
            "services": {
                "status": True,
                "data": [
                    {
                        "id": 1,
                        "name": "Followers",
                        "price": 1000,
                        "min": 100,
                        "max": 10000,
                        "note": "Catatan",
                        "category": "Instagram",
                    }
                ],
            },
            "order": {"status": True, "data": {"id": "123"}},
            "status": {
                "status": True,
                "data": {"status": "Processing", "start_count": 777, "remains": 1000},
            },
            "cancel": {"status": True, "data": [{"order": 123}]},
        }
        FakeAsyncClient.calls = []
        original_client = smm_api.httpx.AsyncClient
        smm_api.httpx.AsyncClient = FakeAsyncClient
        try:
            balance = await adapter.balance()
            check(balance["balance"] == "777777", "saldo profil PusatPanel terbaca")
            sent = FakeAsyncClient.calls[-1]["data"]
            check(sent.get("action") == "profile", "aksi profile dipakai untuk saldo")
            check(sent.get("api_key") == "APIKEY123", "api_key dikirim di body")
            check(sent.get("secret_key") == "SECRET456", "secret_key dikirim di body")

            services = await adapter.fetch_services()
            check(
                len(services) == 1 and services[0]["provider_rate"] == "1000",
                "harga layanan dibaca dari field price",
            )
            check(
                services[0]["category"] == "Instagram"
                and services[0]["description"] == "Catatan",
                "kategori & note layanan terbaca",
            )

            created = await adapter.create_order("1", "https://x.com/target", 500)
            check(created["order_id"] == "123", "ID pesanan provider dibaca dari data.id")
            sent = FakeAsyncClient.calls[-1]["data"]
            check(sent.get("action") == "order", "aksi order dipakai untuk pemesanan")
            check(
                sent.get("service") == "1"
                and sent.get("data") == "https://x.com/target"
                and sent.get("quantity") == 500,
                "payload service/data/quantity benar",
            )

            status = await adapter.order_status("123")
            check(
                status["status"] == "processing" and status["start_count"] == 777,
                "status pesanan & start_count terbaca",
            )
            check(
                FakeAsyncClient.calls[-1]["data"].get("id") == "123",
                "cek status memakai field id",
            )

            FakeAsyncClient.payloads["status"] = {
                "status": False,
                "data": {"msg": "Order Id Tidak Di Temukan"},
            }
            error_text = ""
            try:
                await adapter.order_status("999")
            except smm_api.ProviderError as exc:
                error_text = str(exc)
            check(
                "Order Id Tidak Di Temukan" in error_text,
                "pesan error envelope diteruskan",
            )
        finally:
            smm_api.httpx.AsyncClient = original_client

        # ------------------------------------------------- anti-duplikasi update
        print("\n[10] Transfer bank manual: kode unik & anti-duplikasi")
        check(await db.claim_update(424242) is True, "update baru berhasil diklaim")
        check(
            await db.claim_update(424242) is False,
            "update yang sama ditolak saat diproses ulang",
        )
        reopened = Database(db.path)
        await reopened.connect()
        try:
            check(
                await reopened.claim_event("uji:ketat:1") is True
                and await reopened.claim_event("uji:ketat:1") is False,
                "kunci idempoten bertahan setelah koneksi dibuka ulang",
            )
        finally:
            await reopened.close()

        check(
            mutations.mask_account("1234567890") == "•••• 7890",
            "nomor rekening disamarkan untuk channel",
        )
        bank = mutations.bank_config(
            {
                "bank_name": "BCA",
                "bank_account_number": "1234567890",
                "unique_code_min": 999,
                "unique_code_max": 100,
                "payment_expire_minutes": 30,
            }
        )
        check(
            bank["code_min"] == 100 and bank["code_max"] == 999,
            "rentang kode unik yang terbalik dirapikan",
        )
        check(
            bank["expire_minutes"] == 30 and bank["bank_name"] == "BCA",
            "pengaturan rekening & batas bayar terbaca",
        )
        check(
            mutations.generate_unique_code([100, 101, 102]) not in {100, 101, 102},
            "kode unik tidak memakai kode order aktif",
        )

        now = utc_iso()
        deadline = utc_iso(helpers.now_utc() + timedelta(minutes=30))
        async with db.transaction() as conn:
            code, pay_amount = await mutations.allocate_unique_code(conn, 30000, 100, 999)
            cursor = await conn.execute(
                """
                INSERT INTO orders(
                    invoice, user_id, user_telegram_id, service_id, provider_id,
                    provider_service_id, service_name, target, quantity,
                    provider_rate, provider_cost, unit_price, total_price,
                    payment_status, order_status, created_at, payment_deadline,
                    unique_code, pay_amount, payment_method, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'transfer_bank', ?)
                """,
                (
                    "INV-UJI-TRANSFER",
                    ids["user_id"],
                    555001,
                    ids["service_id"],
                    ids["provider_id"],
                    "101",
                    "Instagram Followers Test",
                    "@target",
                    1000,
                    "10000",
                    10000,
                    10000,
                    30000,
                    "pending_payment",
                    "waiting_payment",
                    now,
                    deadline,
                    code,
                    pay_amount,
                    now,
                ),
            )
            order_id = int(cursor.lastrowid)
        check(
            code >= 100 and pay_amount == 30000 + code,
            "nominal bayar = total belanja + kode unik",
        )
        async with db.transaction() as conn:
            _code2, pay_amount2 = await mutations.allocate_unique_code(
                conn, 30000, 100, 999
            )
        check(pay_amount2 != pay_amount, "order aktif kedua mendapat nominal berbeda")

        order_row = await db.fetchone("SELECT * FROM orders WHERE id = ?", (order_id,))
        check(
            order_row["pay_amount"] == pay_amount
            and order_row["unique_code"] == code,
            "nominal & kode unik tersimpan pada order",
        )
        check(
            order_row["payment_status"] == "pending_payment",
            "order baru tetap menunggu pembayaran sebelum admin memverifikasi",
        )

        from handlers import common as common_handlers
        from telegram.error import NetworkError as _TgNetworkError

        class _FlagDb:
            called = False

            async def claim_event(self, key) -> bool:
                _FlagDb.called = True
                return True

        class _FlagApplication:
            bot_data = {"db": _FlagDb()}

        class _FlagUpdate:
            error = None
            application = _FlagApplication()
            bot = None

        transient_context = _FlagUpdate()
        transient_context.error = _TgNetworkError("httpx.ReadError: ")
        await common_handlers.error_handler(None, transient_context)
        check(
            _FlagDb.called is False,
            "gangguan jaringan Telegram tidak memicu alert admin",
        )
        real_context = _FlagUpdate()
        real_context.error = ValueError("rusak")
        await common_handlers.error_handler(None, real_context)
        check(_FlagDb.called is True, "error nyata tetap dilaporkan ke admin")

        # ------------------------------------------------------ bendera & Instagram
        print("\n[11] Bendera negara nokos & kategori Instagram")
        check(flags.flag_for("indonesia") == "🇮🇩", "Indonesia → 🇮🇩")
        check(flags.flag_for("usa") == "🇺🇸", "USA → 🇺🇸")
        check(flags.flag_for("england") == "🇬🇧", "England → 🇬🇧")
        check(flags.flag_for("uk") == "🇬🇧", "UK → 🇬🇧 (bukan 🇺🇰)")
        check(flags.flag_for("ID") == "🇮🇩", "kode ISO langsung (ID) → 🇮🇩")
        check(flags.flag_for("saudiarabia") == "🇸🇦", "Saudi Arabia → 🇸🇦")
        check(flags.flag_for("southkorea") == "🇰🇷", "South Korea → 🇰🇷")
        check(
            flags.flag_for("atlantis") == flags.FALLBACK_FLAG,
            "kode negara tak dikenal memakai ikon alternatif",
        )
        check(
            flags.with_flag("Indonesia", "indonesia") == "🇮🇩 Indonesia",
            "label negara mendapat bendera",
        )

        stamp = utc_iso()
        await db.execute(
            "INSERT INTO providers(name, api_url, api_key, created_at) "
            "VALUES(?, ?, ?, ?)",
            ("IG Test Provider", "https://example.test", "key", stamp),
        )
        ig_provider = await db.scalar(
            "SELECT id FROM providers WHERE name = 'IG Test Provider'"
        )
        await db.execute(
            "INSERT INTO categories(provider_id, name, created_at) VALUES(?, ?, ?)",
            (ig_provider, "Instagram Followers", stamp),
        )
        ig_category = await db.scalar(
            "SELECT id FROM categories WHERE name = 'Instagram Followers'"
        )
        await db.execute(
            "INSERT INTO services(provider_id, category_id, provider_service_id, "
            "name, provider_rate, updated_at) VALUES(?, ?, ?, ?, ?, ?)",
            (
                ig_provider,
                ig_category,
                "IG-TEST-1",
                "Instagram Followers Test",
                "1000",
                stamp,
            ),
        )
        ig_categories = await catalog.instagram_categories(db)
        ig_services = await catalog.instagram_services(db)
        check(
            any(row["name"] == "Instagram Followers" for row in ig_categories),
            "sub-kategori Instagram terdeteksi dari database",
        )
        check(
            any(row["provider_service_id"] == "IG-TEST-1" for row in ig_services),
            "layanan Instagram ikut tampil di daftar gabungan",
        )

        # ------------------------------------------------ router tombol keyboard
        print("\n[12] Setiap callback_data keyboard punya handler")
        callbacks = _keyboard_callbacks()
        unrouted = _unrouted_callbacks()
        check(len(callbacks) >= 40, f"{len(callbacks)} callback terbaca dari keyboards/")
        check(
            not unrouted,
            "semua callback punya cabang di main.py / _route admin / panel nokos",
        )
        for callback, reason in unrouted:
            print(f"     ❌ {callback} — {reason}")

        # ------------------------------- gaya visual tombol (bentuk & struktur)
        print("\n[12b] Gaya visual tombol konsisten di semua keyboard")
        specs = _button_specs()
        styles = [style for _label, style in specs if style is not None]
        check(
            len(specs) >= 150 and all(style in BUTTON_STYLE_ALLOWED for style in styles),
            f"{len(specs)} tombol hanya memakai gaya success/primary/danger",
        )
        legacy_labels = [
            label for label, _style in specs if label.startswith(LEGACY_DOT_PREFIXES)
        ]
        check(
            not legacy_labels,
            "label tombol tidak lagi memakai penanda warna 🔵/🟡/🟢/🔴",
        )
        colored = set(styles)
        neutral_count = len([style for _label, style in specs if style is None])
        check(
            colored == BUTTON_STYLE_ALLOWED and neutral_count > 0,
            f"tiga warna dipakai sesuai peran + {neutral_count} tombol netral",
        )

        # ---------------------- tidak ada dua tombol dengan aksi yang sama
        print("\n[12c] Satu keyboard tidak memuat aksi ganda")
        same_screen = [
            record
            for path in sorted(KEYBOARD_DIR.glob("*.py"))
            for record in _same_screen_buttons(path.read_text(encoding="utf-8"))
        ]
        duplicates = _keyboard_duplicates()
        check(
            len(same_screen) >= 150,
            f"{len(same_screen)} tombol ber-callback tetap diperiksa per layar",
        )
        check(
            not duplicates,
            "tidak ada callback_data yang dirender dua kali di keyboard yang sama",
        )
        for where, callback, first, second in duplicates:
            print(f"     ❌ {where}: {callback} dipakai '{first}' dan '{second}'")
        toggle_sample = (
            "def sakelar(aktif):\n"
            "    if aktif:\n"
            "        rows = [btn('✅ Aktifkan', 'adm:set:toggle')]\n"
            "    else:\n"
            "        rows = [btn('🚫 Nonaktifkan', 'adm:set:toggle')]\n"
            "    return rows\n"
        )
        fake_sample = (
            "def palsu():\n"
            "    return [btn('🔄 Kembali', 'm:home'), btn('❌ Tutup', 'm:home')]\n"
        )
        check(
            not _same_screen_duplicates(toggle_sample)
            and len(_same_screen_duplicates(fake_sample)) == 1,
            "cabang if/else dilewati, tombol kembar tetap tertangkap",
        )

        # -------------------------------------- metode QRIS dari panel admin
        print("\n[12d] Pembayaran QRIS bisa dijangkau dan disiapkan dari panel")
        check(
            "adm:pm" in _markup_callbacks(admin_kb.admin_home())
            and "adm:pm" in _markup_callbacks(admin_kb.bank_menu()),
            "tombol Metode Pembayaran ada di Panel Admin & layar Rekening Transfer",
        )
        check(
            "adm:pm:qris"
            in _markup_callbacks(admin_kb.payment_methods_list([], 0, 1)),
            "tombol 📱 Tambah QRIS ada di daftar metode pembayaran",
        )
        qris_db = Database(str(Path(tmp) / "qris.db"))
        await qris_db.connect()
        qris_id, qris_created = await admin_panel.create_qris_method(qris_db)
        qris_row = await qris_db.fetchone(
            "SELECT * FROM payment_methods WHERE id = ?", (qris_id,)
        )
        check(
            qris_created
            and qris_row is not None
            and qris_row["kind"] == "qris"
            and int(qris_row["is_active"]) == 1
            and "qris" in str(qris_row["instructions"]).lower(),
            "tambah QRIS membuat metode qris aktif lengkap dengan instruksi",
        )
        qris_again, qris_again_created = await admin_panel.create_qris_method(qris_db)
        check(
            not qris_again_created and qris_again == qris_id,
            "tambah QRIS berulang tidak membuat metode ganda",
        )
        await qris_db.close()

        # ------------------------------------ QRIS otomatis Atlantic
        print("\n[12e] QRIS otomatis Atlantic: metode, QR, & verifikasi otomatis")
        atlantic_buttons = _markup_callbacks(admin_kb.payment_methods_list([], 0, 1))
        check(
            {"adm:pk", "adm:pm:pkadd"} <= atlantic_buttons
            and "adm:pk" in _markup_callbacks(admin_kb.settings_menu()),
            "tombol QRIS otomatis & pengaturan Atlantic bisa dijangkau admin",
        )
        gateway_buttons = _markup_callbacks(admin_kb.atlantic_menu(True, True))
        check(
            {"adm:pk:key", "adm:pk:test", "adm:pk:off", "adm:pktx:all:0"}
            <= gateway_buttons,
            "panel payment gateway punya simpan key, tes, nonaktif, & riwayat",
        )
        check(
            "⚙️ Pengaturan Payment Gateway"
            in [
                b.text
                for row in admin_kb.settings_menu().inline_keyboard
                for b in row
            ],
            "menu admin memakai nama Pengaturan Payment Gateway",
        )
        sealed = secretbox.seal("atlantikRahasia123456")
        check(
            sealed.startswith("enc:v1:")
            and "Rahasia" not in sealed
            and secretbox.unseal(sealed) == "atlantikRahasia123456"
            and "Rahasia" not in secretbox.mask("atlantikRahasia123456"),
            "API key Atlantic terenkripsi di database & ditampilkan sebagian",
        )
        check(
            atlantic_service.is_valid_api_key("dUIc5hKuHqvwoT5CHNljN2VEvYq1ukmX")
            and atlantic_service.is_valid_api_key(
                "dUIc5hKuHqvwoT5CHNljN2VE\nvYq1ukmX"
            )
            and atlantic_service.clean_api_key(" a b \n c ") == "abc",
            "validasi API key Atlantic menerima key tanpa awalan pk_ & buang spasi",
        )
        check(
            not atlantic_service.is_valid_api_key("")
            and not atlantic_service.is_valid_api_key("    ")
            and not atlantic_service.is_valid_api_key("pendek12")
            and not atlantic_service.is_valid_api_key("x" * 600),
            "validasi API key Atlantic menolak key kosong, terlalu pendek, terlalu panjang",
        )
        check(
            atlantic_service.looks_like_cloudflare_block(CloudflareResponse.text)
            and not atlantic_service.looks_like_cloudflare_block(
                '{"status": true, "data": {}}'
            ),
            "halaman blokir Cloudflare dikenali, balasan JSON biasa tidak",
        )
        original_cf_client = atlantic_service.httpx.AsyncClient
        atlantic_service.httpx.AsyncClient = CloudflareAsyncClient
        try:
            try:
                await atlantic_service._call(
                    {"atlantic_api_key": "dUIc5hKuHqvwoT5CHNljN2VEvYq1ukmX"},
                    "POST",
                    "/get_profile",
                )
                cloudflare_error = None
            except atlantic_service.AtlanticError as exc:
                cloudflare_error = exc
        finally:
            atlantic_service.httpx.AsyncClient = original_cf_client
        check(
            cloudflare_error is not None
            and cloudflare_error.code == "cloudflare_block"
            and "Cloudflare" in cloudflare_error.message
            and "tidak dikenali" not in cloudflare_error.message,
            "HTTP 403 halaman Cloudflare → pesan blokir jelas, bukan balasan tidak dikenali",
        )
        deposit_msg = (
            "API Deposit tidak tersedia,silahkan gunakan Dompetx.com untuk "
            "kebutuhan payment gateway"
        )
        deposit_hint = atlantic_service.access_help(deposit_msg)
        check(
            atlantic_service.deposit_unavailable(deposit_msg)
            and "API Deposit" in deposit_hint
            and "coba ulang tidak akan menolong" in deposit_hint
            and atlantic_service.access_help("Gangguan sesaat") == "",
            "API Deposit tidak tersedia → saran jelas, bukan anjuran coba ulang",
        )
        check(
            "2404:c0:4810:5d8b:fcc8:3bff:fe33:bb63"
            in atlantic_service.access_help(
                "IP Address tidak dikenal "
                "(2404:c0:4810:5d8b:fcc8:3bff:fe33:bb63)"
            ),
            "saran IP Atlantic memuat alamat IP yang ditolak",
        )
        ip_message = (
            "IP Address tidak dikenal "
            "(2404:c0:4810:5d8b:fcc8:3bff:fe33:bb63)"
        )
        check(
            atlantic_service.is_ip_not_allowed(ip_message)
            and atlantic_service.denied_ip(ip_message)
            == "2404:c0:4810:5d8b:fcc8:3bff:fe33:bb63"
            and not atlantic_service.is_ip_not_allowed("Credential tidak valid"),
            "penolakan IP Atlantic dikenali & alamat IP-nya diambil",
        )
        check(
            atlantic_service.denied_ip("IP Address tidak dikenal (203.0.113.9) x")
            == "203.0.113.9"
            and atlantic_service.denied_ip("tanpa alamat") == ""
            and atlantic_service.denied_ip("IP tidak dikenal (bukan ip)") == "",
            "alamat IP hanya diambil bila isinya benar-benar IPv4/IPv6",
        )
        check(
            atlantic_service.signature_matches(
                "akunAtlantic", hashlib.md5(b"akunAtlantic").hexdigest()
            )
            and not atlantic_service.signature_matches("akunAtlantic", "salah")
            and not atlantic_service.signature_matches("", "abc"),
            "signature webhook = md5(username); username kosong/salah ditolak",
        )
        check(
            atlantic_service.status_label("processing") == "Sedang diproses"
            and atlantic_service.status_label("failed") == "Gagal"
            and atlantic_service.status_label("success") == "Lunas",
            "status processing, failed, & success diterjemahkan untuk pembeli",
        )
        method_samples = (
            {
                "metode": "qris",
                "type": "ewallet",
                "name": "QRIS",
                "min": "2000",
                "max": "5000000",
                "fee": "0",
                "fee_persen": "0.7",
                "status": "aktif",
            },
            {
                "metode": "BCA",
                "type": "bank",
                "name": "BCA",
                "min": "10000",
                "max": "50000000",
                "fee": "0",
                "fee_persen": "0",
                "status": "aktif",
            },
            {
                "metode": "BNI",
                "type": "bank",
                "name": "BNI",
                "min": "10000",
                "max": "50000000",
                "fee": "0",
                "fee_persen": "0",
                "status": "nonaktif",
            },
        )
        parsed_method = atlantic_service.normalize_method(method_samples[1])
        check(
            parsed_method is not None
            and parsed_method["metode"] == "BCA"
            and parsed_method["type"] == "bank"
            and parsed_method["min_amount"] == 10000
            and parsed_method["max_amount"] == 50000000
            and parsed_method["is_active"] == 1,
            "metode deposit Atlantic dibaca: kode, jenis, min, maks, status",
        )
        check(
            atlantic_service.method_type_enabled({"atlantic_type_va": "0"}, "va")
            is False
            and atlantic_service.method_type_enabled({}, "qris") is True,
            "admin bisa mematikan jenis metode deposit (mis. VA)",
        )

        async def fake_methods(settings_, method_type="", metode=""):
            rows = [
                atlantic_service.normalize_method(item) for item in method_samples
            ]
            return [
                row
                for row in rows
                if row is not None and (not method_type or row["type"] == method_type)
            ]

        original_fetch_methods = atlantic_service.fetch_methods
        atlantic_service.fetch_methods = fake_methods
        try:
            method_count = await atlantic_service.refresh_methods(
                db, await db.get_settings()
            )
            cached_methods = await atlantic_service.cached_methods(
                db, await db.get_settings()
            )
        finally:
            atlantic_service.fetch_methods = original_fetch_methods
        check(
            method_count == 3
            and {row["metode"] for row in cached_methods} == {"qris", "BCA"},
            "cache metode menyimpan semua metode & menyembunyikan yang nonaktif",
        )
        method_buttons = menus.atlantic_methods(7, cached_methods).inline_keyboard
        check(
            method_buttons[0][0].callback_data.startswith("atlm:smm:7:")
            and "BCA" in method_buttons[0][0].text,
            "tombol pilih metode Atlantic membawa id pesanan & id metode",
        )
        for _ in range(2):
            await db.execute(
                "INSERT OR IGNORE INTO atlantic_webhooks("
                "kind, event, fingerprint, reff_id, status, signature_ok, "
                "payload, created_at"
                ") VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "deposit",
                    "deposit",
                    "deposit:ATL-UJI-1:success",
                    "ATL-UJI-1",
                    "success",
                    1,
                    "{}",
                    utc_iso(),
                ),
            )
        check(
            int(
                await db.scalar(
                    "SELECT COUNT(*) FROM atlantic_webhooks "
                    "WHERE reff_id = 'ATL-UJI-1'",
                    default=0,
                )
            )
            == 1,
            "webhook Atlantic yang sama hanya dicatat sekali (idempoten)",
        )
        check(
            await db.get_setting("atlantic_enabled") == "1"
            and atlantic_service.gateway_enabled({"atlantic_enabled": "0"}) is False,
            "payment gateway aktif secara bawaan & bisa dinonaktifkan admin",
        )
        check(
            await db.get_setting("atlantic_timezone") == "Asia/Jakarta",
            "zona waktu gateway bawaan adalah WIB (Asia/Jakarta)",
        )
        check(
            helpers.utc_iso(
                atlantic_service.parse_gateway_dt("2023-12-26 14:16:19", {})
            )
            == "2023-12-26T07:16:19+00:00"
            and helpers.utc_iso(
                atlantic_service.parse_gateway_dt("2023-12-26T07:16:19Z", {})
            )
            == "2023-12-26T07:16:19+00:00",
            "timestamp Atlantic tanpa zona dibaca sebagai WIB, bukan UTC",
        )
        check(
            helpers.utc_iso(
                atlantic_service.parse_gateway_dt(
                    "2023-12-26 14:16:19", {"atlantic_timezone": "Asia/Makassar"}
                )
            )
            == "2023-12-26T06:16:19+00:00",
            "zona waktu gateway bisa diubah admin (WITA)",
        )
        check(
            atlantic_service.is_valid_timezone("Asia/Jayapura")
            and not atlantic_service.is_valid_timezone("bukan/zona")
            and not atlantic_service.is_valid_timezone("")
            and atlantic_service.gateway_timezone_name(
                {"atlantic_timezone": "bukan/zona"}
            )
            == "Asia/Jakarta",
            "nama zona waktu salah ditolak & kembali ke WIB",
        )
        check(
            atlantic_service._expiry_stamp("2999-01-01 00:00:00", {})
            == "2998-12-31T17:00:00+00:00",
            "batas waktu QRIS Atlantic digeser 7 jam ke UTC saat disimpan",
        )
        ppob_item = ppob_service.service_payload(
            {
                "code": "PLN50",
                "name": "PLN 50.000",
                "price": "50113",
                "category": "PLN",
                "note": "masukkan nomor meter",
            }
        ) or {}
        check(
            ppob_item.get("provider_rate") == "50113000"
            and ppob_item.get("min_order") == 1
            and ppob_item.get("max_order") == 1
            and ppob_item.get("provider_service_id") == "PLN50",
            "produk PPOB menyimpan rate per 1.000 agar harga per item benar",
        )
        check(
            pricing.ppob_total(
                50113,
                {"provider_adapter": "atlantic_ppob"},
                {"markup_percent": "10", "markup_fixed": "0"},
            )
            == 55125,
            "harga jual PPOB = modal + markup per item (bukan per 1.000)",
        )
        check(
            ppob_service.status_from_atlantic("success") == "completed"
            and ppob_service.status_from_atlantic("pending") == "pending"
            and ppob_service.status_from_atlantic("failed") == "failed",
            "status transaksi prabayar Atlantic dipetakan ke status pesanan bot",
        )
        ppob_adapter = smm_api.get_adapter(
            {
                "adapter": "atlantic_ppob",
                "api_url": "https://atlantich2h.com",
                "api_key": "kunci-uji",
            }
        )
        check(
            isinstance(ppob_adapter, ppob_service.AtlanticPPOBAdapter)
            and ppob_adapter.adapter_name == "atlantic_ppob",
            "adapter PPOB Atlantic terdaftar di get_adapter",
        )
        async with db.transaction() as conn:
            cursor = await conn.execute(
                "INSERT INTO providers(name, api_url, api_key, adapter, is_active, "
                "created_at) VALUES('Atlantic PPOB', 'https://atlantich2h.com', "
                "'kunci-uji', 'atlantic_ppob', 1, ?)",
                (utc_iso(),),
            )
            ppob_provider = int(cursor.lastrowid)
            await cursor.close()
            cursor = await conn.execute(
                "INSERT INTO categories(provider_id, name, created_at) "
                "VALUES(?, 'PPOB Uji', ?)",
                (ppob_provider, utc_iso()),
            )
            ppob_category = int(cursor.lastrowid)
            await cursor.close()
            await conn.execute(
                "INSERT INTO services(provider_id, category_id, "
                "provider_service_id, name, provider_rate, updated_at) "
                "VALUES(?, ?, 'PLN50', 'PLN 50.000', '50113000', ?)",
                (ppob_provider, ppob_category, utc_iso()),
            )
        smm_categories = {str(row["name"]) for row in await catalog.list_categories(db)}
        ppob_categories = await ppob_service.list_categories(db)
        check(
            "PPOB Uji" not in smm_categories
            and [row["name"] for row in ppob_categories] == ["PPOB Uji"]
            and int(ppob_categories[0]["total"]) == 1,
            "produk PPOB tidak tercampur katalog SMM & tampil di menu PPOB",
        )
        pk_db = Database(str(Path(tmp) / "atlantic.db"))
        await pk_db.connect()
        pk_method_id, pk_created = await admin_panel.create_atlantic_method(pk_db)
        pk_method_row = await pk_db.fetchone(
            "SELECT * FROM payment_methods WHERE id = ?", (pk_method_id,)
        )
        check(
            pk_created
            and pk_method_row is not None
            and pk_method_row["kind"] == "atlantic"
            and int(pk_method_row["is_active"]) == 1
            and "otomatis" in str(pk_method_row["instructions"]).lower(),
            "tambah QRIS otomatis membuat metode atlantic aktif dengan instruksi",
        )
        pk_again_id, pk_again_created = await admin_panel.create_atlantic_method(pk_db)
        check(
            not pk_again_created and pk_again_id == pk_method_id,
            "tambah QRIS otomatis berulang tidak membuat metode ganda",
        )
        await pk_db.close()

        original_receipt_dir = atlantic_service.RECEIPT_DIR
        atlantic_service.RECEIPT_DIR = Path(tmp) / "receipts"
        try:
            qr_path = atlantic_service.qr_image("INV-UJI-QR", "0002010102TESTQR")
            check(
                qr_path is not None
                and qr_path.is_file()
                and qr_path.suffix == ".png"
                and qr_path.stat().st_size > 0,
                "QRIS dinamis Atlantic dirender menjadi gambar PNG",
            )
            check(
                atlantic_service.qr_image("INV-UJI-QR", "") is None,
                "QRIS kosong tidak menghasilkan gambar palsu",
            )
        finally:
            atlantic_service.RECEIPT_DIR = original_receipt_dir

        await db.set_setting("atlantic_api_key", "ujiAtlanticSelfcheck123")
        pk_settings = await db.get_settings()
        pk_order = await order_service.create_order(
            db, user, service, 1000, "https://x.com/atlantic", settings
        )
        pk_method = {"id": 77, "label": "QRIS Otomatis (Atlantic)"}
        fake_calls: "list[dict]" = []

        async def fake_create(
            settings_, base_amount, reference, metode="qris", method_type="ewallet"
        ):
            fake_calls.append(
                {
                    "base": int(base_amount),
                    "reference": str(reference),
                    "metode": str(metode),
                    "type": str(method_type),
                }
            )
            return {
                "id": f"pay_uji_{len(fake_calls)}",
                "nominal": int(base_amount) + 123,
                "qris": "0002010102TESTQR",
                "status": "pending",
                "expires_at": utc_iso(helpers.now_utc() + timedelta(minutes=10)),
            }

        original_create = atlantic_service.create_deposit
        atlantic_service.create_deposit = fake_create
        try:
            pk_trx = await atlantic_service.ensure_transaction(
                db, "smm", pk_order, pk_settings, pk_method
            )
            pk_trx_again = await atlantic_service.ensure_transaction(
                db, "smm", pk_order, pk_settings, pk_method
            )
        finally:
            atlantic_service.create_deposit = original_create
        check(
            pk_trx["atlantic_id"] == "pay_uji_1"
            and int(pk_trx["pay_amount"]) == int(pk_order["total_price"]) + 123
            and str(pk_trx["qris"]).startswith("000201")
            and fake_calls
            and fake_calls[0]["reference"].startswith(pk_order["invoice"] + "-"),
            "transaksi Atlantic menyimpan nominal, QRIS, & reff_id unik",
        )
        check(
            len(fake_calls) == 1 and pk_trx_again["id"] == pk_trx["id"],
            "transaksi QRIS yang masih aktif dipakai ulang, bukan dibuat dobel",
        )
        check(
            str(pk_trx.get("reff_id") or "")
            == fake_calls[0]["reference"],
            "reff_id yang dikirim ke Atlantic tersimpan di transaksi",
        )

        approved: "list[tuple[int, int]]" = []

        async def fake_approve(bot_, db_, order_id_, admin_id_):
            approved.append((int(order_id_), int(admin_id_)))
            return True, "terkirim"

        original_approve = order_service.approve_payment
        order_service.approve_payment = fake_approve
        try:
            settled = await atlantic_service.settle_paid(
                bot, db, pk_trx, {"status": "paid", "nominal": pk_trx["pay_amount"]}
            )
            settled_again = await atlantic_service.settle_paid(
                bot, db, pk_trx, {"status": "paid", "nominal": pk_trx["pay_amount"]}
            )
        finally:
            order_service.approve_payment = original_approve
        pk_after = await db.fetchone(
            "SELECT * FROM orders WHERE id = ?", (int(pk_order["id"]),)
        )
        pk_payment = await db.fetchone(
            "SELECT * FROM payments WHERE order_id = ? ORDER BY id DESC LIMIT 1",
            (int(pk_order["id"]),),
        )
        check(
            settled
            and not settled_again
            and pk_after["payment_status"] == "awaiting_verification",
            "settle_paid memverifikasi QRIS tepat satu kali (idempoten)",
        )
        check(
            pk_payment is not None
            and str(pk_payment["proof_type"]) == "qris"
            and int(pk_payment["amount"]) == int(pk_trx["pay_amount"]),
            "bukti pembayaran QRIS tercatat dengan nominal dari Atlantic",
        )
        check(
            approved == [(int(pk_order["id"]), 0)],
            "pesanan QRIS diteruskan ke provider sekali sebagai aktor sistem",
        )

        bank_method = await db.fetchone(
            "SELECT * FROM atlantic_methods WHERE metode = 'BCA'"
        )
        bank_calls: "list[tuple[str, str]]" = []

        async def fake_bank(
            settings_, base_amount, reference, metode="qris", method_type="ewallet"
        ):
            bank_calls.append((str(metode), str(method_type)))
            return {
                "id": "ATL-BANK-1",
                "nominal": int(base_amount) + 522,
                "tambahan": 522,
                "fee": 0,
                "bank": "BCA",
                "tujuan": "12345678",
                "atas_nama": "PT Atlantic Aksa Group",
                "status": "pending",
                "expired_at": utc_iso(helpers.now_utc() + timedelta(minutes=10)),
            }

        bank_order = await order_service.create_order(
            db, user, service, 1000, "https://x.com/atlantic-bank", settings
        )
        original_bank = atlantic_service.create_deposit
        atlantic_service.create_deposit = fake_bank
        try:
            bank_trx = await atlantic_service.ensure_transaction(
                db,
                "smm",
                bank_order,
                pk_settings,
                pk_method,
                dict(bank_method, min_amount=0),
            )
        finally:
            atlantic_service.create_deposit = original_bank
        bank_text = atlantic_service.payment_text(bank_order, bank_trx, "Toko Uji")
        check(
            bank_calls == [("BCA", "bank")]
            and str(bank_trx["method_type"]) == "bank"
            and str(bank_trx["account_number"]) == "12345678"
            and str(bank_trx["account_holder"]) == "PT Atlantic Aksa Group",
            "deposit bank menyimpan nomor rekening, pemilik, & jenis metode",
        )
        check(
            "12345678" in bank_text
            and "BCA" in bank_text
            and "Scan QRIS" not in bank_text,
            "kartu bank menampilkan rekening & tidak meminta scan QRIS",
        )
        try:
            await atlantic_service.ensure_transaction(
                db,
                "smm",
                bank_order,
                pk_settings,
                pk_method,
                dict(bank_method, min_amount=10_000_000),
            )
            minimum_error = None
        except atlantic_service.AtlanticError as exc:
            minimum_error = exc
        check(
            minimum_error is not None and minimum_error.code == "below_minimum",
            "nominal di bawah minimum metode ditolak dengan pesan jelas",
        )

        async def fake_pending(settings_, atlantic_id_):
            return {"id": atlantic_id_, "status": "pending"}

        original_fetch = atlantic_service.fetch_order
        atlantic_service.fetch_order = fake_pending
        try:
            pending_order = await order_service.create_order(
                db, user, service, 1000, "https://x.com/atlantic-2", settings
            )
            original_create = atlantic_service.create_deposit
            atlantic_service.create_deposit = fake_create
            try:
                await atlantic_service.ensure_transaction(
                    db, "smm", pending_order, pk_settings, pk_method
                )
            finally:
                atlantic_service.create_deposit = original_create
            ok_check, message_check, _ = await atlantic_service.check_and_settle(
                bot, db, pk_settings, "smm", int(pending_order["id"])
            )
        finally:
            atlantic_service.fetch_order = original_fetch
        check(
            not ok_check and "belum terdeteksi" in message_check,
            "cek status menjelaskan pembayaran belum terdeteksi",
        )

        # ------------------------- pilihan otomatis/manual, QRIS, auto hapus
        print("\n[12f] Pilihan Pembayaran Otomatis/Manual, tombol QRIS, auto hapus")
        option_kb = menus.payment_options(42, True, True)
        option_rows = [[b.text for b in row] for row in option_kb.inline_keyboard]
        option_data = [
            b.callback_data for row in option_kb.inline_keyboard for b in row
        ]
        check(
            option_rows[0] == ["💳 PEMBAYARAN OTOMATIS"]
            and option_rows[1] == ["🧾 PEMBAYARAN MANUAL"]
            and option_data[0] == "pmo:42:a"
            and option_data[1] == "pmo:42:m",
            "tombol Pembayaran Otomatis tampil di atas Pembayaran Manual",
        )
        check(
            "🧾 PEMBAYARAN MANUAL"
            in [b.text for row in menus.payment_options(1, False, True).inline_keyboard for b in row],
            "Pembayaran Manual tetap ada saat otomatis tidak aktif",
        )
        nokos_option_data = [
            b.callback_data
            for row in nokos_kb.payment_options(7, True, True).inline_keyboard
            for b in row
        ]
        check(
            nokos_option_data[:2] == ["nks:pmo:7:a", "nks:pmo:7:m"],
            "pilihan pembayaran nokos memakai aksi yang benar",
        )
        qr_buttons = [b for row in menus.atlantic_card(42, 9).inline_keyboard for b in row]
        check(
            qr_buttons[0].text == "🔄 CEK PEMBAYARAN"
            and qr_buttons[0].callback_data == "pk:42:9"
            and qr_buttons[1].text == "❌ BATALKAN PEMBAYARAN"
            and qr_buttons[1].callback_data == "pkc:42:9",
            "kartu QRIS punya tombol Cek & Batalkan Pembayaran",
        )
        check(
            all(not getattr(button, "url", None) for button in qr_buttons),
            "kartu QRIS tidak mengarahkan pembeli ke browser",
        )
        nokos_qr_data = [
            b.callback_data for row in nokos_kb.atlantic_card(7, 3).inline_keyboard for b in row
        ]
        check(
            nokos_qr_data[:2] == ["nks:pk:7:3", "nks:pkc:7:3"],
            "kartu QRIS nokos memakai aksi cek & batal yang benar",
        )
        panel_labels = [
            label for label, _style in _button_specs() if "panel" in label.lower()
        ]
        check(not panel_labels, "kata 'panel' tidak lagi tampil di label tombol")

        await db.set_setting("notice_autodelete_seconds", "30")
        auto_settings = await db.get_settings()
        check(
            helpers.auto_delete_seconds(auto_settings) == 30
            and helpers.auto_delete_seconds({"notice_autodelete_seconds": "0"}) == 0
            and helpers.auto_delete_seconds({"notice_autodelete_seconds": "x"})
            == helpers.DEFAULT_NOTICE_SECONDS,
            "pengaturan waktu auto hapus dibaca dengan batas aman",
        )

        class TempBot:
            def __init__(self) -> None:
                self.deleted: "list[tuple[int, int]]" = []

            async def send_message(self, **kwargs):
                return SimpleNamespace(message_id=321)

            async def delete_message(self, chat_id, message_id):
                self.deleted.append((int(chat_id), int(message_id)))

        temp_bot = TempBot()
        await helpers.send_temp(temp_bot, 55, "uji sementara", 0.05)
        await asyncio.sleep(0.2)
        check(
            temp_bot.deleted == [(55, 321)],
            "pesan sementara dihapus otomatis sesuai waktu",
        )
        await db.set_setting("notice_autodelete_seconds", "45")

        async def fake_cancel(settings_, atlantic_id_):
            return {"id": atlantic_id_, "status": "cancelled"}

        original_cancel = atlantic_service.cancel_order
        original_fetch = atlantic_service.fetch_order
        atlantic_service.cancel_order = fake_cancel
        atlantic_service.fetch_order = fake_pending
        try:
            cancelled_ok, cancelled_note = await atlantic_service.cancel_transaction(
                bot, db, pk_settings, "smm", int(pending_order["id"])
            )
        finally:
            atlantic_service.cancel_order = original_cancel
            atlantic_service.fetch_order = original_fetch
        cancelled_row = await db.fetchone(
            "SELECT * FROM atlantic_orders WHERE order_kind = 'smm' AND order_id = ?",
            (int(pending_order["id"]),),
        )
        check(
            cancelled_ok
            and cancelled_row is not None
            and str(cancelled_row["status"]) == "cancelled"
            and "dibatalkan" in cancelled_note.lower(),
            "batalkan pembayaran menutup QRIS yang masih aktif",
        )
        calls_before = len(fake_calls)
        original_create = atlantic_service.create_deposit
        atlantic_service.create_deposit = fake_create
        try:
            await atlantic_service.ensure_transaction(
                db, "smm", pending_order, pk_settings, pk_method
            )
        finally:
            atlantic_service.create_deposit = original_create
        check(
            len(fake_calls) == calls_before + 1,
            "QRIS baru dibuat setelah pembayaran dibatalkan",
        )
        check(
            fake_calls[-1]["reference"] != fake_calls[0]["reference"],
            "reff_id baru berbeda setelah transaksi lama dibatalkan",
        )

        async def fake_processing(settings_, atlantic_id_):
            return {"id": atlantic_id_, "status": "processing"}

        original_fetch = atlantic_service.fetch_order
        atlantic_service.fetch_order = fake_processing
        try:
            proc_ok, proc_msg, _ = await atlantic_service.check_and_settle(
                bot, db, pk_settings, "smm", int(pending_order["id"])
            )
        finally:
            atlantic_service.fetch_order = original_fetch
        proc_row = await db.fetchone(
            "SELECT * FROM atlantic_orders WHERE order_kind = 'smm' AND order_id = ?",
            (int(pending_order["id"]),),
        )
        proc_audit = await db.fetchone(
            "SELECT * FROM audit_log WHERE action = 'atlantic_status' "
            "ORDER BY id DESC LIMIT 1"
        )
        check(
            not proc_ok
            and "sedang diproses" in proc_msg.lower()
            and str(proc_row["status"]) == "pending"
            and str(proc_row["gateway_status"]) == "processing",
            "status processing tidak melunasi & tercatat sedang diproses",
        )
        check(
            proc_audit is not None and "processing" in str(proc_audit["detail"]),
            "perubahan status Atlantic dicatat di audit log",
        )

        # ------------------------------------------- webhook Atlantic
        print("\n[12g] Webhook Atlantic: prabayar, pascabayar, deposit, transfer")
        check(
            atlantic_webhook_service.EVENTS["deposit"] == ("deposit", "deposit.fast")
            and atlantic_webhook_service.EVENTS["pascabayar"]
            == ("transaksi.pascabayar",)
            and atlantic_webhook_service.next_status("success", "failed") == "success"
            and atlantic_webhook_service.next_status("pending", "processing")
            == "processing",
            "event tiap webhook dipisah & status final tidak bisa mundur",
        )
        try:
            atlantic_webhook_service.parse_payload(
                "prabayar",
                {
                    "event": "transfer",
                    "data": {"id": "x", "reff_id": "y", "status": "success"},
                },
            )
            event_error = None
        except atlantic_webhook_service.WebhookError as exc:
            event_error = exc
        check(
            event_error is not None and event_error.code == "event_invalid",
            "payload jenis lain ditolak, tidak dicampur antarwebhook",
        )

        class WebhookBot:
            def __init__(self) -> None:
                self.sent: "list[tuple[int, str]]" = []

            async def send_message(self, chat_id, text, parse_mode=None, **kwargs):
                self.sent.append((int(chat_id), str(text)))

        wh_bot = WebhookBot()
        wh_order = await order_service.create_order(
            db, user, service, 1000, "https://x.com/wh-deposit", settings
        )
        await db.execute(
            "INSERT INTO atlantic_orders(order_kind, order_id, atlantic_id, reference, "
            "base_amount, pay_amount, status, gateway_status, created_at, updated_at) "
            "VALUES('smm', ?, 'ATL-WH-1', ?, ?, ?, 'pending', 'pending', ?, ?)",
            (
                int(wh_order["id"]),
                wh_order["invoice"],
                int(wh_order["total_price"]),
                int(wh_order["total_price"]),
                utc_iso(),
                utc_iso(),
            ),
        )

        def deposit_payload(status_: str) -> dict:
            return {
                "event": "deposit",
                "status": status_,
                "data": {
                    "id": "ATL-WH-1",
                    "reff_id": wh_order["invoice"],
                    "metode": "E-Wallet QRIS",
                    "nominal": int(wh_order["total_price"]),
                    "fee": "18",
                    "status": status_,
                    "created_at": "2024-07-02 16:23:14",
                },
            }

        dep_code, _, _ = await atlantic_webhook_service.ingest(
            db, wh_bot, "deposit", deposit_payload("processing"), "{}", True
        )
        dep_row = await db.fetchone(
            "SELECT * FROM atlantic_orders WHERE atlantic_id = 'ATL-WH-1'"
        )
        check(
            dep_code == 200
            and str(dep_row["status"]) == "pending"
            and str(dep_row["gateway_status"]) == "processing",
            "deposit processing tidak melunasi pesanan",
        )

        wh_approvals: "list[int]" = []

        async def fake_wh_approve(bot_, db_, order_id_, admin_id_):
            wh_approvals.append(int(order_id_))
            return True, "terkirim"

        async def fake_wh_fetch(settings_, atlantic_id_):
            return {
                "id": atlantic_id_,
                "status": "success",
                "nominal": int(wh_order["total_price"]),
            }

        original_wh_fetch = atlantic_service.fetch_order
        original_wh_approve = order_service.approve_payment
        atlantic_service.fetch_order = fake_wh_fetch
        order_service.approve_payment = fake_wh_approve
        try:
            ok_code, ok_log, _ = await atlantic_webhook_service.ingest(
                db, wh_bot, "deposit", deposit_payload("success"), "{}", True
            )
            dup_code, _, _ = await atlantic_webhook_service.ingest(
                db, wh_bot, "deposit", deposit_payload("success"), "{}", True
            )
        finally:
            atlantic_service.fetch_order = original_wh_fetch
            order_service.approve_payment = original_wh_approve
        dep_after = await db.fetchone(
            "SELECT * FROM atlantic_orders WHERE atlantic_id = 'ATL-WH-1'"
        )
        dep_log_row = await db.fetchone(
            "SELECT * FROM atlantic_webhooks WHERE id = ?", (ok_log,)
        )
        check(
            ok_code == 200
            and dup_code == 200
            and str(dep_after["status"]) == "paid"
            and wh_approvals == [int(wh_order["id"])],
            "deposit success dikonfirmasi API & pesanan dilunasi tepat sekali",
        )
        check(
            dep_log_row is not None
            and int(dep_log_row["processed"]) == 2
            and int(dep_log_row["signature_ok"]) == 1,
            "webhook deposit duplikat ditandai duplikat, bukan diproses ulang",
        )

        # Webhook lama (processing) setelah success tidak boleh mundur.
        await atlantic_webhook_service.ingest(
            db, wh_bot, "deposit", deposit_payload("processing"), "{}", True
        )
        dep_late = await db.fetchone(
            "SELECT * FROM atlantic_orders WHERE atlantic_id = 'ATL-WH-1'"
        )
        check(
            str(dep_late["status"]) == "paid",
            "webhook terlambat tidak memundurkan status lunas",
        )

        bad_code, bad_log, _ = await atlantic_webhook_service.ingest(
            db, wh_bot, "deposit", deposit_payload("success"), "{}", False
        )
        bad_row = await db.fetchone(
            "SELECT * FROM atlantic_webhooks WHERE id = ?", (bad_log,)
        )
        check(
            bad_code == 403
            and bad_row is not None
            and int(bad_row["signature_ok"]) == 0
            and int(bad_row["processed"]) == atlantic_webhook_service.PROCESSED_ERROR,
            "signature salah ditolak 403 & payload tidak diproses",
        )
        invalid_code, _, _ = await atlantic_webhook_service.ingest(
            db, wh_bot, "deposit", {}, "{}", True
        )
        check(invalid_code == 400, "payload tanpa event/data ditolak 400")

        # --------------------------------------------- prabayar/pascabayar
        pp_order = await order_service.create_order(
            db, user, service, 1000, "https://x.com/wh-prabayar", settings
        )
        await db.execute(
            "UPDATE orders SET payment_status = 'paid', order_status = 'processing', "
            "provider_order_id = 'ATL-PR-1' WHERE id = ?",
            (int(pp_order["id"]),),
        )

        def prepaid_payload(status_: str, target_: str, event_: str = "transaksi") -> dict:
            return {
                "event": event_,
                "status": status_,
                "data": {
                    "id": "ATL-PR-1",
                    "reff_id": pp_order["invoice"],
                    "layanan": pp_order["service_name"],
                    "code": "ML10",
                    "target": target_,
                    "price": str(pp_order["total_price"]),
                    "sn": "SN-Example123",
                    "status": status_,
                    "created_at": "2024-01-16 11:59:55",
                },
            }

        pp_code, _, _ = await atlantic_webhook_service.ingest(
            db,
            wh_bot,
            "prabayar",
            prepaid_payload("success", str(pp_order["target"])),
            "{}",
            True,
        )
        pp_row = await db.fetchone(
            "SELECT * FROM orders WHERE id = ?", (int(pp_order["id"]),)
        )
        sent_before = len(wh_bot.sent)
        await atlantic_webhook_service.ingest(
            db,
            wh_bot,
            "prabayar",
            prepaid_payload("success", str(pp_order["target"])),
            "{}",
            True,
        )
        check(
            pp_code == 200
            and str(pp_row["order_status"]) == "completed"
            and str(pp_row["provider_sn"]) == "SN-Example123",
            "webhook prabayar success menyimpan SN & menandai pesanan selesai",
        )
        check(
            len(wh_bot.sent) == sent_before,
            "notifikasi prabayar sukses tidak dikirim dua kali",
        )
        wrong_code, _, _ = await atlantic_webhook_service.ingest(
            db,
            wh_bot,
            "prabayar",
            prepaid_payload("failed", "999999"),
            "{}",
            True,
        )
        pp_late = await db.fetchone(
            "SELECT * FROM orders WHERE id = ?", (int(pp_order["id"]),)
        )
        check(
            wrong_code == 200 and str(pp_late["order_status"]) == "completed",
            "target tidak cocok tidak mengubah pesanan & dibalas 200",
        )

        # Invoice sama tetapi pesanan tidak punya ID Atlantic itu: jangan diubah.
        no_atl_order = await order_service.create_order(
            db, user, service, 1000, "https://x.com/wh-tanpa-atlantic", settings
        )
        await db.execute(
            "UPDATE orders SET payment_status = 'paid', order_status = 'processing' "
            "WHERE id = ?",
            (int(no_atl_order["id"]),),
        )
        no_atl_payload = {
            "event": "transaksi",
            "status": "success",
            "data": {
                "id": "ATL-BUKAN-PUNYAKU",
                "reff_id": no_atl_order["invoice"],
                "layanan": no_atl_order["service_name"],
                "code": "ML10",
                "target": str(no_atl_order["target"]),
                "price": str(no_atl_order["total_price"]),
                "sn": "SN-PALSU",
                "status": "success",
                "created_at": "2024-01-16 11:59:55",
            },
        }
        no_atl_code, no_atl_log, _ = await atlantic_webhook_service.ingest(
            db, wh_bot, "prabayar", no_atl_payload, "{}", True
        )
        no_atl_row = await db.fetchone(
            "SELECT * FROM orders WHERE id = ?", (int(no_atl_order["id"]),)
        )
        no_atl_log_row = await db.fetchone(
            "SELECT * FROM atlantic_webhooks WHERE id = ?", (no_atl_log,)
        )
        check(
            no_atl_code == 200
            and str(no_atl_row["order_status"]) == "processing"
            and no_atl_row["provider_sn"] is None
            and int(no_atl_log_row["processed"])
            == atlantic_webhook_service.PROCESSED_UNMATCHED,
            "ID Atlantic tidak cocok: pesanan tetap, dibalas 200, log tidak cocok",
        )

        pb_order = await order_service.create_order(
            db, user, service, 1000, "https://x.com/wh-pascabayar", settings
        )
        await db.execute(
            "UPDATE orders SET payment_status = 'paid', order_status = 'processing', "
            "provider_order_id = 'ATL-PB-1' WHERE id = ?",
            (int(pb_order["id"]),),
        )
        pb_payload = {
            "event": "transaksi.pascabayar",
            "status": "failed",
            "data": {
                "id": "ATL-PB-1",
                "reff_id": pb_order["invoice"],
                "layanan": pb_order["service_name"],
                "code": "HP3",
                "target": str(pb_order["target"]),
                "price": str(pb_order["total_price"]),
                "sn": "",
                "status": "failed",
                "created_at": "2024-02-09 15:19:56",
            },
        }
        pb_code, _, _ = await atlantic_webhook_service.ingest(
            db, wh_bot, "pascabayar", pb_payload, "{}", True
        )
        pb_row = await db.fetchone(
            "SELECT * FROM orders WHERE id = ?", (int(pb_order["id"]),)
        )
        check(
            pb_code == 200 and str(pb_row["order_status"]) == "failed",
            "webhook pascabayar failed menandai pesanan gagal",
        )

        # ------------------------------------------------------- transfer
        await db.execute(
            "INSERT INTO atlantic_transfers(atlantic_id, ref_id, bank_code, "
            "account_number, account_holder, amount, fee, total, status, "
            "created_at, updated_at) VALUES('ATL-TR-1', 'TRX-1', 'BCA', "
            "'12345678', 'John Doe', 20000, 2000, 22000, 'pending', ?, ?)",
            (utc_iso(), utc_iso()),
        )

        def transfer_payload(status_: str) -> dict:
            return {
                "event": "transfer",
                "status": status_,
                "data": {
                    "id": "ATL-TR-1",
                    "reff_id": "TRX-1",
                    "nama": "John Doe",
                    "nomor_tujuan": "12345678",
                    "nominal": "20000",
                    "fee": "2000",
                    "status": status_,
                    "detail": {"email": "", "phone": "", "note": ""},
                    "created_at": "2023-12-19 10:27:26",
                },
            }

        tr_code, _, _ = await atlantic_webhook_service.ingest(
            db, wh_bot, "transfer", transfer_payload("success"), "{}", True
        )
        tr_row = await db.fetchone(
            "SELECT * FROM atlantic_transfers WHERE atlantic_id = 'ATL-TR-1'"
        )
        await atlantic_webhook_service.ingest(
            db, wh_bot, "transfer", transfer_payload("failed"), "{}", True
        )
        tr_late = await db.fetchone(
            "SELECT * FROM atlantic_transfers WHERE atlantic_id = 'ATL-TR-1'"
        )
        check(
            tr_code == 200
            and str(tr_row["status"]) == "success"
            and str(tr_late["status"]) == "success",
            "webhook transfer memperbarui status & tidak mundur ke failed",
        )
        wh_list = admin_kb.atlantic_webhook_list("all", 0, 1, [1, 2])
        wh_list_cb = {
            b.callback_data for row in wh_list.inline_keyboard for b in row
        }
        wh_bad_retry = {
            b.callback_data
            for row in admin_kb.atlantic_webhook_detail(1, False, 4).inline_keyboard
            for b in row
        }
        wh_ok_retry = {
            b.callback_data
            for row in admin_kb.atlantic_webhook_detail(1, True, 3).inline_keyboard
            for b in row
        }
        check(
            {"adm:pk:wh:deposit:0", "adm:pk:wh:pascabayar:0", "adm:pk:whd:1"}
            <= wh_list_cb,
            "panel webhook punya filter jenis, halaman, & tombol detail",
        )
        check(
            "adm:pk:whr:1" not in wh_bad_retry
            and "adm:pk:whr:1" in wh_ok_retry,
            "proses ulang hanya untuk log signature valid yang belum berhasil",
        )

        # Pencarian ID/reff_id & filter tanggal di panel webhook.
        wh_search_cb = {
            b.callback_data
            for row in admin_kb.atlantic_webhook_list("all", 0, 1, [1], "ATL", 0).inline_keyboard
            for b in row
        }
        wh_search_days = {
            b.callback_data
            for row in admin_kb.atlantic_webhook_list("all", 0, 1, [1], "", 7).inline_keyboard
            for b in row
        }
        check(
            "adm:pk:whq" in wh_search_cb
            and "adm:pk:whf:7" in wh_search_days
            and "adm:pk:whx" in wh_search_days,
            "panel webhook punya tombol cari ID/reff, filter tanggal, & hapus filter",
        )
        wh_where, wh_params = admin_panel.webhook_filter_where("deposit", "50%", 7)
        check(
            "kind = ?" in wh_where
            and "atlantic_id LIKE ?" in wh_where
            and "reff_id LIKE ?" in wh_where
            and "created_at >= ?" in wh_where
            and wh_params[0] == "deposit"
            and wh_params[1] == "%50\\%%"
            and wh_params[2] == "%50\\%%"
            and str(wh_params[3]).startswith("20"),
            "filter webhook menyusun klausa jenis, LIKE aman, & tanggal",
        )
        wh_found = await db.fetchall(
            "SELECT * FROM atlantic_webhooks WHERE "
            + admin_panel.webhook_filter_where("prabayar", "ATL-PR-1", 0)[0],
            admin_panel.webhook_filter_where("prabayar", "ATL-PR-1", 0)[1],
        )
        wh_missed = await db.fetchall(
            "SELECT * FROM atlantic_webhooks WHERE "
            + admin_panel.webhook_filter_where("prabayar", "tidak-ada-xyz", 0)[0],
            admin_panel.webhook_filter_where("prabayar", "tidak-ada-xyz", 0)[1],
        )
        wh_recent = await db.scalar(
            "SELECT COUNT(*) FROM atlantic_webhooks WHERE "
            + admin_panel.webhook_filter_where("all", "", 30)[0],
            admin_panel.webhook_filter_where("all", "", 30)[1],
            default=0,
        )
        check(
            bool(wh_found) and not wh_missed and int(wh_recent) >= len(wh_found),
            "pencarian webhook menemukan ID yang ada & menyaring yang tidak ada",
        )

        # ----------------------------------- webhook pembayaran generik
        print("\n[12h] Webhook pembayaran generik (SMM & nokos)")
        import hashlib as _hashlib
        import hmac as _hmac

        pay_body = b'{"reference":"INV-9","status":"paid"}'
        good_header = "sha256=" + _hmac.new(
            b"uji", pay_body, _hashlib.sha256
        ).hexdigest()
        check(
            pay_webhook_service.signature_matches("uji", good_header, pay_body)
            and not pay_webhook_service.signature_matches("uji", "sha256=00", pay_body)
            and not pay_webhook_service.signature_matches("", good_header, pay_body),
            "HMAC-SHA256 webhook pembayaran: benar diterima, salah/kosong ditolak",
        )
        parsed_pay = pay_webhook_service.parse_payload(
            "tripay",
            {
                "data": {
                    "reference": "inv-9",
                    "status": "PAID",
                    "total_amount": "15000",
                }
            },
        )
        check(
            parsed_pay["reference"] == "INV-9"
            and parsed_pay["amount"] == 15000
            and pay_webhook_service.status_group(parsed_pay["status"]) == "paid"
            and pay_webhook_service.parse_payload(
                "x", {"merchant_ref": "A", "transaction_status": "expired"}
            )["reference"]
            == "A",
            "payload berbagai gateway dibaca: referensi, nominal, status",
        )
        try:
            pay_webhook_service.parse_payload("x", {"status": "paid"})
            pay_error = None
        except pay_webhook_service.WebhookError as exc:
            pay_error = exc
        check(
            pay_error is not None and pay_error.code == "payload_invalid",
            "webhook pembayaran tanpa referensi ditolak",
        )
        no_secret_code, _, _ = await pay_webhook_service.ingest(
            db, None, "tripay", {"reference": "INV-9", "status": "paid"}, "{}", "", ""
        )
        bad_code, bad_log, _ = await pay_webhook_service.ingest(
            db,
            None,
            "tripay",
            {"reference": "INV-9", "status": "paid"},
            pay_body.decode(),
            "uji",
            "sha256=00",
        )
        bad_row = await db.fetchone(
            "SELECT * FROM pay_webhooks WHERE id = ?", (bad_log,)
        )
        check(
            no_secret_code == 503
            and bad_code == 401
            and bad_row is not None
            and int(bad_row["signature_ok"]) == 0,
            "webhook pembayaran: tanpa secret 503, signature salah 401",
        )

        # ---------------------------------- pengaturan TOKOSHOPP di admin
        print("\n[12i] Pengaturan API key TOKOSHOPP di panel admin")
        tks_menu = _markup_callbacks(admin_kb.payment_methods_list([], 0, 1))
        check(
            "adm:tks" in tks_menu
            and "adm:tks" in _markup_callbacks(admin_kb.settings_menu()),
            "tombol pengaturan TOKOSHOPP bisa dijangkau admin",
        )
        check(
            {"adm:tks:key", "adm:tks:test"}
            <= _markup_callbacks(admin_kb.tokoshopp_menu(True)),
            "panel TOKOSHOPP punya simpan key & tes koneksi",
        )
        tks_sealed = secretbox.seal("tksRahasia123456")
        check(
            tks_sealed.startswith("enc:v1:")
            and "Rahasia" not in tks_sealed
            and tokoshopp_service.api_key({"tokoshopp_api_key": tks_sealed})
            == "tksRahasia123456"
            and "Rahasia" not in tokoshopp_service.mask(
                {"tokoshopp_api_key": tks_sealed}
            ),
            "API key TOKOSHOPP terenkripsi di database & ditampilkan sebagian",
        )
        check(
            tokoshopp_service.is_valid_api_key("tksKey12345678")
            and tokoshopp_service.clean_api_key(" a b \n c ") == "abc"
            and not tokoshopp_service.is_valid_api_key("")
            and not tokoshopp_service.is_valid_api_key("pendek")
            and not tokoshopp_service.is_valid_api_key("x" * 300),
            "validasi API key TOKOSHOPP terima key wajar & tolak key kosong/pendek",
        )
        check(
            tokoshopp_service.base_url({}) == "https://tokoshopp.web.id"
            and tokoshopp_service.base_url(
                {"tokoshopp_base_url": "https://contoh.test/"}
            )
            == "https://contoh.test"
            and not tokoshopp_service.is_configured({})
            and tokoshopp_service.is_configured(
                {"tokoshopp_api_key": secretbox.seal("tksKey12345678")}
            ),
            "base URL & status terkonfigurasi TOKOSHOPP benar",
        )

        # ---------------------------------- pembayaran otomatis TOKOSHOPP
        print("\n[12j] Pembayaran QRIS otomatis TOKOSHOPP")
        check(
            "adm:tks:add" in _markup_callbacks(admin_kb.tokoshopp_menu(True))
            and hasattr(jobs_service, "tokoshopp_sync_job"),
            "admin bisa mengaktifkan metode TOKOSHOPP & job sinkron terdaftar",
        )
        tks_methods_kb = _markup_callbacks(
            menus.payment_methods(
                1,
                [
                    {"id": 2, "kind": "tokoshopp", "label": "QRIS Otomatis (TOKOSHOPP)"},
                    {"id": 3, "kind": "bank", "label": "Transfer BCA"},
                ],
            )
        )
        check(
            "pm:1:2" in tks_methods_kb and "pm:1:3" in tks_methods_kb,
            "TOKOSHOPP masuk kelompok pembayaran otomatis, bank tetap manual",
        )

        tks_db = Database(str(Path(tmp) / "tokoshopp_flow.db"))
        await tks_db.connect()
        await tks_db.set_setting(
            "tokoshopp_api_key", secretbox.seal("tksKey12345678")
        )
        tks_png = (
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNg"
            "AAAAAgABVKJPXwAAAABJRU5ErkJggg=="
        )

        async def _fake_tks_run(settings, method, *args, **kwargs):
            if method == "create_payment":
                return QrisTransaction(
                    transaction_id="TRX-SC",
                    total=25_000,
                    qr_image=tks_png,
                    expires_at=utc_iso(helpers.now_utc() + timedelta(minutes=5)),
                )
            return PaymentStatus(transaction_id="TRX-SC", status="pending")

        _original_tks_run = tokoshopp_flow_service._run
        tokoshopp_flow_service._run = _fake_tks_run
        tks_order = {
            "id": 1,
            "invoice": "INV-TKS-1",
            "total_price": 25_000,
            "service_name": "Tes",
            "payment_deadline": utc_iso(helpers.now_utc() + timedelta(minutes=30)),
        }
        try:
            tks_row = await tokoshopp_flow_service.ensure_transaction(
                tks_db,
                "smm",
                tks_order,
                await tks_db.get_settings(),
                {"id": 2, "label": "QRIS Otomatis (TOKOSHOPP)"},
            )
            tks_text = tokoshopp_flow_service.payment_text(tks_order, tks_row, "Toko")
            tks_ok, tks_message, _ = await tokoshopp_flow_service.check_and_settle(
                None, tks_db, await tks_db.get_settings(), "smm", 1
            )
        finally:
            tokoshopp_flow_service._run = _original_tks_run
        check(
            tks_row["transaction_id"] == "TRX-SC"
            and tks_row["status"] == "pending"
            and tks_row["pay_amount"] == 25_000
            and "TRX-SC" in tks_text
            and "25.000" in tks_text
            and not tks_ok
            and "belum terdeteksi" in tks_message.lower(),
            "QRIS TOKOSHOPP tersimpan, nominal & kartu benar, status dicek",
        )
        await tks_db.close()

        # ---------------------------------- pembayaran otomatis ZANNPAY
        print("\n[12k] Pembayaran QRIS otomatis ZANNPAY")
        check(
            "adm:znp" in _markup_callbacks(admin_kb.settings_menu())
            and "adm:znp" in _markup_callbacks(admin_kb.payment_methods_list([], 0, 1))
            and {
                "adm:znp:merchant",
                "adm:znp:secret",
                "adm:znp:pin",
                "adm:znp:test",
                "adm:znp:add",
            }
            <= _markup_callbacks(admin_kb.zannpay_menu(True))
            and hasattr(jobs_service, "zannpay_sync_job"),
            "panel ZANNPAY lengkap & job sinkron terdaftar",
        )
        check(
            zannpay_service.merchant({"zannpay_merchant": "zncllira"}) == "ZNCLLIRA"
            and zannpay_service.payment_code({}) == "QRISNB"
            and zannpay_service.type_fee({}) == "merchant"
            and zannpay_service.base_url({}) == "https://api.zannpay.com/v1"
            and zannpay_service.is_valid_merchant("ZNCLLIRA")
            and not zannpay_service.is_valid_merchant("Z N")
            and zannpay_service.is_valid_secret("x" * 20)
            and not zannpay_service.is_valid_secret("pendek")
            and zannpay_service.is_valid_pin("123456")
            and not zannpay_service.is_valid_pin("12345"),
            "validasi merchant/secret/PIN & nilai bawaan ZANNPAY benar",
        )
        znp_sealed = secretbox.seal("zannpaySecret98765")
        check(
            "Secret" not in znp_sealed
            and zannpay_service.secret_key({"zannpay_secret_key": znp_sealed})
            == "zannpaySecret98765"
            and "Secret" not in zannpay_service.mask({"zannpay_secret_key": znp_sealed})
            and zannpay_service.is_configured(
                {"zannpay_merchant": "ZNCLLIRA", "zannpay_secret_key": znp_sealed}
            )
            and not zannpay_service.is_configured({}),
            "secret key ZANNPAY terenkripsi & status terkonfigurasi benar",
        )
        check(
            zannpay.sign("ZNCLLIRA", "rahasia", "INV-1001")
            == hashlib.sha256(
                ("ZNCLLIRA" + "rahasia" + "INV-1001").encode()
            ).hexdigest()
            and zannpay.sign("ZNCLLIRA", "rahasia")
            == hashlib.sha256(("ZNCLLIRA" + "rahasia").encode()).hexdigest()
            and zannpay_service.callback_url(
                {"zannpay_callback_url": "https://toko.test/cb"}
            )
            == "https://toko.test/cb",
            "signature SHA-256 ZANNPAY sesuai rumus resmi & callback dibaca",
        )

        class _FakeZnpSession:
            def __init__(self, payload) -> None:
                self.payload = payload
                self.bodies = []

            def post(self, url, json=None, headers=None, timeout=None):
                self.bodies.append(dict(json or {}))
                return SimpleNamespace(
                    status_code=200, headers={}, json=lambda: self.payload
                )

            def close(self) -> None:
                return None

        fake_znp = _FakeZnpSession(
            {
                "status": True,
                "data": {
                    "trx_svr": "ZP-TRX-1",
                    "trx_id": "INV-ZNP-1",
                    "status": "Pending",
                    "amount": 25000,
                    "qr_content": "000201010212",
                },
            }
        )
        znp_client = zannpay.ZannpayClient("ZNCLLIRA", "rahasia", session=fake_znp)
        znp_trx = znp_client.create_qris(
            "INV-ZNP-1", 25000, callback_url="https://toko.test/cb"
        )
        znp_client.close()
        znp_sent = fake_znp.bodies[0] if fake_znp.bodies else {}
        check(
            znp_trx.trx_svr == "ZP-TRX-1"
            and znp_trx.status == "pending"
            and znp_trx.amount == 25_000
            and znp_sent.get("request") == "new"
            and znp_sent.get("merchant") == "ZNCLLIRA"
            and znp_sent.get("type_fee") == "merchant"
            and znp_sent.get("signature")
            == hashlib.sha256(
                ("ZNCLLIRA" + "rahasia" + "INV-ZNP-1").encode()
            ).hexdigest()
            and "rahasia" not in json.dumps(znp_sent),
            "klien ZANNPAY kirim signature benar & rahasia tidak ikut terkirim",
        )

        znp_db = Database(str(Path(tmp) / "zannpay_flow.db"))
        await znp_db.connect()
        await znp_db.set_setting("zannpay_merchant", "ZNCLLIRA")
        await znp_db.set_setting("zannpay_secret_key", secretbox.seal("rahasiaPanjang123"))
        await znp_db.set_setting("zannpay_callback_url", "https://toko.test/cb")

        async def _fake_znp_run(settings, method, *args, **kwargs):
            if method == "create_qris":
                return zannpay.QrisTransaction(
                    trx_svr="ZP-SC-1",
                    trx_id=args[0],
                    status="pending",
                    amount=25_000,
                    qr_content="00020101021226670016ID.CO.QRIS",
                )
            return zannpay.PaymentStatus(status="Pending", amount=25_000)

        _original_znp_run = zannpay_flow_service._run
        _original_znp_dir = zannpay_flow_service.RECEIPT_DIR
        zannpay_flow_service._run = _fake_znp_run
        zannpay_flow_service.RECEIPT_DIR = str(Path(tmp) / "znp_qris")
        znp_order = {
            "id": 1,
            "invoice": "INV-ZNP-1",
            "total_price": 25_000,
            "service_name": "Tes",
            "payment_deadline": utc_iso(helpers.now_utc() + timedelta(minutes=30)),
        }
        try:
            znp_row = await zannpay_flow_service.ensure_transaction(
                znp_db,
                "smm",
                znp_order,
                await znp_db.get_settings(),
                {"id": 4, "label": "QRIS Otomatis (ZANNPAY)"},
            )
            znp_text = zannpay_flow_service.payment_text(znp_order, znp_row, "Toko")
            znp_ok, znp_message, _ = await zannpay_flow_service.check_and_settle(
                None, znp_db, await znp_db.get_settings(), "smm", 1
            )
            znp_png = zannpay_flow_service.qr_image("INV-ZNP-1", znp_row)
        finally:
            zannpay_flow_service._run = _original_znp_run
            zannpay_flow_service.RECEIPT_DIR = _original_znp_dir
        check(
            znp_row["transaction_id"] == "ZP-SC-1"
            and str(znp_row["gateway_order_id"]).startswith("INV-ZNP-1")
            and znp_row["status"] == "pending"
            and znp_row["pay_amount"] == 25_000
            and znp_png is not None
            and znp_png.exists()
            and "ZP-SC-1" in znp_text
            and "25.000" in znp_text
            and not znp_ok
            and "belum terdeteksi" in znp_message.lower(),
            "QRIS ZANNPAY tersimpan, kartu & gambar QR benar, status dicek",
        )

        bad_sig_payload = {
            "data": {
                "trx_id": "INV-ZNP-1",
                "trx_svr": "ZP-SC-1",
                "status": "Pending",
                "amount": "25000",
                "signature": "salah",
            }
        }
        bad_sig_code, _, _ = await pay_webhook_service.ingest(
            znp_db,
            None,
            "zannpay",
            bad_sig_payload,
            json.dumps(bad_sig_payload),
            "",
            "",
        )
        good_payload = {
            "data": {
                "trx_id": "INV-ZNP-1",
                "trx_svr": "ZP-SC-1",
                "status": "Pending",
                "amount": "25000",
                "signature": zannpay.sign("ZNCLLIRA", "rahasiaPanjang123", "INV-ZNP-1"),
            }
        }
        good_code, good_log, _ = await pay_webhook_service.ingest(
            znp_db, None, "zannpay", good_payload, json.dumps(good_payload), "", ""
        )
        check(
            bad_sig_code == 401 and good_code == 200 and good_log > 0,
            "webhook ZANNPAY tolak signature salah & terima signature resmi",
        )
        await znp_db.close()

        # -------------------------------------- notifikasi panjang & throttle
        print("\n[13] Notifikasi panjang & throttle per chat")
        long_html = "<b>" + "A" * 5000 + "</b>"
        clipped = helpers.clip_html_text(long_html, 4000)
        check(
            clipped.startswith("<b>") and clipped.endswith("</b>") and len(clipped) <= 4100,
            "HTML panjang dipotong tanpa merusak tag",
        )
        entity_clip = helpers.clip_html_text("<b>" + ("&amp;" * 900) + "</b>", 4000)
        check(
            entity_clip.endswith("</b>") and "&am</b>" not in entity_clip,
            "entity HTML tidak terbelah saat dipotong",
        )

        start = time.monotonic()
        await throttle.wait_turn("selfcheck-chat", 0.05)
        await throttle.wait_turn("selfcheck-chat", 0.05)
        elapsed = time.monotonic() - start
        check(elapsed >= 0.045, f"chat yang sama menunggu jeda ({elapsed:.2f} detik)")
        start = time.monotonic()
        await throttle.wait_turn("selfcheck-chat-lain", 0.05)
        check(
            time.monotonic() - start < 0.04,
            "chat berbeda tidak ikut menunggu",
        )

        # --------------------------------------- struk, channel, chat history
        print("\n[14] Struk PNG, channel Telegram, dan kelola riwayat chat")
        paid_ready = await db.fetchone(
            "SELECT * FROM orders WHERE payment_status = 'paid' "
            "AND order_status = 'pending' LIMIT 1"
        )
        check(paid_ready is not None, "ada pesanan lunas yang siap diselesaikan")
        await db.set_setting("channel_id", "@penelssmstore")
        bot.photos = []
        # Struk pesanan ini sudah dibuat saat pembayaran diverifikasi di bagian
        # [3]; hapus dulu agar jalur "selesai" diuji dari awal.
        if paid_ready is not None:
            await db.execute(
                "DELETE FROM receipts WHERE order_kind = 'smm' AND order_id = ?",
                (int(paid_ready["id"]),),
            )
        if paid_ready is not None:
            await order_service.set_order_status(
                bot, db, int(paid_ready["id"]), "completed", 1
            )
        completed_id = int(paid_ready["id"]) if paid_ready else 0
        receipt = await db.fetchone(
            "SELECT * FROM receipts WHERE order_kind = 'smm' AND order_id = ?",
            (completed_id,),
        )
        check(receipt is not None, "struk dibuat otomatis saat pesanan selesai")
        receipt_no = str((receipt or {}).get("receipt_no") or "")
        check(receipt_no.startswith("RCPT-"), f"nomor struk unik: {receipt_no}")
        check(len(bot.photos) == 2, "struk dikirim ke pembeli dan channel")
        receipt_again = await receipts.issue(bot, db, "smm", completed_id)
        check(
            receipt_again is not None and receipt_again["id"] == (receipt or {})["id"],
            "pemanggilan struk ulang memakai baris yang sama",
        )
        check(len(bot.photos) == 2, "struk tidak terkirim dua kali")
        check(
            int(
                await db.scalar(
                    "SELECT COUNT(*) FROM receipts WHERE order_kind = 'smm' "
                    "AND order_id = ?",
                    (completed_id,),
                    default=0,
                )
            )
            == 1,
            "unique constraint: satu transaksi satu struk",
        )
        if receipts.PILLOW_AVAILABLE:
            sample = receipts.build_receipt_png(
                {
                    "rows": [("Uji", "123"), ("Layanan", "Instagram Followers")],
                    "total": "Rp 1.000",
                    "chip": "SELESAI",
                    "note": "Uji struk",
                }
            )
            check(sample[:8] == b"\x89PNG\r\n\x1a\n", "gambar struk valid berformat PNG")
            watermark = receipts._watermark_layer(760, 920)
            check(
                watermark.mode == "RGBA" and watermark.size == (760, 920),
                "watermark struk seukuran gambar dan transparan (RGBA)",
            )
            watermark_alpha = watermark.getchannel("A").getextrema()[1]
            check(
                0 < watermark_alpha <= 90,
                "watermark struk tipis sehingga tulisan struk tetap terbaca",
            )
            watermark_pixels = sum(1 for pixel in watermark.getdata() if pixel[3])
            check(
                watermark_pixels > (760 * 920) // 20,
                "watermark menyebar di seluruh gambar struk",
            )
            check(
                "@ownerakszyn" in receipts.RECEIPT_WATERMARK,
                "watermark struk memakai teks @ownerakszyn",
            )
            check(
                receipts.ensure_pillow(auto_install=False),
                "ensure_pillow melaporkan Pillow siap dipakai",
            )
            probe = receipts.Image.new("RGB", (60, 24), "#FFFFFF")
            probe_draw = receipts.ImageDraw.Draw(probe)
            receipts._text(
                probe_draw,
                (30, 12),
                "Uji",
                receipts._font(12),
                "#000000",
                anchor="bad",
            )
            check(
                len({probe.getpixel((x, y)) for x in range(60) for y in range(24)}) > 1,
                "teks struk tetap tergambar walau font tidak mendukung anchor",
            )
        else:
            check(False, "Pillow belum terpasang sehingga struk PNG tidak dibuat")
        check(
            ("python-pillow" in receipts.install_hint()) == receipts.is_termux(),
            "petunjuk pemasangan Pillow mengikuti sistem (Termux/pip)",
        )
        original_is_termux = receipts.is_termux
        original_prefix = os.environ.get("PREFIX")
        os.environ["PREFIX"] = "/data/data/com.termux/files/usr"
        receipts.is_termux = lambda: True
        try:
            commands = [
                " ".join(part for part in command[1:])
                for command in receipts._install_commands()
            ]
            check(
                any("python-pillow" in command for command in commands),
                "Termux: Pillow dipasang lewat paket python-pillow",
            )
            check(
                not any("pip" in command for command in commands),
                "Termux: Pillow tidak dipasang lewat pip (tidak ada wheel Android)",
            )
            root_dir = Path(__file__).resolve().parents[1]

            def _requirements_names(path: Path) -> "set[str]":
                return {
                    line.split("=")[0].split("[")[0].strip().lower()
                    for line in path.read_text(encoding="utf-8").splitlines()
                    if line.strip() and not line.strip().startswith("#")
                }

            termux_requirements = root_dir / "requirements-termux.txt"
            check(
                termux_requirements.is_file(),
                "Termux: requirements-termux.txt tersedia",
            )
            if termux_requirements.is_file():
                termux_names = _requirements_names(termux_requirements)
                server_names = _requirements_names(root_dir / "requirements.txt")
                check(
                    "pillow" not in termux_names,
                    "Termux: requirements-termux.txt tanpa pillow",
                )
                check(
                    termux_names == server_names - {"pillow"},
                    "Termux: requirements-termux.txt sama dengan requirements.txt "
                    "tanpa pillow",
                )
            check(
                "python-pillow" in receipts.install_hint(),
                "Termux: petunjuk pemasangan memakai pkg install python-pillow",
            )
            check(
                any(
                    "/share/fonts/TTF/" in name
                    for name in receipts._font_candidates(bold=True)
                ),
                "Termux: font $PREFIX/share/fonts/TTF ikut dicari",
            )
        finally:
            receipts.is_termux = original_is_termux
            if original_prefix is None:
                os.environ.pop("PREFIX", None)
            else:
                os.environ["PREFIX"] = original_prefix
        check(
            any(
                name.endswith("Roboto-Regular.ttf")
                for name in receipts._font_candidates(bold=False)
            ),
            "font Android /system/fonts ikut dicari untuk struk",
        )
        pending_order = await order_service.create_order(
            db, user, service, 1000, "https://x.com/struk", settings
        )
        check(
            await receipts.issue(bot, db, "smm", int(pending_order["id"])) is None,
            "struk tidak dibuat untuk pesanan yang belum dibayar",
        )
        await db.set_setting("channel_receipts_enabled", "0")
        await db.execute(
            "UPDATE orders SET payment_status = 'paid', order_status = 'queued', "
            "paid_at = ? WHERE id = ?",
            (utc_iso(), int(pending_order["id"])),
        )
        bot.photos = []
        await order_service.set_order_status(
            bot, db, int(pending_order["id"]), "completed", 1
        )
        check(len(bot.photos) == 1, "channel nonaktif: struk hanya ke pembeli")
        await db.set_setting("channel_receipts_enabled", "1")
        check(channel.parse_ref("@penelssmstore") == "@penelssmstore", "username channel diterima")
        check(
            channel.parse_ref("https://t.me/penelssmstore") == "@penelssmstore",
            "URL t.me channel diterima",
        )
        check(
            channel.parse_ref("-1001234567890") == "-1001234567890",
            "ID channel numerik diterima",
        )
        check(channel.parse_ref("bukan channel") is None, "nama channel tidak valid ditolak")
        settings = await db.get_settings()
        caption = channel.render_caption(
            settings,
            {
                "receipt_no": "RCPT-1",
                "invoice": "INV-1",
                "buyer": "Tester",
                "service": "IG",
                "total": "Rp 1",
                "date": "07/12/2026",
            },
        )
        check(
            "RCPT-1" in caption and "{receipt_no}" not in caption,
            "caption channel mengisi placeholder",
        )
        ok, text = await channel.test_connection(bot, db)
        check(ok and "Penelssmstore Official" in text, "tes koneksi channel membaca izin bot")
        proof = await db.fetchone(
            "SELECT * FROM payments WHERE proof_file_id = 'file-id' LIMIT 1"
        )
        check(
            proof is not None
            and int(proof.get("sender_id") or 0) == 555001
            and int(proof["amount"]) > 0,
            "bukti menyimpan pengirim, nominal, dan file_id",
        )
        orders_before = int(await db.scalar("SELECT COUNT(*) FROM orders", default=0))
        payments_before = int(await db.scalar("SELECT COUNT(*) FROM payments", default=0))
        receipts_before = int(await db.scalar("SELECT COUNT(*) FROM receipts", default=0))
        await chatlog.record(db, 555001, "in", "text", "halo admin")
        await chatlog.record(db, 555001, "out", "notif", "pesanan diterima")
        await chatlog.record(db, 555002, "in", "text", "hai")
        log_stats = await chatlog.stats(db)
        check(log_stats["total"] == 3, f"3 pesan tercatat ({log_stats['total']})")
        removed = await chatlog.delete_for_user(db, 555001)
        check(removed == 2, "hapus riwayat satu pengguna")
        check(
            await chatlog.count_for_user(db, 555002) == 1,
            "riwayat pengguna lain tetap ada",
        )
        check(
            int(await db.scalar("SELECT COUNT(*) FROM orders", default=0)) == orders_before
            and int(await db.scalar("SELECT COUNT(*) FROM payments", default=0))
            == payments_before
            and int(await db.scalar("SELECT COUNT(*) FROM receipts", default=0))
            == receipts_before,
            "transaksi, pembayaran, dan struk tidak ikut terhapus",
        )
        await chatlog.record(db, 555001, "in", "text", "pesan lama")
        await db.execute(
            "UPDATE chat_logs SET created_at = '2000-01-01T00:00:00+00:00' "
            "WHERE content = 'pesan lama'"
        )
        check(
            await chatlog.delete_older_than(db, 7) == 1,
            "bersihkan riwayat lebih dari 7 hari",
        )
        for telegram_id, message_id in ((555003, 701), (555003, 702), (555004, 703)):
            await chatlog.record(
                db,
                telegram_id,
                "out",
                "notif",
                f"pesan bot {message_id}",
                message_id=message_id,
            )
        bot.rejected_message_ids = {702}
        bot.deleted_messages = []
        telegram = await chatlog.delete_bot_messages(bot, db)
        check(
            telegram["attempted"] == 3
            and telegram["deleted"] == 2
            and telegram["failed"] == 1
            and telegram["users"] == 2,
            "hapus semua pesan bot lewat Telegram untuk tiap pengguna",
        )
        check(
            (555003, 701) in bot.deleted_messages
            and (555004, 703) in bot.deleted_messages
            and (555003, 702) not in bot.deleted_messages,
            "pesan bot yang ditolak Telegram tidak dianggap terhapus",
        )
        check(
            telegram["errors"].get(chatlog.FAILED_BATCH_LABEL) == 1,
            "kegagalan hapus pesan bot dilaporkan beserta alasannya",
        )
        check(
            int(await db.scalar("SELECT COUNT(*) FROM orders", default=0)) == orders_before
            and int(await db.scalar("SELECT COUNT(*) FROM payments", default=0))
            == payments_before
            and int(await db.scalar("SELECT COUNT(*) FROM receipts", default=0))
            == receipts_before,
            "hapus semua pesan bot tidak menyentuh transaksi",
        )
        for telegram_id, message_id in (
            (555005, 801),
            (555005, 802),
            (555005, 803),
            (555006, 804),
        ):
            await chatlog.record(
                db,
                telegram_id,
                "out",
                "notif",
                f"pesan bot {message_id}",
                message_id=message_id,
            )
        bot.rejected_message_ids = {802}
        bot.deleted_messages = []
        single = await chatlog.delete_bot_messages_for_user(bot, db, 555005)
        check(
            single["attempted"] == 3
            and single["deleted"] == 2
            and single["failed"] == 1,
            "hapus chat pengguna memakai delete_messages massal",
        )
        check(
            (555005, 801) in bot.deleted_messages
            and (555005, 803) in bot.deleted_messages
            and (555006, 804) not in bot.deleted_messages,
            "hapus chat pengguna tidak menghapus pesan pengguna lain",
        )
        check(
            single["errors"].get(chatlog.FAILED_BATCH_LABEL) == 1
            and single["failed_users"] == [555005],
            "kegagalan hapus chat pengguna dilaporkan beserta alasannya",
        )
        removed_single = await chatlog.delete_for_user(db, 555005)
        check(
            removed_single == 3
            and await chatlog.count_for_user(db, 555006) == 1,
            "hapus chat pengguna hanya menghapus riwayat pengguna tersebut",
        )
        for telegram_id, message_id in (
            (555007, 901),
            (555007, 902),
            (555008, 903),
        ):
            await chatlog.record(
                db,
                telegram_id,
                "out",
                "notif",
                f"pesan bot {message_id}",
                message_id=message_id,
            )
        await chatlog.record(db, 555008, "in", "text", "pesan baru")
        await db.execute(
            "UPDATE chat_logs SET created_at = '2000-01-01T00:00:00+00:00' "
            "WHERE message_id IN (901, 902, 903)"
        )
        bot.rejected_message_ids = {902}
        bot.deleted_messages = []
        old_report = await chatlog.delete_bot_messages_older_than(bot, db, 7)
        check(
            old_report["attempted"] == 3
            and old_report["deleted"] == 2
            and old_report["failed"] == 1
            and old_report["users"] == 2,
            "bersihkan riwayat memakai delete_messages massal untuk pengguna terdampak",
        )
        check(
            {message_id for _, message_id in bot.deleted_messages} == {901, 903},
            "bersihkan riwayat tidak menyentuh pesan yang masih baru",
        )
        check(
            old_report["errors"].get(chatlog.FAILED_BATCH_LABEL) == 1,
            "kegagalan hapus saat bersihkan riwayat dilaporkan beserta alasannya",
        )
        old_rows = await chatlog.count_older_than(db, 7)
        removed_old = await chatlog.delete_older_than(db, 7)
        check(
            removed_old == old_rows
            and await chatlog.count_for_user(db, 555008) == 1,
            "bersihkan riwayat hanya menghapus pesan lama pengguna terdampak",
        )
        remaining = (await chatlog.stats(db))["total"]
        total_removed = await chatlog.delete_all(db)
        check(
            total_removed == remaining and (await chatlog.stats(db))["total"] == 0,
            "hapus semua riwayat chat tersimpan",
        )
        from keyboards import menus as user_menus

        menu_flat = [
            button.callback_data
            for row in user_menus.main_menu(False).inline_keyboard
            for button in row
        ]
        check(
            "m:delchat" in menu_flat,
            "menu pengguna punya tombol hapus riwayat chat sendiri",
        )
        confirm_flat = [
            button.callback_data
            for row in user_menus.delete_chat_confirm().inline_keyboard
            for button in row
        ]
        check(
            "m:delchat:yes" in confirm_flat,
            "hapus riwayat chat pengguna meminta konfirmasi",
        )
        own_source = _handler_source(ROOT / "handlers/user.py", "_delete_own_chat")
        check(
            "delete_bot_messages_for_user" in own_source
            and "delete_for_user" in own_source
            and "delete_all" not in own_source,
            "hapus riwayat chat pengguna hanya menyentuh riwayatnya sendiri",
        )

        # --------------------------------- struk transaksi lama (backfill)
        print("\n[15] Backfill struk transaksi lama tanpa duplikasi")
        legacy = await order_service.create_order(
            db, user, service, 1000, "https://x.com/legacy", settings
        )
        legacy_id = int(legacy["id"])
        await db.execute(
            "UPDATE orders SET payment_status = 'paid', order_status = 'completed', "
            "paid_at = ? WHERE id = ?",
            (utc_iso(), legacy_id),
        )
        check(
            await receipts.count_missing(db) >= 1,
            "transaksi lama lunas tanpa struk terdeteksi",
        )
        photos_before = len(bot.photos)
        backfill = await receipts.backfill_missing(bot, db, limit=50, notify=False)
        check(
            backfill["created"] >= 1 and backfill["failed"] == 0,
            f"backfill membuat {backfill['created']} struk tanpa gagal",
        )
        legacy_receipt = await db.fetchone(
            "SELECT * FROM receipts WHERE order_kind = 'smm' AND order_id = ?",
            (legacy_id,),
        )
        check(legacy_receipt is not None, "struk transaksi lama tersimpan")
        check(
            len(bot.photos) == photos_before,
            "backfill tidak mengirim foto ke pembeli/channel",
        )
        check(
            str((legacy_receipt or {}).get("buyer_status")) == "skipped"
            and str((legacy_receipt or {}).get("channel_status")) == "skipped",
            "struk backfill ditandai tidak dikirim otomatis",
        )
        legacy_no = str((legacy_receipt or {}).get("receipt_no") or "")
        again = await receipts.backfill_missing(bot, db, limit=50, notify=False)
        check(again["created"] == 0, "backfill kedua tidak membuat struk baru")
        check(
            int(
                await db.scalar(
                    "SELECT COUNT(*) FROM receipts WHERE order_kind = 'smm' "
                    "AND order_id = ?",
                    (legacy_id,),
                    default=0,
                )
            )
            == 1,
            "satu transaksi lama tetap satu struk",
        )
        kept = await db.fetchone(
            "SELECT receipt_no, buyer_status, buyer_sent_at FROM receipts WHERE id = ?",
            (int((legacy_receipt or {}).get("id") or 0),),
        )
        check(
            kept is not None
            and str(kept["receipt_no"]) == legacy_no
            and kept["buyer_sent_at"] is None,
            "struk lama tidak diubah oleh backfill ulang",
        )
        sent, _message = await receipts.resend_to_user(
            bot, db, "smm", legacy_id, 555001
        )
        check(sent, "struk transaksi lama bisa dikirim dari menu riwayat")
        check(
            await receipts.count_missing(db) == 0,
            "tidak ada transaksi lunas & selesai yang tertinggal",
        )

        # ------------------------- otorisasi struk & klaim notifikasi channel
        print("\n[16] Otorisasi pemilik pesanan & klaim notifikasi")
        check(
            await order_service.order_belongs_to(db, legacy_id, 555001),
            "pemilik pesanan dikenali",
        )
        check(
            not await order_service.order_belongs_to(db, legacy_id, 777777),
            "pengguna lain tidak boleh membuka struk/cek status pesanan",
        )

        now = utc_iso()
        await db.execute(
            "INSERT INTO nokos_orders(invoice, user_id, user_telegram_id, country, "
            "country_text, operator, product, product_text, provider_price, "
            "provider_cost, total_price, payment_status, order_status, "
            "created_at, updated_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "NKS-SELFTEST-1",
                ids["user_id"],
                555001,
                "indonesia",
                "Indonesia",
                "any",
                "whatsapp",
                "whatsapp",
                "0.05",
                800,
                1080,
                "paid",
                "completed",
                now,
                now,
            ),
        )
        nokos_id = int(
            await db.scalar(
                "SELECT id FROM nokos_orders WHERE invoice = 'NKS-SELFTEST-1'", default=0
            )
        )
        check(
            await nokos_service.nokos_order_belongs_to(db, nokos_id, 555001),
            "pemilik pesanan nokos dikenali",
        )
        check(
            not await nokos_service.nokos_order_belongs_to(db, nokos_id, 777777),
            "pengguna lain tidak boleh cek SMS/selesai/struk nokos",
        )

        class _FailingBot:
            async def send_message(self, **kwargs):
                raise TelegramError("gagal kirim")

        await db.set_setting("channel_id", "@penelssmstore")
        retry_key = "selftest:channel:retry"
        check(
            not await channel.send_text(
                _FailingBot(), db, "tes", event_key=retry_key
            ),
            "pengiriman channel yang gagal dilaporkan gagal",
        )
        check(
            await db.claim_event(retry_key) is True,
            "klaim notifikasi channel dilepas setelah gagal agar bisa retry",
        )
        await db.release_event(retry_key)
        await db.set_setting("channel_id", "")

        check(
            "delete_webhook" in (ROOT / "main.py").read_text(encoding="utf-8"),
            "mode polling menghapus webhook lama agar tidak 409 Conflict",
        )
        for path, name in (
            ("handlers/user.py", "_show_receipt"),
            ("handlers/nokos.py", "_show_receipt"),
        ):
            source = _handler_source(ROOT / path, name)
            check(
                "belongs_to" in source,
                f"{path}/{name} memeriksa pemilik pesanan",
            )
        check(
            "order_belongs_to"
            in _handler_source(ROOT / "handlers/user.py", "cb_order"),
            "tombol Cek Status SMM memeriksa pemilik pesanan",
        )
        check(
            "nokos_order_belongs_to"
            in _handler_source(ROOT / "handlers/nokos.py", "cb_nokos"),
            "tombol Cek SMS/Selesai nokos memeriksa pemilik pesanan",
        )
        check(
            'pop("draft", None)'
            in _handler_source(ROOT / "handlers/user.py", "_confirm_order"),
            "konfirmasi pesanan mengklaim draft sebelum membuat invoice",
        )
        check(
            'data["draft"] = None'
            in _handler_source(ROOT / "handlers/nokos.py", "_create_order"),
            "buat pesanan nokos mengklaim draft sebelum membuat invoice",
        )

        # ------------------ pemulihan pesanan macet di submitting/buying
        print("\n[17] Pemulihan pesanan macet di submitting/buying")
        smm_api.ADAPTERS["standard"] = FakeProviderAdapter
        FakeProviderAdapter.calls = []
        admin_ids_backup = notify_service.ADMIN_IDS
        notify_service.ADMIN_IDS = [999]

        stuck = await order_service.create_order(
            db, user, service, 1000, "https://x.com/stuck", settings
        )
        stuck_id = int(stuck["id"])
        await db.execute(
            "UPDATE orders SET payment_status = 'paid', order_status = 'submitting', "
            "updated_at = '2000-01-01T00:00:00+00:00' WHERE id = ?",
            (stuck_id,),
        )
        fresh = await order_service.create_order(
            db, user, service, 1000, "https://x.com/fresh", settings
        )
        fresh_id = int(fresh["id"])
        await db.execute(
            "UPDATE orders SET payment_status = 'paid', order_status = 'submitting', "
            "updated_at = ? WHERE id = ?",
            (utc_iso(), fresh_id),
        )

        sent_before = len(bot.sent)
        recovered = await order_service.recover_stuck_submissions(bot, db)
        check(recovered == 1, f"hanya pesanan macet yang dipulihkan ({recovered})")
        stuck_row = await db.fetchone("SELECT * FROM orders WHERE id = ?", (stuck_id,))
        fresh_row = await db.fetchone("SELECT * FROM orders WHERE id = ?", (fresh_id,))
        check(
            stuck_row["order_status"] == "submission_failed",
            "pesanan macet jadi gagal-kirim sehingga bisa dikirim ulang",
        )
        check(
            fresh_row["order_status"] == "submitting",
            "pesanan yang masih dikirim tidak ikut dipulihkan",
        )
        check(
            "dashboard sistem" in str(stuck_row["provider_message"] or "").lower(),
            "catatan pemulihan meminta admin memeriksa dashboard sistem dulu",
        )
        check(len(FakeProviderAdapter.calls) == 0, "pemulihan tidak memanggil provider")
        stuck_msgs = [
            m
            for m in bot.sent[sent_before:]
            if int(m.get("chat_id") or 0) == 999
            and "Macet Dipulihkan" in str(m.get("text") or "")
        ]
        check(
            bool(stuck_msgs) and stuck["invoice"] in str(stuck_msgs[0]["text"]),
            "admin diberi tahu pesanan macet dipulihkan",
        )
        check(
            not [
                m
                for m in bot.sent[sent_before:]
                if int(m.get("chat_id") or 0) == 555001
            ],
            "pemulihan tidak mengirim klaim gagal ke pelanggan",
        )
        check(
            int(
                await db.scalar(
                    "SELECT COUNT(*) FROM audit_log "
                    "WHERE action = 'submission_recovered'",
                    default=0,
                )
            )
            == 1,
            "pemulihan pesanan macet dicatat di audit log",
        )
        check(
            await order_service.recover_stuck_submissions(bot, db) == 0,
            "pemulihan kedua tidak memproses pesanan yang sama",
        )
        ok, _ = await order_service.submit_to_provider(bot, db, stuck_id)
        check(
            ok and len(FakeProviderAdapter.calls) == 1,
            "pesanan hasil pemulihan bisa dikirim ulang tepat sekali",
        )
        ok, _ = await order_service.submit_to_provider(bot, db, stuck_id)
        check(
            not ok and len(FakeProviderAdapter.calls) == 1,
            "kirim ulang kedua ditolak sehingga provider tidak menerima dobel",
        )

        # Respons provider yang tiba setelah pesanan sudah ditandai gagal-kirim
        # (mis. job pemulihan berjalan saat request masih menggantung).
        class FakeLateProviderAdapter(FakeProviderAdapter):
            calls: "list[tuple]" = []
            hook = None

            async def create_order(self, service_id, link, quantity, reff_id=""):
                FakeLateProviderAdapter.calls.append((service_id, link, quantity))
                if FakeLateProviderAdapter.hook is not None:
                    await FakeLateProviderAdapter.hook()
                return {"order_id": "PRV-LATE", "status": "pending", "raw": {}}

        late = await order_service.create_order(
            db, user, service, 1000, "https://x.com/late", settings
        )
        late_id = int(late["id"])
        await order_service.attach_proof(
            db, late_id, method, "file-late", 555001, 71, "photo"
        )

        async def _flip_to_failed() -> None:
            FakeLateProviderAdapter.hook = None
            await db.execute(
                "UPDATE orders SET order_status = 'submission_failed' WHERE id = ?",
                (late_id,),
            )

        smm_api.ADAPTERS["standard"] = FakeLateProviderAdapter
        FakeLateProviderAdapter.hook = _flip_to_failed
        sent_before = len(bot.sent)
        await order_service.approve_payment(bot, db, late_id, 999)
        late_row = await db.fetchone("SELECT * FROM orders WHERE id = ?", (late_id,))
        check(
            late_row["provider_order_id"] == "PRV-LATE",
            "hasil provider yang datang terlambat tetap disimpan",
        )
        check(
            late_row["order_status"] == "pending",
            "status provider menggantikan status gagal-kirim",
        )
        check(
            any(
                "JANGAN kirim ulang" in str(m.get("text") or "")
                for m in bot.sent[sent_before:]
            ),
            "admin diberi tahu agar pesanan itu tidak dikirim ulang",
        )
        ok, _ = await order_service.submit_to_provider(bot, db, late_id)
        check(
            not ok and len(FakeLateProviderAdapter.calls) == 1,
            "pesanan yang ternyata diterima provider tidak bisa dikirim ulang",
        )

        # ------------------------------------------------ sisi nokos (buying)
        class FakeNokosProviderClient:
            calls = 0

            def __init__(self, api_key="") -> None:
                pass

            async def buy_activation(self, country, operator, product):
                FakeNokosProviderClient.calls += 1
                return {
                    "id": 88001,
                    "phone": "+628123456789",
                    "status": "PENDING",
                    "expires": "2030-01-01T00:00:00Z",
                    "sms": [],
                }

        def _insert_nokos(invoice: str, status: str, updated_at: str, provider_id=None):
            return db.execute(
                "INSERT INTO nokos_orders(invoice, user_id, user_telegram_id, "
                "country, country_text, operator, product, product_text, "
                "provider_price, provider_cost, total_price, payment_status, "
                "order_status, provider_order_id, created_at, updated_at) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    invoice,
                    ids["user_id"],
                    555001,
                    "indonesia",
                    "Indonesia",
                    "any",
                    "whatsapp",
                    "whatsapp",
                    "0.05",
                    800,
                    1080,
                    "paid",
                    status,
                    provider_id,
                    utc_iso(),
                    updated_at,
                ),
            )

        await _insert_nokos(
            "NKS-STUCK-1", "buying", "2000-01-01T00:00:00+00:00"
        )
        await _insert_nokos("NKS-FRESH-1", "buying", utc_iso())
        await _insert_nokos(
            "NKS-BOUGHT-1", "buying", "2000-01-01T00:00:00+00:00", "PROV-OLD"
        )
        nokos_stuck_id = int(
            await db.scalar(
                "SELECT id FROM nokos_orders WHERE invoice = 'NKS-STUCK-1'", default=0
            )
        )

        sent_before = len(bot.sent)
        recovered_nokos = await nokos_service.recover_stuck_purchases(bot, db)
        check(
            recovered_nokos == 1,
            f"hanya pembelian nokos macet yang dipulihkan ({recovered_nokos})",
        )
        nokos_stuck = await db.fetchone(
            "SELECT * FROM nokos_orders WHERE id = ?", (nokos_stuck_id,)
        )
        check(
            nokos_stuck["order_status"] == "submission_failed",
            "pembelian nokos macet jadi gagal-beli sehingga bisa dibeli ulang",
        )
        check(
            (await db.fetchone(
                "SELECT order_status FROM nokos_orders WHERE invoice = 'NKS-FRESH-1'"
            ))["order_status"]
            == "buying",
            "pembelian nokos yang masih berjalan tidak disentuh",
        )
        check(
            (await db.fetchone(
                "SELECT order_status FROM nokos_orders WHERE invoice = 'NKS-BOUGHT-1'"
            ))["order_status"]
            == "buying",
            "pembelian yang sudah punya ID provider tidak dipulihkan",
        )
        check(
            "dashboard sistem" in str(nokos_stuck["provider_message"] or ""),
            "catatan pemulihan nokos meminta admin memeriksa dashboard sistem",
        )
        check(
            not [
                m
                for m in bot.sent[sent_before:]
                if int(m.get("chat_id") or 0) == 555001
            ],
            "pemulihan nokos tidak mengirim klaim gagal ke pelanggan",
        )
        check(
            any(
                "Macet Dipulihkan" in str(m.get("text") or "")
                for m in bot.sent[sent_before:]
            ),
            "admin diberi tahu pembelian nokos macet dipulihkan",
        )
        check(
            await nokos_service.recover_stuck_purchases(bot, db) == 0,
            "pemulihan nokos kedua tidak memproses ulang",
        )

        original_get_client = nokos_service.get_client
        nokos_service.get_client = lambda _settings: FakeNokosProviderClient()
        await db.set_setting("nokos_api_key", "kunci-uji")
        try:
            ok, _ = await nokos_service.buy_number(bot, db, nokos_stuck_id)
            check(
                ok and FakeNokosProviderClient.calls == 1,
                "pembelian nokos hasil pemulihan bisa dibeli ulang sekali",
            )
            nokos_bought = await db.fetchone(
                "SELECT * FROM nokos_orders WHERE id = ?", (nokos_stuck_id,)
            )
            check(
                nokos_bought["provider_order_id"] == "88001"
                and nokos_bought["order_status"] == "pending",
                "nomor provider hasil pembelian ulang tersimpan",
            )
            ok, _ = await nokos_service.buy_number(bot, db, nokos_stuck_id)
            check(
                not ok and FakeNokosProviderClient.calls == 1,
                "pembelian ulang kedua ditolak sehingga nomor tidak dobel",
            )
        finally:
            nokos_service.get_client = original_get_client
            await db.set_setting("nokos_api_key", "")

        # -------------------------- isi ID provider untuk pesanan hasil pulih
        print("\n[18] Isi ID provider pada pesanan hasil pemulihan")
        manual = await order_service.create_order(
            db, user, service, 1000, "https://x.com/manual", settings
        )
        manual_id = int(manual["id"])
        await db.execute(
            "UPDATE orders SET payment_status = 'paid', "
            "order_status = 'submission_failed', provider_message = 'macet' "
            "WHERE id = ?",
            (manual_id,),
        )
        smm_calls_before = len(FakeLateProviderAdapter.calls)
        ok, _ = await order_service.attach_provider_order(
            bot, db, manual_id, "PRV-MANUAL", 999
        )
        manual_row = await db.fetchone(
            "SELECT * FROM orders WHERE id = ?", (manual_id,)
        )
        check(
            ok and manual_row["provider_order_id"] == "PRV-MANUAL",
            "admin bisa mengisi ID provider pesanan hasil pemulihan",
        )
        check(
            manual_row["order_status"] == "pending",
            "pesanan ber-ID provider tidak lagi berstatus gagal-kirim",
        )
        ok, _ = await order_service.submit_to_provider(bot, db, manual_id)
        check(
            not ok and len(FakeLateProviderAdapter.calls) == smm_calls_before,
            "pesanan yang ID provider-nya diisi tidak bisa dikirim ulang",
        )
        ok, _ = await order_service.attach_provider_order(
            bot, db, manual_id, "PRV-LAIN", 999
        )
        manual_row = await db.fetchone(
            "SELECT * FROM orders WHERE id = ?", (manual_id,)
        )
        check(
            not ok and manual_row["provider_order_id"] == "PRV-MANUAL",
            "ID provider yang sudah tersimpan tidak bisa ditimpa",
        )
        ok, _ = await order_service.attach_provider_order(
            bot, db, manual_id, "ID DENGAN SPASI", 999
        )
        check(not ok, "ID provider tidak valid ditolak")
        check(
            int(
                await db.scalar(
                    "SELECT COUNT(*) FROM audit_log "
                    "WHERE action = 'provider_id_manual'",
                    default=0,
                )
            )
            == 1,
            "isi ID provider dicatat di audit log",
        )
        manual_callbacks = {
            button.callback_data
            for row in admin_kb.order_actions(
                {
                    "id": manual_id,
                    "payment_status": "paid",
                    "order_status": "submission_failed",
                }
            ).inline_keyboard
            for button in row
        }
        check(
            f"adm:fillid:{manual_id}" in manual_callbacks,
            "detail pesanan gagal-kirim menampilkan tombol isi ID provider",
        )

        await _insert_nokos("NKS-MANUAL-1", "submission_failed", utc_iso())
        nokos_manual_id = int(
            await db.scalar(
                "SELECT id FROM nokos_orders WHERE invoice = 'NKS-MANUAL-1'", default=0
            )
        )
        ok, _ = await nokos_service.attach_provider_number(
            bot, db, nokos_manual_id, "88002|+628111222333", 999
        )
        nokos_manual = await db.fetchone(
            "SELECT * FROM nokos_orders WHERE id = ?", (nokos_manual_id,)
        )
        check(
            ok
            and nokos_manual["provider_order_id"] == "88002"
            and nokos_manual["phone"] == "+628111222333",
            "admin bisa mengisi ID provider & nomor pesanan hasil pemulihan",
        )
        check(
            nokos_manual["order_status"] == "pending",
            "pesanan nokos ber-ID provider tidak lagi berstatus gagal-beli",
        )
        ok, _ = await nokos_service.buy_number(bot, db, nokos_manual_id)
        check(
            not ok and FakeNokosProviderClient.calls == 1,
            "nomor yang ID-nya diisi tidak bisa dibeli ulang",
        )
        ok, _ = await nokos_service.attach_provider_number(
            bot, db, nokos_manual_id, "99003", 999
        )
        nokos_manual = await db.fetchone(
            "SELECT * FROM nokos_orders WHERE id = ?", (nokos_manual_id,)
        )
        check(
            not ok and nokos_manual["provider_order_id"] == "88002",
            "format isi ID provider salah ditolak tanpa mengubah data",
        )
        check(
            int(
                await db.scalar(
                    "SELECT COUNT(*) FROM audit_log "
                    "WHERE action = 'nokos_provider_manual'",
                    default=0,
                )
            )
            == 1,
            "isi ID provider dicatat di audit log",
        )
        nokos_callbacks = {
            button.callback_data
            for row in admin_kb.nokos_actions(
                {
                    "id": nokos_manual_id,
                    "payment_status": "paid",
                    "order_status": "submission_failed",
                }
            ).inline_keyboard
            for button in row
        }
        check(
            f"adm:nks:fillid:{nokos_manual_id}" in nokos_callbacks,
            "detail nokos gagal-beli menampilkan tombol isi ID provider",
        )

        # -------------------------------- logika pemulihan tidak lagi duplikat
        recovery_source = (ROOT / "services/recovery.py").read_text(encoding="utf-8")
        check(
            "async def recover_stuck(" in recovery_source
            and "recovery.recover_stuck"
            in (ROOT / "services/orders.py").read_text(encoding="utf-8")
            and "recovery.recover_stuck"
            in (ROOT / "services/nokos.py").read_text(encoding="utf-8"),
            "SMM & nokos memakai satu mekanisme pemulihan bersama",
        )
        check(
            "fillid" in _handler_source(ROOT / "admin/panel.py", "_route")
            and "provider_id"
            in _handler_source(ROOT / "admin/panel.py", "handle_admin_text"),
            "panel admin menyediakan aksi isi ID provider",
        )
        check(
            "fillid" in _handler_source(ROOT / "admin/nokos_panel.py", "route")
            and "nks_provider_fill"
            in _handler_source(ROOT / "admin/nokos_panel.py", "handle_text"),
            "panel nokos menyediakan aksi isi ID provider",
        )

        jobs_source = (ROOT / "services/jobs.py").read_text(encoding="utf-8")
        check(
            "recover_stuck_job" in jobs_source
            and 'name="recover_stuck"' in jobs_source,
            "job pemulihan pesanan macet terdaftar di JobQueue",
        )
        notify_service.ADMIN_IDS = admin_ids_backup

        print("\n[19] Broadcast pesan admin")
        from telegram.error import BadRequest

        class _BroadcastBot(FakeBot):
            """Bot palsu yang menolak pesan dengan entity HTML tidak valid."""

            async def send_message(self, **kwargs):
                text = kwargs.get("text") or ""
                if kwargs.get("parse_mode") and "<3" in text and "&lt;" not in text:
                    raise BadRequest(
                        'Can\'t parse entities: unsupported start tag "3" '
                        "at byte offset 9"
                    )
                self.sent.append(kwargs)
                return SimpleNamespace(message_id=len(self.sent))

        broadcast_bot = _BroadcastBot()
        progress_calls = []

        async def _on_progress(done, total, ok, failed):
            progress_calls.append((done, total, ok, failed))

        targets = notify_service.clean_targets(
            ["", "abc", 900001, 900001, 900002, -5, None]
        )
        check(targets == [900001, 900002], f"tujuan broadcast bersih & unik: {targets}")
        ok, failed, plain = await notify_service.broadcast(
            broadcast_bot,
            targets + [900003],
            "Promo <3 semua",
            on_progress=_on_progress,
        )
        check(
            (ok, failed, plain) == (3, 0, 3),
            "broadcast tetap terkirim saat HTML ditolak "
            f"(ok={ok} gagal={failed} teks={plain})",
        )
        check(
            any("&lt;3" in (item.get("text") or "") for item in broadcast_bot.sent),
            "fallback broadcast memakai teks yang sudah di-escape",
        )
        check(
            progress_calls and progress_calls[-1] == (3, 3, 3, 0),
            f"progres broadcast dilaporkan sampai selesai: {progress_calls}",
        )
        ok_plain, failed_plain, plain_plain = await notify_service.broadcast(
            broadcast_bot, [900004], "Halo <b>kak</b>"
        )
        check(
            (ok_plain, failed_plain, plain_plain) == (1, 0, 0),
            "HTML valid dikirim apa adanya tanpa fallback",
        )
        admin_text_source = _handler_source(ROOT / "admin/panel.py", "handle_admin_text")
        check(
            "create_task" in admin_text_source
            and "notify.broadcast" in admin_text_source,
            "panel admin menjalankan broadcast di latar belakang",
        )

        # ------------------------------------------ struk otomatis saat lunas
        print("\n[20] Struk otomatis saat pembayaran lunas & antrean /start")
        await db.set_setting("channel_id", "@penelssmstore")
        await db.set_setting("channel_receipts_enabled", "1")
        hook_order = await order_service.create_order(
            db, user, service, 1000, "https://x.com/struk-lunas", settings
        )
        hook_id = int(hook_order["id"])
        await order_service.attach_proof(
            db, hook_id, method, "file-hook", int(user["telegram_id"]), 70, "photo"
        )
        bot.photos = []
        approved, _ = await order_service.approve_payment(bot, db, hook_id, 999)
        hook_receipt = await db.fetchone(
            "SELECT * FROM receipts WHERE order_kind = 'smm' AND order_id = ?",
            (hook_id,),
        )
        check(
            approved
            and hook_receipt is not None
            and str(hook_receipt["buyer_status"]) == "sent",
            "verifikasi pembayaran langsung membuat & mengirim struk",
        )
        check(
            hook_receipt is not None
            and str(hook_receipt["channel_status"]) == "sent",
            "struk pesanan lunas juga masuk ke channel admin",
        )

        # Pembeli belum /start: foto gagal, struk harus masuk antrean.
        queue_order = await order_service.create_order(
            db, user, service, 1000, "https://x.com/struk-antre", settings
        )
        queue_id = int(queue_order["id"])
        await db.execute(
            "UPDATE orders SET payment_status = 'paid', order_status = 'queued', "
            "paid_at = ? WHERE id = ?",
            (utc_iso(), queue_id),
        )
        original_send_photo = bot.send_photo

        async def _reject_buyer_photo(**kwargs):
            if kwargs.get("chat_id") == int(user["telegram_id"]):
                raise Forbidden(
                    "Forbidden: bot can't initiate conversation with a user"
                )
            return await original_send_photo(**kwargs)

        bot.send_photo = _reject_buyer_photo  # type: ignore[method-assign]
        try:
            queued_receipt = await receipts.issue(bot, db, "smm", queue_id)
        finally:
            bot.send_photo = original_send_photo  # type: ignore[method-assign]
        check(
            queued_receipt is not None
            and str(queued_receipt["buyer_status"]) == "waiting",
            "pembeli belum /start: struk disimpan di antrean",
        )
        bot.photos = []
        delivered = await receipts.deliver_waiting_for_user(
            bot, db, int(user["telegram_id"])
        )
        queued_after = await db.fetchone(
            "SELECT * FROM receipts WHERE order_kind = 'smm' AND order_id = ?",
            (queue_id,),
        )
        check(
            delivered >= 1
            and queued_after is not None
            and str(queued_after["buyer_status"]) == "sent"
            and len(bot.photos) >= 1,
            "saat /start antrean struk terkirim otomatis",
        )

        # Gambar gagal dibuat: pembeli & channel tetap menerima struk teks.
        text_order = await order_service.create_order(
            db, user, service, 1000, "https://x.com/struk-teks", settings
        )
        text_id = int(text_order["id"])
        await db.execute(
            "UPDATE orders SET payment_status = 'paid', order_status = 'queued', "
            "paid_at = ? WHERE id = ?",
            (utc_iso(), text_id),
        )
        original_build = receipts.build_receipt_png

        def _broken_receipt(_data):
            raise receipts.ReceiptError("uji gambar gagal")

        receipts.build_receipt_png = _broken_receipt  # type: ignore[assignment]
        bot.sent = []
        try:
            text_receipt = await receipts.issue(bot, db, "smm", text_id)
        finally:
            receipts.build_receipt_png = original_build  # type: ignore[assignment]
        check(
            text_receipt is not None
            and str(text_receipt["buyer_status"]) == "sent"
            and str(text_receipt["channel_status"]) == "sent",
            "gambar gagal: struk teks tetap dikirim ke pembeli & channel",
        )
        check(
            any("LUNAS" in str(item.get("text") or "") for item in bot.sent),
            "struk teks cadangan memuat status LUNAS",
        )
        image_audit = await db.fetchone(
            "SELECT detail FROM audit_log WHERE action = 'receipt_image_failed' "
            "ORDER BY id DESC LIMIT 1"
        )
        check(
            image_audit is not None
            and "uji gambar gagal" in str(image_audit["detail"]),
            "penyebab gagal gambar struk tercatat di audit log",
        )

        # ------------------------ tombol pembayaran manual (sisi pembeli)
        print("\n[21] Alur tombol pembayaran manual (payproof, paydone, paycancel)")
        from handlers import user as user_handlers

        notify_backup = notify_service.ADMIN_IDS
        notify_service.ADMIN_IDS = [999]

        class _ClickChat:
            def __init__(self) -> None:
                self.id = 555001
                self.sent: "list[str]" = []

            async def send_message(self, text, **kwargs):
                self.sent.append(str(text))
                return SimpleNamespace(message_id=len(self.sent))

            async def send_photo(self, **kwargs):
                self.sent.append(str(kwargs.get("caption") or ""))
                return SimpleNamespace(message_id=len(self.sent))

        class _ClickQuery:
            def __init__(self, data: str, user_id: int = 555001) -> None:
                self.data = data
                self.bot = bot
                self.from_user = SimpleNamespace(id=user_id)
                self.answers: "list[tuple[str, bool]]" = []
                self.chat = _ClickChat()
                self.message = SimpleNamespace(chat=self.chat, delete=self._delete)

            async def answer(self, text: str = "", show_alert: bool = False) -> None:
                self.answers.append((str(text), bool(show_alert)))

            async def _delete(self) -> None:
                return None

        def _click(data: str, user_id: int = 555001):
            query = _ClickQuery(data, user_id)
            update = SimpleNamespace(
                callback_query=query,
                effective_user=SimpleNamespace(
                    id=user_id, username="uji", full_name="Uji"
                ),
                effective_chat=SimpleNamespace(id=user_id),
                effective_message=query.message,
            )
            return update, query

        click_context = SimpleNamespace(
            application=SimpleNamespace(bot_data={"db": db}),
            bot=bot,
            user_data={},
        )

        button_order = await order_service.create_order(
            db, user, service, 1000, "https://x.com/tombol", settings
        )
        button_id = int(button_order["id"])

        proof_update, proof_query = _click(f"payproof:{button_id}:7")
        await user_handlers.cb_order(proof_update, click_context)
        check(
            click_context.user_data.get("proof_order_id") == button_id
            and click_context.user_data.get("state") == "await_proof"
            and click_context.user_data.get("payment_method_id") == 7,
            "payproof membuka mode unggah bukti untuk invoice tersebut",
        )
        check(
            any(
                "Kirim Bukti Pembayaran" in text and "Nominal" in text
                for text in proof_query.chat.sent
            ),
            "layar payproof memuat nominal & instruksi kirim foto",
        )

        click_context.user_data.clear()
        stranger_update, stranger_query = _click(f"payproof:{button_id}", 777777)
        await user_handlers.cb_order(stranger_update, click_context)
        check(
            not click_context.user_data
            and any(
                "tidak ditemukan" in text and alert
                for text, alert in stranger_query.answers
            ),
            "payproof pesanan orang lain ditolak tanpa membuka mode bukti",
        )

        bot.sent = []
        done_update, _done_query = _click(f"paydone:{button_id}")
        await user_handlers.cb_order(done_update, click_context)
        done_row = await db.fetchone("SELECT * FROM orders WHERE id = ?", (button_id,))
        check(
            done_row is not None
            and done_row["payment_status"] == "awaiting_verification",
            "paydone mengubah status menjadi menunggu verifikasi",
        )
        proof_row = await db.fetchone(
            "SELECT * FROM payments WHERE order_id = ? ORDER BY id DESC LIMIT 1",
            (button_id,),
        )
        check(
            proof_row is not None
            and str(proof_row["proof_type"]) == "none"
            and int(proof_row["amount"]) == int(button_order["pay_amount"]),
            "paydone mencatat bukti tanpa foto dengan nominal berkode",
        )
        check(
            any(
                "Menandai Sudah Bayar" in str(item.get("text") or "")
                for item in bot.sent
            ),
            "paydone memberi tahu admin untuk memeriksa pembayaran",
        )

        again_update, again_query = _click(f"paydone:{button_id}")
        await user_handlers.cb_order(again_update, click_context)
        proof_count = int(
            await db.scalar(
                "SELECT COUNT(*) FROM payments WHERE order_id = ?",
                (button_id,),
                default=0,
            )
        )
        check(
            proof_count == 1
            and bool(again_query.answers)
            and "sudah ditandai" in again_query.answers[0][0],
            "paydone kedua tidak membuat bukti baru",
        )

        cancel_target = await order_service.create_order(
            db, user, service, 1000, "https://x.com/batal", settings
        )
        cancel_id = int(cancel_target["id"])
        cancel_update, _cancel_query = _click(f"paycancel:{cancel_id}")
        await user_handlers.cb_order(cancel_update, click_context)
        canceled_row = await db.fetchone(
            "SELECT * FROM orders WHERE id = ?", (cancel_id,)
        )
        check(
            canceled_row is not None
            and canceled_row["payment_status"] == "canceled"
            and canceled_row["order_status"] == "canceled",
            "paycancel membatalkan invoice yang belum dibayar",
        )

        repeat_update, repeat_query = _click(f"paycancel:{cancel_id}")
        await user_handlers.cb_order(repeat_update, click_context)
        check(
            bool(repeat_query.answers)
            and repeat_query.answers[0][1]
            and "tidak bisa dibatalkan" in repeat_query.answers[0][0],
            "paycancel kedua ditolak dengan peringatan",
        )
        notify_service.ADMIN_IDS = notify_backup

        # ---------------- pra-verifikasi bukti: selisih nominal & bukti bekas
        print("\n[22] Pra-verifikasi bukti: selisih nominal & bukti bekas")

        precheck_order = await order_service.create_order(
            db, user, service, 1000, "https://x.com/precheck", settings
        )
        precheck_id = int(precheck_order["id"])
        pay_target = int(precheck_order["pay_amount"])
        proof_ok, _, _ = await order_service.attach_proof(
            db, precheck_id, None, "file-bukti-bekas", 555001, 1001
        )
        check(proof_ok, "bukti pembayaran tersimpan untuk pemeriksaan pra-verifikasi")

        checks = await order_service.precheck_proofs(db, [precheck_id])
        info = checks.get(precheck_id) or {}
        check(
            info.get("expected") == pay_target
            and info.get("state") == "match"
            and info.get("recorded") is False
            and info.get("has_proof") is True,
            "pra-verifikasi memakai tagihan berkode & menandai nominal belum dicatat",
        )
        check(
            "nominal" in order_service.precheck_badge(info).lower()
            and any(
                "belum dicatat" in line
                for line in order_service.precheck_lines(info)
            ),
            "badge & rincian mengingatkan nominal mutasi belum dicatat",
        )

        ok_under, _ = await order_service.set_received_amount(
            db, precheck_id, pay_target - 147, 999
        )
        info_under = (
            await order_service.precheck_proofs(db, [precheck_id])
        )[precheck_id]
        check(
            ok_under
            and info_under["state"] == "under"
            and info_under["diff"] == -147
            and info_under["recorded"] is True,
            "nominal diterima kurang terdeteksi sebagai selisih -147",
        )
        row_under = await db.fetchone(
            "SELECT amount, amount_source FROM payments WHERE order_id = ? "
            "ORDER BY id DESC LIMIT 1",
            (precheck_id,),
        )
        audit_amount = await db.fetchone(
            "SELECT detail FROM audit_log WHERE action = 'proof_amount_recorded' "
            "ORDER BY id DESC LIMIT 1"
        )
        check(
            row_under is not None
            and int(row_under["amount"]) == pay_target - 147
            and str(row_under["amount_source"]) == "received"
            and audit_amount is not None
            and str(pay_target - 147) in str(audit_amount["detail"]),
            "nominal diterima tersimpan di baris bukti & tercatat di audit log",
        )
        check(
            "kurang" in " ".join(order_service.precheck_lines(info_under))
            and "kurang" in order_service.precheck_badge(info_under),
            "rincian & badge menampilkan kekurangan nominal",
        )

        await order_service.set_received_amount(db, precheck_id, pay_target + 500, 999)
        info_over = (
            await order_service.precheck_proofs(db, [precheck_id])
        )[precheck_id]
        check(
            info_over["state"] == "over"
            and info_over["diff"] == 500
            and "lebih" in order_service.precheck_badge(info_over),
            "nominal diterima lebih terdeteksi sebagai selisih positif",
        )
        ok_zero, _ = await order_service.set_received_amount(db, precheck_id, 0, 999)
        check(not ok_zero, "nominal nol ditolak saat mencatat nominal diterima")

        reuse_order = await order_service.create_order(
            db, user, service, 1000, "https://x.com/precheck-2", settings
        )
        reuse_id = int(reuse_order["id"])
        await order_service.attach_proof(
            db, reuse_id, None, "file-bukti-bekas", 555001, 1002
        )
        friends = await order_service.precheck_proofs(db, [precheck_id, reuse_id])
        reuse_info = friends.get(reuse_id) or {}
        own_info = (
            await order_service.precheck_proofs(db, [precheck_id])
        )[precheck_id]
        check(
            any(
                item["invoice"] == precheck_order["invoice"]
                and item["kind"] == "smm"
                for item in reuse_info.get("duplicates", [])
            ),
            "bukti yang sudah dipakai pesanan SMM lain terdeteksi",
        )
        check(
            any(
                item["invoice"] == reuse_order["invoice"]
                for item in own_info.get("duplicates", [])
            )
            and all(
                item["invoice"] != precheck_order["invoice"]
                for item in own_info.get("duplicates", [])
            ),
            "pesanan tidak menganggap buktinya sendiri sebagai duplikat",
        )
        check(
            "bukti dipakai" in order_service.precheck_badge(reuse_info)
            and any(
                "sudah dipakai" in line
                for line in order_service.precheck_lines(reuse_info)
            ),
            "badge & rincian memperingatkan bukti bekas pesanan lain",
        )

        nokos_seed = await db.fetchone(
            "SELECT id FROM nokos_orders WHERE invoice = 'NKS-PRECHECK-1'"
        )
        if nokos_seed is None:
            await db.execute(
                "INSERT INTO nokos_orders("
                "invoice, user_id, user_telegram_id, country, country_text, "
                "operator, product, product_text, provider_price, provider_cost, "
                "total_price, payment_status, order_status, created_at, updated_at"
                ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "NKS-PRECHECK-1",
                    int(user["id"]),
                    int(user["telegram_id"]),
                    "id",
                    "Indonesia",
                    "any",
                    "wa",
                    "WhatsApp",
                    "1000",
                    900,
                    2000,
                    "awaiting_verification",
                    "waiting_verification",
                    utc_iso(),
                    utc_iso(),
                ),
            )
            nokos_id = int(
                await db.scalar(
                    "SELECT id FROM nokos_orders WHERE invoice = 'NKS-PRECHECK-1'",
                    default=0,
                )
            )
            await db.execute(
                "INSERT INTO nokos_payments("
                "order_id, amount, proof_file_id, status, submitted_at"
                ") VALUES(?, ?, ?, 'waiting', ?)",
                (nokos_id, 2000, "file-bukti-bekas", utc_iso()),
            )
        nokos_dupes = (
            await order_service.precheck_proofs(db, [precheck_id])
        )[precheck_id]["duplicates"]
        check(
            any(item["kind"] == "nokos" for item in nokos_dupes),
            "bukti yang sama di pesanan nokos juga terdeteksi",
        )
        check(
            (await order_service.precheck_proofs(db, [999999999])).get(999999999)
            is None,
            "pra-verifikasi mengabaikan pesanan yang tidak ada",
        )

        no_photo_order = await order_service.create_order(
            db, user, service, 1000, "https://x.com/precheck-3", settings
        )
        no_photo_id = int(no_photo_order["id"])
        await order_service.attach_proof(
            db, no_photo_id, None, None, 555001, 1003, proof_type="none"
        )
        no_photo_info = (
            await order_service.precheck_proofs(db, [no_photo_id])
        )[no_photo_id]
        check(
            no_photo_info["has_proof"] is False
            and "tanpa foto" in order_service.precheck_badge(no_photo_info)
            and any(
                "foto bukti" in line
                for line in order_service.precheck_lines(no_photo_info)
            ),
            "bukti tanpa foto ditandai di antrean pra-verifikasi",
        )

        paid_target = await order_service.create_order(
            db, user, service, 1000, "https://x.com/precheck-4", settings
        )
        paid_id = int(paid_target["id"])
        await db.execute(
            "UPDATE orders SET payment_status = 'paid' WHERE id = ?", (paid_id,)
        )
        ok_paid, _ = await order_service.set_received_amount(db, paid_id, 5000, 999)
        check(
            not ok_paid,
            "nominal diterima tidak bisa dicatat setelah pembayaran lunas",
        )

        review_kb = admin_kb.payment_review(precheck_id)
        callbacks = [
            str(button.callback_data)
            for row in review_kb.inline_keyboard
            for button in row
        ]
        check(
            f"adm:pay:amt:{precheck_id}" in callbacks,
            "tombol Catat Nominal Diterima tersedia di detail pesanan",
        )

        panel_path = Path(admin_panel.__file__)
        show_src = _handler_source(panel_path, "_show_order")
        pending_src = _handler_source(panel_path, "_pending_payments")
        route_src = _handler_source(panel_path, "_route")
        check(
            "precheck_proofs" in show_src
            and "precheck_lines" in show_src
            and "precheck_badge" in pending_src
            and '"amt"' in route_src,
            "layar antrean & detail admin memakai pemeriksaan pra-verifikasi",
        )

        await db.close()

    print("\n" + "=" * 60)
    if FAILED:
        print(f"HASIL: {PASSED} lulus, {len(FAILED)} GAGAL")
        for item in FAILED:
            print(f"  - {item}")
        raise SystemExit(1)
    print(f"HASIL: SEMUA {PASSED} PEMERIKSAAN LULUS")


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001 - pastikan proses tidak menggantung
        import traceback

        traceback.print_exc()
        os._exit(1)
