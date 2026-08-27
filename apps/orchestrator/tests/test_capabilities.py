"""Capability catalog, browser tools, and the skills log."""

from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from jarvis_orchestrator.capabilities.base import StubCapability
from jarvis_orchestrator.capabilities.browser import BrowserCapability, extract_text, normalise_url
from jarvis_orchestrator.capabilities.catalog import execute, list_public
from jarvis_orchestrator.capabilities.skills import recent

_REAL_ASYNCIO_SLEEP = asyncio.sleep


async def _fast_sleep(delay: float = 0) -> None:
    """Skip poll delays in tests but always yield so background play tasks can run."""
    await _REAL_ASYNCIO_SLEEP(0)


class _FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = (
            b"<html><title>Fixture</title><body>"
            b"<script>secret()</script><p>Hello from JARVIS.</p>"
            b"</body></html>"
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return


@pytest.mark.asyncio
async def test_catalog_lists_live_browser_and_integrations():
    listing = await list_public()
    by_id = {item["id"]: item for item in listing}
    assert by_id["browser"]["status"] == "live"
    assert by_id["github"]["status"] in {"live", "needs_auth"}
    assert "list_pull_requests" in by_id["github"]["tools"]
    assert by_id["spotify"]["status"] in {"live", "needs_auth"}
    assert "spotify_now_playing" in by_id["spotify"]["tools"]
    assert by_id["linkedin"]["status"] == "live"
    assert "open_linkedin" in by_id["linkedin"]["tools"]
    assert by_id["gmail"]["status"] in {"live", "needs_auth"}
    assert by_id["workshop"]["status"] == "live"
    assert "build_app" in by_id["workshop"]["tools"]


@pytest.mark.asyncio
async def test_stub_refuses_until_connected():
    stub = StubCapability("github", "GitHub", "PRs")
    result = await stub.run("review_pr", url="https://github.com/x/y/pull/1")
    assert "not connected yet" in result["error"]


@pytest.mark.asyncio
async def test_github_lists_prs_via_gh(monkeypatch):
    async def _ready() -> bool:
        return True

    async def _gh(*args: str):
        if args[:2] == ("search", "prs"):
            payload = (
                '[{"title":"Fix HUD","url":"https://github.com/a/b/pull/1",'
                '"number":1,"repository":{"nameWithOwner":"a/b"}}]'
            )
            return 0, payload, ""
        return 1, "", "unused"

    monkeypatch.setattr("jarvis_orchestrator.capabilities.github.github_ready", _ready)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.github._run_gh", _gh)
    from jarvis_orchestrator.capabilities.github import GithubCapability

    result = await GithubCapability().run("list_pull_requests")
    assert "Fix HUD" in result["summary"]
    assert result["pull_requests"][0]["number"] == 1


@pytest.mark.asyncio
async def test_github_refuses_until_connected(monkeypatch):
    async def _disconnected() -> bool:
        return False

    monkeypatch.setattr("jarvis_orchestrator.capabilities.github.github_ready", _disconnected)
    from jarvis_orchestrator.capabilities.github import GithubCapability

    result = await GithubCapability().run("list_pull_requests")
    assert "not connected" in result["error"].lower()


@pytest.mark.asyncio
async def test_linkedin_open_uses_browser_search(monkeypatch):
    opened: list[str] = []

    async def _open(self, tool: str, **kwargs):
        opened.append(str(kwargs.get("url") or ""))
        return {"opened": True, "url": kwargs.get("url")}

    monkeypatch.setattr(
        "jarvis_orchestrator.capabilities.browser.BrowserCapability.run",
        _open,
    )
    from jarvis_orchestrator.capabilities.linkedin import LinkedInCapability

    result = await LinkedInCapability().run("open_linkedin", query="Satya Nadella")
    assert result["opened"] is True
    assert "linkedin.com" in (opened[0] or "")
    assert "Satya" in result["summary"]


@pytest.mark.asyncio
async def test_spotify_search_opens_uri(monkeypatch):
    monkeypatch.setattr(
        "jarvis_orchestrator.capabilities.spotify.spotify_installed",
        lambda: True,
    )

    async def _script(script: str, timeout: float = 8.0):
        return 0, "true"

    launched: list[tuple] = []

    async def _fake_exec(*args, **kwargs):
        launched.append(args)

        class _Proc:
            async def wait(self):
                return 0

        return _Proc()

    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._osascript", _script)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify.asyncio.create_subprocess_exec", _fake_exec)
    from jarvis_orchestrator.capabilities.spotify import SpotifyCapability

    result = await SpotifyCapability().run("spotify_search", query="kind of blue")
    assert result["ok"] is True
    assert "kind of blue" in result["summary"].lower()
    assert any("spotify:search:" in str(item) for item in launched)


