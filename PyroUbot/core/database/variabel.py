import json
from typing import List, Optional, Union

from PyroUbot.core.database import execute, fetchall, fetchone


_JSON_PREFIX = "\x01json:"


def _encode(value) -> str:
    if isinstance(value, str):
        return value
    return _JSON_PREFIX + json.dumps(value)


def _decode(raw):
    if raw is None:
        return None
    text = str(raw)
    if text.startswith(_JSON_PREFIX):
        try:
            return json.loads(text[len(_JSON_PREFIX):])
        except ValueError:
            return text[len(_JSON_PREFIX):]
    return text


async def set_vars(user_id: int, vars_name: str, value: Union[int, str], query: str = "vars"):
    await execute(
        "INSERT INTO vars(user_id, query, name, value) VALUES(?, ?, ?, ?) "
        "ON CONFLICT(user_id, query, name) DO UPDATE SET value = excluded.value",
        (int(user_id), str(query), str(vars_name), _encode(value)),
    )


async def get_vars(user_id: int, vars_name: str, query: str = "vars"):
    row = await fetchone(
        "SELECT value FROM vars WHERE user_id = ? AND query = ? AND name = ?",
        (int(user_id), str(query), str(vars_name)),
    )
    if row is None:
        return None
    return _decode(row["value"])


async def remove_vars(user_id: int, vars_name: str, query: str = "vars"):
    await execute(
        "DELETE FROM vars WHERE user_id = ? AND query = ? AND name = ?",
        (int(user_id), str(query), str(vars_name)),
    )


async def all_vars(user_id: int, query: str = "vars") -> Optional[dict]:
    rows = await fetchall(
        "SELECT name, value FROM vars WHERE user_id = ? AND query = ?",
        (int(user_id), str(query)),
    )
    if not rows:
        return None
    return {str(row["name"]): _decode(row["value"]) for row in rows}


async def remove_all_vars(user_id: int):
    await execute("DELETE FROM vars WHERE user_id = ?", (int(user_id),))


async def get_list_from_vars(user_id: int, vars_name: str, query: str = "vars") -> List[int]:
    vars_data = await get_vars(user_id, vars_name, query)
    return [int(x) for x in str(vars_data).split()] if vars_data else []


async def add_to_vars(user_id: int, vars_name: str, value: int, query: str = "vars"):
    vars_list = await get_list_from_vars(user_id, vars_name, query)
    vars_list.append(value)
    await set_vars(user_id, vars_name, " ".join(map(str, vars_list)), query)


async def remove_from_vars(user_id: int, vars_name: str, value: int, query: str = "vars"):
    vars_list = await get_list_from_vars(user_id, vars_name, query)
    if value in vars_list:
        vars_list.remove(value)
        await set_vars(user_id, vars_name, " ".join(map(str, vars_list)), query)


async def get_pm_id(user_id: int) -> List[int]:
    pm_id = await get_vars(user_id, "PM_PERMIT")
    return [int(x) for x in str(pm_id).split()] if pm_id else []


async def add_pm_id(me_id: int, user_id: int):
    pm_id = await get_vars(me_id, "PM_PERMIT")
    if pm_id:
        user_id = f"{pm_id} {user_id}"
    await set_vars(me_id, "PM_PERMIT", user_id)


async def remove_pm_id(me_id: int, user_id: int):
    pm_id = await get_vars(me_id, "PM_PERMIT")
    if pm_id:
        list_id = [int(x) for x in str(pm_id).split() if x != str(user_id)]
        await set_vars(me_id, "PM_PERMIT", " ".join(map(str, list_id)))


async def set_status(user_id, status):
    await set_vars(user_id, "WORD_DETECTION_STATUS", status)


async def get_status(user_id):
    status = await get_vars(user_id, "WORD_DETECTION_STATUS")
    return status if status is not None else False
