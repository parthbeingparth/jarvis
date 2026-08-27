"""On-device speech-to-text, via the resident `jarvis-listen` service.

The HUD cannot use Chromium's Web Speech API: Electron ships without the Google
Speech credentials that implementation needs, so recognition always fails with a
`network` error. Recognition is delegated to a small Swift service built on
Apple's SpeechAnalyzer, which runs entirely on-device.

The service is kept running rather than spawned per utterance. Launching it on
demand cost about a second of LaunchServices, privacy checks and audio setup —
all of it while the user was already speaking, so their opening words never
reached the recognizer and the transcript came back wrong.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Awaitable, Callable

from jarvis_orchestrator.voice.listen_app import listen_app

logger = logging.getLogger(__name__)

APP_BUNDLE = listen_app()
BINARY = APP_BUNDLE / "Contents" / "MacOS" / "jarvis-listen"
SOCKET_PATH = Path.home() / ".jarvis" / "run" / "stt.sock"
LOG_PATH = Path.home() / ".jarvis" / "logs" / "stt.log"
DEFAULT_TIMEOUT = 12.0
DEFAULT_LOCALE = "en-GB"
# Time allowed for the service to come up and install its speech model
STARTUP_TIMEOUT = 90.0

PartialHandler = Callable[[str], Awaitable[None]]

_start_lock = asyncio.Lock()
# SpeechAnalyzer and AVAudioEngine support one capture at a time. The wake loop,
# push-to-talk, and voice onboarding all share this lock rather than racing the
# daemon and receiving "already listening".
_listen_lock = asyncio.Lock()


def is_available() -> bool:
    return BINARY.exists() and os.access(BINARY, os.X_OK)


def binary_path() -> str:
    return str(APP_BUNDLE)


async def _connect() -> tuple[asyncio.StreamReader, asyncio.StreamWriter] | None:
    if not SOCKET_PATH.exists():
        return None
    try:
        return await asyncio.open_unix_connection(str(SOCKET_PATH))
    except (OSError, ConnectionError):
        return None


async def _request(payload: dict, timeout: float = 5.0) -> dict | None:
    """Send one command and read a single reply."""
    connection = await _connect()
    if connection is None:
        return None
    reader, writer = connection
    try:
        writer.write(json.dumps(payload).encode() + b"\n")
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), timeout=timeout)
        return json.loads(line) if line else None
    except (asyncio.TimeoutError, json.JSONDecodeError, ConnectionError, OSError):
        return None
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except (ConnectionError, OSError):
            pass


async def status() -> dict:
    """Ask the service whether it has finished preparing."""
    reply = await _request({"command": "ping"})
    if not reply:
        return {"running": False, "ready": False, "listening": False}
    return {
        "running": True,
        "ready": bool(reply.get("ready")),
        "listening": bool(reply.get("listening")),
        "locale": reply.get("locale"),
    }


async def ensure_running(locale: str = DEFAULT_LOCALE) -> bool:
    """Start the service if it isn't up, and wait until it can transcribe.

    Launched through LaunchServices because privacy usage descriptions are only
    honoured for a bundle; executing Contents/MacOS directly makes macOS ignore
    the Info.plist and kill the process with SIGABRT.
    """
    if not is_available():
        return False

    async with _start_lock:
        current = await status()
        if current["ready"]:
            return True

        if not current["running"]:
            SOCKET_PATH.parent.mkdir(parents=True, exist_ok=True)
            if SOCKET_PATH.exists():
                try:
                    SOCKET_PATH.unlink()
                except OSError:
                    pass
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            # `open` detaches the process, so its diagnostics would otherwise be
            # lost — route them to a log alongside the orchestrator's own
            args = [
                "open",
                "-n",
                str(APP_BUNDLE),
                "--stderr",
                str(LOG_PATH),
                "--args",
                "--socket",
                str(SOCKET_PATH),
                "--locale",
                locale,
            ]
            try:
                proc = await asyncio.create_subprocess_exec(
                    *args,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                )
                _, stderr = await proc.communicate()
                if proc.returncode != 0:
                    detail = stderr.decode(errors="replace").strip()
                    logger.error("Could not launch STT service: %s", detail)
                    return False
            except Exception as exc:
                logger.error("Could not launch STT service: %s", exc)
                return False
            logger.info("Started STT service")

        # The first run downloads the locale's speech model
        deadline = asyncio.get_running_loop().time() + STARTUP_TIMEOUT
        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.3)
            if (await status())["ready"]:
                logger.info("STT service ready")
                return True

    logger.error("STT service did not become ready within %.0fs", STARTUP_TIMEOUT)
    return False


async def stop_listening() -> None:
    """Ask the service to finalize the current utterance immediately."""
    await _request({"command": "stop"})


async def cancel_listening() -> None:
    """Abandon capture immediately so another microphone owner can proceed."""
    current = await status()
    if not current.get("listening"):
        return
    await _request({"command": "cancel"})
    deadline = asyncio.get_running_loop().time() + 3.0
    while asyncio.get_running_loop().time() < deadline:
        if not (await status()).get("listening"):
            return
        await asyncio.sleep(0.05)
    logger.warning("STT capture did not release after cancellation")


async def listen(
    timeout: float = DEFAULT_TIMEOUT,
    locale: str | None = None,
    on_partial: PartialHandler | None = None,
    mode: str | None = None,
) -> dict[str, str | None]:
    """Capture one utterance, serializing all microphone owners."""
    async with _listen_lock:
        return await _listen_unlocked(timeout, locale, on_partial, mode)


async def _listen_unlocked(
    timeout: float = DEFAULT_TIMEOUT,
    locale: str | None = None,
    on_partial: PartialHandler | None = None,
    mode: str | None = None,
) -> dict[str, str | None]:
    """Capture one utterance, reporting partial text as it firms up.

    Returns {"transcript": ...} or {"reason": ...}.
    """
    if not is_available():
        return {
            "transcript": None,
            "reason": f"STT service not built at {BINARY} — run: npm run build:voice",
        }
    if not await ensure_running(locale or DEFAULT_LOCALE):
        return {"transcript": None, "reason": "STT service unavailable"}

    connection = await _connect()
    if connection is None:
        return {"transcript": None, "reason": "could not reach STT service"}
    reader, writer = connection

    command = {
        "command": "listen",
        "timeout": timeout,
        "locale": locale or DEFAULT_LOCALE,
    }
    if mode:
        command["mode"] = mode

    try:
        writer.write(json.dumps(command).encode() + b"\n")
        await writer.drain()

        # The service closes the turn on a trailing pause, so allow headroom
        # beyond the caller's window before giving up on it entirely.
        deadline = asyncio.get_running_loop().time() + timeout + 15.0

        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                return {"transcript": None, "reason": "listening timed out"}

            line = await asyncio.wait_for(reader.readline(), timeout=remaining)
            if not line:
                return {"transcript": None, "reason": "STT service closed the connection"}

            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue

            kind = event.get("type")
            if kind == "partial":
                text = event.get("transcript") or ""
                if text and on_partial is not None:
                    await on_partial(text)
            elif kind == "final":
                return {"transcript": event.get("transcript"), "reason": None}
            elif kind == "error":
                return {"transcript": None, "reason": event.get("reason") or "recognition failed"}

    except asyncio.TimeoutError:
        return {"transcript": None, "reason": "listening timed out"}
    except (ConnectionError, OSError) as exc:
        return {"transcript": None, "reason": f"STT service error: {exc}"}
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except (ConnectionError, OSError):
            pass
