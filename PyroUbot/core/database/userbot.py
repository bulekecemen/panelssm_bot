from PyroUbot.core.database import execute, fetchall


async def add_ubot(user_id: int, api_id: int, api_hash: str, session_string: str):
    await execute(
        "INSERT INTO ubot(user_id, api_id, api_hash, session_string) "
        "VALUES(?, ?, ?, ?) "
        "ON CONFLICT(user_id) DO UPDATE SET api_id = excluded.api_id, "
        "api_hash = excluded.api_hash, session_string = excluded.session_string",
        (int(user_id), int(api_id), str(api_hash), str(session_string)),
    )


async def remove_ubot(user_id: int):
    await execute("DELETE FROM ubot WHERE user_id = ?", (int(user_id),))


async def get_userbots():
    rows = await fetchall(
        "SELECT user_id, api_id, api_hash, session_string FROM ubot ORDER BY user_id"
    )
    return [
        dict(
            name=str(row["user_id"]),
            api_id=int(row["api_id"]),
            api_hash=str(row["api_hash"]),
            session_string=str(row["session_string"]),
        )
        for row in rows
    ]