def test_spotify_playlist_query_becomes_this_is_search():
    from jarvis_orchestrator.capabilities.spotify import (
        is_play_utterance,
        playback_matches,
        search_term,
        title_matches,
    )

    assert search_term("play AC/DC playlist on spotify") == "This Is AC/DC"
    assert search_term("Can you play AC/DC on Spotify?") == "This Is AC/DC"
    assert search_term("Play AC/DC songs on Spotify") == "This Is AC/DC"
    assert search_term("Play AC/DC on Highway of its Spotify.") == "Highway to Hell"
    assert search_term("Highway to Hell on Spotify.") == "Highway to Hell"
    assert search_term("Play CDC on Spotify") == "This Is AC/DC"
    assert search_term("Can you open AC/DC on Spotify?") == "This Is AC/DC"
    assert search_term("Thunderstruck") == "Thunderstruck"
    assert is_play_utterance("Can you play AC/DC on Spotify?")
    assert is_play_utterance("Highway to Hell on Spotify.")
    assert is_play_utterance("Can you open AC/DC on Spotify?")
    assert not is_play_utterance("search AC/DC on Spotify")
    assert title_matches("AC/DC - Highway to Hell", "This Is AC/DC")
    assert title_matches("Thunderstruck", "Thunderstruck")
    assert not title_matches("Queued Song – Other Artist", "This Is AC/DC")
    assert not title_matches("Spotify", "This Is AC/DC")
    matched, label = playback_matches(
        "This Is AC/DC",
        window_title="Spotify Premium",
        artist="AC/DC",
        track="Thunderstruck",
    )
    assert matched is True
    assert label == "AC/DC - Thunderstruck"


@pytest.mark.asyncio
async def test_spotify_missing_uri_does_not_type_into_search(monkeypatch):
    monkeypatch.setattr(
        "jarvis_orchestrator.capabilities.spotify.spotify_installed",
        lambda: True,
    )
    typed: list[str] = []

    async def _resolve(_term: str):
        return None

    async def _script(script: str, timeout: float = 8.0):
        if "contains \"Spotify\"" in script:
            return 0, "true"
        return 0, ""

    async def _type(term: str, submits: int = 2, down: int = 0):
        typed.append(term)
        return 0, ""

    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify.resolve_spotify_uri", _resolve)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._osascript", _script)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._type_via_helper", _type)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify.asyncio.sleep", _fast_sleep)
    from jarvis_orchestrator.capabilities.spotify import SpotifyCapability

    result = await SpotifyCapability().run("spotify_play", query="xyzzy-not-a-band on Spotify")
    assert "error" in result
    assert typed == []


