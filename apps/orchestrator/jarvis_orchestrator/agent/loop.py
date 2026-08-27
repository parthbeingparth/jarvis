"""Agent loop: session + LangGraph turn (clock, route, tools, speech stream)."""

from __future__ import annotations

from typing import Any, AsyncIterator

from langchain_core.language_models.chat_models import BaseChatModel

from jarvis_orchestrator.agent.graph import run_turn, stream_turn
from jarvis_orchestrator.llm.ollama_client import OllamaClient
from jarvis_orchestrator.memory.session import SessionStore
from jarvis_orchestrator.memory.store import MemoryStore
from jarvis_orchestrator.tools.registry import ToolRegistry


class AgentLoop:
    def __init__(
        self,
        ollama: OllamaClient | None = None,
        tools: ToolRegistry | None = None,
        sessions: SessionStore | None = None,
        memory: MemoryStore | None = None,
        llm: BaseChatModel | None = None,
    ) -> None:
        self.ollama = ollama or OllamaClient()
        self.tools = tools or ToolRegistry()
        self.sessions = sessions or SessionStore()
        self.memory = memory or MemoryStore()
        self.llm = llm

    async def process_message(
        self,
        user_message: str,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        session = self.sessions.get_or_create(session_id)
        session.add_message("user", user_message)
        result = await run_turn(
            user_message, session, self.memory, llm=self.llm
        )
        session.add_message("assistant", result["response"])
        self.sessions.save(session)
        return {
            "response": result["response"],
            "tool_used": result.get("tool_used", False),
            "session_id": session.id,
            "model": result.get("model"),
        }

    async def stream_message(
        self,
        user_message: str,
        session_id: str | None = None,
    ) -> AsyncIterator[str]:
        """Yield the reply as it is generated, so speech can begin early.

        Tool answers are produced whole — they're already fast — and arrive as a
        single chunk.
        """
        session = self.sessions.get_or_create(session_id)
        session.add_message("user", user_message)
        collected: list[str] = []
        async for chunk in stream_turn(
            user_message, session, self.memory, llm=self.llm
        ):
            collected.append(chunk)
            yield chunk
        session.add_message("assistant", "".join(collected))
        self.sessions.save(session)
