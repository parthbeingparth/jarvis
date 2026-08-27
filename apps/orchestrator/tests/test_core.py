"""Orchestrator unit tests."""

import asyncio
import json
from unittest.mock import patch

import pytest
from jarvis_orchestrator.tools.weather import get_weather, geocode_city
from jarvis_orchestrator.tools.registry import ToolRegistry
from jarvis_orchestrator.agent.loop import AgentLoop
from jarvis_orchestrator.llm import router
from langchain_core.messages import AIMessage
from tests.fakes import ScriptedChat
from jarvis_orchestrator.voice import neural_tts, tts
from jarvis_orchestrator.tools.clock import answer_clock_question
from jarvis_orchestrator.voice.wake import command_after_wake
from jarvis_orchestrator.main import _name_from_transcript
from jarvis_core.config import load_config
from jarvis_core.model_selector import select_model, detect_ram_gb
from jarvis_core.persona import (
    build_system_prompt,
    build_quick_prompt,
    build_greeting,
    working_line,
    BOOT_MESSAGES,
    DIALOGUE_STYLE_REFERENCE,
)
from datetime import datetime


@pytest.mark.asyncio
async def test_weather_london():
    result = await get_weather(city="London")
    assert "error" not in result
    assert "London" in result["location"]
    assert result["temperature_c"] is not None
    assert "summary" in result


@pytest.mark.asyncio
async def test_weather_unknown_city():
    result = await get_weather(city="XyzNonexistentCity12345")
    assert "error" in result


@pytest.mark.asyncio
async def test_geocode_city():
    geo = await geocode_city("Paris")
    assert geo is not None
    assert geo[2] == "Paris"


def test_tool_registry():
    registry = ToolRegistry()
    tools = registry.list_tools()
    assert any(t["name"] == "get_weather" for t in tools)


@pytest.mark.asyncio
async def test_agent_weather_tool():
    llm = ScriptedChat(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "get_weather",
                        "args": {"city": "Tokyo"},
                        "id": "call_weather",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="In Tokyo, it is currently mild with a clear sky."),
        ]
    )
    agent = AgentLoop(llm=llm)
    result = await agent.process_message("What's the weather in Tokyo?")
    assert result["tool_used"] is True
    assert "tokyo" in result["response"].lower()


def test_model_selector_16gb():
    # Voice stays on the 4B; Gemma is the lazy tool/deliberate model.
    cfg = select_model(ram_gb=16.0)
    assert cfg.primary == "gemma4:e4b"
    assert cfg.quick == "qwen3:4b-instruct"
    assert cfg.fallback == "qwen3:4b-instruct"


def test_model_selector_8gb():
    cfg = select_model(ram_gb=8.0)
    assert cfg.primary == "llama3.2:3b"


def test_roomy_machine_gets_a_separate_thinking_model():
    cfg = select_model(ram_gb=64.0)
    assert cfg.primary != cfg.quick


def test_history_window_holds_still_between_turns():
    from jarvis_orchestrator.memory.session import Session

    session = Session(id="t")
    for index in range(40):
        session.add_message("user" if index % 2 == 0 else "assistant", f"message {index}")

    # The prompt prefix must be identical across consecutive turns, or Ollama
    # re-reads the whole history before answering
    before = session.recent()
    session.add_message("user", "one more")
    assert session.recent()[: len(before)] == before


def test_persona_with_name():
    prompt = build_system_prompt("Tony")
    assert "Tony" in prompt


def test_persona_includes_dialogue_style():
    prompt = build_system_prompt()
    assert "At your service, sir." in prompt
    assert len(DIALOGUE_STYLE_REFERENCE) >= 10


@pytest.mark.parametrize(
    "hour,expected",
    [(8, "Good morning"), (14, "Good afternoon"), (19, "Good evening")],
)
def test_greeting_matches_time_of_day(hour, expected):
    greeting = build_greeting("Tony", now=datetime(2026, 8, 17, hour))
    assert greeting.startswith(expected)
    assert "Tony" in greeting


def test_greeting_falls_back_to_sir():
    assert "sir" in build_greeting(None, now=datetime(2026, 8, 17, 19))


