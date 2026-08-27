"""Durable conversation memory: episodes, facts, and FTS recall.

The live prompt still uses Session.recent() so Ollama can keep its prefix
cache. This store is searched only when the user asks to remember or recall.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jarvis_core.paths import jarvis_home

_TOKEN = re.compile(r"[A-Za-z0-9]{2,}")
_RECALL_HINT = re.compile(
    r"\b("
    r"remember|recall|earlier|last time|what did i|you said|we talked|"
    r"do you remember"
    r")\b",
    re.IGNORECASE,
)


def wants_recall(message: str) -> bool:
    """True when this turn should search long-term memory."""
    return bool(_RECALL_HINT.search(message or ""))


def _memory_dir() -> Path:
    path = jarvis_home() / "memory"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _fts_query(text: str) -> str:
    tokens = _TOKEN.findall(text or "")
    if not tokens:
        return '"' + (text or "").replace('"', "")[:80] + '"'
    return " OR ".join(tokens[:8])


class MemoryStore:
    def __init__(self) -> None:
        self._dir = _memory_dir()
        self._episodes = self._dir / "episodes.jsonl"
        self._facts_path = self._dir / "facts.json"
        self._db_path = self._dir / "index.sqlite"
        self._conn = sqlite3.connect(self._db_path)
        self._conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts "
            "USING fts5(kind, text, extra, tokenize='porter')"
        )
        self._conn.commit()

    def append_episode(
        self,
        role: str,
        text: str,
        *,
        session_id: str = "default",
    ) -> None:
        entry = {
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "session_id": session_id,
            "role": role,
            "text": text,
        }
        with self._episodes.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")
        extra = json.dumps({"session_id": session_id, "role": role, "at": entry["at"]})
        self._conn.execute(
            "INSERT INTO memory_fts(kind, text, extra) VALUES (?, ?, ?)",
            ("episode", text, extra),
        )
        self._conn.commit()

    def remember(self, fact: str, *, source: str = "user") -> dict[str, Any]:
        cleaned = (fact or "").strip()
        if not cleaned:
            return {"error": "There was nothing to remember."}
        facts = self._load_facts()
        entry = {
            "text": cleaned,
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": source,
        }
        facts.append(entry)
        self._facts_path.write_text(json.dumps(facts, indent=2), encoding="utf-8")
        extra = json.dumps({"at": entry["at"], "source": source})
        self._conn.execute(
            "INSERT INTO memory_fts(kind, text, extra) VALUES (?, ?, ?)",
            ("fact", cleaned, extra),
        )
        self._conn.commit()
        return {"ok": True, "text": cleaned, "summary": f"I shall remember that {cleaned}."}

    def recall(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
        fts = _fts_query(query)
        try:
            rows = self._conn.execute(
                "SELECT kind, text, extra FROM memory_fts "
                "WHERE memory_fts MATCH ? LIMIT ?",
                (fts, limit),
            ).fetchall()
        except sqlite3.OperationalError:
            return []
        hits: list[dict[str, Any]] = []
        for kind, text, extra in rows:
            payload: dict[str, Any] = {}
            try:
                payload = json.loads(extra) if extra else {}
            except json.JSONDecodeError:
                payload = {}
            hits.append({"kind": kind, "text": text, **payload})
        return hits

    def format_hits(self, hits: list[dict[str, Any]], *, cap: int = 400) -> str:
        if not hits:
            return ""
        parts: list[str] = []
        used = 0
        for hit in hits:
            kind = hit.get("kind", "note")
            text = str(hit.get("text") or "").strip()
            if not text:
                continue
            line = f"{kind}: {text}"
            if used + len(line) + 1 > cap:
                remain = cap - used - 1
                if remain > 20:
                    parts.append(line[:remain].rstrip() + "…")
                break
            parts.append(line)
            used += len(line) + 1
        return "\n".join(parts)

    def _load_facts(self) -> list[dict[str, Any]]:
        if not self._facts_path.exists():
            return []
        try:
            data = json.loads(self._facts_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return []
        return data if isinstance(data, list) else []
