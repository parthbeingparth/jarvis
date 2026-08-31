"""LangGraph turn: clock short-circuit, model route, tools, streamed speech."""

from __future__ import annotations

import os
import re
from typing import Annotated, Any, AsyncIterator, TypedDict

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_ollama import ChatOllama
from langgraph.graph import START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition

from jarvis_core.config import load_config
from jarvis_orchestrator.agent.bindings import bound_tools
from jarvis_orchestrator.llm import router
from jarvis_orchestrator.llm.ollama_client import strip_reasoning
from jarvis_orchestrator.memory.session import Session
from jarvis_orchestrator.memory.store import MemoryStore, wants_recall
from jarvis_orchestrator.capabilities.spotify import spotify_from_utterance
from jarvis_orchestrator.integrations.voice_shortcuts import integration_reply
from jarvis_orchestrator.tools.clock import answer_clock_question

# Do not phone home to LangSmith from a local voice assistant.
os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")
os.environ.setdefault("LANGSMITH_TRACING", "false")

_MAX_HOPS = 3
_TOOLISH = re.compile(
    r"\b("
    r"open|browse|browsing|visit|navigate|read (?:the )?page|weather|temperature|"
    r"search(?: the)? web|web search|google|look up|near me|in my area|nearby|"
    r"distance between|compare .{0,60}(?:laptop|phone|city|cities|macbook|dell)|"
    r"email|emails|inbox|gmail|calendar|meeting|schedule|appointment|"
    r"github|pull requests?|notifications?|repos?|issues?|"
    r"remember|recall|earlier|last time|what did i|you said|we talked|"
    r"spotify|linkedin|integrate with|self.?develop|self.?development(?: status)?|"
    r"improve yourself|develop yourself|build yourself|add (?:a )?capability|"
    r"diagnostics?|run diagnostics|full diagnostics|check systems?|"
    r"check capabilities?|launch|screenshot|screen|desktop|"
    r"play .{0,50}(?:spotify|playlist|song|track|album)|"
    r"(?:pause|resume|skip|next|previous|quit|close|volume|louder|quieter) .{0,30}(?:spotify|music|track|song|playback)|"
    r"(?:what(?:'s| is) playing|now playing|current track)|"
    r"application|what's on my|what is on my|look at (?:my |the )?screen|"
    r"build(?:ing)? .{0,60}(?:app|application|website|project|site)|"
    r"create .{0,40}(?:app|application|website|project|site)|"
    r"make .{0,40}(?:app|application|website|project)|workshop|http|"
    r"(?:find|show me|list|search for|search)\s+.{0,80}?\b(?:in|near|around|close to|at)\b\s+\w+|"
    r"where (?:can|are|is)\s+.{0,60}\b(?:shop|store|place|restaurant|cafe|bar|hotel|market|clinic|dealer|dealership|buy|purchase|get|find)\b|"
    r"best\s+.{0,60}\b(?:in|near|around)\b\s+\w+|"
    r"top(?:\s+\d+)?\s+.{0,60}\b(?:in|near|around)\b\s+\w+"
    r")\b",
    re.IGNORECASE,
)

_UNAVAILABLE = (
    "I apologise, sir. The local inference engine appears unavailable. "
    "Please ensure Ollama is running."
)


def wants_tools(message: str) -> bool:
    return bool(_TOOLISH.search(message or ""))


def _chat_model(model: str, max_tokens: int, llm: BaseChatModel | None = None) -> BaseChatModel:
    if llm is not None:
        return llm
    config = load_config()
    return ChatOllama(
        model=model,
        base_url=config.ollama_host,
        keep_alive=config.model_keep_alive,
        num_predict=max_tokens,
        reasoning=False,
        temperature=0.7,
    )


def _history_messages(session: Session) -> list[BaseMessage]:
    out: list[BaseMessage] = []
    for item in session.recent():
        role = item.get("role")
        content = item.get("content") or ""
        if role == "user":
            out.append(HumanMessage(content=content))
        elif role == "assistant":
            out.append(AIMessage(content=content))
    return out


def _system_with_recall(prompt: str, store: MemoryStore, user_message: str) -> str:
    if not wants_recall(user_message):
        return prompt
    hits = store.recall(user_message)
    block = store.format_hits(hits)
    if not block:
        return prompt
    return prompt + "\n\nNotes from earlier, use only if relevant:\n" + block