def test_working_line_uses_name():
    line = working_line("Parth", rng=__import__("random").Random(1))
    assert line
    assert "needful" not in line.lower()


def test_small_talk_does_not_want_a_working_line():
    from jarvis_orchestrator.main import _wants_working_line

    assert not _wants_working_line("Are you up?")
    assert _wants_working_line("What's the weather in London?")
    assert _wants_working_line("build me a todo app")


def test_boot_messages():
    assert len(BOOT_MESSAGES) >= 4
    assert any("JARVIS" in m for m in BOOT_MESSAGES)


def test_detect_ram():
    ram = detect_ram_gb()
    assert ram > 0


@pytest.mark.asyncio
async def test_voice_listing_parses_single_space_locale(monkeypatch):
    """`say -v ?` uses one space before the locale for some voices."""

    class FakeProc:
        async def communicate(self):
            return (
                b"Daniel (English (UK)) en_GB    # Hello! My name is Daniel.\n"
                b"Flo (English (UK))  en_GB    # Hello! My name is Flo.\n"
                b"Daniel (English (UK)) en_GB    # Hello! My name is Daniel.\n",
                b"",
            )

    async def fake_exec(*args, **kwargs):
        return FakeProc()

    monkeypatch.setattr(tts.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(tts, "is_available", lambda: True)

    voices = await tts.list_voices(refresh=True)
    names = [v["name"] for v in voices]

    assert names == ["Daniel (English (UK))", "Flo (English (UK))"]
    assert voices[0]["locale"] == "en_GB"


def test_speech_commands_stripped_from_spoken_text():
    assert tts._strip_speech_commands("[[pbas 90]]Hello") == "Hello"


def test_sentences_split_so_first_line_plays_immediately():
    chunks = neural_tts.split_sentences(
        "Good evening, Parth. All systems are online and operating normally."
    )
    assert chunks[0] == "Good evening, Parth."
    assert len(chunks) == 2


def test_short_fragments_are_not_spoken_alone():
    chunks = neural_tts.split_sentences("The diagnostic is complete and all is well. Indeed.")
    assert chunks == ["The diagnostic is complete and all is well. Indeed."]


def test_streamed_text_yields_finished_sentences_only():
    sentences, remainder = tts.take_complete_sentences(
        "All systems are online, sir. The reactor is at ninety per cent and cli"
    )
    assert sentences == ["All systems are online, sir."]
    assert remainder == "The reactor is at ninety per cent and cli"


def test_decimals_do_not_end_a_sentence():
    sentences, remainder = tts.take_complete_sentences(
        "The temperature is 25.5 degrees outside and rising steadily. "
    )
    assert sentences == ["The temperature is 25.5 degrees outside and rising steadily."]
    assert remainder == ""


@pytest.mark.parametrize(
    "message",
    [
        "Hi JARVIS",
        "Good evening",
        "how are you",
        "thanks",
        "are you there",
        "what's your name",
        "any messages",
    ],
)
def test_small_talk_uses_the_quick_model(message):
    route = router.choose(message, "Parth")
    assert route.quick
    assert route.model == load_config().quick_model


@pytest.mark.parametrize(
    "message",
    [
        "Why does the arc reactor need palladium",
        "Explain how the suit's flight stabilisers work",
        "Write me a script that renames these files",
        "Compare qwen and llama for local inference",
        "Walk me through the deployment step by step",
        "Tell me everything you know about the structural integrity of the east wing supports",
    ],
)
def test_substantive_asks_use_the_larger_model(message):
    route = router.choose(message, "Parth")
    assert not route.quick
    assert route.model == load_config().model


def test_quick_prompt_is_far_cheaper_to_evaluate():
    # The saving here is time to first word, so it has to be a real difference
    assert len(build_quick_prompt("Parth")) * 3 < len(build_system_prompt("Parth"))


@pytest.mark.asyncio
async def test_stopping_abandons_the_rest_of_a_queued_reply(monkeypatch):
    """A reply is spoken sentence by sentence, each queued behind the last.

    Stopping has to discard the ones still waiting, or JARVIS carries on talking
    into the microphone that was just opened for the user.
    """
    played: list[str] = []

    async def fake_ensure_loaded():
        return True

    async def fake_render(text, voice, speed):
        return text

    def fake_write_wav(audio, path):
        played.append(audio)

    monkeypatch.setattr(neural_tts, "ensure_loaded", fake_ensure_loaded)
    monkeypatch.setattr(neural_tts, "_render", fake_render)
    monkeypatch.setattr(neural_tts, "_write_wav", fake_write_wav)

    async def fake_player(*args, **kwargs):
        class Done:
            returncode = 0

            async def wait(self):
                return 0

            def terminate(self):
                pass

        return Done()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_player)

    first = asyncio.create_task(neural_tts.speak("Systems are online.", interrupt=False))
    await asyncio.sleep(0)
    queued = asyncio.create_task(neural_tts.speak("Shall I continue?", interrupt=False))
    await asyncio.sleep(0)

    await neural_tts.stop()
    await asyncio.gather(first, queued, return_exceptions=True)

    assert "Shall I continue?" not in played


