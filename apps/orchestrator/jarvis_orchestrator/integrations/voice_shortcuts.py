"""Spoken short-circuits for integration asks before the LLM runs."""

from __future__ import annotations

import re

from jarvis_orchestrator.capabilities.catalog import get

_MAIL = re.compile(
    r"\b(?:email|emails|inbox|gmail|unread mail|recent mail|my mail|check mail)\b",
    re.I,
)
_CALENDAR = re.compile(
    r"\b(?:calendar|meeting|meetings|schedule|appointment|appointments|"
    r"what(?:'s| is) on my calendar|events today|today(?:'s)? schedule)\b",
    re.I,
)
_GITHUB = re.compile(
    r"\b(?:github|pull requests?|open prs?|my prs?|notifications?|repos?)\b",
    re.I,
)
_CAPABILITIES = re.compile(
    r"\b(?:browsing capabilities|browse the web|web search|search the web|"
    r"can you browse|do you have browsing|internet access)\b",
    re.I,
)

_OPEN_URL = re.compile(
    r"\b(?:open|visit|browse|navigate)\b.*\b(?:https?://|www\.|[a-z0-9-]+\.[a-z]{2,})",
    re.I,
)
_AUTH_LINES = {
    "gmail": "Gmail is not connected yet. Open CONFIG and connect Google first.",
    "calendar": "Calendar is not connected yet. Open CONFIG and connect Google first.",
    "github": (
        "GitHub is not connected yet. Open CONFIG and save a token, "
        "or run gh auth login in a terminal."
    ),
}


async def integration_reply(message: str) -> str | None:
    """Return a spoken line when an integration ask should not hit the LLM."""
    text = (message or "").strip()
    if not text:
        return None

    if _CAPABILITIES.search(text):
        return (
            "Yes, sir. I can search the web, read pages, compare options, "
            "and estimate distances between places. Ask me directly."
        )

    if _MAIL.search(text):
        cap = get("gmail")
        if cap and await cap.status() != "live":
            return _AUTH_LINES["gmail"]

    if _CALENDAR.search(text):
        cap = get("calendar")
        if cap and await cap.status() != "live":
            return _AUTH_LINES["calendar"]

    if _GITHUB.search(text) and not _OPEN_URL.search(text):
        cap = get("github")
        if cap and await cap.status() != "live":
            return _AUTH_LINES["github"]

    return None
