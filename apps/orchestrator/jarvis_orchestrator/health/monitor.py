"""System health monitoring."""

from __future__ import annotations

import psutil
from dataclasses import dataclass, asdict

from jarvis_orchestrator.health.network import probe_network
from jarvis_orchestrator.llm.ollama_client import OllamaClient


@dataclass
class HealthStatus:
    ollama_available: bool
    model_loaded: str
    cpu_percent: float
    memory_percent: float
    memory_used_gb: float
    memory_total_gb: float
    voice_connected: bool
    orchestrator_status: str
    net_ok: bool = True
    net_usable: bool = True
    net_mbps: float = 0.0
    net_status: str = "online"

    def to_dict(self) -> dict:
        return asdict(self)


class HealthMonitor:
    def __init__(self) -> None:
        self.ollama = OllamaClient()
        self.voice_connected = False

    def set_voice_connected(self, connected: bool) -> None:
        self.voice_connected = connected

    async def check(self) -> HealthStatus:
        mem = psutil.virtual_memory()
        ollama_up = await self.ollama.is_available()
        models = []
        if ollama_up:
            try:
                models = await self.ollama.list_models()
            except Exception:
                pass

        model_loaded = self.ollama.model if self.ollama.model in models else (
            models[0] if models else "none"
        )
        network = await probe_network()

        # `voice_connected` used to reflect only "an HUD sent voice_connect over
        # WS", which drifted from what the field looks like it means. Now it
        # tracks the actual STT service readiness — the answer people expect
        # when they check /api/health.
        try:
            from jarvis_orchestrator.voice import stt as _stt
            voice_up = bool((await _stt.status()).get("ready"))
        except Exception:
            voice_up = self.voice_connected

        return HealthStatus(
            ollama_available=ollama_up,
            model_loaded=model_loaded,
            # interval=None returns the delta since the last call (or 0 on first
            # call) without blocking. The 100 ms sleep the previous form paid on
            # every /api/health added up to seconds of boot-time HUD polling.
            cpu_percent=psutil.cpu_percent(interval=None),
            memory_percent=mem.percent,
            memory_used_gb=round(mem.used / (1024**3), 1),
            memory_total_gb=round(mem.total / (1024**3), 1),
            voice_connected=voice_up,
            orchestrator_status="online",
            net_ok=bool(network.get("ok")),
            net_usable=bool(network.get("usable")),
            net_mbps=float(network.get("mbps") or 0),
            net_status=str(network.get("status") or "offline"),
        )
