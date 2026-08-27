"""OUR — Ongoing Reliability Watch.

Tails local logs, re-runs lightweight health probes, and alerts when something
breaks. JARVIS speaks critical faults aloud when not muted.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from jarvis_core.config import load_config
from jarvis_core.paths import jarvis_home
from jarvis_orchestrator.health.monitor import HealthMonitor
from jarvis_orchestrator.watch.preflight import run_preflight

logger = logging.getLogger(__name__)

BroadcastHandler = Callable[[dict[str, Any]], Awaitable[None]]
SpeakHandler = Callable[[str], Awaitable[None]]

_LOG_FILES = ("orchestrator.log", "hud.log")
_LOG_PATTERNS: list[tuple[re.Pattern[str], str, str, str]] = [
    (
        re.compile(r"ModuleNotFoundError: No module named '([^']+)'"),
        "critical",
        "python_dependency",
        "A Python dependency is missing. Run npm run bootstrap.",
    ),
    (
        re.compile(r"not healthy after \d+ attempt"),
        "high",
        "orchestrator_startup",
        "The orchestrator did not become healthy on launch.",
    ),
    (
        re.compile(r"Permission denied", re.IGNORECASE),
        "high",
        "mic_permission",
        "Microphone permission was denied. Enable it in System Settings.",
    ),
    (
        re.compile(r"Exception in ASGI application"),
        "high",
        "api_exception",
        "The orchestrator hit an internal API error.",
    ),
    (
        re.compile(r"STT service did not become ready"),
        "high",
        "stt_startup",
        "On-device speech recognition failed to start.",
    ),
    (
        re.compile(r"Wake-word loop failed"),
        "medium",
        "wake_loop",
        "Wake-word listening encountered an error.",
    ),
    (
        re.compile(r"\bERROR\b"),
        "medium",
        "log_error",
        "An error was written to the logs.",
    ),
]

_ALERT_COOLDOWN = 90.0
_SPEAK_COOLDOWN = 180.0
_TICK_SECONDS = 20.0
# Hold the speaker for the launch greeting. Historical log lines are ignored
# separately; this is only so OUR does not talk over the first line.
_STARTUP_QUIET_SECONDS = 12.0

_task: asyncio.Task | None = None
_on_broadcast: BroadcastHandler | None = None
_on_speak: SpeakHandler | None = None
_health = HealthMonitor()
_file_offsets: dict[str, int] = {}
_seen_alerts: dict[str, float] = {}
_last_spoken: float = 0.0
_started_at: float = 0.0
_active: list[dict[str, Any]] = []
_known_preflight: set[str] = set()
_known_health: set[str] = set()


def set_handlers(
    on_broadcast: BroadcastHandler | None,
    on_speak: SpeakHandler | None,
) -> None:
    global _on_broadcast, _on_speak
    _on_broadcast = on_broadcast
    _on_speak = on_speak


def active_alerts() -> list[dict[str, Any]]:
    return list(_active)


def in_startup_quiet() -> bool:
    """True while the launch greeting should own the speaker."""
    if _started_at <= 0:
        return True
    if time.time() - _started_at < _STARTUP_QUIET_SECONDS:
        return True
    try:
        from jarvis_orchestrator.voice import neural_tts

        if neural_tts.has_pending():
            return True
    except Exception:
        pass
    return False


async def start_our() -> None:
    global _task, _started_at
    _started_at = time.time()
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop(), name="jarvis-our")


async def stop_our() -> None:
    global _task
    task, _task = _task, None
    if task:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def _log_dir() -> Path:
    return jarvis_home() / "logs"


def _prime_log_offsets() -> None:
    """Start watching at EOF so leftover lines from earlier boots are ignored.

    orchestrator.log is append-only. Without this, the first tick re-reads a
    historical `ModuleNotFoundError` and OUR speaks a false missing-dependency
    alert on every launch.
    """
    log_dir = _log_dir()
    for name in _LOG_FILES:
        path = log_dir / name
        try:
            if path.is_file():
                _file_offsets[str(path)] = path.stat().st_size
        except OSError:
            continue


def _tail_new_lines(path: Path) -> list[str]:
    if not path.is_file():
        return []
    try:
        size = path.stat().st_size
        key = str(path)
        if key not in _file_offsets:
            _file_offsets[key] = size
            return []
        offset = _file_offsets[key]
        if offset > size:
            offset = 0
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            handle.seek(offset)
            chunk = handle.read()
            _file_offsets[key] = handle.tell()
    except OSError:
        return []
    return [line.strip() for line in chunk.splitlines() if line.strip()]


def _scan_logs() -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    log_dir = _log_dir()
    for name in _LOG_FILES:
        for line in _tail_new_lines(log_dir / name):
            for pattern, severity, kind, fix in _LOG_PATTERNS:
                match = pattern.search(line)
                if not match:
                    continue
                detail = match.group(0)
                if match.lastindex:
                    detail = f"{match.group(0)} ({match.group(1)})"
                found.append(
                    {
                        "id": f"log_{kind}_{hash(line) & 0xfffffff}",
                        "source": "log",
                        "severity": severity,
                        "kind": kind,
                        "title": kind.replace("_", " ").upper(),
                        "detail": detail[:240],
                        "fix": fix,
                        "log": name,
                    }
                )
                break
    return found


async def _probe_health() -> list[dict[str, Any]]:
    global _known_health
    alerts: list[dict[str, Any]] = []
    current_ids: set[str] = set()
    try:
        status = await _health.check()
        if not status.ollama_available:
            current_ids.add("health_ollama")
            alerts.append(
                {
                    "id": "health_ollama",
                    "source": "health",
                    "severity": "critical",
                    "kind": "ollama_down",
                    "title": "Ollama offline",
                    "detail": "Inference engine is not responding.",
                    "fix": "Start Ollama or open the Ollama app.",
                }
            )
        if status.memory_percent >= 95:
            current_ids.add("health_memory")
            alerts.append(
                {
                    "id": "health_memory",
                    "source": "health",
                    "severity": "high",
                    "kind": "memory_pressure",
                    "title": "Memory pressure",
                    "detail": f"Memory at {status.memory_percent:.0f}%.",
                    "fix": "Close heavy apps or restart JARVIS.",
                }
            )
        if not status.net_usable:
            current_ids.add("health_network")
            alerts.append(
                {
                    "id": "health_network",
                    "source": "health",
                    "severity": "high",
                    "kind": "network_unusable",
                    "title": "Internet unusable",
                    "detail": (
                        "The connection is offline or too slow to reach the internet."
                    ),
                    "fix": "Check Wi-Fi or Ethernet, then try again.",
                }
            )
    except Exception as exc:
        logger.debug("OUR health probe failed: %s", exc)
    new_only = [a for a in alerts if a["id"] not in _known_health]
    _known_health = current_ids
    return new_only


async def _probe_preflight() -> list[dict[str, Any]]:
    global _known_preflight
    alerts: list[dict[str, Any]] = []
    current_ids: set[str] = set()
    try:
        snapshot = await run_preflight()
        for issue in snapshot.get("issues", []):
            if not isinstance(issue, dict):
                continue
            issue_id = str(issue.get("id") or "unknown")
            current_ids.add(issue_id)
            alerts.append(
                {
                    "id": f"preflight_{issue_id}",
                    "source": "preflight",
                    "severity": issue.get("severity", "medium"),
                    "kind": "preflight",
                    "title": str(issue.get("title") or "Preflight issue"),
                    "detail": str(issue.get("detail") or ""),
                    "fix": issue.get("fix"),
                }
            )
    except Exception as exc:
        logger.debug("OUR preflight probe failed: %s", exc)
    new_only = [a for a in alerts if a["id"].replace("preflight_", "") not in _known_preflight]
    _known_preflight = current_ids
    return new_only


def _dedupe_and_record(alerts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    fresh: list[dict[str, Any]] = []
    now = time.time()
    for alert in alerts:
        key = f"{alert.get('kind')}:{alert.get('title')}"
        last = _seen_alerts.get(key, 0.0)
        if now - last < _ALERT_COOLDOWN:
            continue
        _seen_alerts[key] = now
        alert["at"] = now
        fresh.append(alert)
    return fresh


def _spoken_line(alert: dict[str, Any]) -> str:
    title = str(alert.get("title") or "a subsystem fault")
    if alert.get("kind") == "mic_permission":
        return "Sir, OUR reports microphone access is denied. Please enable it in System Settings."
    if alert.get("kind") == "python_dependency":
        return "Sir, OUR reports missing Python dependencies. Run bootstrap to repair the runtime."
    if alert.get("kind") == "ollama_down":
        return "Sir, OUR reports Ollama is offline. I cannot reason until it is restored."
    if alert.get("kind") == "network_unusable":
        return "Sir, OUR reports the network is too slow to reach the internet."
    return f"Sir, OUR reports {title}."


async def _emit(alerts: list[dict[str, Any]], *, speak: bool) -> None:
    global _active, _last_spoken
    if not alerts:
        return
    _active = (_active + alerts)[-12:]
    payload = {
        "type": "our_alert",
        "alerts": _active,
        "summary": f"OUR detected {len(alerts)} new issue(s).",
    }
    if _on_broadcast is not None:
        await _on_broadcast(payload)

    if not speak or _on_speak is None or load_config().muted:
        return
    if in_startup_quiet():
        logger.info("OUR: holding spoken alert until after greeting")
        return
    critical = [a for a in alerts if a.get("severity") == "critical"]
    if not critical:
        return
    now = time.time()
    if now - _last_spoken < _SPEAK_COOLDOWN:
        return
    _last_spoken = now
    try:
        await _on_speak(_spoken_line(critical[0]))
    except Exception:
        logger.exception("OUR could not speak alert")


async def _loop() -> None:
    await asyncio.sleep(_STARTUP_QUIET_SECONDS)
    _prime_log_offsets()
    while True:
        try:
            combined: list[dict[str, Any]] = []
            combined.extend(_scan_logs())
            combined.extend(await _probe_health())
            combined.extend(await _probe_preflight())
            fresh = _dedupe_and_record(combined)
            if fresh:
                logger.warning("OUR: %d new alert(s)", len(fresh))
                await _emit(fresh, speak=True)
            else:
                snapshot = await run_preflight()
                health = await _health.check()
                nominal = (
                    snapshot.get("ready")
                    and not snapshot.get("issues")
                    and health.ollama_available
                    and health.memory_percent < 95
                    and health.net_usable
                )
                if nominal and _active:
                    _active.clear()
                    if _on_broadcast is not None:
                        await _on_broadcast({"type": "our_clear", "alerts": []})
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("OUR tick failed")
        await asyncio.sleep(_TICK_SECONDS)
