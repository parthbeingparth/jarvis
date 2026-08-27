"""Background self-development: Cursor agent, tests, logs, restart."""

from __future__ import annotations

import asyncio
import logging
import subprocess
from typing import Any

from jarvis_orchestrator.memory.store import MemoryStore
from jarvis_orchestrator.self_dev import repo as repo_paths
from jarvis_orchestrator.self_dev import tasks

logger = logging.getLogger(__name__)

_AGENT_TIMEOUT = 60 * 45
_TEST_TIMEOUT = 300
_active: asyncio.Task | None = None


def repo_available() -> bool:
    return repo_paths.repo_root() is not None


async def cursor_ready() -> bool:
    cursor = repo_paths.cursor_bin()
    if not cursor:
        return False
    code, out, _ = await _run([cursor, "agent", "status"], timeout=20)
    text = (out or "").lower()
    return code == 0 and "not logged in" not in text


def latest_task() -> dict[str, Any] | None:
    return tasks.public(tasks.latest())


def task_public(task_id: str | None = None) -> dict[str, Any] | None:
    if task_id:
        return tasks.public(tasks.get(task_id))
    return tasks.public(tasks.latest())


async def start_self_dev(goal: str, *, memory: MemoryStore | None = None) -> dict[str, Any]:
    global _active
    cleaned = (goal or "").strip()
    if not cleaned:
        return {"error": "I need a goal before I can begin self-development."}
    root = repo_paths.repo_root()
    if root is None:
        return {"error": "I cannot find the JARVIS source tree on this machine."}
    if _active is not None and not _active.done():
        current = tasks.latest()
        return {
            "error": "A self-development task is already running.",
            "task": tasks.public(current),
        }

    store = memory or MemoryStore()
    task = tasks.create(cleaned, kind="self", workspace=str(root))
    store.remember(f"Self-development task started: {cleaned}", source="self_dev")
    summary = (
        f"I've begun working on that in the background, sir. "
        f"I'll research the codebase, make changes through Cursor, run tests, "
        f"check the logs, and restart myself if needed. Task {task['id'][:8]}."
    )
    await tasks.emit({"type": "self_dev_progress", "task": tasks.public(task)})
    _active = asyncio.create_task(_run_task(task["id"], root, store), name="jarvis-self-dev")
    return {"ok": True, "task_id": task["id"], "summary": summary}


async def _run_task(task_id: str, root, store: MemoryStore) -> None:
    try:
        await _phase(task_id, "researching", "Inspecting repository and Cursor availability")
        if not repo_paths.cursor_bin():
            await _fail(task_id, store, "Cursor CLI is not installed.")
            return

        logged_in = await cursor_ready()
        if not logged_in:
            await _phase(task_id, "needs_cursor_login", "Opening Cursor — please sign in to Cursor Agent")
            await _open_cursor(root)
            await _fail(
                task_id,
                store,
                "Cursor Agent is not signed in. Complete login in Cursor, then ask me to continue.",
            )
            return

        prompt = _agent_prompt(root, tasks.get(task_id) or {})
        await _phase(task_id, "coding", "Cursor Agent is editing the codebase")
        code, output, err = await _run(
            [
                repo_paths.cursor_bin(),
                "agent",
                "-p",
                "--trust",
                "--force",
                "--workspace",
                str(root),
                prompt,
            ],
            timeout=_AGENT_TIMEOUT,
            cwd=root,
        )
        tasks.update(task_id, cursor_output=(output or err or "")[:8000])
        if code != 0:
            await _fail(task_id, store, f"Cursor Agent exited with code {code}.")
            return

        await _phase(task_id, "testing", "Running orchestrator unit tests")
        tests_ok, test_tail = await _run_tests(root)
        tasks.update(task_id, tests_passed=tests_ok)
        tasks.append_log(task_id, test_tail[-500:] if test_tail else "tests finished")

        await _phase(task_id, "checking_logs", "Reading orchestrator logs")
        log_issues = _scan_logs()
        if log_issues:
            tasks.append_log(task_id, f"log issues: {log_issues[:300]}")

        restarted = False
        if tests_ok:
            await _phase(task_id, "restarting", "Restarting orchestrator to load changes")
            restarted = await _restart_orchestrator(root)
            tasks.update(task_id, restarted=restarted)

        status = "completed" if tests_ok else "failed"
        tasks.update(task_id, status=status, phase=status, error=None if tests_ok else "Unit tests failed.")
        spoken = (
            f"Self-development finished, sir. Tests {'passed' if tests_ok else 'failed'}."
            + (" I restarted the orchestrator." if restarted else "")
        )
        store.remember(spoken, source="self_dev")
        await tasks.emit({"type": "self_dev_progress", "task": tasks.public(tasks.get(task_id))})
    except asyncio.CancelledError:
        tasks.update(task_id, status="cancelled", phase="cancelled")
        raise
    except Exception as exc:
        logger.exception("self-dev task failed")
        await _fail(task_id, store, str(exc))


