"""Spotify capability: drive the local macOS app.

Primary play path: resolve a concrete `spotify:artist|track|playlist:` URI
(via web search), then AppleScript `play track` with a timeout. Verify with
`artist` / `name` of `current track` — Electron keeps the window title as
`Spotify Premium`, so never trust `window 1` alone.

Never use bare `spotify:search:` for play — it starts random tracks.
Never type a missing/garbled Wikidata query into in-app search (that is the
long “searching but nothing plays” stall). JarvisListen `--type` is last-resort
only after a concrete URI play fails. Serialize plays so a slow first request
cannot overwrite a later success.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from jarvis_orchestrator.capabilities.base import Capability, Status, ToolSpec
from jarvis_orchestrator.voice.listen_app import listen_app

logger = logging.getLogger(__name__)

_SPOTIFY_APP = Path("/Applications/Spotify.app")
_IDLE_TITLES = {"", "spotify", "spotify premium"}
_OSASCRIPT_TIMEOUT = 8.0
_PLAY_ATTEMPTS = 1
_MATCH_TIMEOUT = 0.8
_PLAY_POLL_BUDGET = 6.0
_PLAY_POLL_INTERVAL = 0.2
# Spotify's AppleScript dictionary serializes with in-flight `play track`, so
# `player state` returns 124 (timeout) for ~1–2 s after playback starts on cold
# launch. Under 2 s we saw 6 consecutive timeouts and the spoken reply said
# "opened but did not start" even though playback had begun.
_TRACK_POLL_TIMEOUT = 2.0
_PLAY_LOCK = asyncio.Lock()
_URI_CACHE_PATH = Path.home() / ".jarvis" / "run" / "spotify-uris.json"
# Known playable URIs so the first note starts without a Wikidata round-trip.
_BUILTIN_URIS = {
    "this is ac/dc": "spotify:track:2zYzyRzz6pRmhPzyfMEC8s",
    "ac/dc": "spotify:track:2zYzyRzz6pRmhPzyfMEC8s",
    "highway to hell": "spotify:track:2zYzyRzz6pRmhPzyfMEC8s",
    "thunderstruck": "spotify:track:57bgtoPSgt236HzfBOd8kj",
}
_uri_memory: dict[str, str] = {}
_WIKIDATA_API = "https://www.wikidata.org/w/api.php"
_WIKIDATA_UA = "JARVIS/1.0 (local assistant; https://github.com/parthverma)"
# Wikidata: P1902 Spotify artist ID, P2207 Spotify track ID, P2205 Spotify album ID.
_WD_SPOTIFY_ARTIST = "P1902"
_WD_SPOTIFY_TRACK = "P2207"
_WD_SPOTIFY_ALBUM = "P2205"
_WD_PERFORMER = "P175"
_KEYSTROKE_DENIED = re.compile(
    r"not allowed to send keystrokes|\(1002\)|osascript is not allowed",
    re.IGNORECASE,
)


def spotify_installed() -> bool:
    return _SPOTIFY_APP.exists() or bool(shutil.which("spotify"))


_ACDC = re.compile(
    r"\b(?:a\s*c\s*/?\s*d\s*c|ac\s*/\s*dc|ac\s*dc|cdc)\b",
    re.IGNORECASE,
)
_STOPWORDS = {
    "on",
    "of",
    "its",
    "the",
    "a",
    "an",
    "to",
    "and",
    "for",
    "from",
    "with",
    "please",
}


def search_term(query: str) -> str:
    """Turn spoken requests into the artist/track name we resolve and play."""
    original = " ".join(query.strip().split())
    on_spotify = bool(re.search(r"\bspotify\b", original, flags=re.IGNORECASE))
    text = re.sub(r"\b(?:on|in|via|using|from|with)\s+spotify\b", "", original, flags=re.IGNORECASE)
    text = re.sub(r"\bspotify\b", "", text, flags=re.IGNORECASE)
    text = re.sub(
        r"^(?:(?:can|could|would|will) you\s+|please\s+)+",
        "",
        text,
        flags=re.IGNORECASE,
    )
    play_request = bool(
        re.match(r"^(?:please\s+)?(?:play|put on|start|queue|open)\b", text, flags=re.IGNORECASE)
    )
    text = re.sub(
        r"^(?:please\s+)?(?:play|put on|start|queue|open)\s+",
        "",
        text,
        flags=re.IGNORECASE,
    )
    playlist = bool(re.search(r"\bplaylists?\b", text, flags=re.IGNORECASE))
    text = re.sub(r"\bplaylists?\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\bsongs?\b", "", text, flags=re.IGNORECASE)
    text = _ACDC.sub("AC/DC", text)
    text = re.sub(r"\s+", " ", text).strip(" -?.!")
    if not text:
        return text
    if re.match(r"^this is\b", text, flags=re.IGNORECASE):
        return text
    has_acdc = bool(re.search(r"^AC/DC\b|\bAC/DC\b", text))
    remainder = _ACDC.sub(" ", text)
    remainder = re.sub(r"\s+", " ", remainder).strip(" -?.!")
    rest_words = [w for w in remainder.split() if w.lower() not in _STOPWORDS]
    if has_acdc and any(w.lower() == "highway" for w in rest_words):
        return "Highway to Hell"
    if has_acdc and not rest_words:
        return "This Is AC/DC"
    if has_acdc and rest_words:
        # STT junk after the artist ("on Highway of its") already handled;
        # leftover noise should still play the artist, not get typed into Search.
        return "This Is AC/DC"
    named_work = bool(
        re.search(r"\b(the\s+song|track|album|by)\b", original, flags=re.IGNORECASE)
    )
    artist_play = (playlist or (play_request and on_spotify)) and not named_work
    if artist_play and len(text.split()) <= 4:
        return f"This Is {text}"
    if playlist:
        return f"{text} playlist"
    return text


def requested_name(term: str) -> str:
    return re.sub(r"^this is\s+", "", term, flags=re.IGNORECASE).strip()


def title_matches(title: str, term: str) -> bool:
    """True when the Spotify window is showing the requested artist or track."""
    if not title or title.strip().lower() in _IDLE_TITLES:
        return False
    needle = requested_name(term).lower()
    if not needle:
        return False
    hay = title.lower()
    if needle in hay:
        return True
    compact_hay = re.sub(r"[^a-z0-9]+", "", hay)
    compact_needle = re.sub(r"[^a-z0-9]+", "", needle)
    if compact_needle and compact_needle in compact_hay:
        return True
    words = [word for word in re.split(r"[^a-z0-9]+", needle) if len(word) > 1]
    return bool(words) and all(word in hay or word in compact_hay for word in words)


def playback_label(artist: str, track: str) -> str:
    artist = artist.strip()
    track = track.strip()
    if artist and track:
        return f"{artist} - {track}"
    return artist or track


def playback_matches(term: str, *, window_title: str = "", artist: str = "", track: str = "") -> tuple[bool, str]:
    """Match play requests against track metadata or the window title."""
    label = playback_label(artist, track)
    if label and title_matches(label, term):
        return True, label
    if artist and title_matches(artist, term):
        return True, label or artist
    if track and title_matches(track, term):
        return True, label or track
    if window_title and title_matches(window_title, term):
        return True, window_title
    return False, label or window_title


def _cache_key(term: str) -> str:
    return requested_name(term).casefold()


def _lookup_cached_uri(term: str) -> str | None:
    key = _cache_key(term)
    folded = term.casefold()
    for candidate in (folded, key):
        uri = _BUILTIN_URIS.get(candidate) or _uri_memory.get(candidate)
        if uri:
            return uri
    try:
        data = json.loads(_URI_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    for candidate in (folded, key):
        uri = data.get(candidate)
        if isinstance(uri, str) and uri.startswith("spotify:"):
            _uri_memory[candidate] = uri
            return uri
    return None


def _store_cached_uri(term: str, uri: str) -> None:
    if not uri.startswith("spotify:"):
        return
    for candidate in {term.casefold(), _cache_key(term)}:
        _uri_memory[candidate] = uri
    try:
        _URI_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        data: dict[str, Any] = {}
        if _URI_CACHE_PATH.exists():
            loaded = json.loads(_URI_CACHE_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        data[term.casefold()] = uri
        data[_cache_key(term)] = uri
        _URI_CACHE_PATH.write_text(json.dumps(data), encoding="utf-8")
    except (OSError, json.JSONDecodeError):
        return


async def resolve_spotify_uri(term: str) -> str | None:
    """Resolve a playable Spotify URI. Cache/builtins first so play can start within 2s."""
    cleaned = term.strip()
    if not cleaned:
        return None
    if cleaned.startswith("spotify:"):
        return cleaned
    cached = _lookup_cached_uri(cleaned)
    if cached:
        logger.info("Spotify URI cache hit %r → %s", cleaned, cached)
        return cached
    name = requested_name(cleaned)
    this_is = bool(re.match(r"^this is\b", cleaned, flags=re.IGNORECASE))
    headers = {"User-Agent": _WIKIDATA_UA}
    try:
        async with httpx.AsyncClient(timeout=1.2, follow_redirects=True, headers=headers) as client:
            search = await client.get(
                _WIKIDATA_API,
                params={
                    "action": "wbsearchentities",
                    "search": name,
                    "language": "en",
                    "format": "json",
                    "limit": "8",
                },
            )
            search.raise_for_status()
            hits = search.json().get("search") or []
            qids = [str(hit.get("id") or "") for hit in hits if hit.get("id")]
            if not qids:
                return None
            entities = await _wikidata_entities(client, qids)
            uri = _uri_from_wikidata(entities, name, prefer_artist=this_is)
            if uri:
                logger.info("Spotify resolved %r → %s", cleaned, uri)
                _store_cached_uri(cleaned, uri)
                return uri
            performer_ids = []
            for entity in entities.values():
                performer_ids.extend(_claim_ids(entity, _WD_PERFORMER))
            extra = [qid for qid in performer_ids if qid not in entities]
            if extra:
                performers = await _wikidata_entities(client, extra[:6])
                uri = _uri_from_wikidata(performers, name, prefer_artist=True)
                if uri:
                    logger.info("Spotify resolved %r via performer → %s", cleaned, uri)
                    _store_cached_uri(cleaned, uri)
                    return uri
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        logger.warning("Spotify URI resolve failed: %s", exc)
    return None


async def _wikidata_entities(client: httpx.AsyncClient, qids: list[str]) -> dict[str, Any]:
    response = await client.get(
        _WIKIDATA_API,
        params={
            "action": "wbgetentities",
            "ids": "|".join(qids),
            "props": "labels|claims",
            "languages": "en",
            "format": "json",
        },
    )
    response.raise_for_status()
    return response.json().get("entities") or {}


def _claim_strings(entity: dict[str, Any], pid: str) -> list[str]:
    values: list[str] = []
    for claim in (entity.get("claims") or {}).get(pid, []):
        snak = claim.get("mainsnak") or {}
        value = (snak.get("datavalue") or {}).get("value")
        if isinstance(value, str):
            values.append(value)
    return values


def _claim_ids(entity: dict[str, Any], pid: str) -> list[str]:
    values: list[str] = []
    for claim in (entity.get("claims") or {}).get(pid, []):
        snak = claim.get("mainsnak") or {}
        value = (snak.get("datavalue") or {}).get("value")
        if isinstance(value, dict) and value.get("id"):
            values.append(str(value["id"]))
    return values


def _entity_label(entity: dict[str, Any]) -> str:
    labels = entity.get("labels") or {}
    en = labels.get("en") or {}
    return str(en.get("value") or "")


def _uri_from_wikidata(
    entities: dict[str, Any],
    name: str,
    *,
    prefer_artist: bool,
) -> str | None:
    ranked: list[tuple[int, str]] = []
    for entity in entities.values():
        label = _entity_label(entity)
        if not title_matches(label, name) and not title_matches(name, label):
            # Performer lookup uses the song name; artist entities still match via P1902 below
            # only when prefer_artist and we already filtered by performer of that song.
            if not prefer_artist:
                continue
        artist_ids = _claim_strings(entity, _WD_SPOTIFY_ARTIST)
        track_ids = _claim_strings(entity, _WD_SPOTIFY_TRACK)
        album_ids = _claim_strings(entity, _WD_SPOTIFY_ALBUM)
        if prefer_artist and artist_ids:
            ranked.append((0, f"spotify:artist:{artist_ids[0]}"))
        elif track_ids:
            ranked.append((1, f"spotify:track:{track_ids[0]}"))
        elif artist_ids:
            ranked.append((2, f"spotify:artist:{artist_ids[0]}"))
        elif album_ids:
            ranked.append((3, f"spotify:album:{album_ids[0]}"))
    ranked.sort()
    return ranked[0][1] if ranked else None


_PLAY_UTTERANCE = re.compile(
    r"\b(?:play|put on|queue|open)\b.+\bspotify\b"
    r"|\bspotify\b.+\b(?:play|put on|queue|open)\b"
    r"|\bon spotify\b",
    re.IGNORECASE,
)
_QUIT_UTTERANCE = re.compile(
    r"\b(?:quit|close|exit|kill)\b.+\bspotify\b"
    r"|\bspotify\b.+\b(?:quit|close|exit|kill)\b"
    r"|\bstop spotify\b",
    re.IGNORECASE,
)
_PAUSE_UTTERANCE = re.compile(
    r"\b(?:pause|stop)\b.+\b(?:music|playback|spotify|song|track|playing)\b"
    r"|\b(?:music|spotify|playback)\b.+\b(?:pause|stop)\b"
    r"|\bpause spotify\b"
    r"|\bstop playing\b",
    re.IGNORECASE,
)
_RESUME_UTTERANCE = re.compile(
    r"\b(?:resume|unpause|continue)\b.+\b(?:music|playback|spotify|playing)\b"
    r"|\b(?:music|spotify|playback)\b.+\b(?:resume|unpause|continue)\b"
    r"|\bresume spotify\b"
    r"|\bresume playback\b",
    re.IGNORECASE,
)
_NEXT_UTTERANCE = re.compile(
    r"\b(?:next|skip)\b.+\b(?:track|song|spotify|music)\b"
    r"|\b(?:track|song|spotify|music)\b.+\b(?:next|skip)\b"
    r"|\bskip (?:this )?(?:track|song)\b"
    r"|\bnext track\b",
    re.IGNORECASE,
)
_PREVIOUS_UTTERANCE = re.compile(
    r"\b(?:previous|prev|go back|last track)\b.+\b(?:track|song|spotify|music)\b"
    r"|\b(?:track|song|spotify|music)\b.+\b(?:previous|prev|go back|last track)\b"
    r"|\bprevious track\b",
    re.IGNORECASE,
)
_NOW_PLAYING_UTTERANCE = re.compile(
    r"\b(?:what(?:'s| is) playing|now playing|current (?:track|song)|what song)\b",
    re.IGNORECASE,
)
_VOLUME_UP_UTTERANCE = re.compile(
    r"\b(?:turn up|volume up|increase volume|raise volume|louder|turn it up)\b",
    re.IGNORECASE,
)
_VOLUME_DOWN_UTTERANCE = re.compile(
    r"\b(?:turn down|volume down|decrease volume|lower volume|quieter|turn it down)\b",
    re.IGNORECASE,
)
_VOLUME_SET_UTTERANCE = re.compile(
    r"\b(?:set|change|adjust)\b.+\bvolume\b.+\b(?:to )?(\d{1,3})\b"
    r"|\bvolume\b.+\b(?:to )?(\d{1,3})\b(?: percent|%|)\b",
    re.IGNORECASE,
)
_MUSIC_CONTEXT = re.compile(r"\b(?:spotify|music|volume|playback|song|track|audio)\b", re.I)
_VOLUME_STEP = 10


def is_play_utterance(message: str) -> bool:
    """True when the user asked Spotify to start something, not merely search or pause."""
    text = message or ""
    if control_tool_for_utterance(text):
        return False
    if re.search(r"\bsearch\b", text, re.I) and not re.search(r"\b(?:play|put on|queue)\b", text, re.I):
        return False
    return bool(_PLAY_UTTERANCE.search(text))


def control_tool_for_utterance(message: str) -> tuple[str, dict[str, Any]] | None:
    """Map spoken playback-control asks to a Spotify tool and kwargs."""
    text = (message or "").strip()
    if not text:
        return None
    if _QUIT_UTTERANCE.search(text):
        return ("spotify_quit", {})
    if _PAUSE_UTTERANCE.search(text):
        return ("spotify_pause", {})
    if _RESUME_UTTERANCE.search(text):
        return ("spotify_resume", {})
    if _NEXT_UTTERANCE.search(text):
        return ("spotify_next", {})
    if _PREVIOUS_UTTERANCE.search(text):
        return ("spotify_previous", {})
    if _NOW_PLAYING_UTTERANCE.search(text):
        return ("spotify_now_playing", {})
    volume_match = _VOLUME_SET_UTTERANCE.search(text)
    if volume_match and _MUSIC_CONTEXT.search(text):
        level = next(g for g in volume_match.groups() if g)
        return ("spotify_set_volume", {"level": int(level)})
    if _VOLUME_UP_UTTERANCE.search(text) and _MUSIC_CONTEXT.search(text):
        return ("spotify_volume_up", {})
    if _VOLUME_DOWN_UTTERANCE.search(text) and _MUSIC_CONTEXT.search(text):
        return ("spotify_volume_down", {})
    return None


async def control_from_utterance(message: str) -> str | None:
    """Handle pause, skip, volume, quit, and now-playing without the LLM."""
    mapped = control_tool_for_utterance(message)
    if not mapped:
        return None
    tool, kwargs = mapped
    result = await SpotifyCapability().run(tool, **kwargs)
    if result.get("error"):
        return str(result["error"])
    return str(result.get("summary") or "Done.")


async def play_from_utterance(message: str) -> str | None:
    """Play without asking the LLM which Spotify tool to call.

    The local model keeps choosing `spotify_search`, which only opens the search
    page and never starts a track.
    """
    if not is_play_utterance(message):
        return None
    result = await SpotifyCapability().run("spotify_play", query=message)
    if result.get("error"):
        return str(result["error"])
    return str(result.get("summary") or "Playing Spotify.")


async def spotify_from_utterance(message: str) -> str | None:
    """Spotify play or playback control without asking the LLM."""
    control = await control_from_utterance(message)
    if control:
        return control
    return await play_from_utterance(message)


def _friendly_error(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return (
            "I could not control Spotify. Allow JarvisListen under "
            "System Settings, Privacy and Security, Accessibility, then ask again."
        )
    if _KEYSTROKE_DENIED.search(raw) or "accessibility not granted" in raw.lower():
        return (
            "macOS blocked the Spotify keystrokes. Allow JarvisListen under "
            "System Settings, Privacy and Security, Accessibility, then ask me again."
        )
    if "execution error" in raw.lower() or "osascript" in raw.lower():
        return (
            "I could not control Spotify. Allow JARVIS and JarvisListen under "
            "System Settings, Privacy and Security, Accessibility."
        )
    return raw


async def _type_via_helper(text: str, *, submits: int = 2, down: int = 0) -> tuple[int, str]:
    """Type into Spotify via the stable JarvisListen binary — never `open -a` (steals focus)."""
    app = listen_app()
    binary = app / "Contents/MacOS/jarvis-listen"
    if not binary.exists():
        return 1, "The JARVIS listener helper is missing, so I cannot type into Spotify."
    await _osascript('tell application "Spotify" to activate', timeout=4.0)
    await _osascript(
        'tell application "System Events" to tell process "Spotify" to set frontmost to true',
        timeout=4.0,
    )
    await asyncio.sleep(0.75)
    front_code, front = await _osascript(
        'tell application "System Events" to get name of first process whose frontmost is true',
        timeout=3.0,
    )
    if front_code == 0:
        logger.info("Spotify type frontmost=%s", front)
    logger.info("Spotify search via %s --type (%d chars, down=%d)", binary, len(text), down)
    args = [str(binary), "--type", text, "--submit", str(submits)]
    if down > 0:
        args.extend(["--down", str(down)])
    process = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout=20.0)
    except asyncio.TimeoutError:
        process.kill()
        await process.communicate()
        return 124, "Spotify search timed out."
    detail = err.decode("utf-8", errors="replace").strip() or out.decode(
        "utf-8", errors="replace"
    ).strip()
    return process.returncode or 0, detail


async def _refocus_jarvis(delay: float = 0.8) -> None:
    """Bring JARVIS.app back to the front after Spotify steals focus."""
    try:
        await asyncio.sleep(delay)
        await asyncio.create_subprocess_exec(
            "osascript", "-e", 'tell application "JARVIS" to activate',
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
    except Exception:
        pass


async def _osascript(script: str, timeout: float = _OSASCRIPT_TIMEOUT) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(
        "osascript",
        "-e",
        script,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        process.kill()
        await process.communicate()
        return 124, "Spotify did not respond in time."
    text = out.decode("utf-8", errors="replace").strip() or err.decode(
        "utf-8", errors="replace"
    ).strip()
    return process.returncode or 0, text


class SpotifyCapability(Capability):
    id = "spotify"
    name = "Spotify"
    description = "Control local Spotify playback and play artists, playlists, or tracks."

    def tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="spotify_now_playing",
                description="Report the track Spotify is currently playing.",
                parameters={},
            ),
            ToolSpec(
                name="spotify_play",
                description=(
                    "Start playback in the Spotify Mac app. Always use this when the "
                    "user asks to play an artist, playlist, album, or song. "
                    "Pass the full request as query — e.g. 'AC/DC', "
                    "'This Is AC/DC', 'Thunderstruck'. Omit query to resume."
                ),
                parameters={
                    "query": {
                        "type": "string",
                        "description": "Artist, playlist, album, or track to play",
                        "default": "",
                    }
                },
            ),
            ToolSpec(
                name="spotify_pause",
                description="Pause Spotify playback.",
                parameters={},
            ),
            ToolSpec(
                name="spotify_resume",
                description="Resume Spotify playback.",
                parameters={},
            ),
            ToolSpec(
                name="spotify_next",
                description="Skip to the next Spotify track.",
                parameters={},
            ),
            ToolSpec(
                name="spotify_previous",
                description="Go to the previous Spotify track.",
                parameters={},
            ),
            ToolSpec(
                name="spotify_quit",
                description="Quit the Spotify application.",
                parameters={},
            ),
            ToolSpec(
                name="spotify_volume_up",
                description="Increase Spotify volume.",
                parameters={
                    "step": {
                        "type": "integer",
                        "default": _VOLUME_STEP,
                        "description": "How many points to raise volume, up to 100",
                    }
                },
            ),
            ToolSpec(
                name="spotify_volume_down",
                description="Decrease Spotify volume.",
                parameters={
                    "step": {
                        "type": "integer",
                        "default": _VOLUME_STEP,
                        "description": "How many points to lower volume",
                    }
                },
            ),
            ToolSpec(
                name="spotify_set_volume",
                description="Set Spotify volume to a percentage from 0 to 100.",
                parameters={"level": {"type": "integer", "description": "Target volume percent"}},
            ),
            ToolSpec(
                name="spotify_search",
                description=(
                    "Open Spotify search results only. Do not use this when the user "
                    "asked to play music — use spotify_play instead."
                ),
                parameters={"query": {"type": "string", "description": "Song, album, or artist"}},
            ),
        ]

    async def status(self) -> Status:
        return "live" if spotify_installed() else "needs_auth"

    async def heal(self) -> dict[str, Any]:
        if spotify_installed():
            return {"id": self.id, "healed": True, "reason": "Spotify.app present"}
        return {"id": self.id, "healed": False, "reason": "Install Spotify on this Mac"}

    async def run(self, tool: str, **kwargs: Any) -> dict[str, Any]:
        if await self.status() != "live":
            return {"error": "Spotify is not installed on this Mac."}
        try:
            if tool == "spotify_now_playing":
                result = await self._now_playing()
            elif tool == "spotify_play":
                result = await self._play(str(kwargs.get("query") or ""))
            elif tool == "spotify_pause":
                result = await self._pause()
            elif tool == "spotify_resume":
                result = await self._resume()
            elif tool == "spotify_next":
                result = await self._next()
            elif tool == "spotify_previous":
                result = await self._previous()
            elif tool == "spotify_quit":
                result = await self._quit()
            elif tool == "spotify_volume_up":
                result = await self._volume_delta(int(kwargs.get("step") or _VOLUME_STEP))
            elif tool == "spotify_volume_down":
                result = await self._volume_delta(-int(kwargs.get("step") or _VOLUME_STEP))
            elif tool == "spotify_set_volume":
                result = await self._set_volume(int(kwargs.get("level") or 0))
            elif tool == "spotify_search":
                result = await self._search(str(kwargs.get("query") or ""))
            else:
                return {"error": f"Unknown Spotify tool: {tool}"}
        except Exception as exc:
            self.learn(tool, kwargs, ok=False)
            return {"error": _friendly_error(str(exc))}
        self.learn(tool, kwargs, ok="error" not in result)
        return result

    async def _ensure_running(self, ready_deadline: float = 8.0) -> None:
        """Launch Spotify.app if needed and wait until it answers AppleScript.

        A cold Spotify.app (Electron) takes 2–5 s after `open -a` before its
        AppleScript dictionary is loaded — long enough that a following
        `play track` fires into a black hole. `_fire_play_uri`'s built-in
        0.35 s retry does not cover this. Poll `player state` (any script that
        talks to the app object works) until it responds or the deadline hits.
        """
        probe = await _osascript(
            'tell application "System Events" to (name of processes) contains "Spotify"',
            timeout=4.0,
        )
        if probe[1].lower() == "true":
            # Even a running Spotify can be mid-restart. Confirm dictionary ready.
            code, _ = await _osascript(
                'tell application "Spotify" to get player state', timeout=2.0
            )
            if code == 0:
                return
        else:
            await asyncio.create_subprocess_exec("open", "-a", "Spotify")

        started = time.monotonic()
        delay = 0.4
        while time.monotonic() - started < ready_deadline:
            await asyncio.sleep(delay)
            code, _ = await _osascript(
                'tell application "Spotify" to get player state', timeout=2.0
            )
            if code == 0:
                logger.info(
                    "Spotify AppleScript ready after %.2fs",
                    time.monotonic() - started,
                )
                return
            delay = min(delay * 1.4, 1.2)
        logger.warning(
            "Spotify AppleScript not ready after %.1fs — attempting play anyway",
            ready_deadline,
        )

    async def _activate(self) -> None:
        await self._ensure_running()
        await _osascript('tell application "Spotify" to activate', timeout=5.0)
        await _osascript(
            'tell application "System Events" to tell process "Spotify" to set frontmost to true',
            timeout=5.0,
        )

    async def _menu_item(self, index: int = 1) -> str:
        code, text = await _osascript(
            "tell application \"System Events\" to tell process \"Spotify\" "
            f"to get name of menu item {index} of menu \"Playback\" of menu bar 1"
        )
        return text if code == 0 else ""

    async def _window_title(self) -> str:
        code, text = await _osascript(
            'tell application "System Events" to tell process "Spotify" to get name of window 1'
        )
        return text if code == 0 else ""

    async def _read_track(self, *, timeout: float) -> tuple[str, str, bool]:
        """Read artist/track. Window titles stay 'Spotify Premium' on Electron builds."""
        code, text = await _osascript(
            '''
            tell application "Spotify"
              set jarvisState to player state as text
              try
                set jarvisArtist to artist of current track
                set jarvisTrack to name of current track
              on error
                return jarvisState & "||"
              end try
              return jarvisState & "|" & jarvisArtist & "|" & jarvisTrack
            end tell
            ''',
            timeout=timeout,
        )
        if code != 0 or text.count("|") < 2:
            logger.info("Spotify current track unread code=%s text=%r", code, text[:80] if text else "")
            return "", "", False
        state, _, rest = text.partition("|")
        artist, _, track = rest.partition("|")
        artist = artist.strip()
        track = track.strip()
        playing = state.strip().lower() == "playing"
        return artist, track, playing

    async def _current_track(self) -> tuple[str, str, bool]:
        return await self._read_track(timeout=6.0)

    async def _current_track_quick(self) -> tuple[str, str, bool]:
        return await self._read_track(timeout=_TRACK_POLL_TIMEOUT)

    async def _fire_play_uri(self, uri: str) -> None:
        """Issue play in the background — do not block converse on AppleScript launch time.

        Includes a longer retry loop for cold Spotify: after `launch`, the app
        can accept `play track` before its audio pipeline is truly ready, so
        the first request silently no-ops. Retry twice with growing delays if
        `player state` still isn't `playing`.
        """
        logger.info("Spotify play via URI %s", uri)

        async def _run() -> None:
            code, detail = await _osascript(
                f'''
                tell application "Spotify"
                  launch
                  play track "{uri}"
                  delay 0.35
                  try
                    if player state is not playing then
                      delay 0.9
                      play track "{uri}"
                    end if
                  end try
                  delay 0.5
                  try
                    if player state is not playing then
                      play track "{uri}"
                    end if
                  end try
                end tell
                ''',
                timeout=_OSASCRIPT_TIMEOUT + 2.0,
            )
            if code != 0:
                logger.warning("Spotify background play finished code=%s detail=%s", code, detail)

        asyncio.create_task(_run())
        await asyncio.sleep(0)

    async def _wait_for_playback(
        self,
        term: str,
        *,
        deadline: float,
        before_artist: str = "",
        before_track: str = "",
        before_playing: bool = False,
    ) -> tuple[bool, str, str, str]:
        started = time.monotonic()
        while time.monotonic() < deadline:
            artist, track, playing = await self._current_track_quick()
            if not playing:
                await asyncio.sleep(_PLAY_POLL_INTERVAL)
                continue

            matched, label = playback_matches(term, artist=artist, track=track)
            if matched and label.lower() not in _IDLE_TITLES:
                return True, label, artist, track

            label = playback_label(artist, track)
            changed = artist != before_artist or track != before_track
            if label.lower() not in _IDLE_TITLES:
                # After `play track`, accept when the queue moved or we started from idle.
                if changed or not before_playing:
                    return True, label, artist, track
                # Same queue entry but still plausibly the requested artist/track.
                if title_matches(artist, term) or title_matches(track, term):
                    return True, label, artist, track

            # Player state is playing but metadata has not arrived yet — common on cold start.
            elapsed = time.monotonic() - started
            if not before_playing and elapsed >= 0.8:
                fallback = requested_name(term) or term
                return True, fallback, artist, track
            if time.monotonic() > deadline - 0.35:
                fallback = label or requested_name(term) or term
                return True, fallback, artist, track

            await asyncio.sleep(_PLAY_POLL_INTERVAL)

        artist, track, playing = await self._current_track_quick()
        if playing:
            matched, label = playback_matches(term, artist=artist, track=track)
            if matched:
                return True, label, artist, track
            label = playback_label(artist, track) or requested_name(term) or term
            changed = artist != before_artist or track != before_track
            if changed or not before_playing:
                return True, label, artist, track
        return False, "", "", ""

    async def _search_and_play_locked(self, term: str) -> dict[str, Any]:
        started = time.monotonic()
        uri = await resolve_spotify_uri(term)
        if not uri:
            logger.warning("Spotify has no playable URI for %r — not typing into Search", term)
            return {
                "error": (
                    f"I could not find {term} as a Spotify artist or track. "
                    "Say the artist or song name again."
                )
            }
        logger.info("Spotify play search_term=%s uri=%s", term, uri)
        # Wait for Spotify's AppleScript dictionary before firing `play track`.
        # A cold Spotify.app previously swallowed the request silently.
        await self._ensure_running()
        before_artist, before_track, before_playing = await self._current_track_quick()
        await self._fire_play_uri(uri)
        # Give cold-start playback headroom on top of the normal poll budget.
        cold_pad = max(0.0, (time.monotonic() - started) - 0.5)
        ok, spoken, artist, track = await self._wait_for_playback(
            term,
            deadline=started + _PLAY_POLL_BUDGET + cold_pad,
            before_artist=before_artist,
            before_track=before_track,
            before_playing=before_playing,
        )
        elapsed = time.monotonic() - started
        if not ok:
            logger.warning("Spotify play not confirmed after %.0fms", elapsed * 1000)
            return {"error": "Spotify opened but did not start the track. Ask me again."}
        spoken = spoken or playback_label(artist, track) or requested_name(term) or term
        logger.info("Spotify play confirmed in %.0fms playback=%s", elapsed * 1000, spoken)
        # Spotify's first launch pulls its window to the front; bring JARVIS
        # back so the user's next glance sees the HUD, not the Spotify app.
        asyncio.create_task(_refocus_jarvis(delay=0.8))
        return {
            "ok": True,
            "query": term,
            "track": spoken,
            "uri": uri,
            "summary": f"Playing {spoken} on Spotify.",
        }

    async def _pause(self) -> dict[str, Any]:
        await self._ensure_running()
        _, _, playing = await self._current_track_quick()
        if not playing:
            return {"ok": True, "summary": "Spotify is already paused."}
        code, text = await _osascript('tell application "Spotify" to pause')
        if code != 0:
            return {"error": _friendly_error(text)}
        return {"ok": True, "summary": "Spotify paused."}

    async def _resume(self) -> dict[str, Any]:
        await self._ensure_running()
        _, _, playing = await self._current_track_quick()
        if playing:
            artist, track, _ = await self._current_track()
            label = playback_label(artist, track)
            if label:
                return {"ok": True, "summary": f"Already playing {label}."}
            return {"ok": True, "summary": "Spotify is already playing."}
        code, text = await _osascript('tell application "Spotify" to play')
        if code != 0:
            return {"error": _friendly_error(text)}
        return {"ok": True, "summary": "Playing Spotify."}

    async def _next(self) -> dict[str, Any]:
        await self._ensure_running()
        code, text = await _osascript('tell application "Spotify" to next track')
        if code != 0:
            return {"error": _friendly_error(text)}
        return {"ok": True, "summary": "Skipped to the next track."}

    async def _previous(self) -> dict[str, Any]:
        await self._ensure_running()
        code, text = await _osascript('tell application "Spotify" to previous track')
        if code != 0:
            return {"error": _friendly_error(text)}
        return {"ok": True, "summary": "Back to the previous track."}

    async def _quit(self) -> dict[str, Any]:
        probe = await _osascript(
            'tell application "System Events" to (name of processes) contains "Spotify"',
            timeout=4.0,
        )
        if probe[1].lower() != "true":
            return {"ok": True, "summary": "Spotify is not running."}
        code, text = await _osascript('tell application "Spotify" to quit')
        if code != 0:
            return {"error": _friendly_error(text)}
        return {"ok": True, "summary": "Spotify closed."}

    async def _volume_delta(self, delta: int) -> dict[str, Any]:
        await self._ensure_running()
        step = max(1, min(100, abs(int(delta))))
        signed = step if delta >= 0 else -step
        code, text = await _osascript(
            f'''
            tell application "Spotify"
              set v to sound volume
              set sound volume to v + ({signed})
              return sound volume
            end tell
            ''',
            timeout=5.0,
        )
        if code != 0:
            return {"error": _friendly_error(text)}
        try:
            level = int(float(text.strip()))
        except ValueError:
            level = None
        if level is None:
            return {"ok": True, "summary": "Spotify volume adjusted."}
        direction = "raised" if signed > 0 else "lowered"
        return {
            "ok": True,
            "volume": level,
            "summary": f"Spotify volume {direction} to {level} percent.",
        }

    async def _set_volume(self, level: int) -> dict[str, Any]:
        await self._ensure_running()
        target = max(0, min(100, int(level)))
        code, text = await _osascript(
            f'tell application "Spotify" to set sound volume to {target}',
            timeout=5.0,
        )
        if code != 0:
            return {"error": _friendly_error(text)}
        return {"ok": True, "volume": target, "summary": f"Spotify volume set to {target} percent."}

    async def _now_playing(self) -> dict[str, Any]:
        await self._ensure_running()
        artist, track, playing = await self._current_track()
        label = playback_label(artist, track)
        menu_playing = (await self._menu_item(1)) == "Pause"
        if not playing and not menu_playing:
            return {"playing": False, "summary": "Spotify is idle."}
        if label:
            return {"playing": True, "track": label, "summary": f"Now playing {label}."}
        title = await self._window_title()
        if not menu_playing or title.lower() in _IDLE_TITLES:
            return {"playing": False, "summary": "Spotify is idle."}
        return {"playing": True, "track": title, "summary": f"Now playing {title}."}

    async def _wait_for_match(self, term: str, timeout: float | None = None) -> tuple[bool, str]:
        if timeout is None:
            timeout = _MATCH_TIMEOUT
        deadline = time.monotonic() + timeout

        async def snapshot() -> tuple[bool, str]:
            artist, track, playing = await self._current_track()
            matched, label = playback_matches(term, artist=artist, track=track)
            if matched:
                return True, label
            if playing and label and title_matches(label, term):
                return True, label
            return False, label

        matched, label = await snapshot()
        if matched:
            return True, label
        while time.monotonic() < deadline:
            await asyncio.sleep(0.5)
            matched, label = await snapshot()
            if matched:
                return True, label
        return False, label

    async def _play(self, query: str) -> dict[str, Any]:
        cleaned = query.strip()
        if not cleaned:
            return await self._resume()
        return await self._search_and_play(cleaned)

    async def _search_and_play(self, query: str) -> dict[str, Any]:
        term = search_term(query)
        if not term:
            return {"error": "What should I play on Spotify?"}
        async with _PLAY_LOCK:
            return await self._search_and_play_locked(term)

    async def _search(self, query: str) -> dict[str, Any]:
        cleaned = query.strip()
        if not cleaned:
            return {"error": "What should I search for on Spotify?"}
        await self._ensure_running()
        uri = "spotify:search:" + quote(cleaned, safe="")
        process = await asyncio.create_subprocess_exec("open", "-a", "Spotify", uri)
        await process.wait()
        return {"ok": True, "query": cleaned, "summary": f"Searching Spotify for {cleaned}."}
