"""Persistent local task queue and allow-listed agent registry."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from jarvis_core.paths import jarvis_home
from jarvis_orchestrator.capabilities.catalog import execute
from jarvis_orchestrator.tools.registry import ToolRegistry

from .oauth_stub import recent_gmail, upcoming_events

agent_router = APIRouter(tags=["agents"])


def _db_path() -> Path:
    return jarvis_home() / "tasks.db"


DB_PATH = _db_path()

AgentHandler = Callable[[dict[str, Any]], Awaitable[Any]]
_worker: asyncio.Task | None = None
_wake_worker = asyncio.Event()
_tools = ToolRegistry()


class AgentRunRequest(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict)
    background: bool = True


async def _weather(payload: dict[str, Any]) -> Any:
    return await _tools.execute("get_weather", city=payload.get("city"))


async def _email(payload: dict[str, Any]) -> Any:
    return await recent_gmail(limit=int(payload.get("limit", 10)))


async def _calendar(payload: dict[str, Any]) -> Any:
    return await upcoming_events(limit=int(payload.get("limit", 10)))


async def _github(payload: dict[str, Any]) -> Any:
    tool = str(payload.get("tool") or "list_pull_requests")
    args = {key: value for key, value in payload.items() if key != "tool"}
    return await execute("github", tool, **args)


async def _spotify(payload: dict[str, Any]) -> Any:
    tool = str(payload.get("tool") or "spotify_now_playing")
    args = {key: value for key, value in payload.items() if key != "tool"}
    return await execute("spotify", tool, **args)


async def _linkedin(payload: dict[str, Any]) -> Any:
    tool = str(payload.get("tool") or "open_linkedin")
    args = {key: value for key, value in payload.items() if key != "tool"}
    return await execute("linkedin", tool, **args)


AGENTS: dict[str, dict[str, Any]] = {
    "weather": {
        "name": "Weather Agent",
        "description": "Fetch current weather for a city.",
        "handler": _weather,
        "requires": None,
    },
    "email": {
        "name": "Email Agent",
        "description": "Read recent Gmail message metadata.",
        "handler": _email,
        "requires": "gmail",
    },
    "calendar": {
        "name": "Calendar Agent",
        "description": "Read upcoming Google Calendar events.",
        "handler": _calendar,
        "requires": "calendar",
    },
    "github": {
        "name": "GitHub Agent",
        "description": "List pull requests and notifications.",
        "handler": _github,
        "requires": "github",
    },
    "spotify": {
        "name": "Spotify Agent",
        "description": "Control local Spotify playback.",
        "handler": _spotify,
        "requires": "spotify",
    },
    "linkedin": {
        "name": "LinkedIn Agent",
        "description": "Open or read LinkedIn in the signed-in browser.",
        "handler": _linkedin,
        "requires": "linkedin",
    },
}


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            agent_id TEXT NOT NULL,
            status TEXT NOT NULL,
            input_json TEXT NOT NULL,
            result_json TEXT,
            error TEXT,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )
        """
    )
    connection.commit()
    return connection


def _row(task_id: str) -> dict[str, Any] | None:
    with _connect() as connection:
        value = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return dict(value) if value else None


def _next_task() -> dict[str, Any] | None:
    with _connect() as connection:
        value = connection.execute(
            "SELECT * FROM tasks WHERE status = 'queued' ORDER BY created_at LIMIT 1"
        ).fetchone()
        if value:
            connection.execute(
                "UPDATE tasks SET status = 'running', updated_at = ? WHERE id = ?",
                (time.time(), value["id"]),
            )
            connection.commit()
    return dict(value) if value else None


def _finish(task_id: str, status: str, result: Any = None, error: str | None = None) -> None:
    with _connect() as connection:
        connection.execute(
            """
            UPDATE tasks
            SET status = ?, result_json = ?, error = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                status,
                json.dumps(result, default=str) if result is not None else None,
                error,
                time.time(),
                task_id,
            ),
        )
        connection.commit()


def _public(task: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": task["id"],
        "agent_id": task["agent_id"],
        "status": task["status"],
        "input": json.loads(task["input_json"]),
        "result": json.loads(task["result_json"]) if task.get("result_json") else None,
        "error": task.get("error"),
        "created_at": task["created_at"],
        "updated_at": task["updated_at"],
    }


async def _execute(agent_id: str, payload: dict[str, Any]) -> Any:
    definition = AGENTS.get(agent_id)
    if not definition:
        raise ValueError(f"Unknown agent: {agent_id}")
    handler: AgentHandler = definition["handler"]
    return await handler(payload)


async def _worker_loop() -> None:
    while True:
        task = await asyncio.to_thread(_next_task)
        if task is None:
            _wake_worker.clear()
            try:
                await asyncio.wait_for(_wake_worker.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                pass
            continue
        try:
            result = await _execute(task["agent_id"], json.loads(task["input_json"]))
            await asyncio.to_thread(_finish, task["id"], "completed", result)
        except asyncio.CancelledError:
            await asyncio.to_thread(_finish, task["id"], "queued")
            raise
        except Exception as exc:
            await asyncio.to_thread(_finish, task["id"], "failed", None, str(exc))


async def start_agent_worker() -> None:
    global _worker
    if _worker is None or _worker.done():
        _worker = asyncio.create_task(_worker_loop(), name="jarvis-agent-worker")


async def stop_agent_worker() -> None:
    global _worker
    task, _worker = _worker, None
    if task:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@agent_router.get("/")
async def list_agents():
    return {
        "agents": [
            {
                "id": agent_id,
                "name": definition["name"],
                "description": definition["description"],
                "status": "active",
                "requires": definition["requires"],
            }
            for agent_id, definition in AGENTS.items()
        ]
    }


@agent_router.post("/{agent_id}/run")
async def run_agent(agent_id: str, body: AgentRunRequest):
    if agent_id not in AGENTS:
        raise HTTPException(status_code=404, detail=f"Unknown agent: {agent_id}")
    if not body.background:
        return {"status": "completed", "result": await _execute(agent_id, body.input)}

    await start_agent_worker()
    task_id = str(uuid.uuid4())
    now = time.time()
    with _connect() as connection:
        connection.execute(
            """
            INSERT INTO tasks
            (id, agent_id, status, input_json, created_at, updated_at)
            VALUES (?, ?, 'queued', ?, ?, ?)
            """,
            (task_id, agent_id, json.dumps(body.input), now, now),
        )
        connection.commit()
    _wake_worker.set()
    return {"status": "queued", "task_id": task_id}


def list_tasks_snapshot(limit: int = 6) -> list[dict[str, Any]]:
    """Synchronous list used by the WebSocket broadcaster (no HTTP overhead)."""
    with _connect() as connection:
        rows = connection.execute(
            "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?",
            (min(200, max(1, limit)),),
        ).fetchall()
    return [_public(dict(row)) for row in rows]


@agent_router.get("/tasks")
async def list_tasks(limit: int = 50):
    return {"tasks": list_tasks_snapshot(limit=limit)}


@agent_router.get("/tasks/{task_id}")
async def get_task(task_id: str):
    task = await asyncio.to_thread(_row, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return _public(task)


@agent_router.delete("/tasks/{task_id}")
async def cancel_task(task_id: str):
    task = await asyncio.to_thread(_row, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if task["status"] != "queued":
        raise HTTPException(status_code=409, detail="Only queued tasks can be cancelled")
    await asyncio.to_thread(_finish, task_id, "cancelled")
    return {"cancelled": True}