@pytest.mark.asyncio
async def test_spotify_play_uses_resolved_uri(monkeypatch):
    monkeypatch.setattr(
        "jarvis_orchestrator.capabilities.spotify.spotify_installed",
        lambda: True,
    )
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._MATCH_TIMEOUT", 0)
    scripts: list[str] = []
    typed: list[str] = []

    async def _resolve(_term: str):
        return "spotify:artist:711MCceyCBcFnzjGY4Q7Un"

    async def _script(script: str, timeout: float = 8.0):
        scripts.append(script)
        if "play track" in script:
            return 0, "playing|AC/DC|Highway to Hell"
        if "menu item 1" in script:
            return 0, "Pause"
        if "player state as text" in script:
            return 0, "playing|AC/DC|Highway to Hell"
        if "name of window 1" in script:
            return 0, "Spotify Premium"
        if "contains \"Spotify\"" in script:
            return 0, "true"
        return 0, ""

    async def _type(term: str, submits: int = 2, down: int = 0):
        typed.append(term)
        return 0, ""

    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify.resolve_spotify_uri", _resolve)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._osascript", _script)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._type_via_helper", _type)

    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify.asyncio.sleep", _fast_sleep)
    from jarvis_orchestrator.capabilities.spotify import SpotifyCapability

    result = await SpotifyCapability().run("spotify_play", query="AC/DC playlist")
    assert result["ok"] is True
    assert typed == []
    assert any("play track" in item and "spotify:artist:711MCceyCBcFnzjGY4Q7Un" in item for item in scripts)
    assert not any("keystroke" in item for item in scripts)
    assert "AC/DC" in result["summary"] or "Highway to Hell" in result["summary"]


@pytest.mark.asyncio
async def test_spotify_keystroke_error_is_spoken_in_plain_english(monkeypatch):
    monkeypatch.setattr(
        "jarvis_orchestrator.capabilities.spotify.spotify_installed",
        lambda: True,
    )

    async def _resolve(_term: str):
        return "spotify:artist:711MCceyCBcFnzjGY4Q7Un"

    async def _script(script: str, timeout: float = 8.0):
        if "contains \"Spotify\"" in script:
            return 0, "true"
        if "play track" in script:
            return 1, "play track failed"
        return 0, ""

    async def _type(_term: str, submits: int = 2, down: int = 0):
        return (
            1,
            '147:179: execution error: System Events got an error: osascript is not allowed to send keystrokes. (1002)',
        )

    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify.resolve_spotify_uri", _resolve)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._osascript", _script)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._type_via_helper", _type)

    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify.asyncio.sleep", _fast_sleep)
    from jarvis_orchestrator.capabilities.spotify import SpotifyCapability, play_from_utterance

    result = await SpotifyCapability().run("spotify_play", query="Play AC/DC songs on Spotify")
    assert "error" in result
    assert "1002" not in result["error"]
    assert "osascript" not in result["error"].lower()
    spoken = await play_from_utterance("Play AC/DC songs on Spotify")
    assert spoken and "1002" not in spoken


@pytest.mark.asyncio
async def test_spotify_play_retries_until_playback_matches(monkeypatch):
    monkeypatch.setattr(
        "jarvis_orchestrator.capabilities.spotify.spotify_installed",
        lambda: True,
    )
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._MATCH_TIMEOUT", 0)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._PLAY_ATTEMPTS", 3)
    scripts: list[str] = []
    tracks = ["playing|Other Artist|Queued Hit", "playing|AC/DC|Thunderstruck"]

    async def _resolve(_term: str):
        return "spotify:artist:711MCceyCBcFnzjGY4Q7Un"

    async def _script(script: str, timeout: float = 8.0):
        scripts.append(script)
        if "play track" in script:
            return 0, "playing|AC/DC|Highway to Hell"
        if "menu item 1" in script:
            return 0, "Pause"
        if "player state as text" in script:
            artist_track = tracks[0]
            if len(tracks) > 1:
                tracks.pop(0)
            return 0, artist_track
        if "name of window 1" in script:
            return 0, "Spotify Premium"
        if "contains \"Spotify\"" in script:
            return 0, "true"
        return 0, ""

    async def _type(term: str, submits: int = 2, down: int = 0):
        return 0, ""

    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify.resolve_spotify_uri", _resolve)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._osascript", _script)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._type_via_helper", _type)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify.asyncio.sleep", _fast_sleep)
    from jarvis_orchestrator.capabilities.spotify import SpotifyCapability

    result = await SpotifyCapability().run("spotify_play", query="Play AC/DC songs on Spotify")
    assert result["ok"] is True
    assert sum(1 for item in scripts if "play track" in item) == 1
    assert not any('click menu item "Play"' in item for item in scripts)
    assert "AC/DC" in result["summary"] or "Thunderstruck" in result["summary"]


