"""Proactive diagnostics and conservative, allow-listed recovery."""

from __future__ import annotations

import asyncio
import platform
import shutil
import subprocess
import time
from pathlib import Path

import psutil
from fastapi import APIRouter, HTTPException

from jarvis_orchestrator.llm.ollama_client import OllamaClient
from jarvis_orchestrator.voice import stt

auto_heal_router = APIRouter(tags=["auto-heal"])
_ollama = OllamaClient()
_supervisor: asyncio.Task | None = None
_attempts: dict[str, int] = {"ollama": 0, "voice": 0}
_last_action: dict[str, float] = {}
_failure_streak: dict[str, int] = {"ollama": 0, "voice": 0}
COOLDOWN_SECONDS = 120.0


async def _snapshot() -> dict:
    ollama_up = await _ollama.is_available()
    voice = await stt.status()
    disk = shutil.disk_usage(Path.home())
    memory = psutil.virtual_memory()
    issues = []
    if not ollama_up:
        issues.append({"component": "ollama", "status": "down", "severity": "critical"})
    if not voice.get("ready"):
        issues.append({"component": "voice", "status": "down", "severity": "high"})
    if disk.free < 2 * 1024**3:
        issues.append({"component": "disk", "status": "low", "severity": "high"})
    if memory.percent >= 95:
        issues.append({"component": "memory", "status": "critical", "severity": "high"})
    return {
        "healthy": not issues,
        "issues": issues,
        "components": {
            "ollama": {"available": ollama_up},
            "voice": voice,
            "disk": {
                "free_gb": round(disk.free / 1024**3, 1),
                "total_gb": round(disk.total / 1024**3, 1),
            },
            "memory": {"percent": memory.percent},
        },
        "restart_attempts": dict(_attempts),
        "last_action": dict(_last_action),
    }


@auto_heal_router.get("/diagnostics")
async def run_diagnostics():
    return await _snapshot()


def _outside_cooldown(component: str) -> bool:
    return time.time() - _last_action.get(component, 0) >= COOLDOWN_SECONDS


async def _heal_ollama() -> dict:
    if not _outside_cooldown("ollama"):
        return {"healed": False, "component": "ollama", "reason": "cooldown"}
    _attempts["ollama"] += 1
    _last_action["ollama"] = time.time()
    try:
        if platform.system() == "Darwin":
            subprocess.Popen(
                ["open", "-a", "Ollama"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            subprocess.Popen(
                ["ollama", "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        for _ in range(20):
            await asyncio.sleep(0.5)
            if await _ollama.is_available():
                await _ollama.warm()
                return {"healed": True, "component": "ollama"}
    except FileNotFoundError:
        return {"healed": False, "component": "ollama", "reason": "not installed"}
    return {"healed": False, "component": "ollama", "reason": "restart failed"}


async def _heal_voice() -> dict:
    if not _outside_cooldown("voice"):
        return {"healed": False, "component": "voice", "reason": "cooldown"}
    _attempts["voice"] += 1
    _last_action["voice"] = time.time()
    ready = await stt.ensure_running()
    return {
        "healed": ready,
        "component": "voice",
        "reason": None if ready else "listener unavailable",
    }


@auto_heal_router.post("/heal")
async def auto_heal(component: str | None = None):
    snapshot = await _snapshot()
    failing = {issue["component"] for issue in snapshot["issues"]}
    requested = {component} if component else failing & {"ollama", "voice"}
    if not requested:
        return {"healed": False, "message": "All recoverable systems nominal.", "actions": []}

    actions = []
    for target in requested:
        if target == "ollama":
            actions.append(await _heal_ollama())
        elif target == "voice":
            actions.append(await _heal_voice())
        else:
            raise HTTPException(
                status_code=400,
                detail=f"Component is not auto-recoverable: {target}",
            )
    return {"healed": any(action["healed"] for action in actions), "actions": actions}


async def _supervisor_loop() -> None:
    while True:
        try:
            snapshot = await _snapshot()
            failing = {issue["component"] for issue in snapshot["issues"]}
            for component in ("ollama", "voice"):
                if component in failing:
                    _failure_streak[component] += 1
                else:
                    _failure_streak[component] = 0
                # Two checks avoid restarting a service for a transient timeout.
                if _failure_streak[component] >= 2:
                    if component == "ollama":
                        await _heal_ollama()
                    else:
                        await _heal_voice()
                    _failure_streak[component] = 0
            try:
                from jarvis_orchestrator.capabilities.catalog import heal_all

                await heal_all()
            except Exception:
                pass
        except asyncio.CancelledError:
            raise
        except Exception:
            # Diagnostics must never be able to take down the orchestrator.
            pass
        await asyncio.sleep(30)


async def start_supervisor() -> None:
    global _supervisor
    if _supervisor is None or _supervisor.done():
        _supervisor = asyncio.create_task(_supervisor_loop(), name="jarvis-supervisor")


async def stop_supervisor() -> None:
    global _supervisor
    task, _supervisor = _supervisor, None
    if task:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
