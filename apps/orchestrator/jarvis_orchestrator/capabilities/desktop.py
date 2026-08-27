"""Desktop capability: open any local Mac app and look at the screen."""

from __future__ import annotations

import asyncio
import base64
import logging
import re
from pathlib import Path
from typing import Any

import httpx

from jarvis_core.config import load_config
from jarvis_core.paths import jarvis_home
from jarvis_orchestrator.capabilities.base import Capability, Status, ToolSpec

logger = logging.getLogger(__name__)

_APP_ROOTS = (
    Path("/Applications"),
    Path("/System/Applications"),
    Path("/System/Applications/Utilities"),
    Path.home() / "Applications",
)

_VISION_NAME = re.compile(
    r"(vision|llava|moondream|minicpm|bakllava|qwen2(\.5)?-?vl|llama3\.2-vision|gemma3|gemma4)",
    re.IGNORECASE,
)


async def _run(*args: str, timeout: float = 20.0) -> tuple[int, str, str]:
    process = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except TimeoutError:
        process.kill()
        await process.communicate()
        return 124, "", "timed out"
    return (
        process.returncode or 0,
        out.decode("utf-8", errors="replace").strip(),
        err.decode("utf-8", errors="replace").strip(),
    )


def _iter_apps() -> list[Path]:
    found: dict[str, Path] = {}
    for root in _APP_ROOTS:
        if not root.is_dir():
            continue
        for path in root.glob("*.app"):
            found.setdefault(path.stem.lower(), path)
        for path in root.glob("*/*.app"):
            found.setdefault(path.stem.lower(), path)
    return sorted(found.values(), key=lambda item: item.stem.lower())


def resolve_app(name: str) -> Path | None:
    cleaned = name.strip().removesuffix(".app").strip()
    if not cleaned:
        return None
    needle = cleaned.lower()
    apps = _iter_apps()
    exact = [path for path in apps if path.stem.lower() == needle]
    if exact:
        return exact[0]
    contains = [path for path in apps if needle in path.stem.lower()]
    if len(contains) == 1:
        return contains[0]
    if contains:
        contains.sort(key=lambda path: len(path.stem))
        return contains[0]
    return None


