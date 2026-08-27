"""Build user applications in the JARVIS workshop folder via Cursor Agent."""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Any

from jarvis_core.config import load_config, save_config
from jarvis_orchestrator.memory.store import MemoryStore
from jarvis_orchestrator.self_dev import repo as repo_paths
from jarvis_orchestrator.self_dev import runner
from jarvis_orchestrator.self_dev import tasks

logger = logging.getLogger(__name__)

_AGENT_TIMEOUT = 60 * 45


def _slug(text: str) -> str:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return "-".join(words[:6]) or "project"


def busy() -> bool:
    active = runner._active
    return active is not None and not active.done()


async def start_build(
    goal: str,
    *,
    name: str = "",
    memory: MemoryStore | None = None,
) -> dict[str, Any]:
    cleaned = (goal or "").strip()
    if not cleaned:
        return {"error": "What should I build, sir?"}
    if busy():
        current = tasks.latest()
        return {
            "error": "I am already working on a development task.",
            "task": tasks.public(current),
        }

    workshop = repo_paths.workshop_root()
    folder_name = _slug(name or cleaned)
    project = workshop / folder_name
    project.mkdir(parents=True, exist_ok=True)
    readme = project / "README.md"
    if not readme.exists():
        readme.write_text(
            f"# {folder_name}\n\nGoal: {cleaned}\n\nBuilt by JARVIS in the workshop.\n",
            encoding="utf-8",
        )

    store = memory or MemoryStore()
    task = tasks.create(cleaned, kind="workshop", workspace=str(project))
    store.remember(f"Workshop build started: {cleaned} at {project}", source="workshop")
    summary = (
        f"I'll build that in the workshop, sir. Working folder: {project}. "
        f"Task {task['id'][:8]}."
    )
    await tasks.emit({"type": "self_dev_progress", "task": tasks.public(task)})
    runner._active = asyncio.create_task(
        _run_build(task["id"], project, store),
        name="jarvis-workshop-build",
    )
    return {
        "ok": True,
        "task_id": task["id"],
        "workspace": str(project),
        "summary": summary,
    }


async def _run_build(task_id: str, project: Path, store: MemoryStore) -> None:
    try:
        await runner._phase(task_id, "researching", f"Preparing workshop project at {project}")
        if not repo_paths.cursor_bin():
            await runner._fail(task_id, store, "Cursor CLI is not installed.")
            return
        if not await runner.cursor_ready():
            await runner._phase(task_id, "needs_cursor_login", "Opening Cursor — please sign in")
            await runner._open_cursor(project)
            await runner._fail(
                task_id,
                store,
                "Cursor Agent is not signed in. Complete login in Cursor, then ask me to continue.",
            )
            return

        prompt = _build_prompt(project, tasks.get(task_id) or {})
        await runner._phase(task_id, "coding", "Cursor Agent is building the application")
        code, output, err = await runner._run(
            [
                repo_paths.cursor_bin(),
                "agent",
                "-p",
                "--trust",
                "--force",
                "--workspace",
                str(project),
                prompt,
            ],
            timeout=_AGENT_TIMEOUT,
            cwd=project,
        )
        tasks.update(task_id, cursor_output=(output or err or "")[:8000])
        if code != 0:
            await runner._fail(task_id, store, f"Cursor Agent exited with code {code}.")
            return

        await runner._open_cursor(project)
        tasks.update(task_id, status="completed", phase="completed", error=None)
        spoken = f"The application is ready in {project}."
        store.remember(spoken, source="workshop")
        await tasks.emit({"type": "self_dev_progress", "task": tasks.public(tasks.get(task_id))})
    except Exception as exc:
        logger.exception("workshop build failed")
        await runner._fail(task_id, store, str(exc))


def _build_prompt(project: Path, task: dict[str, Any]) -> str:
    goal = task.get("goal") or "Build a small local application"
    return (
        f"You are building an application for the user in this folder only: {project}\n"
        f"Goal: {goal}\n\n"
        "Create a complete, runnable project. Prefer a simple local stack "
        "(HTML/CSS/JS, Python, or Node). Do not modify files outside this folder.\n"
        "Add a short README with how to run it. Do not commit unless asked.\n"
        "Keep the scope small enough to finish in one pass."
    )


def set_workshop(path: str) -> dict[str, Any]:
    cleaned = (path or "").strip()
    if not cleaned:
        return {"error": "I need a folder path for the workshop."}
    resolved = Path(cleaned).expanduser().resolve()
    resolved.mkdir(parents=True, exist_ok=True)
    config = load_config()
    config.workshop_path = str(resolved)
    save_config(config)
    return {
        "ok": True,
        "workspace": str(resolved),
        "summary": f"Workshop is now {resolved}.",
    }


def workshop_status() -> dict[str, Any]:
    root = repo_paths.workshop_root()
    projects = sorted(
        [item.name for item in root.iterdir() if item.is_dir() and not item.name.startswith(".")]
    )[:20]
    latest = tasks.public(tasks.latest())
    preview = ", ".join(projects[:6]) if projects else "empty"
    return {
        "workspace": str(root),
        "projects": projects,
        "task": latest,
        "summary": f"Workshop is {root}. Projects: {preview}.",
    }
