"""FastAPI orchestrator — WebSocket hub and REST API."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from jarvis_core.config import load_config, save_config, JarvisConfig
from jarvis_core.persona import (
    FIRST_RUN_GREETING,
    build_greeting,
    build_onboarding_confirmation,
    working_line,
)
from jarvis_orchestrator.agent.loop import AgentLoop
from jarvis_orchestrator.agent.graph import wants_tools
from jarvis_orchestrator.boot import emit_boot_log, probe_boot
from jarvis_orchestrator import boot as boot_mod
from jarvis_orchestrator.capabilities.catalog import list_public
from jarvis_orchestrator.health.monitor import HealthMonitor
from jarvis_orchestrator.llm import router
from jarvis_orchestrator.voice import audio_focus, neural_tts, stt, tts
from jarvis_orchestrator.voice.wake import WakeWordService
from jarvis_orchestrator.watch.our import (
    active_alerts,
    in_startup_quiet,
    set_handlers,
    start_our,
    stop_our,
)
from jarvis_orchestrator.watch.permissions import open_settings, snapshot as permissions_snapshot
from jarvis_orchestrator.watch.preflight import run_preflight


# Uvicorn only installs handlers on its own loggers, so without this every
# logger.info in the voice and agent modules went nowhere. Their output belongs
# in orchestrator.log alongside uvicorn's, which is where stdout is pointed.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)

logger = logging.getLogger(__name__)

agent = AgentLoop()
health_monitor = HealthMonitor()
connected_clients: set[WebSocket] = set()
wake_service = WakeWordService()
_speak_guard = asyncio.Lock()
_active_utterance: str | None = None
_FOLLOWUP_CUE = re.compile(
    r"\b("
    r"would you like|should i|shall i|do you want|"
    r"anything else|what(?: would)? you like|let me know|tell me"
    r")\b",
    re.IGNORECASE,
)


async def _broadcast_speech_envelope(frames: list[float], hop_ms: int) -> None:
    """Hand the HUD the loudness of the line just as it begins playing."""
    await _broadcast({"type": "speech_envelope", "frames": frames, "hop_ms": hop_ms})


async def _our_speak(text: str) -> None:
    if in_startup_quiet():
        return
    await wake_service.pause()
    await tts.stop()
    await _broadcast({"type": "voice_state", "state": "speaking"})
    await _broadcast({"type": "subtitle", "text": text})
    try:
        await tts.speak(text, interrupt=False)
    finally:
        await _broadcast({"type": "subtitle", "text": ""})
        await _broadcast({"type": "voice_state", "state": "idle"})
        await wake_service.resume()


@asynccontextmanager
async def lifespan(app: FastAPI):
    neural_tts.on_playback = _broadcast_speech_envelope
    set_notifier(_broadcast)
    set_handlers(_broadcast, _our_speak)
    asyncio.create_task(_health_broadcast_loop())
    # These functions internally create_task; awaiting them adds no ordering
    # guarantee and just delays the lifespan yield. Fire-and-forget so uvicorn
    # signals ready as soon as possible.
    await start_agent_worker()  # keep awaited: creates the SQLite table
    asyncio.create_task(start_supervisor())
    asyncio.create_task(start_our())
    boot_mod.on_boot_log = _broadcast_boot_log
    neural_tts.on_ready = _flush_queued_greeting
    asyncio.create_task(_announce_boot())
    # Loading the neural voice can take a minute; never block /api/speak on it.
    # The greeting is queued and flushed from warm_up via on_ready.
    if load_config().voice_engine == "neural":
        asyncio.create_task(_warm_neural())
    else:
        asyncio.create_task(emit_boot_log("VOICE  system engine selected", "audio"))
    # Same for recognition: bringing the recognizer up on first use cost about a
    # second, which clipped the beginning of whatever the user said
    asyncio.create_task(_start_voice_services())
    asyncio.create_task(_keep_models_warm())
    asyncio.create_task(_precompile_agents())
    try:
        yield
    finally:
        set_notifier(None)
        set_handlers(None, None)
        boot_mod.on_boot_log = None
        neural_tts.on_ready = None
        await stop_our()
        await wake_service.stop()
        await stop_agent_worker()
        await stop_supervisor()


async def _broadcast_boot_log(entry: dict[str, Any]) -> None:
    await _broadcast({"type": "boot_log", **entry})


async def _flush_queued_greeting(text: str) -> None:
    await speak(SpeakRequest(text=text, neural_only=True))


async def _announce_boot() -> None:
    await emit_boot_log("ORCHESTRATOR  runtime online", "core")
    await emit_boot_log("BUS  health monitor armed", "core")
    try:
        from jarvis_orchestrator.llm.ollama_client import OllamaClient

        await emit_boot_log("INFERENCE  contacting local Ollama", "ai")
        client = OllamaClient()
        if await client.is_available():
            models = await client.list_models()
            await emit_boot_log(f"INFERENCE  {len(models)} model(s) resident", "ai")
        else:
            await emit_boot_log("INFERENCE  Ollama unreachable", "ai")
    except Exception:
        await emit_boot_log("INFERENCE  probe failed", "ai")
    try:
        caps = await list_public()
        live = sum(1 for item in caps if item["status"] == "live")
        auth = sum(1 for item in caps if item["status"] == "needs_auth")
        await emit_boot_log(f"CAPABILITIES  {live} live · {auth} awaiting auth", "cap")
        for cap in caps:
            label = str(cap.get("name") or cap.get("id") or "skill").upper()
            if cap["status"] == "live":
                await emit_boot_log(f"{label}  online", "cap")
            elif cap["status"] == "needs_auth":
                await emit_boot_log(f"{label}  awaiting authorization", "cap")
    except Exception:
        pass


async def _warm_neural() -> None:
    config = load_config()
    await emit_boot_log(f"VOICE  loading {config.neural_model}", "audio")

    async def _beats() -> None:
        while not neural_tts.is_ready() and not neural_tts.is_failed():
            elapsed = neural_tts.load_elapsed()
            if elapsed is not None:
                await emit_boot_log(f"VOICE  Kokoro still loading · {elapsed:.0f}s", "audio")
            await asyncio.sleep(5)

    beat = asyncio.create_task(_beats())
    try:
        await neural_tts.warm_up()
    finally:
        beat.cancel()
    if neural_tts.is_ready():
        await emit_boot_log(f"VOICE  {config.neural_voice} online", "audio")
    elif neural_tts.is_failed():
        await emit_boot_log("VOICE  neural engine failed to load", "audio")
    else:
        await emit_boot_log("VOICE  engine not ready", "audio")


async def _start_voice_services() -> None:
    await emit_boot_log("LISTEN  launching on-device recognizer", "stt")
    if not await stt.ensure_running():
        await emit_boot_log("LISTEN  recognizer unavailable", "stt")
        return
    await emit_boot_log("LISTEN  recognizer ready", "stt")
    config = load_config()
    if config.onboarding_complete and config.always_on_wake_enabled:
        await wake_service.start(_broadcast, _handle_wake_command)
        await emit_boot_log(f'WAKE  armed "{config.wake_word}"', "wake")
    else:
        await emit_boot_log("WAKE  standby", "wake")


async def _handle_wake_command(command: str) -> None:
    """Put a hands-free command through the same streamed path as the HUD."""
    logger.info("Dispatching hands-free command")
    await _converse(command, None, broadcast_reply=True)


async def _precompile_agents() -> None:
    """Build ChatOllama + LangGraph agents up front for both routes.

    First tool turn used to pay ~1–2 s for `bind_tools` + graph.compile() even
    once Ollama was warm. Doing it during boot pushes that cost off the user's
    critical path.
    """
    from jarvis_orchestrator.agent.graph import precompile_agents

    config = load_config()
    routes = [(config.quick_model, config.max_reply_tokens),
              (config.model, config.max_reply_tokens)]
    if config.fallback_model and config.fallback_model not in {config.quick_model, config.model}:
        routes.append((config.fallback_model, config.max_reply_tokens))
    try:
        # bound_tools + compile are synchronous but they hit ChatOllama's init
        # path which does a schema probe against Ollama. Run in the default
        # executor so we do not block the event loop.
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, precompile_agents, agent.memory, routes)
        logger.info("Precompiled agents: %s", [r[0] for r in routes])
    except Exception as exc:
        logger.warning("Agent precompile failed: %s", exc)


async def _keep_models_warm() -> None:
    """Hold both models resident on machines with room for both.

    Below 16 GB the deliberate model would evict the quick and the first small-
    talk turn after a tool call would pay the reload. On 16 GB+ we warm both up
    front so the first tool turn does not pay the 15–25 s Ollama load penalty.

    Kokoro/MLX loads the neural voice via mmap; loading a 9 GB Ollama model at
    the same time thrashes RAM and pushes Kokoro from ~0.5 s to 90+ s. Hold the
    deliberate model until the first neural utterance has actually rendered (or
    a hard 45 s deadline), then warm gemma in the background. Waiting on
    `is_ready()` was not enough: that flips before the first render, which is
    the expensive one — pipeline build, voice load and Metal compile — so gemma
    still landed on top of the greeting.
    """
    from jarvis_core.model_selector import detect_ram_gb

    config = load_config()
    ram = detect_ram_gb()
    both = ram >= 16 and config.model != config.quick_model

    # Warm the quick model straight away — it's small, so it doesn't compete
    # meaningfully with Kokoro's mmap paging.
    try:
        await agent.ollama.warm([config.quick_model])
    except Exception:
        pass

    if both:
        started = asyncio.get_running_loop().time()
        deadline = started + 45.0
        while asyncio.get_running_loop().time() < deadline:
            if neural_tts.has_rendered() or neural_tts.is_failed():
                break
            await asyncio.sleep(0.5)
        waited = asyncio.get_running_loop().time() - started
        logger.info(
            "Warming %s after %.1fs (first utterance rendered=%s)",
            config.model,
            waited,
            neural_tts.has_rendered(),
        )
        try:
            await agent.ollama.warm([config.model])
        except Exception:
            pass

    while True:
        try:
            targets = [config.quick_model, config.model] if both else None
            await agent.ollama.warm(targets)
        except Exception:
            pass
        await asyncio.sleep(600)


app = FastAPI(title="JARVIS Orchestrator", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    # This process can eventually expose Keychain-backed integrations. Never
    # allow arbitrary websites to call localhost APIs from a browser.
    allow_origins=["jarvis://app", "http://localhost:5174", "http://127.0.0.1:5174"],
    allow_origin_regex=r"^https?://(?:localhost|127\.0\.0\.1)(?::\d+)?$",
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None


class OnboardingRequest(BaseModel):
    user_name: str


class ConfigUpdate(BaseModel):
    user_name: str | None = None
    model: str | None = None
    onboarding_complete: bool | None = None
    muted: bool | None = None
    workshop_path: str | None = None
    jarvis_repo: str | None = None


class MuteRequest(BaseModel):
    muted: bool


class SpeakRequest(BaseModel):
    text: str
    neural_only: bool = False


class ListenRequest(BaseModel):
    timeout: float = 12.0
    locale: str | None = None


class WakeConfigUpdate(BaseModel):
    enabled: bool | None = None
    wake_word: str | None = None
    sensitivity: float | None = None


class VoiceConfigUpdate(BaseModel):
    engine: str | None = None
    voice: str | None = None
    speed: float | None = None
    rate: int | None = None
    pitch: int | None = None
    modulation: int | None = None
    preview: str | None = None


class VoicePreviewRequest(BaseModel):
    text: str = "Good evening. All systems are online and at your disposal."
    voice: str | None = None
    engine: str | None = None


@app.get("/api/health")
async def health():
    status = await health_monitor.check()
    return status.to_dict()


@app.get("/api/preflight")
async def preflight():
    """Launch readiness: Python deps, voice stack, and inference."""
    return await run_preflight()


@app.get("/api/permissions")
async def permissions_status():
    """Current macOS TCC grants. Does not show new dialogs."""
    return await permissions_snapshot(prompt=False)


@app.post("/api/permissions/request")
async def permissions_request():
    """Show every pending permission dialog, then return current grants."""
    return await permissions_snapshot(prompt=True)


class PermissionOpenRequest(BaseModel):
    id: str | None = None


@app.post("/api/permissions/open")
async def permissions_open(body: PermissionOpenRequest):
    return await open_settings(body.id)


@app.get("/api/our/status")
async def our_status():
    """OUR — Ongoing Reliability Watch: active alerts from logs and probes."""
    return {"alerts": active_alerts(), "watching": True}


@app.get("/api/config")
async def get_config():
    config = load_config()
    return config.to_dict()


@app.post("/api/config")
async def update_config(body: ConfigUpdate):
    config = load_config()
    if body.user_name is not None:
        config.user_name = body.user_name
        agent.sessions.set_user_name("default", body.user_name)
    if body.model is not None:
        config.model = body.model
    if body.onboarding_complete is not None:
        config.onboarding_complete = body.onboarding_complete
    if body.muted is not None:
        config.muted = body.muted
    if body.workshop_path is not None:
        config.workshop_path = body.workshop_path.strip() or None
    if body.jarvis_repo is not None:
        config.jarvis_repo = body.jarvis_repo.strip() or None
    save_config(config)
    return config.to_dict()


@app.get("/api/boot")
async def boot_sequence():
    snapshot = await probe_boot()
    return snapshot


@app.get("/api/onboarding/greeting")
async def onboarding_greeting():
    config = load_config()
    if config.onboarding_complete:
        return {
            "greeting": build_greeting(config.user_name),
            "complete": True,
            "user_name": config.user_name,
        }
    return {"greeting": FIRST_RUN_GREETING, "complete": False, "user_name": None}


@app.post("/api/onboarding")
async def complete_onboarding(body: OnboardingRequest):
    config = load_config()
    config.user_name = body.user_name.strip()
    config.onboarding_complete = True
    save_config(config)
    agent.sessions.set_user_name("default", config.user_name)
    greeting = build_onboarding_confirmation(config.user_name)
    await _broadcast({"type": "onboarding_complete", "user_name": config.user_name, "greeting": greeting})
    if config.always_on_wake_enabled:
        await wake_service.start(_broadcast, _handle_wake_command)
    return {"success": True, "greeting": greeting}


def _name_from_transcript(transcript: str) -> str:
    """Extract a spoken name while leaving confirmation to the user."""
    cleaned = transcript.strip().strip(" .?!,")
    lowered = cleaned.lower()
    for prefix in (
        "my name is ",
        "you can call me ",
        "please call me ",
        "call me ",
        "i am ",
        "i'm ",
    ):
        if lowered.startswith(prefix):
            cleaned = cleaned[len(prefix):].strip(" .?!,")
            break
    # Names are short; refusing a sentence prevents accidental storage of the
    # recognizer's trailing commentary as identity.
    return " ".join(cleaned.split()[:4])


@app.post("/api/onboarding/listen")
async def listen_for_name(body: ListenRequest):
    """Capture a name by voice and return it for visible user confirmation."""
    await wake_service.pause()
    await tts.stop()
    await _broadcast({"type": "voice_state", "state": "listening"})

    async def on_partial(text: str) -> None:
        await _broadcast({"type": "transcript_partial", "text": text})

    try:
        result = await stt.listen(
            timeout=body.timeout, locale=body.locale, on_partial=on_partial
        )
        transcript = (result.get("transcript") or "").strip()
        if not transcript:
            return result
        name = _name_from_transcript(transcript)
        if not name:
            return {"transcript": transcript, "name": None, "reason": "name not understood"}
        return {"transcript": transcript, "name": name, "reason": None}
    finally:
        await _broadcast({"type": "transcript_partial", "text": ""})
        await _broadcast({"type": "voice_state", "state": "idle"})
        await wake_service.resume()


@app.post("/api/speak")
async def speak(body: SpeakRequest):
    """Speak text on-device, driving the HUD's voice state while it plays.

    The greeting is spoken as one chunk. A second call with the same text while
    the first is still playing is ignored, so StrictMode cannot start a second
    engine over the first.
    """
    global _active_utterance

    cleaned = body.text.strip()
    if not cleaned:
        return {"spoken": False, "reason": "empty"}

    config = load_config()
    if config.muted:
        return {"spoken": False, "reason": "muted", "muted": True}

    logger.info(
        "Speak request neural_only=%s ready=%s (%d chars)",
        body.neural_only,
        neural_tts.is_ready(),
        len(cleaned),
    )

    # Never hold this HTTP request on Kokoro load. Queue the launch greeting and
    # let warm_up flush it through on_ready once Daniel can actually speak.
    if body.neural_only and not neural_tts.is_ready():
        if neural_tts.is_failed() or not neural_tts.is_supported():
            logger.error("Speak dropped: neural unavailable (failed=%s supported=%s)", neural_tts.is_failed(), neural_tts.is_supported())
            return {"spoken": False, "reason": "neural unavailable", "engine": "neural"}
        neural_tts.queue_greeting(cleaned)
        if not neural_tts.is_ready():
            logger.info("Speak queued until Kokoro is ready")
            await emit_boot_log("VOICE  greeting queued — engine warming", "audio")
            return {
                "spoken": False,
                "queued": True,
                "reason": "neural warming",
                "engine": "neural",
            }
        neural_tts.take_pending()

    async with _speak_guard:
        if _active_utterance == cleaned:
            return {"spoken": True, "reason": "already speaking", "deduped": True}
        _active_utterance = cleaned

    await wake_service.pause()
    engine = "neural" if body.neural_only else tts.ready_engine()
    if engine == "system" and not tts.is_available():
        async with _speak_guard:
            if _active_utterance == cleaned:
                _active_utterance = None
        await wake_service.resume()
        return {"spoken": False, "reason": "no voice available"}

    voice = config.neural_voice if engine == "neural" else await tts.resolve_voice()

    await _broadcast({"type": "voice_state", "state": "speaking"})
    await _broadcast({"type": "subtitle", "text": cleaned})
    try:
        spoken = await tts.speak(
            cleaned,
            voice=voice,
            engine=engine,
            split=False,
            allow_system_fallback=not body.neural_only,
        )
    finally:
        async with _speak_guard:
            if _active_utterance == cleaned:
                _active_utterance = None
        await _broadcast({"type": "subtitle", "text": ""})
        await _broadcast({"type": "voice_state", "state": "idle"})
        await wake_service.resume()
    reason = None
    if not spoken:
        reason = "neural unavailable" if body.neural_only else "voice unavailable"
    logger.info("Speak finished spoken=%s engine=%s voice=%s reason=%s", spoken, engine, voice, reason)
    return {"spoken": spoken, "engine": engine, "voice": voice, "reason": reason}


@app.post("/api/mute")
async def set_mute(body: MuteRequest):
    config = load_config()
    config.muted = body.muted
    save_config(config)
    if body.muted:
        await tts.stop()
        await _broadcast({"type": "voice_state", "state": "idle"})
    await _broadcast({"type": "muted", "muted": body.muted})
    return {"muted": config.muted}


@app.get("/api/capabilities")
async def capabilities():
    listing = await list_public()
    live = sum(1 for item in listing if item["status"] == "live")
    return {"capabilities": listing, "live": live, "registered": len(listing)}


@app.get("/api/self-dev/status")
async def self_dev_status():
    from jarvis_orchestrator.self_dev import latest_task

    return {"task": latest_task()}


@app.post("/api/speak/stop")
async def stop_speaking():
    await tts.stop()
    await _broadcast({"type": "voice_state", "state": "idle"})
    return {"stopped": True}


@app.post("/api/listen")
async def listen(body: ListenRequest):
    """Capture one utterance, streaming the text to the HUD as it firms up."""
    await wake_service.pause()
    # Silence JARVIS first. The microphone hears the speakers, so listening while
    # he talks transcribes his own reply back as if the user had said it.
    await tts.stop()
    # Duck Spotify so music doesn't drown the user's voice. No-op if Spotify
    # isn't playing.
    await audio_focus.duck()

    await _broadcast({"type": "voice_state", "state": "listening"})

    async def on_partial(text: str) -> None:
        await _broadcast({"type": "transcript_partial", "text": text})

    try:
        result = await stt.listen(
            timeout=body.timeout, locale=body.locale, on_partial=on_partial
        )
    finally:
        await audio_focus.restore()
        await _broadcast({"type": "transcript_partial", "text": ""})
        await _broadcast({"type": "voice_state", "state": "idle"})
        await wake_service.resume()

    # When the mic gave us nothing, tell the user out loud — a silent HUD flash
    # after they clicked mic feels broken. Speak it via the neural engine on the
    # same code path a normal reply uses.
    if not (result.get("transcript") or "").strip():
        reason = (result.get("reason") or "").lower()
        if "timed out" in reason or "did not respond" in reason:
            phrase = "I'm still listening, sir. Try again when you're ready."
        elif "unavailable" in reason or "closed the connection" in reason:
            phrase = "Speech recognition is unavailable right now, sir."
        else:
            phrase = "I didn't catch that, sir."
        asyncio.create_task(_our_speak(phrase))

    return result


@app.post("/api/listen/stop")
async def stop_listening():
    """End the current utterance now, for push-to-talk release."""
    await stt.stop_listening()
    return {"stopped": True}


@app.get("/api/voice/status")
async def voice_status():
    """Reports whether the voice stack is usable, for HUD diagnostics."""
    config = load_config()
    return {
        "engine": config.voice_engine,
        "active_engine": await tts.active_engine(),
        "neural_supported": neural_tts.is_supported(),
        "neural_voice": config.neural_voice,
        "neural_speed": config.neural_speed,
        "tts_available": tts.is_available(),
        "tts_voice": await tts.resolve_voice(),
        "rate": config.voice_rate,
        "pitch": config.voice_pitch,
        "modulation": config.voice_modulation,
        "stt_available": stt.is_available(),
        "stt_binary": stt.binary_path(),
        "stt_service": await stt.status(),
        "wake": {
            "enabled": config.always_on_wake_enabled,
            "running": wake_service.running,
            "paused": wake_service.paused,
            "wake_word": config.wake_word,
            "sensitivity": config.wake_word_sensitivity,
        },
    }


@app.get("/api/wake/status")
async def wake_status():
    config = load_config()
    return {
        "enabled": config.always_on_wake_enabled,
        "running": wake_service.running,
        "paused": wake_service.paused,
        "wake_word": config.wake_word,
        "sensitivity": config.wake_word_sensitivity,
    }


@app.post("/api/wake/config")
async def update_wake_config(body: WakeConfigUpdate):
    config = load_config()
    if body.wake_word is not None and body.wake_word.strip():
        config.wake_word = " ".join(body.wake_word.strip().lower().split())
    if body.sensitivity is not None:
        config.wake_word_sensitivity = min(1.0, max(0.0, body.sensitivity))
    if body.enabled is not None:
        config.always_on_wake_enabled = body.enabled
    save_config(config)

    if config.always_on_wake_enabled and config.onboarding_complete:
        await wake_service.start(_broadcast, _handle_wake_command)
        await wake_service.set_enabled(True)
    else:
        await wake_service.set_enabled(False)
    return await wake_status()


@app.get("/api/voice/voices")
async def list_voices(locale: str | None = None):
    """Available voices for both engines."""
    system_voices = await tts.list_voices(refresh=True)
    if locale:
        system_voices = [
            v for v in system_voices if v["locale"].lower().startswith(locale.lower())
        ]
    config = load_config()
    return {
        "engine": config.voice_engine,
        "neural_voices": neural_tts.BRITISH_MALE_VOICES,
        "neural_selected": config.neural_voice,
        "voices": system_voices,
        "selected": await tts.resolve_voice(),
    }


@app.post("/api/voice/config")
async def set_voice_config(body: VoiceConfigUpdate):
    """Change the engine, voice and prosody, then persist it."""
    config = load_config()
    if body.engine is not None:
        config.voice_engine = body.engine
    if body.voice is not None:
        # Kokoro voice ids are prefixed by accent and gender
        if body.voice.startswith(("bm_", "bf_", "am_", "af_")):
            config.neural_voice = body.voice
        else:
            config.voice = body.voice or None
    if body.speed is not None:
        config.neural_speed = body.speed
    if body.rate is not None:
        config.voice_rate = body.rate
    if body.pitch is not None:
        config.voice_pitch = body.pitch
    if body.modulation is not None:
        config.voice_modulation = body.modulation
    save_config(config)
    tts.invalidate_voice_cache()

    if body.preview:
        asyncio.create_task(tts.speak(body.preview))

    return {
        "engine": config.voice_engine,
        "neural_voice": config.neural_voice,
        "neural_speed": config.neural_speed,
        "voice": await tts.resolve_voice(),
        "rate": config.voice_rate,
        "pitch": config.voice_pitch,
        "modulation": config.voice_modulation,
    }


@app.post("/api/voice/preview")
async def preview_voice(body: VoicePreviewRequest):
    """Speak a sample line, without persisting the voice it was spoken in."""
    spoken = await tts.speak(body.text, voice=body.voice, engine=body.engine)
    return {
        "spoken": spoken,
        "engine": await tts.active_engine(),
        "voice": body.voice or load_config().neural_voice,
    }


@app.post("/api/chat")
async def chat(body: ChatRequest):
    result = await agent.process_message(body.message, body.session_id)
    return result


@app.post("/api/converse")
async def converse(body: ChatRequest):
    """Answer aloud, speaking each sentence as soon as it has been generated.

    The HTTP response returns as soon as the text is ready. Speech continues in
    the background so the HUD can show the reply without waiting for the last
    word to be spoken — that wait was a large part of the perceived lag.
    """
    # The caller receives the reply in the response body and shows it itself, so
    # it must not also be broadcast: the HUD would then paint it twice.
    return await _converse(body.message, body.session_id, broadcast_reply=False)


def _wants_working_line(message: str) -> bool:
    """Cover speech for tool use or anything that will not answer instantly."""
    if wants_tools(message):
        return True
    return not router.choose(message, load_config().user_name).quick


async def _converse(
    message: str,
    session_id: str | None,
    *,
    broadcast_reply: bool,
) -> dict[str, Any]:
    started = time.perf_counter()
    await wake_service.pause()
    await tts.stop()
    silenced = time.perf_counter()
    muted = load_config().muted
    cover = _wants_working_line(message) and not muted
    spoken: list[asyncio.Task] = []
    collected: list[str] = []
    pending = ""
    speaking_started = False

    if cover:
        line = working_line(load_config().user_name)
        speaking_started = True
        await _broadcast({"type": "voice_state", "state": "speaking"})
        await _broadcast({"type": "subtitle", "text": line})
        spoken.append(asyncio.create_task(tts.speak(line, interrupt=False)))
    else:
        await _broadcast({"type": "voice_state", "state": "processing"})

    try:
        async for chunk in agent.stream_message(message, session_id):
            if not collected:
                logger.info(
                    "converse: silenced in %.0fms, first token at %.0fms",
                    (silenced - started) * 1000,
                    (time.perf_counter() - started) * 1000,
                )
            collected.append(chunk)
            pending += chunk
            await _broadcast({"type": "response_partial", "text": "".join(collected)})

            if load_config().muted:
                pending = ""
                continue

            sentences, pending = tts.take_complete_sentences(pending)
            for sentence in sentences:
                if load_config().muted:
                    continue
                if not speaking_started:
                    speaking_started = True
                    await _broadcast({"type": "voice_state", "state": "speaking"})
                spoken.append(asyncio.create_task(tts.speak(sentence, interrupt=False)))

        tail = pending.strip()
        if tail and not load_config().muted:
            if not speaking_started:
                await _broadcast({"type": "voice_state", "state": "speaking"})
            spoken.append(asyncio.create_task(tts.speak(tail, interrupt=False)))
    except Exception:
        await _broadcast({"type": "response_partial", "text": ""})
        await _broadcast({"type": "voice_state", "state": "idle"})
        await wake_service.resume()
        raise

    response_text = "".join(collected).strip()
    expects_input = _expects_follow_up(response_text)

    # Hands-free turns have no HTTP caller to paint the reply, so those alone are
    # pushed to every client.
    if broadcast_reply and response_text:
        await _broadcast(
            {
                "type": "chat_response",
                "response": response_text,
                "expects_input": expects_input,
            }
        )
    await _broadcast({"type": "expect_input", "value": expects_input})

    async def finish_speech() -> None:
        try:
            if spoken:
                await asyncio.gather(*spoken, return_exceptions=True)
        finally:
            await _broadcast({"type": "response_partial", "text": ""})
            await _broadcast({"type": "voice_state", "state": "idle"})
            await wake_service.resume()

    if spoken:
        asyncio.create_task(finish_speech())
    else:
        await _broadcast({"type": "response_partial", "text": ""})
        await _broadcast({"type": "voice_state", "state": "idle"})
        await wake_service.resume()

    return {"response": response_text, "expects_input": expects_input}


def _expects_follow_up(text: str) -> bool:
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    if cleaned.rstrip(' "\'').endswith("?"):
        return True
    return bool(_FOLLOWUP_CUE.search(cleaned))


@app.get("/api/tools")
async def list_tools():
    return agent.tools.list_tools()


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    connected_clients.add(ws)
    is_voice_client = False
    try:
        await ws.send_json({"type": "connected", "message": "JARVIS orchestrator online"})
        while True:
            data = await ws.receive_text()
            msg = json.loads(data)
            if msg.get("client") == "voice" or msg.get("type") == "voice_connect":
                is_voice_client = True
            await _handle_ws_message(ws, msg)
    except WebSocketDisconnect:
        pass
    finally:
        connected_clients.discard(ws)
        if is_voice_client:
            health_monitor.set_voice_connected(False)


async def _handle_ws_message(ws: WebSocket, msg: dict[str, Any]) -> None:
    msg_type = msg.get("type")

    if msg_type == "voice_connect":
        health_monitor.set_voice_connected(True)
        await ws.send_json({"type": "voice_ack", "status": "connected"})

    elif msg_type == "voice_state":
        await _broadcast({"type": "voice_state", "state": msg.get("state", "idle")})

    elif msg_type == "chat":
        result = await agent.process_message(msg.get("message", ""), msg.get("session_id"))
        await ws.send_json({"type": "chat_response", **result})

    elif msg_type == "transcript":
        await _broadcast({"type": "transcript", "text": msg.get("text", ""), "partial": msg.get("partial", False)})

    elif msg_type == "ping":
        await ws.send_json({"type": "pong"})


async def _broadcast(payload: dict[str, Any]) -> None:
    dead: list[WebSocket] = []
    for client in connected_clients:
        try:
            await client.send_json(payload)
        except Exception:
            dead.append(client)
    for d in dead:
        connected_clients.discard(d)


async def _health_broadcast_loop() -> None:
    """Push health, capabilities, and agent tasks over WS so the HUD stops polling.

    Before this loop the HUD polled `/api/capabilities` every 2.5 s and
    `/api/agents/tasks?limit=6` every 4 s per client — hundreds of requests per
    session for state that changes rarely. Now the orchestrator broadcasts a
    snapshot only when it differs from the previous one.
    """
    last_caps: str | None = None
    last_tasks: str | None = None
    while True:
        if connected_clients:
            status = await health_monitor.check()
            await _broadcast({"type": "health", "data": status.to_dict()})
            try:
                caps = await list_public()
                caps_json = json.dumps(caps, sort_keys=True)
                if caps_json != last_caps:
                    last_caps = caps_json
                    await _broadcast({"type": "capabilities", "capabilities": caps})
            except Exception:
                pass
            try:
                from jarvis_orchestrator.integrations.agent_registry import list_tasks_snapshot
                tasks = list_tasks_snapshot(limit=6)
                tasks_json = json.dumps(tasks, sort_keys=True)
                if tasks_json != last_tasks:
                    last_tasks = tasks_json
                    await _broadcast({"type": "agent_tasks", "tasks": tasks})
            except Exception:
                pass
        await asyncio.sleep(5)


# Local integrations, persistent agents, and supervised recovery
from jarvis_orchestrator.integrations.oauth_stub import oauth_router  # noqa: E402
from jarvis_orchestrator.integrations.agent_registry import (  # noqa: E402
    agent_router,
    start_agent_worker,
    stop_agent_worker,
)
from jarvis_orchestrator.integrations.auto_heal import (  # noqa: E402
    auto_heal_router,
    start_supervisor,
    stop_supervisor,
)
from jarvis_orchestrator.self_dev.tasks import set_notifier  # noqa: E402

app.include_router(oauth_router, prefix="/api/integrations")
app.include_router(agent_router, prefix="/api/agents")
app.include_router(auto_heal_router, prefix="/api/system")
