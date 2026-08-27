"""Registry of capabilities and a public listing for the HUD."""

from __future__ import annotations

from typing import Any

from jarvis_orchestrator.capabilities.base import Capability
from jarvis_orchestrator.capabilities.browser import BrowserCapability
from jarvis_orchestrator.capabilities.desktop import DesktopCapability
from jarvis_orchestrator.capabilities.diagnostics import DiagnosticsCapability
from jarvis_orchestrator.capabilities.gmail import CalendarCapability, GmailCapability
from jarvis_orchestrator.capabilities.github import GithubCapability
from jarvis_orchestrator.capabilities.linkedin import LinkedInCapability
from jarvis_orchestrator.capabilities.self_dev import SelfDevCapability
from jarvis_orchestrator.capabilities.spotify import SpotifyCapability
from jarvis_orchestrator.capabilities.workshop import WorkshopCapability

_CAPS: list[Capability] = [
    BrowserCapability(),
    DesktopCapability(),
    DiagnosticsCapability(),
    GmailCapability(),
    CalendarCapability(),
    GithubCapability(),
    SpotifyCapability(),
    LinkedInCapability(),
    SelfDevCapability(),
    WorkshopCapability(),
]


def all_capabilities() -> list[Capability]:
    return list(_CAPS)


def get(cap_id: str) -> Capability | None:
    for cap in _CAPS:
        if cap.id == cap_id:
            return cap
    return None


async def list_public() -> list[dict[str, Any]]:
    listing = []
    for cap in _CAPS:
        state = await cap.status()
        listing.append(
            {
                "id": cap.id,
                "name": cap.name,
                "description": cap.description,
                "status": state,
                "tools": [tool.name for tool in cap.tools()],
            }
        )
    return listing


async def execute(cap_id: str, tool: str, **kwargs: Any) -> dict[str, Any]:
    cap = get(cap_id)
    if cap is None:
        return {"error": f"Unknown capability: {cap_id}"}
    return await cap.run(tool, **kwargs)


async def heal_all() -> list[dict[str, Any]]:
    actions = []
    for cap in _CAPS:
        health = await cap.health()
        if health.get("ok") or health.get("status") in {"stub", "needs_auth"}:
            continue
        actions.append(await cap.heal())
    return actions


async def probe_boot_messages() -> list[str]:
    """Spoken/legacy boot lines derived from the live subsystem snapshot."""
    from jarvis_orchestrator.boot import probe_boot_messages as live_boot

    try:
        return await live_boot()
    except Exception:
        from jarvis_core.persona import BOOT_MESSAGES

        return list(BOOT_MESSAGES)
