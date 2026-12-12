"""Sinkronisasi katalog & query layanan untuk tampilan bot."""

from __future__ import annotations

import logging
from typing import Any, Mapping, Sequence

from database import Database
from services.smm_api import ProviderError, get_adapter
from utils.helpers import utc_iso

logger = logging.getLogger(__name__)

SERVICE_SELECT = """
SELECT s.*,
       c.name                 AS category_name,
       c.markup_percent       AS category_markup_percent,
       c.markup_fixed         AS category_markup_fixed,
       p.name                 AS provider_name,
       p.adapter              AS provider_adapter
FROM services s
JOIN categories c ON c.id = s.category_id
JOIN providers  p ON p.id = s.provider_id
"""


async def sync_provider_services(db: Database, provider_id: int) -> "dict[str, Any]":
    """Ambil layanan dari provider lalu simpan ke database (upsert).

    - Kategori baru dibuat otomatis.
    - Harga provider, min/max, deskripsi diperbarui.
    - Markup & status aktif yang diatur admin TIDAK diubah.
    - Layanan yang tidak lagi dikembalikan provider dinonaktifkan.
    """

    provider = await db.fetchone("SELECT * FROM providers WHERE id = ?", (provider_id,))
    if not provider:
        raise ProviderError("API SMM tidak ditemukan.")

    adapter = get_adapter(provider)
    raw_services = await adapter.fetch_services()
    if not raw_services:
        raise ProviderError("API SMM tidak mengembalikan layanan.")

    stamp = utc_iso()
    created = 0
    updated = 0
    deactivated = 0
    categories_touched: "set[str]" = set()
    keep_ids = {str(item["provider_service_id"]) for item in raw_services}

    async with db.transaction() as conn:
        for item in raw_services:
            name = item["category"]
            if name not in categories_touched:
                await conn.execute(
                    "INSERT INTO categories(provider_id, name, created_at) "
                    "VALUES(?, ?, ?) ON CONFLICT(provider_id, name) DO NOTHING",
                    (provider_id, name, stamp),
                )
                categories_touched.add(name)

            cursor = await conn.execute(
                "SELECT id FROM categories WHERE provider_id = ? AND name = ?",
                (provider_id, name),
            )
            category_row = await cursor.fetchone()
            await cursor.close()
            if category_row is None:  # pragma: no cover - proteksi tambahan
                continue
            category_id = int(category_row["id"])

            cursor = await conn.execute(
                "SELECT id FROM services WHERE provider_id = ? AND provider_service_id = ?",
                (provider_id, item["provider_service_id"]),
            )
            exists = await cursor.fetchone()
            await cursor.close()

            await conn.execute(
                """
                INSERT INTO services(
                    provider_id, category_id, provider_service_id, name, type,
                    description, provider_rate, min_order, max_order, avg_time,
                    updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(provider_id, provider_service_id) DO UPDATE SET
                    category_id   = excluded.category_id,
                    name          = excluded.name,
                    type          = excluded.type,
                    description   = excluded.description,
                    provider_rate = excluded.provider_rate,
                    min_order     = excluded.min_order,
                    max_order     = excluded.max_order,
                    avg_time      = excluded.avg_time,
                    updated_at    = excluded.updated_at
                """,
                (
                    provider_id,
                    category_id,
                    item["provider_service_id"],
                    item["name"],
                    item["type"],
                    item["description"],
                    item["provider_rate"],
                    item["min_order"],
                    item["max_order"],
                    item["avg_time"],
                    stamp,
                ),
            )
            if exists:
                updated += 1
            else:
                created += 1

        # Layanan yang hilang dari respons provider = tidak dijual lagi.
        # Dibandingkan berdasarkan ID, bukan timestamp, agar dua sinkronisasi
        # yang terjadi pada detik yang sama tetap akurat.
        cursor = await conn.execute(
            "SELECT id, provider_service_id, is_active FROM services WHERE provider_id = ?",
            (provider_id,),
        )
        existing_rows = await cursor.fetchall()
        await cursor.close()
        for row in existing_rows:
            if (
                str(row["provider_service_id"]) not in keep_ids
                and int(row["is_active"]) == 1
            ):
                await conn.execute(
                    "UPDATE services SET is_active = 0 WHERE id = ?", (int(row["id"]),)
                )
                deactivated += 1
        await conn.execute(
            "UPDATE providers SET last_checked = ? WHERE id = ?", (stamp, provider_id)
        )

    logger.info(
        "Sync provider %s: %s kategori, %s layanan baru, %s diperbarui, %s nonaktif.",
        provider_id,
        len(categories_touched),
        created,
        updated,
        deactivated,
    )
    return {
        "categories": len(categories_touched),
        "created": created,
        "updated": updated,
        "deactivated": deactivated,
        "total": len(raw_services),
    }


