"""Small async wrapper around the operating system credential vault."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import keyring

SERVICE = "com.jarvis.assistant.integrations"


async def store_json(account: str, value: dict[str, Any]) -> None:
    payload = json.dumps(value, separators=(",", ":"))
    await asyncio.to_thread(keyring.set_password, SERVICE, account, payload)


async def load_json(account: str) -> dict[str, Any] | None:
    payload = await asyncio.to_thread(keyring.get_password, SERVICE, account)
    if not payload:
        return None
    try:
        value = json.loads(payload)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


async def delete(account: str) -> None:
    try:
        await asyncio.to_thread(keyring.delete_password, SERVICE, account)
    except keyring.errors.PasswordDeleteError:
        pass
