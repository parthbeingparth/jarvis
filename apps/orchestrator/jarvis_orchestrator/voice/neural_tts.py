"""Neural speech synthesis via Kokoro-82M on Apple Silicon (MLX).

The system `say` voices are formant-synthesised and sound artificial. Kokoro is
an 82M-parameter neural model that runs on the GPU through MLX at roughly 2.5x
realtime, which is fast enough to speak conversationally while staying entirely
on-device.

Generation is blocking and CPU/GPU bound, so it runs in worker threads. Output
is streamed a sentence at a time: the first sentence begins playing while later
ones are still rendering, which keeps the perceived delay to well under a second
even for long replies.
"""

from __future__ import annotations

import asyncio
import logging
import os
import platform
import re
import tempfile
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from jarvis_core.config import load_config

logger = logging.getLogger(__name__)

SAMPLE_RATE = 24000
LOAD_HEARTBEAT_SECONDS = 5.0

# Milliseconds of audio per loudness sample sent to the HUD. Fine enough for the
# core to move on individual syllables, coarse enough to stay a small message.
ENVELOPE_HOP_MS = 40

# Called with (frames, hop_ms) the instant a chunk starts playing, so the HUD can
# animate in step with the words actually being spoken.
EnvelopeHandler = Callable[[list[float], int], Awaitable[None]]
on_playback: EnvelopeHandler | None = None
# Fired once the engine can speak, with any greeting queued during load.
ReadyHandler = Callable[[str], Awaitable[None]]
on_ready: ReadyHandler | None = None

# British male voices, best-rated first. Kokoro's `b` pipeline covers these.
BRITISH_MALE_VOICES = ["bm_daniel", "bm_fable", "bm_lewis", "bm_george"]

_model: Any = None
_warm = False
# True once a first waveform exists. The first render is far more expensive than
# later ones (pipeline build, voice load, Metal kernel compile), so anything that
# competes for RAM has to stay out of the way until this flips, not merely until
# the weights are loaded.
_rendered = False
_load_failed = False
_mlx_ok: bool | None = None
_load_started_at: float | None = None
_load_lock = asyncio.Lock()
_play_lock = asyncio.Lock()
# MLX generation isn't thread-safe, so only one render runs at a time. Playback
# happens outside this lock, which is what lets the next chunk render early.
_render_lock = asyncio.Lock()
_player: asyncio.subprocess.Process | None = None
_generation = 0
_pending_greeting: str | None = None


def is_supported() -> bool:
    """True on Apple Silicon. Never imports MLX on the event loop.

    Importing mlx / mlx_audio here while `load_model` runs in a worker thread
    deadlocks Metal. Boot polls used to do that every 650ms, which is why the
    launch greeting queued and then never spoke.
    """
    global _mlx_ok
    if _mlx_ok is not None:
        return _mlx_ok
    _mlx_ok = platform.machine() in {"arm64", "aarch64"}
    return _mlx_ok


# The voice packs live in a second repo that KokoroPipeline snapshot_downloads
# on the first render, so both have to be cached before we can go offline.
VOICE_REPO_ID = "prince-canuma/Kokoro-82M"


def _hf_snapshot_dir(repo_id: str) -> Path | None:
    """The cached snapshot directory for a repo, or None if nothing is cached.

    Read straight off the cache layout rather than through `snapshot_download`:
    these repos were fetched with `allow_patterns`, so the Hub considers the
    snapshot "incomplete" and refuses to resolve it offline even though every
    file Kokoro needs is on disk.
    """
    from huggingface_hub.constants import HF_HUB_CACHE

    root = Path(HF_HUB_CACHE) / f"models--{repo_id.replace('/', '--')}"
    ref = root / "refs" / "main"
    if ref.is_file():
        candidate = root / "snapshots" / ref.read_text().strip()
        if candidate.is_dir():
            return candidate
    snapshots = sorted(p for p in (root / "snapshots").glob("*") if p.is_dir())
    return snapshots[-1] if snapshots else None


def _pin_hf_offline(model_id: str) -> Path | None:
    """Cut Hugging Face out of the speak path once the weights are on disk.

    `load_model` and KokoroPipeline both call `snapshot_download`, which reaches
    huggingface.co for revision metadata even when every file is cached. That
    request is normally 0.3s, but when the Hub is slow or half-reachable it
    hangs on the connect timeout: a boot that logged no HF response at all sat
    at "Neural TTS still loading" for 95s and the greeting never fired. Nothing
    about speaking needs the network, so pin the Hub to the local cache.

    Returns the local model directory when offline mode is on. If either repo
    is missing we leave the Hub reachable so it can still be fetched, but with
    short timeouts so a stall costs seconds instead of minutes.
    """
    import huggingface_hub.constants as hf_constants

    model_dir = _hf_snapshot_dir(model_id)
    if model_dir and (model_dir / "config.json").is_file() and _hf_snapshot_dir(VOICE_REPO_ID):
        os.environ["HF_HUB_OFFLINE"] = "1"
        # The env var is only read at import time; the module attribute is what
        # snapshot_download actually checks, and hub may already be imported.
        hf_constants.HF_HUB_OFFLINE = True
        logger.info("Hugging Face pinned to local cache (offline)")
        return model_dir

    os.environ.setdefault("HF_HUB_ETAG_TIMEOUT", "3")
    os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "10")
    hf_constants.HF_HUB_ETAG_TIMEOUT = 3
    hf_constants.HF_HUB_DOWNLOAD_TIMEOUT = 10
    logger.warning("Kokoro weights not fully cached; allowing Hub download with short timeouts")
    return None