def test_routing_can_be_switched_off(monkeypatch):
    config = load_config()
    config.quick_routing = False
    monkeypatch.setattr(router, "load_config", lambda: config)
    assert not router.choose("Hi JARVIS", "Parth").quick


@pytest.mark.parametrize(
    ("transcript", "expected"),
    [
        ("Hey JARVIS, what is the weather?", "what is the weather?"),
        ("Hey, JARVIS, are you there?", "are you there?"),
        ("Unrelated room speech. Hey JARVIS, are you there?", "are you there?"),
        ("Jarvis. Run a diagnostic.", "Run a diagnostic."),
        ("HEY JARVIS", ""),
        ("Hey generous, run diagnostics", "run diagnostics"),
        ("hey harvest run a diagnostic", "run a diagnostic"),
        ("It's generous, status report", "status report"),
        ("Could you ask Jarvis later?", None),
        ("This is unrelated speech", None),
        ("A generous offer came in", None),
        ("Harvest season is coming", None),
    ],
)
def test_wake_phrase_extracts_only_an_addressed_command(transcript, expected):
    assert command_after_wake(transcript, "hey jarvis") == expected


@pytest.mark.parametrize(
    ("transcript", "expected"),
    [
        ("My name is Parth", "Parth"),
        ("You can call me Doctor Verma", "Doctor Verma"),
        ("I'm Parth.", "Parth"),
        ("Parth", "Parth"),
    ],
)
def test_spoken_name_is_cleaned_for_confirmation(transcript, expected):
    assert _name_from_transcript(transcript) == expected


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What's the date?", "It is Monday, 17 August 2026."),
        ("what day is it", "It is Monday, 17 August 2026."),
        ("What year is it?", "It is Monday, 17 August 2026."),
        ("What time is it?", "It is 11:42 p.m."),
        ("What's the time and date?", "It is 11:42 p.m. on Monday, 17 August 2026."),
    ],
)
def test_clock_questions_are_answered_from_the_system_clock(question, expected):
    """A model can only guess the date from its training cutoff, so it isn't asked."""
    moment = datetime(2026, 8, 17, 23, 42)
    assert answer_clock_question(question, now=moment) == expected


@pytest.mark.parametrize(
    "message",
    ["What's the weather?", "Are you up?", "Tell me about dates in history"],
)
def test_other_questions_are_left_to_the_model(message):
    assert answer_clock_question(message) is None


def test_prompts_state_the_date_and_time_of_day():
    """Without the hour, the model volunteers remarks about the morning at 11pm."""
    moment = datetime(2026, 8, 17, 23, 42)
    for prompt in (build_system_prompt("Parth", now=moment), build_quick_prompt("Parth", now=moment)):
        assert "Monday, 17 August 2026" in prompt
        assert "late evening" in prompt


def test_quick_prompt_holds_still_between_turns():
    """A clock in the prompt would invalidate Ollama's cache on every turn."""
    early = build_quick_prompt("Parth", now=datetime(2026, 8, 17, 21, 5))
    later = build_quick_prompt("Parth", now=datetime(2026, 8, 17, 23, 59))
    assert early == later


