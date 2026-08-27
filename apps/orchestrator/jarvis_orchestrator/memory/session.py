"""Session memory with JSON persistence."""

from __future__ import annotations

from pathlib import Path
import json
from dataclasses import dataclass, field
from typing import Any

from jarvis_core.paths import jarvis_home


def _sessions_dir() -> Path:
    return jarvis_home() / "sessions"


# Kept for imports; prefer _sessions_dir() so JARVIS_HOME is honored at runtime.
SESSIONS_DIR = _sessions_dir()


@dataclass
class Session:
    id: str
    messages: list[dict[str, str]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def add_message(self, role: str, content: str) -> None:
        self.messages.append({"role": role, "content": content})

    def get_messages(self, limit: int | None = None) -> list[dict[str, str]]:
        if limit:
            return self.messages[-limit:]
        return self.messages

    def recent(self, keep: int = 8, stride: int = 8) -> list[dict[str, str]]:
        """The tail of the conversation, on a window that only moves in steps.

        A window that slides by one message per turn changes the start of the
        prompt every time, and Ollama can only reuse its cached evaluation up to
        the first token that differs. That turned every reply into a full
        re-reading of the history — about a second before the first word, which
        is exactly where a pause is least welcome.

        Advancing in strides means the prompt grows only at the end for several
        turns together, so the cache holds and only the newest words are read.
        """
        if len(self.messages) <= keep:
            return self.messages
        start = ((len(self.messages) - keep) // stride) * stride
        return self.messages[start:]


class SessionStore:
    def __init__(self) -> None:
        self._dir = _sessions_dir()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._sessions: dict[str, Session] = {}
        self._default_id = "default"

    def get_or_create(self, session_id: str | None = None) -> Session:
        sid = session_id or self._default_id
        if sid not in self._sessions:
            path = self._dir / f"{sid}.json"
            if path.exists():
                data = json.loads(path.read_text())
                self._sessions[sid] = Session(
                    id=sid,
                    messages=data.get("messages", []),
                    metadata=data.get("metadata", {}),
                )
            else:
                self._sessions[sid] = Session(id=sid)
        return self._sessions[sid]

    def save(self, session: Session) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        path = self._dir / f"{session.id}.json"
        path.write_text(
            json.dumps(
                {"messages": session.messages, "metadata": session.metadata},
                indent=2,
            )
        )

    def set_user_name(self, session_id: str, name: str) -> None:
        session = self.get_or_create(session_id)
        session.metadata["user_name"] = name
        self.save(session)

    def get_user_name(self, session_id: str | None = None) -> str | None:
        session = self.get_or_create(session_id)
        return session.metadata.get("user_name")
