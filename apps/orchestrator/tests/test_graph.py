"""LangGraph agent, tool binding, and durable memory."""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage

from jarvis_core.config import load_config
from jarvis_orchestrator.agent.bindings import bound_tools
from jarvis_orchestrator.agent.graph import wants_tools
from jarvis_orchestrator.agent.loop import AgentLoop
from jarvis_orchestrator.llm import router
from jarvis_orchestrator.memory.store import MemoryStore, wants_recall
from tests.fakes import ScriptedChat


def test_bound_tools_include_weather_browser_and_memory():
    names = {tool.name for tool in bound_tools(MemoryStore())}
    assert {
        "get_weather",
        "search_web",
        "find_nearby",
        "compare_web",
        "distance_between",
        "open_url",
        "read_page",
        "remember",
        "recall",
        "recent_mail",
        "search_mail",
        "read_mail",
        "events_today",
        "upcoming_events",
        "list_repos",
        "list_issues",
        "list_pull_requests",
        "spotify_now_playing",
        "spotify_pause",
        "spotify_resume",
        "spotify_next",
        "spotify_previous",
        "spotify_quit",
        "spotify_volume_up",
        "spotify_volume_down",
        "spotify_set_volume",
        "open_linkedin",
        "self_develop",
        "self_dev_status",
        "open_app",
        "read_screen",
        "run_full_diagnostics",
        "build_app",
        "workshop_status",
        "set_workshop",
    } <= names


def test_small_talk_does_not_want_tools_or_recall():
    assert not wants_tools("Are you up?")
    assert not wants_recall("good evening")
    assert not wants_recall("Are you up?")


def test_weather_and_recall_use_the_deep_model():
    config = load_config()
    weather = router.choose("What's the weather in Tokyo?", "Parth")
    assert not weather.quick
    assert weather.model == config.model
    recall = router.choose("Do you remember my tea time?", "Parth")
    assert not recall.quick
    assert wants_recall("Do you remember my tea time?")
    assert wants_tools("open github.com")
    assert wants_tools("check my email")
    assert wants_tools("what is on my calendar today")
    assert wants_tools("find the best laptop shop in my area")
    assert wants_tools("what is the distance between delhi and mumbai")
    assert wants_tools("play AC/DC playlist on spotify")
    assert wants_tools("play ac/dc playlist")
    assert wants_tools("Can you play AC/DC on Spotify?")


@pytest.mark.asyncio
async def test_remember_and_recall_round_trip():
    store = MemoryStore()
    stored = store.remember("Parth takes tea at eleven")
    assert stored["ok"] is True
    hits = store.recall("tea time")
    assert any("eleven" in hit["text"] for hit in hits)
    block = store.format_hits(hits)
    assert len(block) <= 400
    assert "eleven" in block


@pytest.mark.asyncio
async def test_episodes_are_searchable_after_a_later_turn():
    store = MemoryStore()
    store.append_episode("user", "Please open github.com", session_id="t")
    store.append_episode("assistant", "Opened https://github.com.", session_id="t")
    hits = store.recall("what did I ask you to open")
    assert any("github" in hit["text"].lower() for hit in hits)


@pytest.mark.asyncio
async def test_clock_skips_the_language_model():
    agent = AgentLoop(llm=ScriptedChat(responses=[]))
    result = await agent.process_message("What time is it?")
    assert result["tool_used"] is True
    assert result["model"] == "clock"
    assert "it is" in result["response"].lower()


@pytest.mark.asyncio
async def test_small_talk_uses_quick_model_without_tools():
    llm = ScriptedChat(
        responses=[AIMessage(content="Good evening, Parth. I am operational.")]
    )
    agent = AgentLoop(llm=llm)
    result = await agent.process_message("Are you up?")
    assert result["tool_used"] is False
    assert result["model"] == load_config().quick_model
    assert "Parth" in result["response"] or "operational" in result["response"].lower()


@pytest.mark.asyncio
async def test_open_url_tool_is_invoked(monkeypatch):
    calls: list[str] = []

    async def fake_execute(cap_id, tool, **kwargs):
        calls.append(tool)
        return {"summary": f"Opened {kwargs.get('url')}.", "opened": True}

    monkeypatch.setattr("jarvis_orchestrator.agent.bindings.execute", fake_execute)
    llm = ScriptedChat(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "open_url",
                        "args": {"url": "https://github.com"},
                        "id": "call_open",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="Opened github.com for you, Parth."),
        ]
    )
    agent = AgentLoop(llm=llm)
    result = await agent.process_message("Open github.com")
    assert calls == ["open_url"]
    assert result["tool_used"] is True
    assert "github" in result["response"].lower()