def test_speech_envelope_follows_the_shape_of_the_audio():
    import numpy as np

    from jarvis_orchestrator.voice.neural_tts import ENVELOPE_HOP_MS, loudness_envelope

    hop = int(neural_tts.SAMPLE_RATE * ENVELOPE_HOP_MS / 1000)
    quiet = np.zeros(hop, dtype="float32")
    loud = np.full(hop, 0.8, dtype="float32")
    envelope = loudness_envelope(np.concatenate([quiet, loud, quiet]))

    assert len(envelope) == 3
    assert envelope[1] == pytest.approx(1.0, abs=1e-3)
    assert envelope[0] == 0 and envelope[2] == 0


def test_greeting_does_not_wait_for_the_neural_voice_to_load(monkeypatch):
    """Ten seconds of model loading must not delay the line that greets the user."""
    monkeypatch.setattr(neural_tts, "_model", None)
    monkeypatch.setattr(neural_tts, "_warm", False)
    assert tts.ready_engine() == "system"

    monkeypatch.setattr(neural_tts, "_model", object())
    monkeypatch.setattr(neural_tts, "_warm", True)
    assert tts.ready_engine() == "neural"


def test_reasoning_is_never_spoken():
    from jarvis_orchestrator.llm.ollama_client import strip_reasoning

    assert strip_reasoning("<think>The user greeted me.</think>Good evening, Parth.") == (
        "Good evening, Parth."
    )
    assert strip_reasoning("Good evening.") == "Good evening."
    # A reply truncated mid-thought must not leak the fragment
    assert strip_reasoning("Quite so. <think>Now I shall") == "Quite so."


def test_reasoning_split_across_stream_chunks_is_removed():
    """Tags arrive split across chunks, so they can't be matched chunk by chunk."""
    from jarvis_orchestrator.llm.ollama_client import OllamaClient

    chunks = ["<thi", "nk>delib", "erating</thin", "k>", "Good ", "evening, Parth."]

    class FakeStream:
        def __init__(self, lines):
            self._lines = lines

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def raise_for_status(self):
            return None

        async def aiter_lines(self):
            for chunk in self._lines:
                yield json.dumps({"message": {"content": chunk}, "done": False})
            yield json.dumps({"message": {"content": ""}, "done": True})

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, *args, **kwargs):
            return FakeStream(chunks)

    client = OllamaClient()

    async def collect():
        with patch("httpx.AsyncClient", lambda *a, **k: FakeClient()):
            return "".join([c async for c in client._stream_chat({})])

    assert asyncio.run(collect()).strip() == "Good evening, Parth."


def _converse_with(monkeypatch, *, broadcast_reply):
    """Run one reply through the streaming path, capturing what was broadcast."""
    from jarvis_orchestrator import main as orchestrator

    sent: list[dict] = []

    async def fake_stream(message, session_id=None):
        for chunk in ("Acknowledged", "."):
            yield chunk

    async def fake_broadcast(payload):
        sent.append(payload)

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(orchestrator.agent, "stream_message", fake_stream)
    monkeypatch.setattr(orchestrator, "_broadcast", fake_broadcast)
    monkeypatch.setattr(orchestrator.wake_service, "pause", noop)
    monkeypatch.setattr(orchestrator.wake_service, "resume", noop)
    monkeypatch.setattr(orchestrator.tts, "stop", noop)
    monkeypatch.setattr(orchestrator.tts, "speak", noop)

    result = asyncio.run(
        orchestrator._converse("Are you up?", None, broadcast_reply=broadcast_reply)
    )
    replies = [p for p in sent if p.get("type") == "chat_response"]
    return result, replies


def test_reply_to_an_http_caller_is_not_also_broadcast(monkeypatch):
    """The caller shows the response body, so broadcasting it would paint twice."""
    result, replies = _converse_with(monkeypatch, broadcast_reply=False)
    assert result["response"] == "Acknowledged."
    assert replies == []


def test_hands_free_reply_is_broadcast_exactly_once(monkeypatch):
    """A wake turn has no HTTP caller, so the HUD is told over the socket."""
    result, replies = _converse_with(monkeypatch, broadcast_reply=True)
    assert [r["response"] for r in replies] == [result["response"]]


