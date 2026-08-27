"""Locate the JARVIS source tree and runtime paths."""

from __future__ import annotations

import os
import shutil
from pathlib import Path


def repo_root() -> Path | None:
    env = os.environ.get("JARVIS_REPO")
    if env:
        path = Path(env).expanduser().resolve()
        if _looks_like_repo(path):
            return path
    from jarvis_core.config import load_config

    configured = load_config().jarvis_repo
    if configured:
        path = Path(configured).expanduser().resolve()
        if _looks_like_repo(path):
            return path
    here = Path(__file__).resolve()
    for parent in here.parents:
        if _looks_like_repo(parent):
            return parent
    return None


def _looks_like_repo(path: Path) -> bool:
    return (path / "apps" / "orchestrator" / "jarvis_orchestrator").is_dir()


def python_bin(root: Path) -> Path:
    env = os.environ.get("JARVIS_PYTHON")
    if env:
        return Path(env).expanduser()
    venv = root / ".venv" / "bin" / "python"
    if venv.exists():
        return venv
    home = Path.home() / ".jarvis" / "venv" / "bin" / "python"
    if home.exists():
        return home
    return Path(shutil.which("python3") or "python3")


def orchestrator_log() -> Path:
    return Path.home() / ".jarvis" / "logs" / "orchestrator.log"


def cursor_bin() -> str | None:
    found = shutil.which("cursor")
    if found:
        return found
    for path in (
        Path("/usr/local/bin/cursor"),
        Path("/opt/homebrew/bin/cursor"),
        Path.home() / ".local/bin/cursor",
        Path("/Applications/Cursor.app/Contents/Resources/app/bin/cursor"),
    ):
        if path.exists():
            return str(path)
    return None


def workshop_root() -> Path:
    """Project folder JARVIS builds user applications in."""
    from jarvis_core.config import load_config

    configured = os.environ.get("JARVIS_WORKSHOP") or load_config().workshop_path
    if configured:
        path = Path(configured).expanduser().resolve()
    else:
        path = Path.home() / "Jarvis" / "Workshop"
    path.mkdir(parents=True, exist_ok=True)
    return path


def restart_script(root: Path) -> Path | None:
    packaged = Path.home() / ".jarvis" / "run-orchestrator.sh"
    if packaged.exists():
        return packaged
    dev = root / "scripts" / "restart-orchestrator.sh"
    if dev.exists():
        return dev
    return None