async def _phase(task_id: str, phase: str, line: str) -> None:
    tasks.update(task_id, phase=phase, status="running")
    tasks.append_log(task_id, line)
    await tasks.emit({"type": "self_dev_progress", "task": tasks.public(tasks.get(task_id))})


async def _fail(task_id: str, store: MemoryStore, message: str) -> None:
    tasks.update(task_id, status="failed", phase="failed", error=message)
    tasks.append_log(task_id, message)
    store.remember(f"Self-development failed: {message}", source="self_dev")
    await tasks.emit({"type": "self_dev_progress", "task": tasks.public(tasks.get(task_id))})


def _agent_prompt(root, task: dict[str, Any]) -> str:
    goal = task.get("goal") or "Improve JARVIS"
    return (
        f"You are improving the JARVIS local voice assistant at {root}.\n"
        f"Goal: {goal}\n\n"
        "Follow existing code conventions. Minimize scope. Do not commit unless asked.\n"
        "After editing, run from repo root:\n"
        f"  cd apps/orchestrator && {repo_paths.python_bin(root)} -m pytest tests/ -q\n"
        "If orchestrator Python files changed, note that a restart is required.\n"
        "Do not add LangSmith or vLLM. Keep voice on qwen3:4b-instruct for small talk."
    )


async def _open_cursor(root) -> None:
    cursor = repo_paths.cursor_bin()
    if not cursor:
        return
    await _run([cursor, "-n", str(root)], timeout=15)


async def _run(
    cmd: list[str],
    *,
    timeout: float,
    cwd=None,
) -> tuple[int, str, str]:
    process = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(cwd) if cwd else None,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        process.kill()
        await process.communicate()
        return 124, "", "timed out"
    stdout = out.decode("utf-8", errors="replace")
    stderr = err.decode("utf-8", errors="replace")
    return process.returncode or 0, stdout, stderr


async def _run_tests(root) -> tuple[bool, str]:
    python = repo_paths.python_bin(root)
    cmd = [str(python), "-m", "pytest", "tests/", "-q", "--tb=line"]
    code, out, err = await _run(cmd, timeout=_TEST_TIMEOUT, cwd=root / "apps" / "orchestrator")
    text = (out or "") + (err or "")
    return code == 0, text


def _scan_logs() -> str:
    path = repo_paths.orchestrator_log()
    if not path.exists():
        return ""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-120:]
    except OSError:
        return ""
    hits = [
        line
        for line in lines
        if any(token in line for token in ("ERROR", "Traceback", "Exception", "CRITICAL"))
    ]
    return "\n".join(hits[-8:])


async def _restart_orchestrator(root) -> bool:
    script = repo_paths.restart_script(root)
    if script is None:
        return False
    try:
        subprocess.Popen(
            ["bash", str(script)],
            cwd=str(root),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except OSError:
        return False