def test_muted_converse_does_not_speak(monkeypatch):
    from jarvis_orchestrator import main as orchestrator

    spoken: list[str] = []

    async def track(text, *args, **kwargs):
        spoken.append(text)
        return True

    async def fake_stream(message, session_id=None):
        yield "Acknowledged."

    async def noop(*args, **kwargs):
        return None

    config = load_config()
    config.muted = True
    monkeypatch.setattr(orchestrator, "load_config", lambda: config)
    monkeypatch.setattr(orchestrator.agent, "stream_message", fake_stream)
    monkeypatch.setattr(orchestrator, "_broadcast", noop)
    monkeypatch.setattr(orchestrator.wake_service, "pause", noop)
    monkeypatch.setattr(orchestrator.wake_service, "resume", noop)
    monkeypatch.setattr(orchestrator.tts, "stop", noop)
    monkeypatch.setattr(orchestrator.tts, "speak", track)

    result = asyncio.run(orchestrator._converse("Are you up?", None, broadcast_reply=False))
    assert result["response"] == "Acknowledged."
    assert spoken == []


def test_tool_request_speaks_a_working_line_first(monkeypatch):
    from jarvis_orchestrator import main as orchestrator

    spoken: list[str] = []

    async def track(text, *args, **kwargs):
        spoken.append(text)
        return True

    async def fake_stream(message, session_id=None):
        yield "Rain in London."

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(orchestrator, "working_line", lambda *a, **k: "One moment, Parth.")
    monkeypatch.setattr(orchestrator.agent, "stream_message", fake_stream)
    monkeypatch.setattr(orchestrator, "_broadcast", noop)
    monkeypatch.setattr(orchestrator.wake_service, "pause", noop)
    monkeypatch.setattr(orchestrator.wake_service, "resume", noop)
    monkeypatch.setattr(orchestrator.tts, "stop", noop)
    monkeypatch.setattr(orchestrator.tts, "speak", track)

    result = asyncio.run(
        orchestrator._converse("What's the weather in London?", None, broadcast_reply=False)
    )
    assert result["response"] == "Rain in London."
    assert spoken[0] == "One moment, Parth."
    assert "Rain in London." in spoken


@pytest.mark.asyncio
async def test_greeting_is_spoken_as_one_chunk(monkeypatch):
    rendered: list[str] = []

    async def fake_ensure_loaded():
        return True

    async def fake_render(text, voice, speed):
        rendered.append(text)
        return "audio"

    def fake_write_wav(audio, path):
        return None

    class Done:
        returncode = 0

        async def wait(self):
            return 0

        def terminate(self):
            pass

    async def fake_player(*args, **kwargs):
        return Done()

    monkeypatch.setattr(neural_tts, "ensure_loaded", fake_ensure_loaded)
    monkeypatch.setattr(neural_tts, "_render", fake_render)
    monkeypatch.setattr(neural_tts, "_write_wav", fake_write_wav)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_player)

    text = "Good evening, Parth. All systems are online. At your service."
    await neural_tts.speak(text, interrupt=False, split=False)
    assert rendered == [text]


@pytest.mark.asyncio
async def test_duplicate_speak_is_ignored():
    from jarvis_orchestrator import main as orchestrator

    orchestrator._active_utterance = "Hello there."
    result = await orchestrator.speak(orchestrator.SpeakRequest(text="Hello there."))
    orchestrator._active_utterance = None
    assert result.get("deduped") is True


@pytest.mark.asyncio
async def test_boot_probe_reports_live_subsystems():
    from jarvis_orchestrator.boot import probe_boot
    from jarvis_orchestrator.capabilities.catalog import probe_boot_messages

    snapshot = await probe_boot()
    assert snapshot["modules"]
    ids = {item["id"] for item in snapshot["modules"]}
    assert {"power", "memory", "inference", "audio"} <= ids
    assert any(item["detail"] for item in snapshot["modules"])
    lines = await probe_boot_messages()
    assert any("JARVIS online" in line or "WARNING" in line for line in lines)
    assert not any("neural network integrity" in line.lower() for line in lines)


