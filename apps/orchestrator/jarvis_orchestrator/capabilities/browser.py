"""First live capability: open a URL in the user's browser, or read a page.

Playwright Chromium is used when it is installed, so JavaScript-rendered pages
can be read. Without it, open uses the system browser and read uses a plain HTTP
fetch — enough for the structure to be real, and for tests not to download
Chromium.
"""

from __future__ import annotations

import logging
import re
import webbrowser
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from jarvis_orchestrator.capabilities.base import Capability, Status, ToolSpec

logger = logging.getLogger(__name__)

_URL = re.compile(r"https?://[^\s]+", re.IGNORECASE)
_SEARCH = "https://duckduckgo.com/html/"


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._chunks: list[str] = []
        self._skip = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs) -> None:  # noqa: ANN001
        if tag in {"script", "style", "noscript"}:
            self._skip += 1
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"} and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        text = data.strip()
        if not text:
            return
        if self._in_title:
            self.title += text + " "
            return
        if self._skip:
            return
        self._chunks.append(text)

    def text(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self._chunks)).strip()


def extract_text(html: str) -> tuple[str, str]:
    parser = _TextExtractor()
    parser.feed(html)
    return parser.title.strip(), parser.text()


def normalise_url(raw: str) -> str | None:
    candidate = raw.strip().rstrip(".,)")
    if not candidate:
        return None
    match = _URL.search(candidate)
    if match:
        candidate = match.group(0)
    parsed = urlparse(candidate if "://" in candidate else f"https://{candidate}")
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    host = parsed.hostname or ""
    is_ipv4 = bool(re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", host))
    if not is_ipv4 and not re.search(r"[A-Za-z]", host):
        return None
    return parsed.geturl()


class BrowserCapability(Capability):
    id = "browser"
    name = "Browser"
    description = "Open pages in the system browser and read their text."

    def tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="search_web",
                description="Search the web for a query and return top result snippets.",
                parameters={
                    "query": {"type": "string", "description": "What to search for"},
                    "max_results": {
                        "type": "integer",
                        "default": 5,
                        "description": "How many results to return, up to 8",
                    },
                },
            ),
            ToolSpec(
                name="open_url",
                description="Open a URL in the user's default browser.",
                parameters={"url": {"type": "string"}},
            ),
            ToolSpec(
                name="read_page",
                description="Fetch a page and return its visible text.",
                parameters={"url": {"type": "string"}},
            ),
            ToolSpec(
                name="find_nearby",
                description="Search for businesses or places near a location.",
                parameters={
                    "category": {"type": "string", "description": "What to find, e.g. laptop shop"},
                    "location": {"type": "string", "description": "City or area"},
                    "max_results": {"type": "integer", "default": 5},
                },
            ),
            ToolSpec(
                name="compare_web",
                description="Compare two products, options, or topics using web search.",
                parameters={
                    "left": {"type": "string"},
                    "right": {"type": "string"},
                },
            ),
            ToolSpec(
                name="distance_between",
                description="Estimate driving distance between two cities or places.",
                parameters={
                    "origin": {"type": "string"},
                    "destination": {"type": "string"},
                },
            ),
        ]

    async def status(self) -> Status:
        return "live"

    async def health(self) -> dict[str, Any]:
        playwright = _playwright_available()
        return {
            "id": self.id,
            "status": "live",
            "ok": True,
            "playwright": playwright,
            "engine": "playwright" if playwright else "http",
        }

    async def heal(self) -> dict[str, Any]:
        if _playwright_available():
            return {"id": self.id, "healed": True, "reason": "playwright present"}
        logger.info("Browser capability is using HTTP fallback; Playwright is not installed")
        return {"id": self.id, "healed": True, "reason": "http fallback"}

    async def run(self, tool: str, **kwargs: Any) -> dict[str, Any]:
        if tool == "search_web":
            query = str(kwargs.get("query") or "").strip()
            if not query:
                return {"error": "Tell me what you want me to search for."}
            count = int(kwargs.get("max_results") or 5)
            count = max(1, min(8, count))
            return await self._search(query, count)
        if tool == "find_nearby":
            category = str(kwargs.get("category") or "").strip()
            location = str(kwargs.get("location") or "").strip()
            if not category or not location:
                return {"error": "Tell me what to find and where."}
            count = int(kwargs.get("max_results") or 5)
            count = max(1, min(8, count))
            return await self._search(f"best {category} near {location}", count)
        if tool == "compare_web":
            left = str(kwargs.get("left") or "").strip()
            right = str(kwargs.get("right") or "").strip()
            if not left or not right:
                return {"error": "Tell me the two things you want compared."}
            return await self._compare(left, right)
        if tool == "distance_between":
            origin = str(kwargs.get("origin") or "").strip()
            destination = str(kwargs.get("destination") or "").strip()
            if not origin or not destination:
                return {"error": "Tell me the origin and destination."}
            return await self._distance(origin, destination)
        url = normalise_url(str(kwargs.get("url") or ""))
        if not url:
            return {"error": "I need a web address to open or read."}
        if tool == "open_url":
            return await self._open(url)
        if tool == "read_page":
            return await self._read(url)
        return {"error": f"Unknown browser tool: {tool}"}

    async def _search(self, query: str, max_results: int) -> dict[str, Any]:
        results = await _search_web(query, max_results=max_results)
        ok = bool(results)
        self.learn("search_web", {"query": query, "max_results": max_results}, ok=ok)
        if not ok:
            return {"error": f"I could not find web results for {query}."}
        top = results[0]
        summary = f"Top result: {top['title']} — {top['url']}"
        return {
            "query": query,
            "results": results,
            "summary": summary,
        }

    async def _compare(self, left: str, right: str) -> dict[str, Any]:
        left_results = await _search_web(left, max_results=3)
        right_results = await _search_web(right, max_results=3)
        if not left_results and not right_results:
            return {"error": f"I could not find web results to compare {left} and {right}."}
        left_top = left_results[0] if left_results else {}
        right_top = right_results[0] if right_results else {}
        summary = (
            f"For {left}, top hit: {left_top.get('title') or left}. "
            f"For {right}, top hit: {right_top.get('title') or right}."
        )
        self.learn("compare_web", {"left": left, "right": right}, ok=True)
        return {
            "left": left,
            "right": right,
            "left_results": left_results,
            "right_results": right_results,
            "summary": summary,
        }

    async def _distance(self, origin: str, destination: str) -> dict[str, Any]:
        km, detail = await _route_distance(origin, destination)
        if km is None:
            self.learn("distance_between", {"origin": origin, "destination": destination}, ok=False)
            return {"error": detail or f"I could not calculate distance from {origin} to {destination}."}
        miles = km * 0.621371
        summary = (
            f"Driving distance from {origin} to {destination} is about "
            f"{km:.0f} kilometres, or {miles:.0f} miles."
        )
        self.learn("distance_between", {"origin": origin, "destination": destination}, ok=True)
        return {
            "origin": origin,
            "destination": destination,
            "kilometres": round(km, 1),
            "miles": round(miles, 1),
            "summary": summary,
        }

    async def _open(self, url: str) -> dict[str, Any]:
        opened = webbrowser.open(url, new=2)
        self.learn("open_url", {"url": url}, ok=bool(opened))
        if not opened:
            return {"error": f"I could not open {url}."}
        return {"opened": True, "url": url, "summary": f"Opened {url}."}

    async def _read(self, url: str) -> dict[str, Any]:
        title, text, engine = await _read_page(url)
        ok = bool(text)
        self.learn("read_page", {"url": url}, ok=ok)
        if not ok:
            return {"error": f"I could not read {url}."}
        clipped = text[:4000]
        return {
            "url": url,
            "title": title,
            "text": clipped,
            "engine": engine,
            "summary": _spoken_summary(title, clipped),
        }


