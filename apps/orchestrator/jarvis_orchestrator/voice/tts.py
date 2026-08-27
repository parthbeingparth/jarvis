"""Speech synthesis for JARVIS.

Two engines sit behind `speak`. The default is on-device neural synthesis
(Kokoro via MLX), which sounds close to the character. The fallback is the
system `say` binary, used when MLX isn't available — still tuned with a lowered
pitch base and near-flat modulation, since the stock settings are too singsong.

Either way, synthesis happens outside the browser: Chromium suppresses speech
that isn't triggered by a user gesture, which would silence the launch greeting.
"""

from __future__ import annotations

import asyncio
import logging
import re
import shutil

from jarvis_core.config import load_config

from . import neural_tts

logger = logging.getLogger(__name__)

# Preferred in order. Premium and Enhanced variants are far more natural than
# the compact defaults, but macOS only installs them on request via
# System Settings > Accessibility > Spoken Content > Manage Voices.
PREFERRED_VOICES = [
    "Oliver (Premium)",
    "Oliver (Enhanced)",
    "Daniel (Premium)",
    "Daniel (Enhanced)",
    "Jamie (Premium)",
    "Jamie (Enhanced)",
    "Arthur",
    "Oliver",
    "Malcolm",
    "Daniel (English (UK))",
    "Daniel",
]

_resolved_voice: str | None = None
_voice_lookup_done = False
_installed_voices: list[dict[str, str]] = []
_current_process: asyncio.subprocess.Process | None = None
_lock = asyncio.Lock()
# Bumped by `stop`, so sentences queued behind the lock can tell that the reply
# they belong to has been abandoned rather than speaking over what comes next.
_generation = 0


def is_available() -> bool:
    return shutil.which("say") is not None


