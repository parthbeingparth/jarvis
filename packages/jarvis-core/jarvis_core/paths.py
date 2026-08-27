"""Resolve the JARVIS home directory.

Production uses ``~/.jarvis``. Automated tests set ``JARVIS_HOME`` to a private
directory so they never rewrite the live Desktop configuration or broadcast
onboarding into an open HUD.
"""

from __future__ import annotations

import os
from pathlib import Path


def jarvis_home() -> Path:
    configured = os.environ.get("JARVIS_HOME")
    if configured:
        return Path(configured).expanduser().resolve()
    return (Path.home() / ".jarvis").resolve()