def _load_model_sync(model_id: str) -> Any:
    logger.info("Neural TTS worker importing mlx-audio")
    model_dir = _pin_hf_offline(model_id)
    from mlx_audio.tts.utils import load_model

    # mlx-audio returns an existing path untouched, so handing it the resolved
    # directory skips its download branch entirely. Voices still load by repo
    # id inside KokoroPipeline, which offline mode serves from the same cache.
    target: Any = model_dir or model_id
    logger.info("Neural TTS worker calling load_model(%s)", target)
    model = load_model(target)
    logger.info("Neural TTS worker load_model returned")
    return model


async def ensure_loaded() -> bool:
    """Load the model once. Safe to call concurrently."""
    global _model, _load_failed, _load_started_at

    if _model is not None:
        return True
    if _load_failed:
        return False
    if not is_supported():
        logger.error("Neural TTS requires Apple Silicon")
        _load_failed = True
        return False

    async with _load_lock:
        if _model is not None:
            return True
        if _load_failed:
            return False
        model_id = load_config().neural_model
        _load_started_at = time.monotonic()
        logger.info("Loading neural TTS model %s on a worker thread", model_id)
        task = asyncio.create_task(asyncio.to_thread(_load_model_sync, model_id))
        try:
            while True:
                try:
                    _model = await asyncio.wait_for(asyncio.shield(task), timeout=LOAD_HEARTBEAT_SECONDS)
                    break
                except TimeoutError:
                    logger.info(
                        "Neural TTS still loading (%.0fs)",
                        time.monotonic() - _load_started_at,
                    )
        except Exception as exc:
            logger.error("Neural TTS unavailable (%s); neural greeting will not play", exc)
            _load_failed = True
            return False
        logger.info("Neural TTS model loaded in %.1fs", time.monotonic() - _load_started_at)
    return True


def is_ready() -> bool:
    """True when this engine can start speaking immediately."""
    return _model is not None and _warm


def is_failed() -> bool:
    return _load_failed


def has_rendered() -> bool:
    """True once the first utterance has been synthesised."""
    return _rendered


def is_loading() -> bool:
    return _model is None and not _load_failed and _load_started_at is not None


def load_elapsed() -> float | None:
    if not is_loading() or _load_started_at is None:
        return None
    return time.monotonic() - _load_started_at


def has_pending() -> bool:
    return bool(_pending_greeting)


def queue_greeting(text: str) -> None:
    """Hold a neural-only line until `warm_up` finishes. Overwrites any prior queue."""
    global _pending_greeting
    cleaned = text.strip()
    if not cleaned:
        return
    _pending_greeting = cleaned
    logger.info("Queued neural greeting (%d chars) until engine is warm", len(cleaned))


def take_pending() -> str | None:
    global _pending_greeting
    text, _pending_greeting = _pending_greeting, None
    return text


async def warm_up() -> None:
    """Load Kokoro, then speak any queued launch greeting as the first utterance."""
    global _warm

    if not await ensure_loaded():
        dropped = take_pending()
        if dropped:
            logger.error("Dropping queued greeting; neural engine failed to load")
        return
    _warm = True
    logger.info("Neural TTS ready")
    pending = take_pending()
    if pending and on_ready is not None:
        logger.info("Flushing queued greeting (%d chars)", len(pending))
        try:
            await on_ready(pending)
        except Exception as exc:
            logger.warning("Queued greeting playback failed: %s", exc)
        return
    config = load_config()
    try:
        await _render("Online.", config.neural_voice, config.neural_speed)
        logger.info("Neural TTS warm")
    except Exception as exc:
        logger.warning("Neural TTS warm-up failed: %s", exc)


async def _render(text: str, voice: str, speed: float) -> Any:
    global _rendered
    async with _render_lock:
        try:
            return await asyncio.to_thread(_render_sync, text, voice, speed)
        finally:
            # Even a failed first render has paid the one-off costs, and callers
            # waiting on this must never be stranded.
            _rendered = True


def _render_sync(text: str, voice: str, speed: float) -> Any:
    """Render one chunk of text to a float32 waveform."""
    import numpy as np

    segments = list(
        _model.generate(text, voice=voice, speed=speed, lang_code="b", split_pattern=r"\n+")
    )
    if not segments:
        return None
    return np.concatenate([np.asarray(s.audio).reshape(-1) for s in segments])


