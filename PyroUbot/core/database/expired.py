from datetime import datetime, timezone

from PyroUbot.core.database import execute, fetchone


def _to_storage(value: datetime) -> str:
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.isoformat()


async def get_expired_date(user_id: int):
    row = await fetchone(
        "SELECT expire_date FROM expired WHERE user_id = ?", (int(user_id),)
    )
    if not row or not row["expire_date"]:
        return None
    try:
        return datetime.fromisoformat(str(row["expire_date"]))
    except ValueError:
        return None


async def set_expired_date(user_id: int, expire_date: datetime):
    await execute(
        "INSERT INTO expired(user_id, expire_date) VALUES(?, ?) "
        "ON CONFLICT(user_id) DO UPDATE SET expire_date = excluded.expire_date",
        (int(user_id), _to_storage(expire_date)),
    )


async def rem_expired_date(user_id: int):
    await execute("DELETE FROM expired WHERE user_id = ?", (int(user_id),))
