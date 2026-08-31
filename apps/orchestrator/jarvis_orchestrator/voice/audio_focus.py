"""Duck Spotify's own volume while JARVIS is listening.

The microphone picks up whatever the speakers play. When music is loud, the
Swift recognizer either doesn't detect any voice at all or transcribes the
music back — either way the user hears "no speech detected" and clicks the
mic a second or third time.

Using Spotify's per-app volume (not macOS system output) means nothing else on
the machine — notifications, browsers, calls — is affected. All operations are
no-ops if Spotify isn't running or isn't playing.
"""

from __future__ import annotations

import asyncio
import logging

logger = logging.getLogger(__name__)

_lock = asyncio.Lock()
_original_volume: int | None = None
_DEFAULT_TARGET = 30


async def _osa(script: str, timeout: float = 3.0) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        "osascript",
        "-e",
        script,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        try:
            await proc.communicate()
        except Exception:
            pass
        return 124, "timeout"
    text = out.decode(errors="replace").strip() or err.decode(errors="replace").strip()
    return proc.returncode or 0, text


async def duck(target: int = _DEFAULT_TARGET) -> None:
    """Lower Spotify sound volume so the mic can hear the user."""
    global _original_volume
    async with _lock:
        if _original_volume is not None:
            return  # nested calls: keep the first-saved level
        code, running = await _osa(
            'tell application "System Events" to (name of processes) contains "Spotify"',
            timeout=2.0,
        )
        if code != 0 or running.lower() != "true":
            return
        code, state = await _osa(
            'tell application "Spotify" to player state as string', timeout=2.0
        )
        if code != 0 or state.strip().lower() != "playing":
            return
        code, vol = await _osa(
            'tell application "Spotify" to sound volume', timeout=2.0
        )
        if code != 0:
            return
        try:
            current = int(vol.strip())
        except ValueError:
            return
        if current <= target:
            return  # already quieter than we'd duck to
        _original_volume = current
        await _osa(
            f'tell application "Spotify" to set sound volume to {target}', timeout=2.0
        )
        logger.info("Ducked Spotify volume: %d → %d", current, target)


async def restore() -> None:
    """Put Spotify volume back to whatever it was before duck()."""
    global _original_volume
    async with _lock:
        if _original_volume is None:
            return
        original = _original_volume
        _original_volume = None
        await _osa(
            f'tell application "Spotify" to set sound volume to {original}', timeout=2.0
        )
        logger.info("Restored Spotify volume to %d", original)
