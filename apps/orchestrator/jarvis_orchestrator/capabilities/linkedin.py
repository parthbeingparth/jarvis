"""LinkedIn capability: open or read profiles through the signed-in browser."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote_plus

from jarvis_orchestrator.capabilities.base import Capability, Status, ToolSpec
from jarvis_orchestrator.capabilities.browser import BrowserCapability, normalise_url

_SEARCH = "https://www.linkedin.com/search/results/all/?keywords={query}"


class LinkedInCapability(Capability):
    id = "linkedin"
    name = "LinkedIn"
    description = "Open a LinkedIn profile or search in the signed-in browser and read the page."

    def tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="open_linkedin",
                description="Open a LinkedIn profile URL or search for a person or company.",
                parameters={
                    "query": {
                        "type": "string",
                        "description": "Profile URL or search terms",
                    }
                },
            ),
            ToolSpec(
                name="read_linkedin",
                description="Read a LinkedIn page. Works best when the user is already signed in.",
                parameters={"url": {"type": "string", "description": "LinkedIn URL to read"}},
            ),
        ]

    async def status(self) -> Status:
        return "live"

    async def heal(self) -> dict[str, Any]:
        return {"id": self.id, "healed": True, "reason": "uses the local browser"}

    async def run(self, tool: str, **kwargs: Any) -> dict[str, Any]:
        browser = BrowserCapability()
        try:
            if tool == "open_linkedin":
                result = await self._open(browser, str(kwargs.get("query") or ""))
            elif tool == "read_linkedin":
                result = await self._read(browser, str(kwargs.get("url") or ""))
            else:
                return {"error": f"Unknown LinkedIn tool: {tool}"}
        except Exception as exc:
            self.learn(tool, kwargs, ok=False)
            return {"error": str(exc)}
        self.learn(tool, kwargs, ok="error" not in result)
        return result

    async def _open(self, browser: BrowserCapability, query: str) -> dict[str, Any]:
        cleaned = query.strip()
        if not cleaned:
            return {"error": "Who or what should I open on LinkedIn?"}
        url = normalise_url(cleaned)
        if not url or "linkedin.com" not in url:
            url = _SEARCH.format(query=quote_plus(cleaned))
        result = await browser.run("open_url", url=url)
        if "error" in result:
            return result
        result["summary"] = f"Opened LinkedIn for {cleaned}."
        return result

    async def _read(self, browser: BrowserCapability, raw: str) -> dict[str, Any]:
        url = normalise_url(raw)
        if not url:
            return {"error": "I need a LinkedIn address to read."}
        result = await browser.run("read_page", url=url)
        if "error" in result:
            return result
        if "linkedin.com" in url and "sign in" in (result.get("text") or "").lower()[:400]:
            result["summary"] = (
                "LinkedIn asked for a sign-in. Open the site in your browser first, then ask again."
            )
        return result
