"""Persistent self-development task records."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Awaitable

from jarvis_core.paths import jarvis_home

NotifyFn = Callable[[dict[str, Any]], Awaitable[None]]
_notify: NotifyFn | None = None


def set_notifier(fn: NotifyFn | None) -> None:
    global _notify
    _notify = fn


async def emit(event: dict[str, Any]) -> None:
    if _notify is not None:
        await _notify(event)


def _path() -> Path:
    directory = jarvis_home() / "memory"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "dev_tasks.json"


def _load() -> list[dict[str, Any]]:
    path = _path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def _save(tasks: list[dict[str, Any]]) -> None:
    _path().write_text(json.dumps(tasks, indent=2), encoding="utf-8")


def create(goal: str, **extra: Any) -> dict[str, Any]:
    task = {
        "id": str(uuid.uuid4()),
        "goal": goal.strip(),
        "status": "queued",
        "phase": "queued",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "log": [],
        "tests_passed": None,
        "restarted": False,
        "cursor_output": "",
        "error": None,
        **extra,
    }
    tasks = _load()
    tasks.append(task)
    _save(tasks)
    return task


def update(task_id: str, **fields: Any) -> dict[str, Any] | None:
    tasks = _load()
    for task in tasks:
        if task.get("id") != task_id:
            continue
        task.update(fields)
        task["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _save(tasks)
        return task
    return None


def append_log(task_id: str, line: str) -> None:
    tasks = _load()
    for task in tasks:
        if task.get("id") != task_id:
            continue
        log = task.setdefault("log", [])
        if isinstance(log, list):
            log.append(line)
            if len(log) > 40:
                del log[:-40]
        task["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _save(tasks)
        return


def get(task_id: str) -> dict[str, Any] | None:
    for task in _load():
        if task.get("id") == task_id:
            return task
    return None


def latest() -> dict[str, Any] | None:
    tasks = _load()
    return tasks[-1] if tasks else None


def public(task: dict[str, Any] | None) -> dict[str, Any] | None:
    if not task:
        return None
    return {
        "id": task.get("id"),
        "goal": task.get("goal"),
        "status": task.get("status"),
        "phase": task.get("phase"),
        "updated_at": task.get("updated_at"),
        "tests_passed": task.get("tests_passed"),
        "restarted": task.get("restarted"),
        "error": task.get("error"),
        "kind": task.get("kind"),
        "workspace": task.get("workspace"),
        "log_tail": (task.get("log") or [])[-5:],
    }