async def list_voices(refresh: bool = False) -> list[dict[str, str]]:
    """Enumerate installed voices as {name, locale, sample}."""
    global _installed_voices

    if _installed_voices and not refresh:
        return _installed_voices
    if not is_available():
        return []

    try:
        proc = await asyncio.create_subprocess_exec(
            "say", "-v", "?", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        stdout, _ = await proc.communicate()
    except Exception as exc:
        logger.warning("Could not enumerate system voices: %s", exc)
        return []

    voices: list[dict[str, str]] = []
    for line in stdout.decode(errors="replace").splitlines():
        # Format: "Name (Variant)  locale  # sample sentence". The gap before the
        # locale is sometimes a single space, so split on '#' and take the last
        # token of the head rather than matching on run-length whitespace.
        head, sep, sample = line.partition("#")
        if not sep:
            continue
        parts = head.rstrip().rsplit(None, 1)
        if len(parts) != 2:
            continue
        name, locale = parts[0].strip(), parts[1].strip()
        if not re.fullmatch(r"[a-z]{2,3}(_[A-Za-z]+)?", locale):
            continue
        voices.append({"name": name, "locale": locale, "sample": sample.strip()})

    # Deduplicate while preserving order
    seen: set[str] = set()
    _installed_voices = [
        v for v in voices if not (v["name"] in seen or seen.add(v["name"]))
    ]
    return _installed_voices


async def resolve_voice() -> str | None:
    """Return the configured voice, or the best installed British voice."""
    global _resolved_voice, _voice_lookup_done

    configured = load_config().voice
    if configured:
        return configured

    if _voice_lookup_done:
        return _resolved_voice
    _voice_lookup_done = True

    installed = {v["name"] for v in await list_voices()}
    for candidate in PREFERRED_VOICES:
        if candidate in installed:
            _resolved_voice = candidate
            break

    logger.info("TTS voice selected: %s", _resolved_voice or "system default")
    return _resolved_voice


def invalidate_voice_cache() -> None:
    global _voice_lookup_done, _resolved_voice
    _voice_lookup_done = False
    _resolved_voice = None


def _strip_speech_commands(text: str) -> str:
    """Remove any `[[...]]` so user text can't inject speech commands."""
    return re.sub(r"\[\[.*?\]\]", "", text)


# Sentence end, but not a decimal point or a common abbreviation
_SENTENCE_END = re.compile(r"(?<![0-9])[.!?][\"')\]]*(?=\s)")


def take_complete_sentences(buffer: str, minimum: int = 15) -> tuple[list[str], str]:
    """Pull finished sentences out of partially generated text.

    Returns the sentences ready to speak and whatever is left over. Fragments
    shorter than `minimum` are held back, so a stray "Ah." isn't spoken alone
    while the rest of the clause is still arriving.
    """
    sentences: list[str] = []
    remainder = buffer

    while True:
        match = _SENTENCE_END.search(remainder)
        if not match:
            break
        end = match.end()
        candidate = remainder[:end].strip()
        if len(candidate) < minimum:
            break
        sentences.append(candidate)
        remainder = remainder[end:].lstrip()

    return sentences, remainder


async def stop() -> None:
    """Interrupt any in-flight utterance, on either engine.

    This also abandons the remainder of a streamed reply, not merely the sentence
    being spoken at this instant.
    """
    global _current_process, _generation
    _generation += 1
    await neural_tts.stop()
    proc = _current_process
    if proc and proc.returncode is None:
        try:
            proc.terminate()
            await proc.wait()
        except ProcessLookupError:
            pass
    _current_process = None


async def active_engine() -> str:
    """Which engine `speak` will actually use right now."""
    if load_config().voice_engine == "neural" and await neural_tts.ensure_loaded():
        return "neural"
    return "system"


def ready_engine() -> str:
    """Which engine can begin speaking this instant, without loading anything.

    The neural voice takes about ten seconds to become usable after launch. The
    greeting is meant to land with the window, so while that load is still in
    flight this reports the system voice rather than holding the line back.
    """
    if load_config().voice_engine == "neural" and neural_tts.is_ready():
        return "neural"
    return "system"


async def speak(
    text: str,
    voice: str | None = None,
    engine: str | None = None,
    interrupt: bool = True,
    split: bool = True,
    allow_system_fallback: bool = True,
) -> bool:
    """Speak `text` aloud.

    By default this replaces any utterance in progress. Pass `interrupt=False` to
    queue behind it, which is how a streamed reply is spoken a sentence at a time.

    `split` is forwarded to the neural engine. The greeting is spoken as one
    chunk so it does not skip between sentences.
    """
    global _current_process

    cleaned = _strip_speech_commands(text).strip()
    if not cleaned:
        return False

    # Both engines, always, before choosing which one will talk. Neural interrupt
    # used to leave `say` running, so a remount could play both at once.
    token = _generation
    if interrupt:
        await stop()
        token = _generation

    config = load_config()
    if (engine or config.voice_engine) == "neural":
        # `voice` names differ between engines, so only forward Kokoro voices
        neural_voice = voice if voice and voice.startswith(("bm_", "bf_", "am_", "af_")) else None
        if await neural_tts.speak(
            cleaned, voice=neural_voice, interrupt=False, split=split
        ):
            return True
        if not allow_system_fallback:
            return False
        logger.info("Neural TTS unavailable for this utterance; using system voice")

    if not is_available():
        return False
    prosody = f"[[pbas {config.voice_pitch}]][[pmod {config.voice_modulation}]]"

    # A Kokoro voice name means nothing to `say`, so drop it on fallback
    system_voice = None if voice and voice.startswith(("bm_", "bf_", "am_", "af_")) else voice

    async with _lock:
        if token != _generation:
            return False
        selected = system_voice or await resolve_voice()
        args = ["say", "-r", str(config.voice_rate)]
        if selected:
            args += ["-v", selected]
        args.append(f"{prosody}{cleaned}")

        try:
            _current_process = await asyncio.create_subprocess_exec(
                *args, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
            )
        except Exception as exc:
            logger.error("TTS failed to start: %s", exc)
            return False

    proc = _current_process
    try:
        await proc.wait()
    except asyncio.CancelledError:
        await stop()
        raise
    return True
