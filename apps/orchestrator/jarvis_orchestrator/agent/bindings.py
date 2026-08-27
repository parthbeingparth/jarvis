"""LangChain tools wrapping the capability catalog, weather, and memory."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field, create_model

from jarvis_orchestrator.capabilities.catalog import all_capabilities, execute
from jarvis_orchestrator.capabilities.skills import record as record_skill
from jarvis_orchestrator.memory.store import MemoryStore
from jarvis_orchestrator.tools.weather import get_weather

_TOOL_TIMEOUT = 30.0
_JSON_TYPES = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
}


def _spoken(result: dict[str, Any]) -> str:
    if not isinstance(result, dict):
        return str(result)[:400]
    if result.get("error"):
        return str(result["error"])
    if result.get("summary"):
        return str(result["summary"])
    return json.dumps(result)[:400]


def _args_model(name: str, parameters: dict[str, Any]) -> type[BaseModel]:
    fields: dict[str, Any] = {}
    for field_name, meta in (parameters or {}).items():
        if not isinstance(meta, dict):
            meta = {"type": "string"}
        py_type = _JSON_TYPES.get(str(meta.get("type", "string")), str)
        default = meta.get("default", ...)
        fields[field_name] = (py_type, Field(default=default, description=str(meta.get("description") or "")))
    if not fields:
        return create_model(f"{name.title().replace('_', '')}Args")
    return create_model(f"{name.title().replace('_', '')}Args", **fields)


def _wrap_capability(cap_id: str, tool_name: str, description: str, parameters: dict[str, Any]) -> StructuredTool:
    schema = _args_model(f"{cap_id}_{tool_name}", parameters)
    timeout = 90.0 if tool_name == "run_full_diagnostics" else (
        60.0 if tool_name in {"read_screen", "spotify_play"} else _TOOL_TIMEOUT
    )

    async def _run(**kwargs: Any) -> str:
        try:
            result = await asyncio.wait_for(
                execute(cap_id, tool_name, **kwargs),
                timeout=timeout,
            )
        except TimeoutError:
            record_skill(cap_id, tool_name, {k: type(v).__name__ for k, v in kwargs.items()}, False)
            return "I apologise — that request took too long to complete."
        except Exception as exc:
            record_skill(cap_id, tool_name, {k: type(v).__name__ for k, v in kwargs.items()}, False)
            return f"I apologise — that tool failed ({exc})."
        return _spoken(result) if isinstance(result, dict) else str(result)

    return StructuredTool.from_function(
        coroutine=_run,
        name=tool_name,
        description=description,
        args_schema=schema,
    )


def _weather_tool() -> StructuredTool:
    class WeatherArgs(BaseModel):
        city: str = Field(..., description="City name, e.g. London")

    async def _run(city: str) -> str:
        try:
            result = await asyncio.wait_for(get_weather(city=city), timeout=_TOOL_TIMEOUT)
        except TimeoutError:
            record_skill("weather", "get_weather", {"city": "str"}, False)
            return "I apologise — the weather service took too long to answer."
        except Exception as exc:
            record_skill("weather", "get_weather", {"city": "str"}, False)
            return f"I apologise — the weather service is unavailable ({exc})."
        ok = isinstance(result, dict) and "error" not in result
        record_skill("weather", "get_weather", {"city": "str"}, ok)
        return _spoken(result) if isinstance(result, dict) else str(result)

    return StructuredTool.from_function(
        coroutine=_run,
        name="get_weather",
        description="Get current weather for a city or location.",
        args_schema=WeatherArgs,
    )


def _memory_tools(store: MemoryStore) -> list[StructuredTool]:
    class RememberArgs(BaseModel):
        fact: str = Field(..., description="The fact to remember for later.")

    class RecallArgs(BaseModel):
        query: str = Field(..., description="What to look up in past conversation or saved facts.")

    async def _remember(fact: str) -> str:
        result = store.remember(fact)
        record_skill("memory", "remember", {"fact": "str"}, "error" not in result)
        return _spoken(result)

    async def _recall(query: str) -> str:
        hits = store.recall(query)
        record_skill("memory", "recall", {"query": "str"}, bool(hits))
        if not hits:
            return "I have nothing on file that matches that."
        return store.format_hits(hits)

    return [
        StructuredTool.from_function(
            coroutine=_remember,
            name="remember",
            description="Store a durable fact the user asked you to remember.",
            args_schema=RememberArgs,
        ),
        StructuredTool.from_function(
            coroutine=_recall,
            name="recall",
            description="Search past conversation turns and saved facts.",
            args_schema=RecallArgs,
        ),
    ]


def bound_tools(store: MemoryStore | None = None) -> list[BaseTool]:
    """All capability, weather, and memory tools the agent may call."""
    memory = store or MemoryStore()
    tools: list[BaseTool] = [_weather_tool(), *_memory_tools(memory)]
    seen = {tool.name for tool in tools}
    for cap in all_capabilities():
        for spec in cap.tools():
            if spec.name in seen:
                continue
            tools.append(_wrap_capability(cap.id, spec.name, spec.description, spec.parameters))
            seen.add(spec.name)
    return tools
