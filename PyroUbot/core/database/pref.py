import json

from PyroUbot.core.database import execute, fetchone


async def get_pref(user_id: int):
    row = await fetchone("SELECT prefixes FROM prefix WHERE user_id = ?", (int(user_id),))
    if not row or not row["prefixes"]:
        return ["."]
    raw = str(row["prefixes"])
    if raw.startswith("["):
        try:
            value = json.loads(raw)
            if isinstance(value, list) and value:
                return [str(item) for item in value]
        except ValueError:
            pass
    return [raw]


async def set_pref(user_id: int, prefix):
    text = json.dumps(list(prefix)) if isinstance(prefix, (list, tuple)) else str(prefix)
    await execute(
        "INSERT INTO prefix(user_id, prefixes) VALUES(?, ?) "
        "ON CONFLICT(user_id) DO UPDATE SET prefixes = excluded.prefixes",
        (int(user_id), text),
    )


async def rem_pref(user_id: int):
    await execute("DELETE FROM prefix WHERE user_id = ?", (int(user_id),))
