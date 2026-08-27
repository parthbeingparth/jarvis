"""Ollama LLM client with streaming support."""

from __future__ import annotations

import json
import re
import time
from typing import AsyncIterator

import httpx

from jarvis_core.config import load_config

_THINK_BLOCK = re.compile(r"<think>.*?</think>\s*", re.DOTALL | re.IGNORECASE)
_TAGS_TTL = 15.0
_tags_at = 0.0
_tags_ok = False
_tags_models: list[str] = []


def strip_reasoning(text: str) -> str:
    """Remove any reasoning block a model emitted into its answer.

    Asking Ollama to disable thinking is honoured by most models and ignored by
    some, which then hand back their deliberation as ordinary content. Spoken
    aloud that is JARVIS reading his own notes, so it is removed regardless.
    """
    cleaned = _THINK_BLOCK.sub("", text)
    # An unterminated block means the reply was cut short mid-thought
    opened = cleaned.lower().rfind("<think>")
    if opened != -1:
        cleaned = cleaned[:opened]
    return cleaned.strip()


async def _cached_tags(host: str) -> tuple[bool, list[str]]:
    """One /api/tags call is shared by health, OUR, and the HUD for a few seconds."""
    global _tags_at, _tags_ok, _tags_models
    now = time.monotonic()
    if _tags_at and now - _tags_at < _TAGS_TTL:
        return _tags_ok, list(_tags_models)
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{host.rstrip('/')}/api/tags")
        _tags_ok = resp.status_code == 200
        data = resp.json() if _tags_ok else {}
        _tags_models = [m["name"] for m in data.get("models", []) if isinstance(m, dict) and m.get("name")]
    except (httpx.HTTPError, ValueError):
        _tags_ok = False
        _tags_models = []
    _tags_at = now
    return _tags_ok, list(_tags_models)


class OllamaClient:
    def __init__(self, host: str | None = None, model: str | None = None) -> None:
        config = load_config()
        self.host = (host or config.ollama_host).rstrip("/")
        self.model = model or config.model
        self.fallback_model = config.fallback_model
        self.quick_model = config.quick_model
        self.keep_alive = config.model_keep_alive
        self.max_reply_tokens = config.max_reply_tokens
        self._thinking_models: dict[str, bool] = {}

    async def _thinks(self, model: str) -> bool:
        """Whether `model` reasons before answering, cached per model name.

        Recent small models ship with thinking enabled by default. For a spoken
        assistant that is doubly unwelcome: the reasoning is generated before the
        first word the user hears, and Ollama will hand back the thought text to
        be read aloud. Asking Ollama what the model can do is cheap and avoids
        sending `think` to models that reject it outright.
        """
        if model in self._thinking_models:
            return self._thinking_models[model]
        capable = False
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(f"{self.host}/api/show", json={"model": model})
                if resp.status_code == 200:
                    capable = "thinking" in (resp.json().get("capabilities") or [])
        except (httpx.HTTPError, ValueError):
            capable = False
        self._thinking_models[model] = capable
        return capable

    async def is_available(self) -> bool:
        ok, _ = await _cached_tags(self.host)
        return ok

    async def list_models(self) -> list[str]:
        ok, models = await _cached_tags(self.host)
        if not ok:
            return []
        return models

    async def warm(self, models: list[str] | None = None) -> dict[str, bool]:
        """Load the voice model before it is first needed.

        Gemma is left cold on 18GB so it does not evict the 4B. A cold model
        costs two to four seconds to load; that cost is paid on the first
        tool or deliberate turn instead of on every greeting.
        """
        targets = models or (
            [self.quick_model]
            if self.model != self.quick_model
            else [self.model]
        )
        loaded: dict[str, bool] = {}
        async with httpx.AsyncClient(timeout=180.0) as client:
            for name in dict.fromkeys(targets):
                try:
                    # An empty prompt loads the weights and returns immediately
                    resp = await client.post(
                        f"{self.host}/api/generate",
                        json={"model": name, "keep_alive": self.keep_alive},
                    )
                    loaded[name] = resp.status_code == 200
                except httpx.HTTPError:
                    loaded[name] = False
        return loaded

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        stream: bool = False,
        model: str | None = None,
        max_tokens: int | None = None,
    ) -> str | AsyncIterator[str]:
        selected = model or self.model
        payload: dict = {
            "model": selected,
            "messages": messages,
            "stream": stream,
            "keep_alive": self.keep_alive,
            "options": {"num_predict": max_tokens or self.max_reply_tokens},
        }
        if await self._thinks(selected):
            payload["think"] = False

        if stream:
            return self._stream_chat(payload)

        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(f"{self.host}/api/chat", json=payload)
            if resp.status_code != 200 and model is None:
                payload["model"] = self.fallback_model
                resp = await client.post(f"{self.host}/api/chat", json=payload)
            resp.raise_for_status()
            return strip_reasoning(resp.json()["message"]["content"])

    async def _stream_chat(self, payload: dict) -> AsyncIterator[str]:
        # Reasoning arrives split across chunks, so the tags are tracked across
        # them rather than searched for within any single one.
        thinking = False
        held = ""

        async with httpx.AsyncClient(timeout=120.0) as client:
            async with client.stream(
                "POST", f"{self.host}/api/chat", json=payload
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    data = json.loads(line)
                    content = data.get("message", {}).get("content", "")
                    if content:
                        held += content
                        while held:
                            if thinking:
                                end = held.lower().find("</think>")
                                if end == -1:
                                    # Discard the thought, but keep enough tail to
                                    # recognize a closing tag split across chunks
                                    held = held[-(len("</think>") - 1) :]
                                    break
                                held = held[end + len("</think>") :].lstrip()
                                thinking = False
                                continue

                            start = held.lower().find("<think>")
                            if start == -1:
                                # Hold back a possible partial opening tag
                                safe = max(0, len(held) - len("<think>"))
                                ready, held = held[:safe], held[safe:]
                                if ready:
                                    yield ready
                                break

                            ready, held = held[:start], held[start:]
                            if ready:
                                yield ready
                            held = held[len("<think>") :]
                            thinking = True

                    if data.get("done"):
                        if held and not thinking:
                            yield held
                        break
