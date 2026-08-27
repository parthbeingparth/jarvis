"""Launch permission gate: prompt for every macOS grant JARVIS needs, then poll."""

from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from jarvis_orchestrator.boot import emit_boot_log
from jarvis_orchestrator.voice.listen_app import listen_app as _listen_app

logger = logging.getLogger(__name__)

_OUT = Path.home() / ".jarvis" / "run" / "permissions.json"
_SETTINGS = {
    "microphone": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
    "speech": "x-apple.systempreferences:com.apple.preference.security?Privacy_SpeechRecognition",
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
    "automation": "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation",
    "spotify": "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation",
    "screen": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
}

_prompted = False
_prompt_in_flight = False
_last_granted: dict[str, bool] = {}
_listen_lock = asyncio.Lock()
_listen_cache: tuple[float, dict[str, bool]] | None = None


def _listen_app_path() -> Path:
    return _listen_app()


def _item(
    *,
    id: str,
    name: str,
    granted: bool,
    required: bool,
    detail: str,
) -> dict[str, Any]:
    return {
        "id": id,
        "name": name,
        "granted": granted,
        "required": required,
        "detail": detail,
        "settings": _SETTINGS.get(id),
    }


async def _osascript(script: str, timeout: float = 12.0) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(
        "osascript",
        "-e",
        script,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        process.kill()
        await process.communicate()
        return 124, "timed out"
    text = out.decode("utf-8", errors="replace").strip() or err.decode(
        "utf-8", errors="replace"
    ).strip()
    return process.returncode or 0, text


def _screen_access(prompt: bool) -> bool:
    try:
        core = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
        )
        if prompt:
            core.CGRequestScreenCaptureAccess.restype = ctypes.c_bool
            return bool(core.CGRequestScreenCaptureAccess())
        core.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        return bool(core.CGPreflightScreenCaptureAccess())
    except Exception:
        return True


def _read_out() -> dict[str, bool] | None:
    if not _OUT.exists():
        return None
    try:
        data = json.loads(_OUT.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return {
        "microphone": bool(data.get("microphone")),
        "speech": bool(data.get("speech")),
        "accessibility": bool(data.get("accessibility")),
    }


async def _listen_permissions(prompt: bool) -> dict[str, bool]:
    global _listen_cache
    now = time.monotonic()
    if not prompt and _listen_cache and now - _listen_cache[0] < 1.5:
        return _listen_cache[1]
    if not prompt and _prompt_in_flight:
        cached = _read_out()
        if cached is not None:
            _listen_cache = (time.monotonic(), cached)
            return cached
    if not prompt:
        try:
            age = time.time() - _OUT.stat().st_mtime
        except OSError:
            age = 1e9
        if age < 3.0:
            cached = _read_out()
            if cached is not None:
                _listen_cache = (time.monotonic(), cached)
                return cached
    app = _listen_app_path()
    if not app.exists():
        logger.warning("Permissions probe: JarvisListen missing at %s", app)
        return {"microphone": False, "speech": False, "accessibility": False}
    async with _listen_lock:
        now = time.monotonic()
        if not prompt and _listen_cache and now - _listen_cache[0] < 1.5:
            return _listen_cache[1]
        _OUT.parent.mkdir(parents=True, exist_ok=True)
        args = [
            "open",
            "-n",
            "-W",
            "-a",
            str(app),
            "--args",
            "--permissions",
            "--out",
            str(_OUT),
        ]
        if not prompt:
            args.append("--status")
        process = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            await asyncio.wait_for(process.communicate(), timeout=330.0 if prompt else 20.0)
        except asyncio.TimeoutError:
            process.kill()
            await process.communicate()
            logger.warning("Permissions helper timed out")
        result = _read_out() or {
            "microphone": False,
            "speech": False,
            "accessibility": False,
        }
        _listen_cache = (time.monotonic(), result)
        return result


def _spotify_installed() -> bool:
    return Path("/Applications/Spotify.app").exists()


async def snapshot(*, prompt: bool = False) -> dict[str, Any]:
    """Current grant status. `prompt=True` shows dialogs only for missing listen grants."""
    global _prompted, _prompt_in_flight

    listen = await _listen_permissions(prompt=False)
    listen_ready = listen["microphone"] and listen["speech"]
    should_prompt = prompt and not listen_ready
    if should_prompt:
        _prompt_in_flight = True
    try:
        if should_prompt:
            listen = await _listen_permissions(prompt=True)
        screen = await asyncio.to_thread(_screen_access, False)
    finally:
        if should_prompt:
            _prompt_in_flight = False

    if should_prompt:
        _prompted = True
        await emit_boot_log("PERMISSIONS  macOS dialogs presented — waiting for approval", "core")
    elif prompt and listen_ready:
        await emit_boot_log("PERMISSIONS  existing grants confirmed", "core")

    items = [
        _item(
            id="microphone",
            name="MICROPHONE",
            granted=listen["microphone"],
            required=True,
            detail="JARVIS Listener — spoken commands"
            if listen["microphone"]
            else "Allow JARVIS Listener under Microphone",
        ),
        _item(
            id="speech",
            name="SPEECH RECOGNITION",
            granted=listen["speech"],
            required=True,
            detail="On-device transcription"
            if listen["speech"]
            else "Allow JARVIS Listener under Speech Recognition",
        ),
        _item(
            id="accessibility",
            name="ACCESSIBILITY",
            granted=listen["accessibility"],
            required=False,
            detail="Keystrokes for Spotify and desktop"
            if listen["accessibility"]
            else "On in Settings — helper signature can lag until the next toggle",
        ),
        _item(
            id="screen",
            name="SCREEN RECORDING",
            granted=screen,
            required=False,
            detail="Look-at-screen"
            if screen
            else "Prompted — macOS applies Screen Recording after relaunch",
        ),
    ]
    missing = [item for item in items if item["required"] and not item["granted"]]
    ready = not missing
    for item in items:
        prev = _last_granted.get(item["id"])
        if prev is not item["granted"]:
            state = "granted" if item["granted"] else "awaiting"
            await emit_boot_log(f"PERMISSION  {item['name']}  {state}", "core")
            _last_granted[item["id"]] = item["granted"]
    return {
        "ready": ready,
        "prompted": _prompted,
        "items": items,
        "missing": [item["id"] for item in missing],
    }


async def open_settings(permission_id: str | None = None) -> dict[str, Any]:
    target = _SETTINGS.get(permission_id or "", _SETTINGS["accessibility"])
    await asyncio.create_subprocess_exec("open", target)
    await emit_boot_log("PERMISSIONS  opened System Settings", "core")
    return {"opened": True, "id": permission_id, "url": target}
