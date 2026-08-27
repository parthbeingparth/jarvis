"""Append-only log of successful (and failed) tool runs.

This is the self-learn store for this pass: JARVIS remembers which tools worked
and with what argument shapes. It does not write new integrations by itself.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from jarvis_core.paths import jarvis_home


def _log_path():
    directory = jarvis_home() / "skills"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "log.jsonl"


def record(capability: str, tool: str, input_shape: dict[str, str], ok: bool) -> None:
    entry: dict[str, Any] = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "capability": capability,
        "tool": tool,
        "input_shape": input_shape,
        "ok": ok,
    }
    path = _log_path()
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")


def recent(limit: int = 50) -> list[dict[str, Any]]:
    path = _log_path()
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    out: list[dict[str, Any]] = []
    for line in lines[-limit:]:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out
