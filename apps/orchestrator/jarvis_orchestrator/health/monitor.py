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

        return HealthStatus(
            ollama_available=ollama_up,
            model_loaded=model_loaded,
            cpu_percent=psutil.cpu_percent(interval=0.1),
            memory_percent=mem.percent,
            memory_used_gb=round(mem.used / (1024**3), 1),
            memory_total_gb=round(mem.total / (1024**3), 1),
            voice_connected=self.voice_connected,
            orchestrator_status="online",
            net_ok=bool(network.get("ok")),
            net_usable=bool(network.get("usable")),
            net_mbps=float(network.get("mbps") or 0),
            net_status=str(network.get("status") or "offline"),
        )