@pytest.mark.asyncio
async def test_boot_probe_includes_live_log():
    from jarvis_orchestrator.boot import emit_boot_log, probe_boot, reset_boot_log

    reset_boot_log()
    await emit_boot_log("VOICE  loading Kokoro", "audio")
    snapshot = await probe_boot()
    assert snapshot["log"]
    assert snapshot["log"][-1]["line"] == "VOICE  loading Kokoro"
    assert snapshot["log"][-1]["subsystem"] == "audio"
    assert "neural_ready" in snapshot
    assert "neural_failed" in snapshot


def test_is_supported_does_not_import_mlx():
    """Boot polls must not import mlx on the event loop or Kokoro deadlocks."""
    import sys

    neural_tts._mlx_ok = None
    blocked = {name: sys.modules[name] for name in list(sys.modules) if name.startswith("mlx")}
    for name in blocked:
        sys.modules[name] = None  # type: ignore[assignment]
    try:
        assert neural_tts.is_supported() in {True, False}
        assert neural_tts.is_supported() is neural_tts._mlx_ok
        assert neural_tts.is_supported() is neural_tts.is_supported()
    finally:
        for name, mod in blocked.items():
            sys.modules[name] = mod
        neural_tts._mlx_ok = None


@pytest.mark.asyncio
async def test_warm_up_flushes_queued_greeting(monkeypatch):
    flushed: list[str] = []

    async def on_ready(text: str) -> None:
        flushed.append(text)

    neural_tts.on_ready = on_ready
    neural_tts._pending_greeting = None
    neural_tts._warm = False
    neural_tts._model = object()
    neural_tts._load_failed = False
    neural_tts.queue_greeting("Good morning, Parth.")

    async def fake_ensure():
        return True

    async def fake_render(*_args, **_kwargs):
        return "audio"

    monkeypatch.setattr(neural_tts, "ensure_loaded", fake_ensure)
    monkeypatch.setattr(neural_tts, "_render", fake_render)
    try:
        await neural_tts.warm_up()
        assert neural_tts._warm is True
        assert flushed == ["Good morning, Parth."]
        assert neural_tts.has_pending() is False
    finally:
        neural_tts.on_ready = None
        neural_tts._pending_greeting = None
        neural_tts._warm = False
        neural_tts._model = None


@pytest.mark.asyncio
async def test_neural_only_greeting_queues_until_warm_loop(monkeypatch):
    from jarvis_orchestrator import main as orchestrator

    cfg = load_config()
    cfg.muted = False
    monkeypatch.setattr(orchestrator, "load_config", lambda: cfg)

    async def noop(*_args, **_kwargs):
        return None

    spoken: list[str] = []

    async def fake_tts_speak(text, *_args, **_kwargs):
        spoken.append(text)
        return True

    monkeypatch.setattr(orchestrator, "_broadcast", noop)
    monkeypatch.setattr(orchestrator.wake_service, "pause", noop)
    monkeypatch.setattr(orchestrator.wake_service, "resume", noop)
    monkeypatch.setattr(orchestrator.tts, "speak", fake_tts_speak)

    ready = {"value": False}
    monkeypatch.setattr(neural_tts, "is_ready", lambda: ready["value"])
    monkeypatch.setattr(neural_tts, "is_failed", lambda: False)
    monkeypatch.setattr(neural_tts, "is_supported", lambda: True)

    try:
        for iteration in range(8):
            spoken.clear()
            neural_tts._pending_greeting = None
            ready["value"] = False
            orchestrator._active_utterance = None

            result = await orchestrator.speak(
                orchestrator.SpeakRequest(text="Good morning, Parth.", neural_only=True)
            )
            assert result.get("queued") is True, iteration
            assert result.get("spoken") is False, iteration
            assert neural_tts.has_pending() is True, iteration

            ready["value"] = True
            pending = neural_tts.take_pending()
            flushed = await orchestrator.speak(
                orchestrator.SpeakRequest(text=pending, neural_only=True)
            )
            assert flushed.get("spoken") is True, iteration
            assert spoken == ["Good morning, Parth."], iteration
    finally:
        neural_tts._pending_greeting = None
        orchestrator._active_utterance = None