@pytest.mark.asyncio
async def test_spotify_play_does_not_resume_queue_when_search_misses(monkeypatch):
    monkeypatch.setattr(
        "jarvis_orchestrator.capabilities.spotify.spotify_installed",
        lambda: True,
    )
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._MATCH_TIMEOUT", 0)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._PLAY_ATTEMPTS", 2)
    scripts: list[str] = []

    async def _resolve(_term: str):
        return "spotify:artist:711MCceyCBcFnzjGY4Q7Un"

    async def _script(script: str, timeout: float = 8.0):
        scripts.append(script)
        if "play track" in script:
            return 0, "playing|AC/DC|Highway to Hell"
        if "menu item 1" in script:
            return 0, "Pause"
        if "player state as text" in script:
            return 0, "playing|AC/DC|Highway to Hell"
        if "name of window 1" in script:
            return 0, "Spotify Premium"
        if "contains \"Spotify\"" in script:
            return 0, "true"
        return 0, ""

    async def _type(term: str, submits: int = 2, down: int = 0):
        return 0, ""

    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify.resolve_spotify_uri", _resolve)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._osascript", _script)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._type_via_helper", _type)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify.asyncio.sleep", _fast_sleep)
    from jarvis_orchestrator.capabilities.spotify import SpotifyCapability

    result = await SpotifyCapability().run("spotify_play", query="Play AC/DC songs on Spotify")
    assert result["ok"] is True
    assert any("play track" in item and "spotify:artist:" in item for item in scripts)
    assert not any('click menu item "Play"' in item for item in scripts)
    assert not any("keystroke" in item for item in scripts)


@pytest.mark.asyncio
async def test_spotify_play_succeeds_when_playing_before_metadata_arrives(monkeypatch):
    monkeypatch.setattr(
        "jarvis_orchestrator.capabilities.spotify.spotify_installed",
        lambda: True,
    )
    poll_calls = {"n": 0}

    async def _resolve(_term: str):
        return "spotify:track:2zYzyRzz6pRmhPzyfMEC8s"

    async def _script(script: str, timeout: float = 8.0):
        if "play track" in script:
            return 0, ""
        if "player state as text" in script:
            poll_calls["n"] += 1
            if poll_calls["n"] >= 3:
                return 0, "playing|AC/DC|Highway to Hell"
            return 0, "playing||"
        if "contains \"Spotify\"" in script:
            return 0, "true"
        return 0, ""

    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify.resolve_spotify_uri", _resolve)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._osascript", _script)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify.asyncio.sleep", _fast_sleep)
    from jarvis_orchestrator.capabilities.spotify import SpotifyCapability

    result = await SpotifyCapability().run("spotify_play", query="Play AC/DC on Spotify")
    assert result["ok"] is True
    assert "did not start" not in result.get("summary", "").lower()
    assert "AC/DC" in result["summary"] or "Highway to Hell" in result["summary"]


@pytest.mark.asyncio
async def test_spotify_play_succeeds_when_play_script_times_out_but_audio_starts(monkeypatch):
    monkeypatch.setattr(
        "jarvis_orchestrator.capabilities.spotify.spotify_installed",
        lambda: True,
    )
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._PLAY_POLL_BUDGET", 0.5)
    poll_calls = {"n": 0}

    async def _resolve(_term: str):
        return "spotify:track:2zYzyRzz6pRmhPzyfMEC8s"

    async def _script(script: str, timeout: float = 8.0):
        if "play track" in script:
            return 124, "Spotify did not respond in time."
        if "player state as text" in script:
            poll_calls["n"] += 1
            if poll_calls["n"] >= 2:
                return 0, "playing|AC/DC|Highway to Hell"
            return 0, "stopped||"
        return 0, ""

    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify.resolve_spotify_uri", _resolve)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._osascript", _script)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify.asyncio.sleep", _fast_sleep)
    from jarvis_orchestrator.capabilities.spotify import SpotifyCapability

    result = await SpotifyCapability().run("spotify_play", query="Play AC/DC on Spotify")
    assert result["ok"] is True
    assert "respond in time" not in result.get("summary", "").lower()
    assert "AC/DC" in result["summary"] or "Highway to Hell" in result["summary"]


