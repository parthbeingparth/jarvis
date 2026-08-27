"""Always-on, entirely local wake-word coordinator.

The resident Swift SpeechAnalyzer service already owns the microphone, VAD, and
on-device recognizer. Reusing it for phrase spotting avoids running a second
audio engine beside it (which causes device contention on macOS) and avoids a
licensed wake-word SDK. Ambient utterances are discarded unless they contain
the configured wake phrase; nothing leaves the machine.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable

from jarvis_core.config import load_config

from . import stt

logger = logging.getLogger(__name__)

EventHandler = Callable[[dict], Awaitable[None]]
CommandHandler = Callable[[str], Awaitable[None]]

# On-device English models often render "Jarvis" as a nearby word. These are
# accepted only with an attention prefix ("hey", "hi", …) except for close
# spellings of the name itself.
_JARVIS_CLOSE = {"jarvis", "jarvus", "jarvez", "javis", "charvis", "jarvish"}
_JARVIS_LOOSE = {"generous", "harvest", "harvey", "harveys"}
_ATTENTION = {"hey", "hi", "ok", "okay", "yo", "its"}


def _folded_words(transcript: str) -> list[str]:
    text = transcript.lower().replace("'", "")
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    text = re.sub(r"\bjar\s+vis\b", "jarvis", text)
    return text.split()


def _command_after_jarvis_alias(transcript: str) -> str | None:
    tokens = _folded_words(transcript)
    for index, token in enumerate(tokens):
        close = token in _JARVIS_CLOSE
        loose = token in _JARVIS_LOOSE
        if not close and not loose:
            continue
        prev = tokens[index - 1] if index else ""
        attended = prev in _ATTENTION
        if loose and not attended:
            continue
        if close and index > 0 and not attended:
            continue
        return " ".join(tokens[index + 1 :])
    return None


def command_after_wake(transcript: str, wake_word: str) -> str | None:
    """Return the command following the wake phrase, or None if it was absent."""
    text = " ".join(transcript.strip().split())
    phrase = " ".join(wake_word.strip().split())
    if not text or not phrase:
        return None

    # Speech transcription varies punctuation and occasionally drops "hey".
    # The configured phrase remains authoritative, but "JARVIS" alone is an
    # accepted fallback when the default "hey JARVIS" is selected.
    words = phrase.split()
    separator = r"[\s,.:;!?-]+"
    full_phrase = separator.join(re.escape(word) for word in words)
    # The full configured phrase may follow unrelated room speech accumulated in
    # the same recognition window. A bare "JARVIS" remains start-only, otherwise
    # ordinary sentences such as "ask Jarvis later" become false activations.
    match = re.search(
        rf"(?:^|\b){full_phrase}(?:\b|$)[\s,.:;!?-]*(.*)$",
        text,
        flags=re.IGNORECASE,
    )
    if (
        match is None
        and len(words) > 1
        and words[0].lower() in {"hey", "ok", "okay"}
    ):
        short_phrase = separator.join(re.escape(word) for word in words[1:])
        match = re.search(
            rf"^\s*{short_phrase}(?:\b|$)[\s,.:;!?-]*(.*)$",
            text,
            flags=re.IGNORECASE,
        )
    if match is not None:
        return match.group(1).strip()
    if phrase.lower() in {"hey jarvis", "jarvis"}:
        alias = _command_after_jarvis_alias(text)
        if alias is not None:
            return alias
    return None


class WakeWordService:
    """Runs phrase spotting until paused by push-to-talk or JARVIS speech."""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._active = asyncio.Event()
        self._pause_depth = 0
        self._state_lock = asyncio.Lock()
        self._on_event: EventHandler | None = None
        self._on_command: CommandHandler | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def paused(self) -> bool:
        return self._pause_depth > 0

    async def start(
        self,
        on_event: EventHandler,
        on_command: CommandHandler,
    ) -> None:
        self._on_event = on_event
        self._on_command = on_command
        if self.running:
            self._active.set()
            return
        self._active.set()
        self._task = asyncio.create_task(self._run(), name="jarvis-wake-word")
        logger.info("Wake-word service started")

    async def stop(self) -> None:
        self._active.clear()
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await stt.cancel_listening()
            await asyncio.gather(task, return_exceptions=True)
        logger.info("Wake-word service stopped")

    async def pause(self) -> None:
        async with self._state_lock:
            self._pause_depth += 1
            if self._pause_depth == 1:
                self._active.clear()
                await stt.cancel_listening()

    async def resume(self) -> None:
        async with self._state_lock:
            self._pause_depth = max(0, self._pause_depth - 1)
            if self._pause_depth == 0 and load_config().always_on_wake_enabled:
                self._active.set()

    async def set_enabled(self, enabled: bool) -> None:
        if enabled and self._pause_depth == 0:
            self._active.set()
        else:
            self._active.clear()
            await stt.cancel_listening()

    async def _emit(self, event: dict) -> None:
        if self._on_event is not None:
            await self._on_event(event)

    async def _run(self) -> None:
        while True:
            try:
                await self._active.wait()
                config = load_config()
                if not config.always_on_wake_enabled:
                    self._active.clear()
                    continue

                # Partials are streamed only from the point the wake phrase is
                # recognized, so the HUD shows the command forming while it is
                # still being spoken instead of waiting for finalization, and
                # ambient speech is never displayed.
                spotted: float | None = None

                async def ambient_partial(text: str) -> None:
                    nonlocal spotted
                    tail = command_after_wake(text, config.wake_word)
                    if tail is None:
                        return
                    if spotted is None:
                        spotted = time.perf_counter()
                        await self._emit(
                            {"type": "voice_state", "state": "wake_detected"}
                        )
                    await self._emit({"type": "transcript_partial", "text": tail})

                result = await stt.listen(
                    timeout=45.0, on_partial=ambient_partial, mode="wake"
                )
                if spotted is not None:
                    await self._emit({"type": "transcript_partial", "text": ""})
                    logger.info(
                        "wake: %.0fms from phrase recognized to final transcript",
                        (time.perf_counter() - spotted) * 1000,
                    )
                if not self._active.is_set():
                    continue
                transcript = (result.get("transcript") or "").strip()
                if not transcript:
                    reason = result.get("reason")
                    if reason and reason != "no speech detected":
                        logger.warning("Wake capture ended: %s", reason)
                    await asyncio.sleep(0.1)
                    continue

                # Ambient speech is deliberately not written to normal logs.
                logger.debug("Wake capture produced an on-device transcript")
                command = command_after_wake(transcript, config.wake_word)
                if command is None:
                    logger.info("Wake discarded (no phrase): %s", transcript[:160])
                    continue

                logger.info("Wake phrase detected")
                if spotted is None:
                    await self._emit({"type": "voice_state", "state": "wake_detected"})

                if not command:
                    await self._emit({"type": "voice_state", "state": "listening"})

                    async def partial(text: str) -> None:
                        await self._emit({"type": "transcript_partial", "text": text})

                    follow_up = await stt.listen(timeout=18.0, on_partial=partial)
                    command = (follow_up.get("transcript") or "").strip()
                    await self._emit({"type": "transcript_partial", "text": ""})

                if not command:
                    await self._emit({"type": "voice_state", "state": "idle"})
                    continue

                await self._emit({"type": "voice_state", "state": "processing"})
                await self._emit(
                    {"type": "transcript", "text": command, "partial": False}
                )
                if self._on_command is not None:
                    await self._on_command(command)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Wake-word loop failed; retrying")
                await asyncio.sleep(1.0)
