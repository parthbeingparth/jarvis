"""Pluggable tool registry for JARVIS agents."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Awaitable

from jarvis_orchestrator.tools.weather import get_weather


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., Awaitable[Any]]


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self._register_defaults()

    def _register_defaults(self) -> None:
        self.register(
            Tool(
                name="get_weather",
                description="Get current weather for a city or location",
                parameters={
                    "type": "object",
                    "properties": {
                        "city": {"type": "string", "description": "City name, e.g. London"},
                    },
                },
                handler=get_weather,
            )
        )

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            }
            for t in self._tools.values()
        ]

    async def execute(self, name: str, **kwargs: Any) -> Any:
        tool = self._tools.get(name)
        if not tool:
            return {"error": f"Unknown tool: {name}"}
        return await tool.handler(**kwargs)