def _final_text(payload: dict[str, Any]) -> str:
    messages = payload.get("messages") or []
    for item in reversed(messages):
        if isinstance(item, AIMessage) and item.content and not item.tool_calls:
            return strip_reasoning(str(item.content)).strip()
        if isinstance(item, AIMessage) and item.content:
            return strip_reasoning(str(item.content)).strip()
    return ""


def _diagnostics_spoken(payload: dict[str, Any]) -> str:
    """Prefer the diagnostics tool's own recap so the model cannot skip speaking it."""
    for item in reversed(payload.get("messages") or []):
        name = getattr(item, "name", "") or ""
        content = str(getattr(item, "content", "") or "").strip()
        if not content:
            continue
        if name == "run_full_diagnostics" or (
            isinstance(item, ToolMessage) and content.startswith("Diagnostics complete")
        ):
            return content
    return ""


class _AgentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]


def _compile_agent(model: BaseChatModel, tools: list) -> Any:
    bound = model.bind_tools(tools)

    async def call_model(state: _AgentState) -> dict[str, list[BaseMessage]]:
        hops = sum(
            1
            for item in state["messages"]
            if isinstance(item, AIMessage) and item.tool_calls
        )
        runner = bound if hops < _MAX_HOPS else model
        response = await runner.ainvoke(state["messages"])
        return {"messages": [response]}

    graph = StateGraph(_AgentState)
    graph.add_node("agent", call_model)
    graph.add_node("tools", ToolNode(tools))
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", tools_condition)
    graph.add_edge("tools", "agent")
    return graph.compile()


# Compiled agents are cached by model+token-budget. The tool set is stable
# after startup (bound_tools closes over one MemoryStore), so binding tools and
# building the StateGraph once amortises across every turn.
_AGENT_CACHE: dict[tuple[str, int], Any] = {}
_MODEL_CACHE: dict[tuple[str, int], BaseChatModel] = {}


def precompile_agents(store: MemoryStore, models: list[tuple[str, int]]) -> None:
    """Prebuild ChatOllama + compiled StateGraph for each (model, max_tokens).

    Called once from the lifespan so the first tool turn skips ~1–2 s of
    ChatOllama init + LangGraph graph compilation.
    """
    tools = bound_tools(store)
    for model_name, max_tokens in models:
        key = (model_name, max_tokens)
        if key in _AGENT_CACHE:
            continue
        model = _chat_model(model_name, max_tokens, None)
        _MODEL_CACHE[key] = model
        _AGENT_CACHE[key] = _compile_agent(model, tools)


def _cached_agent(
    model_name: str, max_tokens: int, llm: BaseChatModel | None, tools: list
) -> tuple[BaseChatModel, Any]:
    if llm is not None:
        return llm, _compile_agent(llm, tools)
    key = (model_name, max_tokens)
    if key not in _AGENT_CACHE:
        model = _chat_model(model_name, max_tokens, None)
        _MODEL_CACHE[key] = model
        _AGENT_CACHE[key] = _compile_agent(model, tools)
    return _MODEL_CACHE[key], _AGENT_CACHE[key]


async def _invoke_tools(
    *,
    route: router.Route,
    session: Session,
    store: MemoryStore,
    user_message: str,
    llm: BaseChatModel | None,
) -> tuple[str, bool]:
    config = load_config()
    tools = bound_tools(store)
    model, graph = _cached_agent(route.model, route.max_tokens, llm, tools)
    history: list[BaseMessage] = [SystemMessage(content=route.system_prompt)]
    history.extend(_history_messages(session))
    try:
        payload = await graph.ainvoke(
            {"messages": history},
            {"recursion_limit": _MAX_HOPS * 2 + 2},
        )
        text = _diagnostics_spoken(payload) or _final_text(payload)
        tool_used = any(
            isinstance(item, AIMessage) and item.tool_calls
            for item in payload.get("messages") or []
        )
        if text:
            return text, tool_used
    except Exception:
        if route.model != config.fallback_model and llm is None:
            fallback = router.Route(
                config.fallback_model,
                route.system_prompt,
                quick=False,
                max_tokens=route.max_tokens,
            )
            return await _invoke_tools(
                route=fallback,
                session=session,
                store=store,
                user_message=user_message,
                llm=None,
            )
        raise
    return _UNAVAILABLE, False


