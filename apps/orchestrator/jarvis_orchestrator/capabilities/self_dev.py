"""Self-development capability: evolve JARVIS through Cursor Agent."""

from __future__ import annotations

from typing import Any

from jarvis_orchestrator.capabilities.base import Capability, Status, ToolSpec
from jarvis_orchestrator.self_dev import runner


class SelfDevCapability(Capability):
    id = "self_dev"
    name = "Self Development"
    description = (
        "Research, edit, test, and restart JARVIS when asked to integrate new "
        "features or improve the application."
    )

    def tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="self_develop",
                description=(
                    "Start a background self-improvement task: research the repo, "
                    "edit code via Cursor Agent, run tests, read logs, restart if needed."
                ),
                parameters={
                    "goal": {
                        "type": "string",
                        "description": "What to build or integrate, e.g. integrate with GitHub",
                    }
                },
            ),
            ToolSpec(
                name="self_dev_status",
                description="Report progress on the current or most recent self-development task.",
                parameters={
                    "task_id": {
                        "type": "string",
                        "description": "Optional task id; defaults to the latest task.",
                        "default": "",
                    }
                },
            ),
        ]

    async def status(self) -> Status:
        if not runner.repo_available():
            return "needs_auth"
        return "live"

    async def heal(self) -> dict[str, Any]:
        if runner.repo_available():
            return {"id": self.id, "healed": True, "reason": "source tree found"}
        return {"id": self.id, "healed": False, "reason": "set JARVIS_REPO to the git checkout"}

    async def run(self, tool: str, **kwargs: Any) -> dict[str, Any]:
        try:
            if tool == "self_develop":
                result = await runner.start_self_dev(str(kwargs.get("goal") or ""))
            elif tool == "self_dev_status":
                task_id = str(kwargs.get("task_id") or "").strip() or None
                task = runner.task_public(task_id)
                if not task:
                    return {"summary": "There are no self-development tasks on file."}
                phase = task.get("phase") or task.get("status")
                result = {
                    "task": task,
                    "summary": f"Self-development is {phase}. Goal: {task.get('goal')}.",
                }
            else:
                return {"error": f"Unknown self-development tool: {tool}"}
        except Exception as exc:
            self.learn(tool, kwargs, ok=False)
            return {"error": str(exc)}
        self.learn(tool, kwargs, ok="error" not in result)
        return result