async def list_categories(db: Database) -> "list[dict[str, Any]]":
    """Kategori yang masih punya layanan aktif & provider aktif."""

    return await db.fetchall(
        """
        SELECT c.id, c.name, COUNT(s.id) AS total
        FROM categories c
        JOIN services  s ON s.category_id = c.id AND s.is_active = 1
        JOIN providers p ON p.id = c.provider_id AND p.is_active = 1
        WHERE c.is_active = 1
        GROUP BY c.id
        ORDER BY c.sort_order ASC, c.name COLLATE NOCASE ASC
        """
    )


async def services_in_category(db: Database, category_id: int) -> "list[dict[str, Any]]":
    return await db.fetchall(
        SERVICE_SELECT
        + """
        WHERE s.category_id = ? AND s.is_active = 1
          AND c.is_active = 1 AND p.is_active = 1
        ORDER BY s.name COLLATE NOCASE ASC
        """,
        (category_id,),
    )


# Platform yang diprioritaskan di daftar layanan (urutan sesuai dict).
PLATFORMS: "dict[str, dict[str, str]]" = {
    "ig": {"label": "Instagram", "emoji": "📸", "keyword": "instagram"},
    "yt": {"label": "YouTube", "emoji": "▶️", "keyword": "youtube"},
    "tt": {"label": "TikTok", "emoji": "🎵", "keyword": "tiktok"},
    "fb": {"label": "Facebook", "emoji": "👍", "keyword": "facebook"},
    "web": {"label": "Website Traffic", "emoji": "🌐", "keyword": "traffic"},
    "tg": {"label": "Telegram", "emoji": "✈️", "keyword": "telegram"},
    "sp": {"label": "Spotify", "emoji": "🎧", "keyword": "spotify"},
    "tw": {"label": "Twitter / X", "emoji": "🐦", "keyword": "twitter"},
    "shp": {"label": "Shopee", "emoji": "🛍️", "keyword": "shopee"},
    "kick": {"label": "Kick", "emoji": "🎮", "keyword": "kick"},
    "twitch": {"label": "Twitch", "emoji": "📺", "keyword": "twitch"},
    "wa": {"label": "WhatsApp", "emoji": "💬", "keyword": "whatsapp"},
    "th": {"label": "Threads", "emoji": "🧵", "keyword": "threads"},
    "li": {"label": "LinkedIn", "emoji": "💼", "keyword": "linkedin"},
    "sc": {"label": "SoundCloud", "emoji": "🔊", "keyword": "soundcloud"},
    "snack": {"label": "Snack Video", "emoji": "🍿", "keyword": "snack"},
    "reddit": {"label": "Reddit", "emoji": "👽", "keyword": "reddit"},
    "pin": {"label": "Pinterest", "emoji": "📌", "keyword": "pinterest"},
    "snap": {"label": "Snapchat", "emoji": "👻", "keyword": "snapchat"},
    "likee": {"label": "Likee", "emoji": "❤️", "keyword": "likee"},
    "google": {"label": "Google", "emoji": "🔎", "keyword": "google"},
    "dc": {"label": "Discord", "emoji": "🗨️", "keyword": "discord"},
    "capcut": {"label": "CapCut", "emoji": "✂️", "keyword": "capcut"},
}
INSTAGRAM_KEYWORD = PLATFORMS["ig"]["keyword"]

# Keyword platform; yang lebih panjang diperiksa lebih dulu.
_PLATFORM_KEYWORDS = sorted(
    ((meta["keyword"], slug) for slug, meta in PLATFORMS.items()),
    key=lambda pair: len(pair[0]),
    reverse=True,
)


def platform_of(*texts: Any) -> "str | None":
    """Slug platform yang disebut pada teks pertama yang memuatnya."""

    for text in texts:
        low = str(text or "").lower()
        for keyword, slug in _PLATFORM_KEYWORDS:
            if keyword in low:
                return slug
    return None


def service_platform(
    service: Mapping[str, Any], category_name: Any = None
) -> "str | None":
    """Platform satu layanan, atau ``None`` bila tidak bisa dipastikan.

    Nama layanan menang atas nama kategori. Jadi layanan TikTok yang ikut di
    kategori "Followers" tidak pernah tampil di menu Instagram.
    """

    return platform_of(service.get("name"), category_name)


def _platform_rows(
    rows: "Sequence[Mapping[str, Any]]", slug: str
) -> "list[dict[str, Any]]":
    key = str(slug).lower()
    return [row for row in rows if service_platform(row, row.get("category_name")) == key]


def _platform_like(slug: str) -> "str | None":
    meta = PLATFORMS.get(str(slug).lower())
    if meta is None:
        return None
    return f"%{meta['keyword']}%"


