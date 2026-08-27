"""Self-development task runner and capability."""

from __future__ import annotations

from pathlib import Path

import pytest

from jarvis_orchestrator.agent.graph import wants_tools
from jarvis_orchestrator.capabilities.catalog import execute, list_public
from jarvis_orchestrator.llm import router
from jarvis_orchestrator.memory.store import MemoryStore
from jarvis_orchestrator.self_dev import runner
from jarvis_orchestrator.self_dev import tasks as task_store


@pytest.fixture
def repo_root(tmp_path: Path, monkeypatch) -> Path:
    (tmp_path / "apps" / "orchestrator" / "jarvis_orchestrator").mkdir(parents=True)
    monkeypatch.setenv("JARVIS_REPO", str(tmp_path))
    return tmp_path


def test_integrate_with_routes_to_deep_model():
    route = router.choose("Jarvis, integrate with GitHub", "Parth")
    assert not route.quick
    assert wants_tools("integrate with github")


@pytest.mark.asyncio
async def test_catalog_includes_self_dev(repo_root: Path):
    listing = await list_public()
    by_id = {item["id"]: item for item in listing}
    assert "self_dev" in by_id
    assert "self_develop" in by_id["self_dev"]["tools"]


@pytest.mark.asyncio
async def test_start_self_dev_queues_background_task(repo_root: Path, monkeypatch):
    emitted: list[dict] = []

    async def _capture(payload: dict) -> None:
        emitted.append(payload)

    task_store.set_notifier(_capture)
    monkeypatch.setattr(runner, "cursor_ready", lambda: True)

    async def _fake_run(*args, **kwargs):
        return 0, "done", ""

    monkeypatch.setattr(runner, "_run", _fake_run)
    monkeypatch.setattr(runner, "_run_tests", lambda root: (True, "88 passed"))
    monkeypatch.setattr(runner, "_scan_logs", lambda: "")
    monkeypatch.setattr(runner, "_restart_orchestrator", lambda root: False)

    store = MemoryStore()
    result = await runner.start_self_dev("integrate with GitHub", memory=store)
    assert result["ok"] is True
    assert "background" in result["summary"].lower()
    assert emitted and emitted[0]["type"] == "self_dev_progress"

    if runner._active is not None:
        await runner._active

    latest = task_store.latest()
    assert latest is not None
    assert latest["status"] in {"completed", "failed", "running"}


@pytest.mark.asyncio
async def test_self_develop_tool_via_catalog(repo_root: Path, monkeypatch):
    monkeypatch.setattr(runner, "cursor_ready", lambda: False)

    async def _open(_root):
        return None

    monkeypatch.setattr(runner, "_open_cursor", _open)

    result = await execute("self_dev", "self_develop", goal="add weather widget")
    assert "error" not in result or result.get("ok")
    if runner._active is not None:
        await runner._active


@pytest.mark.asyncio
async def test_self_dev_status_reports_latest(repo_root: Path):
    task_store.create("wire oauth panel")
    result = await execute("self_dev", "self_dev_status")
    assert "wire oauth panel" in result["summary"]


def test_build_app_routes_to_tools():
    assert wants_tools("build me a todo app")
    assert wants_tools("create a website in the workshop")
    assert wants_tools("make an application for notes")
    route = router.choose("Jarvis, build me a local todo app", "Parth")
    assert not route.quick


@pytest.mark.asyncio
async def test_catalog_includes_workshop(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("JARVIS_WORKSHOP", str(tmp_path / "workshop"))
    listing = await list_public()
    by_id = {item["id"]: item for item in listing}
    assert "workshop" in by_id
    assert "build_app" in by_id["workshop"]["tools"]
    assert "set_workshop" in by_id["workshop"]["tools"]


@pytest.mark.asyncio
async def test_start_build_queues_workshop_task(tmp_path: Path, monkeypatch):
    from jarvis_orchestrator.self_dev import workshop

    workshop_dir = tmp_path / "workshop"
    monkeypatch.setenv("JARVIS_WORKSHOP", str(workshop_dir))
    monkeypatch.setattr("jarvis_orchestrator.self_dev.repo.cursor_bin", lambda: "/usr/bin/cursor")

    async def _ready() -> bool:
        return True

    monkeypatch.setattr(runner, "cursor_ready", _ready)

    async def _fake_run(*args, **kwargs):
        return 0, "built", ""

    async def _open(_root):
        return None

    monkeypatch.setattr(runner, "_run", _fake_run)
    monkeypatch.setattr(runner, "_open_cursor", _open)

    emitted: list[dict] = []

    async def _capture(payload: dict) -> None:
        emitted.append(payload)

    task_store.set_notifier(_capture)
    result = await workshop.start_build("a local todo web app", name="todo")
    assert result["ok"] is True
    assert "todo" in result["workspace"]
    assert "workshop" in result["summary"].lower()
    if runner._active is not None:
        await runner._active
    latest = task_store.latest()
    assert latest is not None
    assert latest.get("kind") == "workshop"
    assert latest["status"] in {"completed", "failed", "running"}
    assert emitted


@pytest.mark.asyncio
async def test_build_app_tool_via_catalog(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("JARVIS_WORKSHOP", str(tmp_path / "workshop"))
    monkeypatch.setattr("jarvis_orchestrator.self_dev.repo.cursor_bin", lambda: None)
    result = await execute("workshop", "build_app", goal="notes app")
    assert result.get("ok") is True
    if runner._active is not None:
        await runner._active
    latest = task_store.latest()
    assert latest is not None
    assert latest.get("kind") == "workshop"


def test_set_workshop_updates_config(tmp_path: Path):
    from jarvis_orchestrator.self_dev import workshop

    folder = tmp_path / "apps"
    result = workshop.set_workshop(str(folder))
    assert result["ok"] is True
    assert folder.exists()
    status = workshop.workshop_status()
    assert str(folder) in status["workspace"]
