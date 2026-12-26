from PyroUbot.core.database import fetchone


async def get_user_ids(client_id: int):
    row = await fetchone(
        "SELECT user_ids FROM antigcast WHERE client_id = ?", (int(client_id),)
    )
    if not row or not row["user_ids"]:
        return []
    result = []
    for part in str(row["user_ids"]).split():
        try:
            result.append(int(part))
        except ValueError:
            continue
    return result