def loudness_envelope(audio: Any, hop_ms: int = ENVELOPE_HOP_MS) -> list[float]:
    """Reduce a waveform to per-frame loudness in 0..1.

    Root-mean-square rather than peak: peaks track transients and made the core
    flicker on consonants, where RMS follows the shape of the voice.
    """
    import numpy as np

    samples = np.asarray(audio, dtype="float32").reshape(-1)
    hop = max(1, int(SAMPLE_RATE * hop_ms / 1000))
    usable = (len(samples) // hop) * hop
    if usable == 0:
        return []

    frames = samples[:usable].reshape(-1, hop)
    rms = np.sqrt(np.mean(np.square(frames), axis=1))
    # Normalised per utterance so a quiet line still animates, then curved:
    # perceived loudness is closer to the square root of signal energy.
    peak = float(rms.max())
    if peak <= 0:
        return []
    return [round(float(value), 3) for value in np.sqrt(rms / peak)]


def _write_wav(audio: Any, path: Path) -> None:
    import numpy as np
    from scipy.io import wavfile

    clipped = np.clip(audio, -1.0, 1.0)
    wavfile.write(path, SAMPLE_RATE, (clipped * 32767).astype(np.int16))


def split_sentences(text: str, max_chars: int = 240) -> list[str]:
    """Split into one chunk per sentence, so the first can play immediately.

    Only very short fragments ("Indeed.", "Sir.") are folded into the preceding
    chunk — they'd otherwise sound clipped on their own. Longer sentences are
    kept separate even when they'd fit together, because merging them delays the
    first word by as long as it takes to render both.
    """
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text.strip()) if p.strip()]
    chunks: list[str] = []
    for part in parts:
        if chunks and len(part) < 24 and len(chunks[-1]) + len(part) + 1 <= max_chars:
            chunks[-1] = f"{chunks[-1]} {part}"
            continue
        chunks.append(part)
    return chunks


async def stop() -> None:
    """Cancel any in-flight playback."""
    global _player, _generation
    _generation += 1
    player = _player
    if player and player.returncode is None:
        try:
            player.terminate()
            await player.wait()
        except ProcessLookupError:
            pass
    _player = None


async def speak(
    text: str,
    voice: str | None = None,
    speed: float | None = None,
    interrupt: bool = True,
    split: bool = True,
) -> bool:
    """Speak `text` with the neural voice. Returns False if unavailable.

    With `interrupt` set, whatever is playing is cut off first. Otherwise this
    waits its turn, which is how a streamed reply is spoken sentence by sentence
    without the next one truncating the last.

    `split` is for conversation: the first sentence can play while later ones
    still render. The launch greeting must not split — three short `afplay`
    calls in a row is what made it skip like a broken record.
    """
    global _player

    cleaned = text.strip()
    if not cleaned or not await ensure_loaded():
        return False

    config = load_config()
    selected = voice or config.neural_voice
    rate = speed if speed is not None else config.neural_speed
    chunks = split_sentences(cleaned) if split else [cleaned]
    if not chunks:
        return False

    # Sampled here rather than after the lock, so that a stop arriving while this
    # sentence waits its turn cancels it too. Sampling later meant `stop` only
    # silenced the sentence being played: the rest of the reply was queued behind
    # the lock, woke to a counter that had already moved on, and carried on
    # talking — which the microphone then transcribed as if the user had said it.
    token = _generation

    # Must happen before taking the lock: the current speaker holds it for the
    # duration of playback, so waiting for the lock first would defer the
    # interruption until the thing being interrupted had already finished.
    if interrupt:
        await stop()
        token = _generation

    async with _play_lock:
        if token != _generation:
            return False
        tmpdir = Path(tempfile.mkdtemp(prefix="jarvis-tts-"))

        try:
            # Render the next chunk while the current one plays
            pending = asyncio.create_task(_render(chunks[0], selected, rate))

            for index, _ in enumerate(chunks):
                audio = await pending
                if token != _generation:
                    return False

                if index + 1 < len(chunks):
                    pending = asyncio.create_task(_render(chunks[index + 1], selected, rate))

                if audio is None or not len(audio):
                    continue

                wav = tmpdir / f"{index}.wav"
                await asyncio.to_thread(_write_wav, audio, wav)
                logger.info("Neural TTS playing chunk %d/%d via afplay", index + 1, len(chunks))

                if on_playback is not None:
                    envelope = await asyncio.to_thread(loudness_envelope, audio)
                    if envelope:
                        try:
                            await on_playback(envelope, ENVELOPE_HOP_MS)
                        except Exception as exc:
                            logger.debug("Envelope handler failed: %s", exc)

                _player = await asyncio.create_subprocess_exec(
                    "afplay",
                    str(wav),
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await _player.wait()

                if token != _generation:
                    return False
        except asyncio.CancelledError:
            await stop()
            raise
        except Exception as exc:
            logger.error("Neural TTS playback failed: %s", exc)
            return False
        finally:
            _player = None
            for leftover in tmpdir.glob("*.wav"):
                leftover.unlink(missing_ok=True)
            tmpdir.rmdir()

    return True