async def platform_categories(db: Database, slug: str) -> "list[dict[str, Any]]":
    """Sub-kategori yang benar-benar berisi layanan platform ``slug`` saja."""

    like = _platform_like(slug)
    if like is None:
        return []
    key = str(slug).lower()
    rows = await db.fetchall(
        """
        SELECT s.category_id AS id, c.name AS name, s.name AS service_name
        FROM services s
        JOIN categories c ON c.id = s.category_id
        JOIN providers  p ON p.id = s.provider_id
        WHERE s.is_active = 1 AND c.is_active = 1 AND p.is_active = 1
          AND (LOWER(c.name) LIKE ? OR LOWER(s.name) LIKE ?)
        """,
        (like, like),
    )
    totals: "dict[int, dict[str, Any]]" = {}
    for row in rows:
        # Kategori yang namanya milik platform lain (mis. "Facebook - Live
        # Stream") tidak ditampilkan di menu platform ini.
        if platform_of(row["name"]) not in (None, key):
            continue
        if platform_of(row["service_name"], row["name"]) != key:
            continue
        category_id = int(row["id"])
        entry = totals.setdefault(
            category_id, {"id": category_id, "name": row["name"], "total": 0}
        )
        entry["total"] += 1
    return sorted(totals.values(), key=lambda item: str(item["name"]).lower())


async def platform_category_services(
    db: Database, category_id: int, slug: str
) -> "list[dict[str, Any]]":
    """Layanan satu sub-kategori untuk satu platform saja.

    Kategori bisa berisi layanan beberapa platform (mis. "Followers"). Filter
    platform membuat daftar hanya memuat layanan platform yang dipilih.
    """

    like = _platform_like(slug)
    if like is None:
        return []
    rows = await db.fetchall(
        SERVICE_SELECT
        + """
        WHERE s.is_active = 1 AND c.is_active = 1 AND p.is_active = 1
          AND s.category_id = ?
          AND (LOWER(c.name) LIKE ? OR LOWER(s.name) LIKE ?)
        ORDER BY s.name COLLATE NOCASE ASC
        """,
        (int(category_id), like, like),
    )
    return _platform_rows(rows, slug)


async def platform_services(db: Database, slug: str) -> "list[dict[str, Any]]":
    """Seluruh layanan satu platform lintas kategori."""

    like = _platform_like(slug)
    if like is None:
        return []
    rows = await db.fetchall(
        SERVICE_SELECT
        + """
        WHERE s.is_active = 1 AND c.is_active = 1 AND p.is_active = 1
          AND (LOWER(c.name) LIKE ? OR LOWER(s.name) LIKE ?)
        ORDER BY c.name COLLATE NOCASE ASC, s.name COLLATE NOCASE ASC
        """,
        (like, like),
    )
    return _platform_rows(rows, slug)


async def instagram_categories(db: Database) -> "list[dict[str, Any]]":
    """Sub-kategori Instagram (Followes, Likes, Views, …) dari data API."""

    return await platform_categories(db, "ig")


async def instagram_services(db: Database) -> "list[dict[str, Any]]":
    """Seluruh layanan Instagram lintas kategori, diambil dari katalog API."""

    return await platform_services(db, "ig")


async def favorite_services(
    db: Database, telegram_id: int
) -> "list[dict[str, Any]]":
    """Layanan favorit milik satu pengguna, urut dari yang terbaru."""

    ids = await db.favorite_ids(telegram_id)
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    rows = await db.fetchall(
        SERVICE_SELECT
        + f"""
        WHERE s.id IN ({marks}) AND s.is_active = 1
          AND c.is_active = 1 AND p.is_active = 1
        """,
        tuple(ids),
    )
    by_id = {int(row["id"]): row for row in rows}
    return [by_id[sid] for sid in ids if sid in by_id]


async def get_service(db: Database, service_id: int) -> "dict[str, Any] | None":
    return await db.fetchone(
        SERVICE_SELECT
        + """
        WHERE s.id = ? AND s.is_active = 1 AND c.is_active = 1 AND p.is_active = 1
        """,
        (service_id,),
    )


async def search_services(
    db: Database, query: str, limit: int = 40
) -> "list[dict[str, Any]]":
    term = f"%{(query or '').strip()}%"
    return await db.fetchall(
        SERVICE_SELECT
        + """
        WHERE s.is_active = 1 AND c.is_active = 1 AND p.is_active = 1
          AND (s.name LIKE ? OR s.provider_service_id LIKE ? OR c.name LIKE ?)
        ORDER BY s.name COLLATE NOCASE ASC
        LIMIT ?
        """,
        (term, term, term, int(limit)),
    )


async def service_stats(db: Database) -> "dict[str, int]":
    total = await db.scalar("SELECT COUNT(*) FROM services", default=0)
    active = await db.scalar(
        "SELECT COUNT(*) FROM services WHERE is_active = 1", default=0
    )
    categories = await db.scalar("SELECT COUNT(*) FROM categories", default=0)
    return {"total": int(total), "active": int(active), "categories": int(categories)}