@pytest.mark.asyncio
async def test_spotify_control_tools_use_native_applescript(monkeypatch):
    monkeypatch.setattr(
        "jarvis_orchestrator.capabilities.spotify.spotify_installed",
        lambda: True,
    )
    scripts: list[str] = []

    async def _ensure(self) -> None:
        return None

    async def _script(script: str, timeout: float = 8.0):
        scripts.append(script)
        if "player state as text" in script:
            return 0, "playing|AC/DC|Thunderstruck"
        if script.strip() == 'tell application "Spotify" to pause':
            return 0, ""
        if script.strip() == 'tell application "Spotify" to next track':
            return 0, ""
        if "sound volume" in script:
            return 0, "55"
        if script.strip() == 'tell application "Spotify" to quit':
            return 0, ""
        if 'contains "Spotify"' in script:
            return 0, "true"
        return 0, ""

    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify.SpotifyCapability._ensure_running", _ensure)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._osascript", _script)
    from jarvis_orchestrator.capabilities.spotify import SpotifyCapability

    pause = await SpotifyCapability().run("spotify_pause")
    nxt = await SpotifyCapability().run("spotify_next")
    louder = await SpotifyCapability().run("spotify_volume_up")
    quit_app = await SpotifyCapability().run("spotify_quit")

    assert pause["summary"] == "Spotify paused."
    assert nxt["summary"] == "Skipped to the next track."
    assert louder["volume"] == 55
    assert quit_app["summary"] == "Spotify closed."
    assert not any("click menu item" in item for item in scripts)
    assert not any("keystroke" in item for item in scripts)


def test_spotify_control_utterance_mapping():
    from jarvis_orchestrator.capabilities.spotify import control_tool_for_utterance, is_play_utterance

    assert control_tool_for_utterance("Pause Spotify") == ("spotify_pause", {})
    assert control_tool_for_utterance("Skip this track on Spotify") == ("spotify_next", {})
    assert control_tool_for_utterance("Close Spotify") == ("spotify_quit", {})
    assert control_tool_for_utterance("Turn up the music volume") == ("spotify_volume_up", {})
    assert control_tool_for_utterance("Set Spotify volume to 40") == ("spotify_set_volume", {"level": 40})
    assert control_tool_for_utterance("What's playing?") == ("spotify_now_playing", {})
    assert not is_play_utterance("Pause Spotify")
    assert is_play_utterance("Play AC/DC on Spotify")


@pytest.mark.asyncio
async def test_spotify_from_utterance_routes_control_before_play(monkeypatch):
    monkeypatch.setattr(
        "jarvis_orchestrator.capabilities.spotify.spotify_installed",
        lambda: True,
    )

    async def _ensure(self) -> None:
        return None

    async def _script(script: str, timeout: float = 8.0):
        if "player state as text" in script:
            return 0, "playing|AC/DC|Thunderstruck"
        if script.strip() == 'tell application "Spotify" to pause':
            return 0, ""
        return 0, ""

    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify.SpotifyCapability._ensure_running", _ensure)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.spotify._osascript", _script)
    from jarvis_orchestrator.capabilities.spotify import spotify_from_utterance

    spoken = await spotify_from_utterance("Pause the music on Spotify")
    assert spoken == "Spotify paused."


def test_extract_text_drops_scripts():
    title, text = extract_text(
        "<html><title>Page</title><body><script>x</script><p>Visible</p></body></html>"
    )
    assert title == "Page"
    assert "Visible" in text
    assert "x" not in text


def test_normalise_url_rejects_bare_numbers():
    assert normalise_url("3.14") is None
    assert normalise_url("example.com").startswith("https://example.com")
    assert normalise_url("http://127.0.0.1:8765/") == "http://127.0.0.1:8765/"