async def run_turn(
    user_message: str,
    session: Session,
    store: MemoryStore,
    *,
    llm: BaseChatModel | None = None,
) -> dict[str, Any]:
    """One complete turn. Clock never hits the LLM."""
    user_name = session.metadata.get("user_name")
    store.append_episode("user", user_message, session_id=session.id)

    clock = answer_clock_question(user_message)
    if clock:
        store.append_episode("assistant", clock, session_id=session.id)
        return {"response": clock, "tool_used": True, "model": "clock"}

    spotify = await spotify_from_utterance(user_message)
    if spotify:
        store.append_episode("assistant", spotify, session_id=session.id)
        return {"response": spotify, "tool_used": True, "model": "spotify"}

    integration = await integration_reply(user_message)
    if integration:
        store.append_episode("assistant", integration, session_id=session.id)
        return {"response": integration, "tool_used": True, "model": "integration"}

    route = router.choose(user_message, user_name)
    system = _system_with_recall(route.system_prompt, store, user_message)
    route = router.Route(route.model, system, route.quick, route.max_tokens)

    try:
        if route.quick and not wants_tools(user_message):
            text = await _plain_chat(route, session, llm)
            tool_used = False
        else:
            text, tool_used = await _invoke_tools(
                route=route,
                session=session,
                store=store,
                user_message=user_message,
                llm=llm,
            )
    except Exception as exc:
        text = (
            f"I apologise, sir. The local inference engine appears unavailable ({exc}). "
            "Please ensure Ollama is running."
        )
        tool_used = False
        route = router.choose(user_message, user_name)

    if not text:
        text = _UNAVAILABLE
    store.append_episode("assistant", text, session_id=session.id)
    return {"response": text, "tool_used": tool_used, "model": route.model}


async def _plain_chat(
    route: router.Route,
    session: Session,
    llm: BaseChatModel | None,
) -> str:
    model = _chat_model(route.model, route.max_tokens, llm)
    messages: list[BaseMessage] = [SystemMessage(content=route.system_prompt)]
    messages.extend(_history_messages(session))
    result = await model.ainvoke(messages)
    content = result.content if isinstance(result.content, str) else str(result.content or "")
    return strip_reasoning(content).strip()


async def stream_turn(
    user_message: str,
    session: Session,
    store: MemoryStore,
    *,
    llm: BaseChatModel | None = None,
) -> AsyncIterator[str]:
    """Yield spoken text. Tool turns arrive as a single final chunk."""
    user_name = session.metadata.get("user_name")
    store.append_episode("user", user_message, session_id=session.id)

    clock = answer_clock_question(user_message)
    if clock:
        store.append_episode("assistant", clock, session_id=session.id)
        yield clock
        return

    spotify = await spotify_from_utterance(user_message)
    if spotify:
        store.append_episode("assistant", spotify, session_id=session.id)
        yield spotify
        return

    integration = await integration_reply(user_message)
    if integration:
        store.append_episode("assistant", integration, session_id=session.id)
        yield integration
        return

    route = router.choose(user_message, user_name)
    system = _system_with_recall(route.system_prompt, store, user_message)
    route = router.Route(route.model, system, route.quick, route.max_tokens)

    if not route.quick or wants_tools(user_message):
        try:
            text, _ = await _invoke_tools(
                route=route,
                session=session,
                store=store,
                user_message=user_message,
                llm=llm,
            )
        except Exception as exc:
            text = (
                f"I apologise, sir. The local inference engine appears unavailable ({exc}). "
                "Please ensure Ollama is running."
            )
        store.append_episode("assistant", text, session_id=session.id)
        yield text
        return

    model = _chat_model(route.model, route.max_tokens, llm)
    messages: list[BaseMessage] = [SystemMessage(content=route.system_prompt)]
    messages.extend(_history_messages(session))
    collected: list[str] = []
    try:
        async for chunk in model.astream(messages):
            piece = chunk.content if isinstance(chunk.content, str) else ""
            if piece:
                collected.append(piece)
                yield piece
    except Exception as exc:
        message = (
            f"I apologise, sir. The local inference engine appears unavailable ({exc}). "
            "Please ensure Ollama is running."
        )
        collected.append(message)
        yield message
    text = strip_reasoning("".join(collected)).strip()
    store.append_episode("assistant", text, session_id=session.id)
