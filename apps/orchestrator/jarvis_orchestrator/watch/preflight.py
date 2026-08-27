"""Launch-time readiness probes for orchestrator dependencies and voice stack."""

from __future__ import annotations

import importlib
import logging
from typing import Any

from jarvis_core.config import load_config
from jarvis_orchestrator.llm.ollama_client import OllamaClient
from jarvis_orchestrator.voice import neural_tts, stt, tts

logger = logging.getLogger(__name__)

_REQUIRED_MODULES: list[tuple[str, str]] = [
    ("langchain_core", "LangChain core — run: npm run bootstrap"),
    ("langchain_ollama", "LangChain Ollama bridge — run: npm run bootstrap"),
    ("langgraph", "LangGraph agent runtime — run: npm run bootstrap"),
    ("fastapi", "FastAPI web stack — run: npm run bootstrap"),
    ("httpx", "HTTP client — run: npm run bootstrap"),
]

_SEVERITY = ("critical", "high", "medium", "low")


def _issue(
    *,
    id: str,
    severity: str,
    title: str,
    detail: str,
    fix: str | None = None,
) -> dict[str, Any]:
    return {
        "id": id,
        "severity": severity if severity in _SEVERITY else "medium",
        "title": title,
        "detail": detail,
        "fix": fix,
    }


async def run_preflight() -> dict[str, Any]:
    """Return structured launch checks for the HUD and OUR watchdog."""
    issues: list[dict[str, Any]] = []
    config = load_config()
    ollama = OllamaClient()

    for module, fix in _REQUIRED_MODULES:
        try:
            importlib.import_module(module)
        except ImportError as exc:
            issues.append(
                _issue(
                    id=f"dep_{module}",
                    severity="critical",
                    title=f"Missing Python package: {module}",
                    detail=str(exc),
                    fix=fix,
                )
            )

    if not stt.is_available():
        issues.append(
            _issue(
                id="stt_binary",
                severity="critical",
                title="Speech recognition binary missing",
                detail=f"Expected STT helper at {stt.binary_path()}",
                fix="Run: npm run build:voice",
            )
        )
    else:
        status = await stt.status()
        if not status.get("ready"):
            issues.append(
                _issue(
                    id="stt_service",
                    severity="high",
                    title="Speech recognition not ready",
                    detail=str(status),
                    fix="Restart JARVIS or check ~/.jarvis/logs/orchestrator.log",
                )
            )

    if config.voice_engine == "neural" and not neural_tts.is_supported():
        issues.append(
            _issue(
                id="neural_voice",
                severity="medium",
                title="Neural voice unavailable on this machine",
                detail="Falling back to macOS system voice.",
                fix="Use Apple Silicon and run: npm run bootstrap",
            )
        )
    elif not tts.is_available() and not neural_tts.is_ready():
        issues.append(
            _issue(
                id="tts",
                severity="high",
                title="Text-to-speech unavailable",
                detail="Neither neural nor system voice responded.",
                fix="Check voice permissions and orchestrator logs.",
            )
        )

    ollama_up = await ollama.is_available()
    if not ollama_up:
        issues.append(
            _issue(
                id="ollama",
                severity="critical",
                title="Ollama is not reachable",
                detail=f"Could not reach {config.ollama_host}",
                fix="Start Ollama from the menu bar or run: ollama serve",
            )
        )

    critical = sum(1 for item in issues if item["severity"] == "critical")
    high = sum(1 for item in issues if item["severity"] == "high")
    ready = critical == 0

    if ready and not issues:
        summary = "All preflight checks passed."
    elif critical:
        summary = f"Preflight failed — {critical} critical issue(s) need attention."
    else:
        summary = f"Preflight advisory — {len(issues)} issue(s) detected."

    return {
        "ready": ready,
        "issues": issues,
        "summary": summary,
        "counts": {"critical": critical, "high": high, "total": len(issues)},
        "voice": {
            "engine": config.voice_engine,
            "neural_voice": config.neural_voice,
            "stt_ready": bool((await stt.status()).get("ready")) if stt.is_available() else False,
            "ollama": ollama_up,
        },
    }