class DesktopCapability(Capability):
    id = "desktop"
    name = "Desktop"
    description = (
        "Open any application on this Mac, list windows, and look at the screen."
    )

    def tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="open_app",
                description=(
                    "Open or bring to the front any application installed on this Mac. "
                    "Use the app name, e.g. Safari, Notes, Spotify, Cursor."
                ),
                parameters={
                    "name": {"type": "string", "description": "Application name"}
                },
            ),
            ToolSpec(
                name="list_apps",
                description="List installed and currently running applications.",
                parameters={},
            ),
            ToolSpec(
                name="list_windows",
                description="List visible windows and the frontmost application.",
                parameters={},
            ),
            ToolSpec(
                name="read_screen",
                description=(
                    "Capture the current screen and describe what is visible. "
                    "Use when asked to look at the display, read the screen, or see what is open."
                ),
                parameters={
                    "prompt": {
                        "type": "string",
                        "description": "Optional focus, e.g. 'what error is showing'",
                        "default": "",
                    }
                },
            ),
        ]

    async def status(self) -> Status:
        return "live"

    async def run(self, tool: str, **kwargs: Any) -> dict[str, Any]:
        try:
            if tool == "open_app":
                result = await self._open_app(str(kwargs.get("name") or ""))
            elif tool == "list_apps":
                result = await self._list_apps()
            elif tool == "list_windows":
                result = await self._list_windows()
            elif tool == "read_screen":
                result = await self._read_screen(str(kwargs.get("prompt") or ""))
            else:
                return {"error": f"Unknown desktop tool: {tool}"}
        except Exception as exc:
            self.learn(tool, kwargs, ok=False)
            return {"error": str(exc)}
        self.learn(tool, kwargs, ok="error" not in result)
        return result

    async def _open_app(self, name: str) -> dict[str, Any]:
        cleaned = name.strip()
        if not cleaned:
            return {"error": "Which application should I open?"}
        app = resolve_app(cleaned)
        display = app.stem if app else cleaned
        code, _, err = await _run("open", "-a", display)
        if code != 0 and app:
            code, _, err = await _run("open", str(app))
        if code != 0:
            return {
                "error": (
                    f"I could not open {cleaned}. {err or 'Application not found.'}"
                )
            }
        return {"ok": True, "app": display, "summary": f"Opening {display}."}

    async def _list_apps(self) -> dict[str, Any]:
        installed = [path.stem for path in _iter_apps()]
        code, running, _ = await _run(
            "osascript",
            "-e",
            'tell application "System Events" to get name of every process whose background only is false',
        )
        running_apps = (
            [item.strip() for item in running.split(",") if item.strip()]
            if code == 0 and running
            else []
        )
        preview = ", ".join(installed[:12])
        extra = f" and {len(installed) - 12} more" if len(installed) > 12 else ""
        running_line = ", ".join(running_apps[:8]) or "none reported"
        return {
            "installed": installed,
            "running": running_apps,
            "summary": (
                f"{len(installed)} applications installed, including {preview}{extra}. "
                f"Running: {running_line}."
            ),
        }

    async def _list_windows(self) -> dict[str, Any]:
        front_code, front, _ = await _run(
            "osascript",
            "-e",
            'tell application "System Events" to get name of first application process whose frontmost is true',
        )
        frontmost = front if front_code == 0 and front else "unknown"
        code, raw, err = await _run(
            "osascript",
            "-e",
            """
            tell application "System Events"
              set output to {}
              set procs to every process whose background only is false
              repeat with proc in procs
                try
                  set winNames to name of every window of proc
                  if (count of winNames) > 0 then
                    set end of output to (name of proc) & ": " & (winNames as text)
                  end if
                end try
              end repeat
              set AppleScript's text item delimiters to " | "
              return output as text
            end tell
            """,
        )
        windows = []
        if code == 0 and raw:
            windows = [item.strip() for item in raw.split("|") if item.strip()]
        if not windows:
            detail = err or "no window titles available"
            return {
                "frontmost": frontmost,
                "windows": [],
                "summary": f"{frontmost} is in front. I could not list window titles ({detail}).",
            }
        shown = "; ".join(windows[:8])
        return {
            "frontmost": frontmost,
            "windows": windows,
            "summary": f"{frontmost} is in front. Visible windows: {shown}.",
        }

    async def _read_screen(self, prompt: str) -> dict[str, Any]:
        shots = jarvis_home() / "screens"
        shots.mkdir(parents=True, exist_ok=True)
        path = shots / "latest.jpg"
        code, _, err = await _run("screencapture", "-x", "-t", "jpg", str(path), timeout=15.0)
        if code != 0 or not path.exists() or path.stat().st_size < 100:
            return {
                "error": (
                    "I cannot see the display yet. Enable Screen Recording for JARVIS "
                    f"in System Settings, Privacy and Security. {err}".strip()
                )
            }

        await _run("sips", "-Z", "1280", str(path), timeout=10.0)
        windows = await self._list_windows()
        description = await _describe_image(path, prompt)
        if description:
            summary = description
        else:
            summary = (
                windows.get("summary")
                or "I captured the screen but have no vision model installed to describe it."
            )
            if not description:
                summary += " Install a local vision model in Ollama if you want me to read the pixels."
        return {
            "ok": True,
            "path": str(path),
            "frontmost": windows.get("frontmost"),
            "windows": windows.get("windows") or [],
            "described": bool(description),
            "summary": summary,
        }


async def _vision_model() -> str | None:
    config = load_config()
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            tags = await client.get(f"{config.ollama_host.rstrip('/')}/api/tags")
            if tags.status_code != 200:
                return None
            names = [item.get("name", "") for item in tags.json().get("models", [])]
            for name in names:
                show = await client.post(
                    f"{config.ollama_host.rstrip('/')}/api/show",
                    json={"model": name},
                )
                if show.status_code == 200:
                    caps = show.json().get("capabilities") or []
                    if "vision" in caps:
                        return name
            for name in names:
                if _VISION_NAME.search(name):
                    return name
    except Exception:
        logger.debug("Could not detect a vision model", exc_info=True)
    return None


async def _describe_image(path: Path, prompt: str) -> str | None:
    model = await _vision_model()
    if not model:
        return None
    try:
        payload = path.read_bytes()
    except OSError:
        return None
    encoded = base64.b64encode(payload).decode("ascii")
    focus = prompt.strip() or "what is on this computer screen"
    instruction = (
        "You are JARVIS describing a Mac screen for a spoken briefing. "
        f"Answer this: {focus}. Two or three sentences, no lists, no markdown."
    )
    config = load_config()
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                f"{config.ollama_host.rstrip('/')}/api/generate",
                json={
                    "model": model,
                    "prompt": instruction,
                    "images": [encoded],
                    "stream": False,
                    "keep_alive": "10m",
                },
            )
        if response.status_code != 200:
            return None
        text = (response.json().get("response") or "").strip()
        return text or None
    except Exception:
        logger.debug("Vision describe failed", exc_info=True)
        return None