@pytest.mark.asyncio
async def test_read_page_against_local_fixture():
    server = HTTPServer(("127.0.0.1", 0), _FixtureHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        result = await BrowserCapability().run("read_page", url=f"http://127.0.0.1:{port}/")
    finally:
        server.shutdown()
    assert "error" not in result
    assert result["title"] == "Fixture"
    assert "Hello from JARVIS" in result["text"]
    assert recent()[-1]["tool"] == "read_page"
    assert recent()[-1]["ok"] is True


@pytest.mark.asyncio
async def test_open_url_uses_the_system_browser(monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(
        "jarvis_orchestrator.capabilities.browser.webbrowser.open",
        lambda url, new=2: opened.append(url) or True,
    )
    result = await execute("browser", "open_url", url="https://example.com")
    assert result["opened"] is True
    assert opened == ["https://example.com"]


@pytest.mark.asyncio
async def test_search_web_returns_ranked_results(monkeypatch):
    async def _fake_search(query: str, *, max_results: int = 5):
        assert query == "best laptop shop in delhi"
        assert max_results == 3
        return [
            {
                "title": "Top Laptop Stores in Delhi",
                "url": "https://example.com/laptops-delhi",
                "snippet": "A curated list of highly rated laptop retailers.",
            }
        ]

    monkeypatch.setattr("jarvis_orchestrator.capabilities.browser._search_web", _fake_search)
    result = await BrowserCapability().run(
        "search_web",
        query="best laptop shop in delhi",
        max_results=3,
    )
    assert "error" not in result
    assert result["results"][0]["url"] == "https://example.com/laptops-delhi"
    assert "Top result:" in result["summary"]


@pytest.mark.asyncio
async def test_compare_web_returns_both_sides(monkeypatch):
    async def _fake_search(query: str, *, max_results: int = 5):
        return [{"title": query, "url": f"https://example.com/{query}", "snippet": query}]

    monkeypatch.setattr("jarvis_orchestrator.capabilities.browser._search_web", _fake_search)
    result = await BrowserCapability().run("compare_web", left="MacBook Air", right="Dell XPS")
    assert "error" not in result
    assert "MacBook Air" in result["summary"]
    assert "Dell XPS" in result["summary"]


@pytest.mark.asyncio
async def test_distance_between_uses_route(monkeypatch):
    async def _fake_route(origin: str, destination: str):
        return 1150.0, ""

    monkeypatch.setattr("jarvis_orchestrator.capabilities.browser._route_distance", _fake_route)
    result = await BrowserCapability().run(
        "distance_between",
        origin="Delhi",
        destination="Mumbai",
    )
    assert result["kilometres"] == 1150.0
    assert "Delhi" in result["summary"]


@pytest.mark.asyncio
async def test_integration_reply_for_browsing_question():
    from jarvis_orchestrator.integrations.voice_shortcuts import integration_reply

    spoken = await integration_reply("Do you have browsing capabilities?")
    assert spoken and "search the web" in spoken.lower()


@pytest.mark.asyncio
async def test_integration_reply_auth_short_circuits(monkeypatch):
    from jarvis_orchestrator.integrations import voice_shortcuts as vs

    class _Cap:
        async def status(self) -> str:
            return "needs_auth"

    monkeypatch.setattr(vs, "get", lambda _id: _Cap())

    assert "CONFIG" in (await vs.integration_reply("Check my email") or "")
    assert "CONFIG" in (await vs.integration_reply("What's on my calendar today?") or "")
    assert "CONFIG" in (await vs.integration_reply("List my GitHub repos") or "")
    assert await vs.integration_reply("Open github.com") is None


@pytest.mark.asyncio
async def test_gmail_search_and_read_mail(monkeypatch):
    async def _tokens():
        return {"access_token": "x"}

    async def _search(query: str, *, limit: int = 10):
        assert query == "invoice"
        return {
            "messages": [
                {"id": "m1", "from": "billing@acme.com", "subject": "Invoice due"},
            ]
        }

    async def _read(message_id: str):
        assert message_id == "m1"
        return {
            "id": "m1",
            "from": "billing@acme.com",
            "subject": "Invoice due",
            "body": "Please pay by Friday.",
        }

    monkeypatch.setattr("jarvis_orchestrator.capabilities.gmail.oauth_stub._tokens", _tokens)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.gmail.oauth_stub.search_gmail", _search)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.gmail.oauth_stub.read_gmail", _read)
    from jarvis_orchestrator.capabilities.gmail import GmailCapability

    searched = await GmailCapability().run("search_mail", query="invoice")
    assert "Invoice due" in searched["summary"]
    read = await GmailCapability().run("read_mail", message_id="m1")
    assert "billing@acme.com" in read["summary"]


@pytest.mark.asyncio
async def test_calendar_events_today(monkeypatch):
    async def _tokens():
        return {"access_token": "x"}

    async def _events_today(*, limit: int = 15):
        assert limit == 5
        return {
            "events": [
                {"summary": "Standup", "start": "2026-08-19T10:00:00+05:30"},
            ]
        }

    monkeypatch.setattr("jarvis_orchestrator.capabilities.gmail.oauth_stub._tokens", _tokens)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.gmail.oauth_stub.events_today", _events_today)
    from jarvis_orchestrator.capabilities.gmail import CalendarCapability

    result = await CalendarCapability().run("events_today", limit=5)
    assert "Standup" in result["summary"]


@pytest.mark.asyncio
async def test_github_list_repos_and_issues(monkeypatch):
    async def _ready() -> bool:
        return True

    async def _gh(*args: str):
        if args[:2] == ("repo", "list"):
            payload = '[{"nameWithOwner":"parth/jarvis","description":"HUD","url":"https://github.com/parth/jarvis"}]'
            return 0, payload, ""
        if args[:2] == ("issue", "list"):
            payload = '[{"title":"Fix boot","number":12,"url":"https://github.com/parth/jarvis/issues/12","state":"OPEN"}]'
            return 0, payload, ""
        return 1, "", "unused"

    monkeypatch.setattr("jarvis_orchestrator.capabilities.github.github_ready", _ready)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.github._run_gh", _gh)
    from jarvis_orchestrator.capabilities.github import GithubCapability

    repos = await GithubCapability().run("list_repos", limit=5)
    assert "parth/jarvis" in repos["summary"]
    issues = await GithubCapability().run("list_issues", repo="parth/jarvis", limit=5)
    assert "Fix boot" in issues["summary"]


@pytest.mark.asyncio
async def test_find_nearby_builds_local_search(monkeypatch):
    async def _fake_search(query: str, *, max_results: int = 5):
        assert query == "best laptop shop near Delhi"
        assert max_results == 4
        return [{"title": "Delhi Tech Hub", "url": "https://example.com/hub", "snippet": "Laptops"}]

    monkeypatch.setattr("jarvis_orchestrator.capabilities.browser._search_web", _fake_search)
    result = await BrowserCapability().run(
        "find_nearby",
        category="laptop shop",
        location="Delhi",
        max_results=4,
    )
    assert "Delhi Tech Hub" in result["summary"]


@pytest.mark.asyncio
async def test_desktop_lists_and_opens_apps(monkeypatch, tmp_path):
    fake_app = tmp_path / "Notes.app"
    fake_app.mkdir()
    monkeypatch.setattr(
        "jarvis_orchestrator.capabilities.desktop._iter_apps",
        lambda: [fake_app],
    )

    calls: list[tuple[str, ...]] = []

    async def _fake_run(*args: str, timeout: float = 20.0):
        calls.append(args)
        if args[:2] == ("open", "-a"):
            return 0, "", ""
        if "System Events" in " ".join(args):
            return 0, "Notes, Safari", ""
        return 0, "", ""

    monkeypatch.setattr("jarvis_orchestrator.capabilities.desktop._run", _fake_run)
    listed = await execute("desktop", "list_apps")
    assert "Notes" in listed["summary"]
    opened = await execute("desktop", "open_app", name="notes")
    assert opened["ok"] is True
    assert ("open", "-a", "Notes") in calls
