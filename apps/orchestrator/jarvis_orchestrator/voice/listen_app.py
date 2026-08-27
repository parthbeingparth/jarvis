"""Resolve the JarvisListen.app bundle macOS remembers for TCC grants.

Ad-hoc codesign rotates on every compile. The stable copy lives at
~/.jarvis/bin/JarvisListen.app — grant Accessibility once there and never
replace it on HUD package unless FORCE_VOICE_BUILD=1.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

STABLE_APP = Path.home() / ".jarvis" / "bin" / "JarvisListen.app"


def listen_app() -> Path:
    """Prefer the home install TCC already trusts."""
    if STABLE_APP.exists():
        return STABLE_APP
    override = os.environ.get("JARVIS_VOICE_APP", "").strip()
    if override:
        return Path(override)
    return STABLE_APP


def seed_stable_from(bundled: Path) -> Path:
    """Copy bundled helper into ~/.jarvis/bin only when missing."""
    if STABLE_APP.exists() or not bundled.exists():
        return listen_app()
    STABLE_APP.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(bundled, STABLE_APP)
    return STABLE_APP