def _spoken_summary(title: str, text: str) -> str:
    lead = title or "the page"
    body = text[:280].rsplit(" ", 1)[0] if len(text) > 280 else text
    return f"{lead}. {body}" if body else f"Opened {lead}."


def _strip_tags(text: str) -> str:
    raw = re.sub(r"<[^>]+>", " ", text)
    raw = raw.replace("&nbsp;", " ")
    raw = raw.replace("&amp;", "&")
    raw = raw.replace("&quot;", '"')
    return re.sub(r"\s+", " ", raw).strip()


def _unwrap_duckduckgo(url: str) -> str:
    parsed = urlparse(url)
    if parsed.netloc.endswith("duckduckgo.com") and parsed.path == "/l/":
        query = parse_qs(parsed.query)
        target = query.get("uddg", [url])[0]
        return unquote(target)
    return url


def _extract_results(html: str, max_results: int) -> list[dict[str, str]]:
    links = re.finditer(
        r'<a[^>]+class="[^"]*(?:result__a|result-link)[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    out: list[dict[str, str]] = []
    for match in links:
        url = _unwrap_duckduckgo(match.group(1))
        if not url.startswith(("http://", "https://")):
            continue
        title = _strip_tags(match.group(2))
        snippet = ""
        tail = html[match.end() : match.end() + 1400]
        hit = re.search(
            r'<(?:a|div)[^>]+class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div)>',
            tail,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if hit:
            snippet = _strip_tags(hit.group(1))
        out.append({"title": title or url, "url": url, "snippet": snippet})
        if len(out) >= max_results:
            break
    return out


async def _search_web(query: str, *, max_results: int = 5) -> list[dict[str, str]]:
    async with httpx.AsyncClient(follow_redirects=True, timeout=20.0) as client:
        response = await client.get(
            _SEARCH,
            params={"q": query},
            headers={"User-Agent": "JARVIS/0.1"},
        )
        response.raise_for_status()
    return _extract_results(response.text, max_results=max_results)


async def _geocode(place: str) -> tuple[float, float] | None:
    async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
        response = await client.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": place, "format": "json", "limit": "1"},
            headers={"User-Agent": "JARVIS/0.1"},
        )
        if response.status_code != 200:
            return None
        hits = response.json()
        if not hits:
            return None
        return float(hits[0]["lon"]), float(hits[0]["lat"])


async def _route_distance(origin: str, destination: str) -> tuple[float | None, str]:
    start = await _geocode(origin)
    end = await _geocode(destination)
    if not start or not end:
        return None, "I could not geocode one of those places."
    lon1, lat1 = start
    lon2, lat2 = end
    url = f"https://router.project-osrm.org/route/v1/driving/{lon1},{lat1};{lon2},{lat2}"
    async with httpx.AsyncClient(follow_redirects=True, timeout=20.0) as client:
        response = await client.get(url, params={"overview": "false"})
        if response.status_code != 200:
            return None, "The routing service did not respond."
        payload = response.json()
    routes = payload.get("routes") or []
    if not routes:
        return None, "No driving route was found."
    metres = float(routes[0].get("distance") or 0)
    return metres / 1000.0, ""


def _playwright_available() -> bool:
    try:
        import playwright  # noqa: F401

        return True
    except ImportError:
        return False


async def _read_page(url: str) -> tuple[str, str, str]:
    if _playwright_available():
        try:
            return await _read_with_playwright(url)
        except Exception as exc:
            logger.info("Playwright read failed (%s); falling back to HTTP", exc)
    async with httpx.AsyncClient(follow_redirects=True, timeout=20.0) as client:
        response = await client.get(url, headers={"User-Agent": "JARVIS/0.1"})
        response.raise_for_status()
    title, text = extract_text(response.text)
    return title, text, "http"


async def _read_with_playwright(url: str) -> tuple[str, str, str]:
    from playwright.async_api import async_playwright

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=20000)
            title = await page.title()
            text = await page.inner_text("body")
            return title.strip(), re.sub(r"\s+", " ", text).strip(), "playwright"
        finally:
            await browser.close()
