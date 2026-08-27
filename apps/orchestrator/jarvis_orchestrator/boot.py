"""Live HUD boot snapshot — real subsystem probes, not a scripted checklist."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any, Literal

import psutil

from jarvis_core.config import load_config
from jarvis_orchestrator.capabilities.catalog import list_public
from jarvis_orchestrator.llm.ollama_client import OllamaClient
from jarvis_orchestrator.voice import neural_tts, stt, tts

BootLogHandler = Callable[[dict[str, Any]], Awaitable[None]]
on_boot_log: BootLogHandler | None = None
_BOOT_LOG: list[dict[str, Any]] = []
_BOOT_LOG_MAX = 80

Status = Literal["online", "warming", "offline", "needs_auth"]

_CAP_SLOTS = {
    "browser": "vision",
    "desktop": "desktop",
    "diagnostics": "diag",
    "gmail": "mail",
    "calendar": "calendar",
    "github": "github",
    "spotify": "spotify",
    "linkedin": "linkedin",
    "self_dev": "agents",
    "workshop": "workshop",
}


def _module(
    *,
    id: str,
    name: str,
    slot: str,
    status: Status,
    detail: str,
    group: str,
    critical: bool = False,
) -> dict[str, Any]:
    return {
        "id": id,
        "name": name,
        "slot": slot,
        "status": status,
        "detail": detail,
        "group": group,
        "critical": critical,
    }


def boot_log_snapshot() -> list[dict[str, Any]]:
    return list(_BOOT_LOG)


def reset_boot_log() -> None:
    _BOOT_LOG.clear()


async def emit_boot_log(line: str, subsystem: str = "core") -> None:
    """Record a live startup line and push it to the HUD."""
    entry = {"t": time.time(), "subsystem": subsystem, "line": line}
    _BOOT_LOG.append(entry)
    overflow = len(_BOOT_LOG) - _BOOT_LOG_MAX
    if overflow > 0:
        del _BOOT_LOG[:overflow]
    handler = on_boot_log
    if handler is not None:
        try:
            await handler(entry)
        except Exception:
            pass


async def probe_boot() -> dict[str, Any]:
    """Probe every live subsystem and return a HUD-ready snapshot."""
    config = load_config()
    ollama = OllamaClient()
    memory = psutil.virtual_memory()
    cpu = psutil.cpu_percent(interval=None)

    inference_up = await ollama.is_available()
    models: list[str] = []
    if inference_up:
        try:
            models = await ollama.list_models()
        except Exception:
            models = []
    quick_present = any(config.quick_model in name for name in models)
    deep_present = any(config.model in name for name in models)
    inference_detail = (
        f"{config.quick_model} resident"
        if quick_present
        else (config.model if inference_up else "Ollama unreachable")
    )
    if inference_up and deep_present and config.model != config.quick_model:
        inference_detail = f"{config.quick_model} · {config.model} on demand"

    stt_status = await stt.status() if stt.is_available() else {"ready": False, "running": False}
    tts_engine = (
        "neural"
        if neural_tts.is_ready()
        else ("neural warming" if config.voice_engine == "neural" and not neural_tts.is_failed() else None)
    )
    if tts_engine is None:
        tts_engine = "system" if tts.is_available() else "offline"
    audio_online = bool(stt_status.get("ready") or tts_engine not in {"offline"})
    audio_status: Status = "online" if stt_status.get("ready") and tts_engine != "offline" else (
        "warming" if audio_online or stt_status.get("running") else "offline"
    )
    loading_s = neural_tts.load_elapsed()
    audio_detail = (
        f"listen {'ready' if stt_status.get('ready') else 'warming'} · {tts_engine} {config.neural_voice}"
        if config.voice_engine == "neural"
        else f"listen {'ready' if stt_status.get('ready') else 'warming'} · {tts_engine}"
    )
    if tts_engine == "neural warming" and loading_s is not None:
        audio_detail = f"{audio_detail} · {loading_s:.0f}s"

    wake_status: Status = "online" if config.always_on_wake_enabled else "offline"
    wake_detail = (
        f'phrase "{config.wake_word}"'
        if config.always_on_wake_enabled
        else "disabled"
    )

    caps = await list_public()
    live_caps = [item for item in caps if item["status"] == "live"]
    auth_caps = [item for item in caps if item["status"] == "needs_auth"]

    modules = [
        _module(
            id="power",
            name="POWER BUS",
            slot="nw",
            status="online",
            detail=f"CPU {cpu:.0f}%",
            group="bus",
            critical=True,
        ),
        _module(
            id="memory",
            name="MEMORY",
            slot="n",
            status="online" if memory.percent < 95 else "warming",
            detail=f"{round(memory.used / (1024**3), 1)} / {round(memory.total / (1024**3), 1)} GB",
            group="bus",
            critical=True,
        ),
        _module(
            id="inference",
            name="AI CORE",
            slot="center",
            status="online" if inference_up else "offline",
            detail=inference_detail,
            group="core",
            critical=True,
        ),
        _module(
            id="audio",
            name="AUDIO INTERFACE",
            slot="sw",
            status=audio_status,
            detail=audio_detail,
            group="bus",
            critical=True,
        ),
        _module(
            id="wake",
            name="SENSOR MATRIX",
            slot="w",
            status=wake_status,
            detail=wake_detail,
            group="bus",
        ),
        _module(
            id="network",
            name="NETWORK",
            slot="ne",
            status="online" if inference_up else "offline",
            detail=config.ollama_host.replace("http://", ""),
            group="bus",
        ),
    ]

    for cap in caps:
        slot = _CAP_SLOTS.get(cap["id"], cap["id"])
        cap_status: Status = (
            "online"
            if cap["status"] == "live"
            else ("needs_auth" if cap["status"] == "needs_auth" else "offline")
        )
        modules.append(
            _module(
                id=cap["id"],
                name=cap["name"].upper(),
                slot=slot,
                status=cap_status,
                detail=(
                    f"{len(cap.get('tools') or [])} tools"
                    if cap_status == "online"
                    else ("awaiting authorization" if cap_status == "needs_auth" else cap["status"])
                ),
                group="capability",
            )
        )

    critical_down = [m for m in modules if m["critical"] and m["status"] == "offline"]
    nominal = not critical_down
    messages = [f"{m['name']}........{m['status'].upper().replace('_', ' ')}" for m in modules]
    if nominal:
        messages.append("JARVIS online.")
    else:
        lost = ", ".join(m["name"] for m in critical_down)
        messages.append(f"WARNING — {lost} unavailable")

    return {
        "modules": modules,
        "messages": messages,
        "nominal": nominal,
        "user_name": config.user_name,
        "live_capabilities": len(live_caps),
        "registered_capabilities": len(caps),
        "awaiting_auth": [item["id"] for item in auth_caps],
        "log": boot_log_snapshot(),
        "neural_ready": neural_tts.is_ready(),
        "neural_failed": neural_tts.is_failed(),
        "neural_loading_s": loading_s,
        "voice": {
            "engine": tts_engine,
            "voice": config.neural_voice if config.voice_engine == "neural" else config.voice,
            "speed": config.neural_speed,
        },
    }


async def probe_boot_messages() -> list[str]:
    snapshot = await probe_boot()
    return list(snapshot["messages"])
