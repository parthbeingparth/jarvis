"""Capability contract: live tools, auth gates, stubs, heal, and learn."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Status = Literal["live", "needs_auth", "stub"]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)


class Capability:
    """One integration JARVIS can grow into.

    `live` tools actually run. `needs_auth` is implemented but waiting on the
    user. `stub` is a typed slot so the HUD and healer can see what is coming.
    """

    id: str
    name: str
    description: str

    async def status(self) -> Status:
        raise NotImplementedError

    def tools(self) -> list[ToolSpec]:
        return []

    async def health(self) -> dict[str, Any]:
        state = await self.status()
        return {"id": self.id, "status": state, "ok": state == "live"}

    async def heal(self) -> dict[str, Any]:
        return {"id": self.id, "healed": False, "reason": "nothing to recover"}

    async def run(self, tool: str, **kwargs: Any) -> dict[str, Any]:
        raise NotImplementedError

    def learn(self, tool: str, payload: dict[str, Any], *, ok: bool) -> None:
        from jarvis_orchestrator.capabilities.skills import record

        record(self.id, tool, {key: type(value).__name__ for key, value in payload.items()}, ok)


class StubCapability(Capability):
    """A named slot that refuses until a real integration is written."""

    def __init__(self, cap_id: str, name: str, description: str) -> None:
        self.id = cap_id
        self.name = name
        self.description = description

    async def status(self) -> Status:
        return "stub"

    async def run(self, tool: str, **kwargs: Any) -> dict[str, Any]:
        return {
            "error": (
                f"{self.name} is registered but not connected yet. "
                "The capability slot is in place; the integration is not."
            )
        }

    async def heal(self) -> dict[str, Any]:
        return {"id": self.id, "healed": False, "reason": "not connected yet"}
