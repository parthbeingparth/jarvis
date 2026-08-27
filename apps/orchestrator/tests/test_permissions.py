"""Permission gate returns a HUD snapshot and waits until required grants exist."""

from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_permissions_snapshot_ready_when_all_granted(monkeypatch):
    from jarvis_orchestrator.watch import permissions as perm

    async def listen(*, prompt: bool):
        return {"microphone": True, "speech": True, "accessibility": True}

    async def osa(_script: str, timeout: float = 12.0):
        return 0, "System Events"

    async def noop_log(*_args, **_kwargs):
        return None

    monkeypatch.setattr(perm, "_listen_permissions", listen)
    monkeypatch.setattr(perm, "_osascript", osa)
    monkeypatch.setattr(perm, "_screen_access", lambda _prompt: True)
    monkeypatch.setattr(perm, "_spotify_installed", lambda: True)
    monkeypatch.setattr(perm, "emit_boot_log", noop_log)

    snap = await perm.snapshot(prompt=False)
    assert snap["ready"] is True
    ids = {item["id"] for item in snap["items"]}
    assert {"microphone", "speech", "accessibility"} <= ids
    assert all(item["granted"] for item in snap["items"] if item["required"])


@pytest.mark.asyncio
async def test_permissions_boot_proceeds_without_accessibility(monkeypatch):
    """Settings can show JarvisListen ON while a new ad-hoc signature still reads false."""
    from jarvis_orchestrator.watch import permissions as perm

    async def listen(*, prompt: bool):
        return {"microphone": True, "speech": True, "accessibility": False}

    async def osa(_script: str, timeout: float = 12.0):
        return 0, "System Events"

    async def noop_log(*_args, **_kwargs):
        return None

    monkeypatch.setattr(perm, "_listen_permissions", listen)
    monkeypatch.setattr(perm, "_osascript", osa)
    monkeypatch.setattr(perm, "_screen_access", lambda _prompt: True)
    monkeypatch.setattr(perm, "_spotify_installed", lambda: False)
    monkeypatch.setattr(perm, "emit_boot_log", noop_log)

    snap = await perm.snapshot(prompt=True)
    assert snap["ready"] is True
    assert "accessibility" not in snap["missing"]
    assert snap["prompted"] is False


@pytest.mark.asyncio
async def test_permissions_ready_without_screen(monkeypatch):
    """Screen Recording does not block boot — macOS applies it after relaunch."""
    from jarvis_orchestrator.watch import permissions as perm

    async def listen(*, prompt: bool):
        return {"microphone": True, "speech": True, "accessibility": True}

    async def osa(_script: str, timeout: float = 12.0):
        return 0, "System Events"

    async def noop_log(*_args, **_kwargs):
        return None

    monkeypatch.setattr(perm, "_listen_permissions", listen)
    monkeypatch.setattr(perm, "_osascript", osa)
    monkeypatch.setattr(perm, "_screen_access", lambda _prompt: False)
    monkeypatch.setattr(perm, "_spotify_installed", lambda: False)
    monkeypatch.setattr(perm, "emit_boot_log", noop_log)

    snap = await perm.snapshot(prompt=False)
    assert snap["ready"] is True
    assert "screen" not in snap["missing"]
    screen = next(item for item in snap["items"] if item["id"] == "screen")
    assert screen["required"] is False
    assert screen["granted"] is False


@pytest.mark.asyncio
async def test_permissions_prompt_skipped_when_already_granted(monkeypatch):
    from jarvis_orchestrator.watch import permissions as perm

    calls: list[bool] = []

    async def listen(*, prompt: bool):
        calls.append(prompt)
        return {"microphone": True, "speech": True, "accessibility": True}

    async def noop_log(*_args, **_kwargs):
        return None

    monkeypatch.setattr(perm, "_listen_permissions", listen)
    monkeypatch.setattr(perm, "_screen_access", lambda _prompt: True)
    monkeypatch.setattr(perm, "emit_boot_log", noop_log)

    snap = await perm.snapshot(prompt=True)
    assert snap["ready"] is True
    assert calls == [False]
