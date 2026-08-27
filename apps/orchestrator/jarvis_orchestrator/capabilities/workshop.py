"""Workshop capability: build applications by voice in a dedicated folder."""

from __future__ import annotations

from typing import Any

from jarvis_orchestrator.capabilities.base import Capability, Status, ToolSpec
from jarvis_orchestrator.self_dev import workshop


class WorkshopCapability(Capability):
    id = "workshop"
    name = "Workshop"
    description = (
        "Build applications by voice in a dedicated workshop folder using Cursor Agent."
    )

    def tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="build_app",
                description=(
                    "Build a new application or feature in the JARVIS workshop folder. "
                    "Use when the user asks to create, build, or make an app, website, "
                    "script, or project by voice."
                ),
                parameters={
                    "goal": {
                        "type": "string",
                        "description": "What to build, e.g. a local todo web app",
                    },
                    "name": {
                        "type": "string",
                        "description": "Optional folder name for the project",
                        "default": "",
                    },
                },
            ),
            ToolSpec(
                name="workshop_status",
                description="Report the workshop folder, projects, and latest build task.",
                parameters={},
            ),
            ToolSpec(
                name="set_workshop",
                description="Set the folder JARVIS uses as the workshop for new projects.",
                parameters={
                    "path": {
                        "type": "string",
                        "description": "Absolute or home-relative folder path",
                    }
                },
            ),
        ]

    async def status(self) -> Status:
        return "live"

    async def run(self, tool: str, **kwargs: Any) -> dict[str, Any]:
        try:
            if tool == "build_app":
                result = await workshop.start_build(
                    str(kwargs.get("goal") or ""),
                    name=str(kwargs.get("name") or ""),
                )
            elif tool == "workshop_status":
                result = workshop.workshop_status()
            elif tool == "set_workshop":
                result = workshop.set_workshop(str(kwargs.get("path") or ""))
            else:
                return {"error": f"Unknown workshop tool: {tool}"}
        except Exception as exc:
            self.learn(tool, kwargs, ok=False)
            return {"error": str(exc)}
        self.learn(tool, kwargs, ok="error" not in result)
        return result
