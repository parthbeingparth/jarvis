"""Google Gmail/Calendar OAuth with PKCE and macOS Keychain storage."""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
import time
import urllib.parse
import webbrowser
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from jarvis_core.config import load_config, save_config

from .keychain import delete, load_json, store_json

oauth_router = APIRouter(tags=["oauth"])

GOOGLE_ACCOUNT = "google.oauth"
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
REDIRECT_URI = "http://127.0.0.1:8765/api/integrations/callback/google"
SCOPES = [
    "openid",
    "email",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.readonly",
]

# OAuth state is short-lived and process-local by design. Restarting JARVIS
# invalidates an unfinished browser flow rather than accepting an old callback.
_pending: dict[str, dict[str, str | float]] = {}


class OAuthStartRequest(BaseModel):
    provider: str
    open_browser: bool = True


class GoogleConfigRequest(BaseModel):
    client_id: str


class GithubTokenRequest(BaseModel):
    token: str


def _client_id() -> str | None:
    return os.environ.get("JARVIS_GOOGLE_CLIENT_ID") or load_config().google_client_id


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    return verifier, challenge


async def _tokens() -> dict[str, Any] | None:
    return await load_json(GOOGLE_ACCOUNT)


async def _access_token() -> str:
    tokens = await _tokens()
    if not tokens:
        raise HTTPException(status_code=401, detail="Google is not connected")
    if float(tokens.get("expires_at", 0)) > time.time() + 60:
        return str(tokens["access_token"])

    refresh_token = tokens.get("refresh_token")
    client_id = _client_id()
    if not refresh_token or not client_id:
        raise HTTPException(status_code=401, detail="Google authorization expired")

    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(
            GOOGLE_TOKEN,
            data={
                "client_id": client_id,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
    if response.status_code != 200:
        raise HTTPException(status_code=401, detail="Google token refresh failed")
    refreshed = response.json()
    tokens.update(refreshed)
    tokens["refresh_token"] = refresh_token
    tokens["expires_at"] = time.time() + float(refreshed.get("expires_in", 3600))
    await store_json(GOOGLE_ACCOUNT, tokens)
    return str(tokens["access_token"])


@oauth_router.get("/providers")
async def list_providers():
    from jarvis_orchestrator.capabilities.github import github_ready
    from jarvis_orchestrator.capabilities.spotify import spotify_installed

    connected = await _tokens() is not None
    configured = bool(_client_id())
    status = "connected" if connected else "ready" if configured else "needs_configuration"
    github_status = "connected" if await github_ready() else "ready"
    spotify_status = "connected" if spotify_installed() else "needs_configuration"
    linkedin_status = await _linkedin_status()
    return {
        "providers": [
            {"id": "gmail", "name": "Gmail", "status": status, "phase": 2},
            {"id": "calendar", "name": "Google Calendar", "status": status, "phase": 2},
            {"id": "github", "name": "GitHub", "status": github_status, "phase": 2},
            {"id": "spotify", "name": "Spotify", "status": spotify_status, "phase": 2},
            {"id": "linkedin", "name": "LinkedIn", "status": linkedin_status, "phase": 2},
        ]
    }


async def _linkedin_status() -> str:
    """Best-effort probe — LinkedIn has no OAuth; detect sign-in wall via HTTP."""
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=8.0) as client:
            response = await client.get(
                "https://www.linkedin.com/feed/",
                headers={"User-Agent": "JARVIS/0.1"},
            )
        sample = response.text[:500].lower()
        if "sign in" in sample or "join linkedin" in sample:
            return "ready"
        return "connected"
    except Exception:
        return "ready"


@oauth_router.post("/spotify/open")
async def open_spotify():
    import asyncio

    process = await asyncio.create_subprocess_exec("open", "-a", "Spotify")
    await process.wait()
    return {"opened": True}


@oauth_router.post("/google/config")
async def configure_google(body: GoogleConfigRequest):
    client_id = body.client_id.strip()
    if not client_id.endswith(".apps.googleusercontent.com"):
        raise HTTPException(status_code=400, detail="Invalid Google OAuth client ID")
    config = load_config()
    config.google_client_id = client_id
    save_config(config)
    return {"configured": True}


@oauth_router.post("/start")
async def start_oauth(body: OAuthStartRequest):
    if body.provider not in {"gmail", "calendar", "google"}:
        raise HTTPException(status_code=404, detail="Unknown OAuth provider")
    client_id = _client_id()
    if not client_id:
        return {
            "status": "needs_configuration",
            "message": "Add a Google Desktop OAuth client ID before connecting.",
            "authorization_url": None,
        }

    state = secrets.token_urlsafe(32)
    verifier, challenge = _pkce_pair()
    _pending[state] = {"verifier": verifier, "created_at": time.time()}
    params = {
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "include_granted_scopes": "true",
        "prompt": "consent",
    }
    authorization_url = f"{GOOGLE_AUTH}?{urllib.parse.urlencode(params)}"
    if body.open_browser:
        webbrowser.open(authorization_url)
    return {"status": "authorization_required", "authorization_url": authorization_url}


@oauth_router.get("/callback/google", response_class=HTMLResponse)
async def google_callback(code: str, state: str):
    pending = _pending.pop(state, None)
    if not pending or time.time() - float(pending["created_at"]) > 600:
        raise HTTPException(status_code=400, detail="OAuth state expired or invalid")
    client_id = _client_id()
    if not client_id:
        raise HTTPException(status_code=400, detail="Google client ID is not configured")

    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(
            GOOGLE_TOKEN,
            data={
                "client_id": client_id,
                "code": code,
                "code_verifier": pending["verifier"],
                "grant_type": "authorization_code",
                "redirect_uri": REDIRECT_URI,
            },
        )
    if response.status_code != 200:
        raise HTTPException(status_code=400, detail="Google token exchange failed")
    tokens = response.json()
    tokens["expires_at"] = time.time() + float(tokens.get("expires_in", 3600))
    await store_json(GOOGLE_ACCOUNT, tokens)
    return HTMLResponse(
        "<html><body style='background:#000;color:#7fe9ff;font-family:monospace'>"
        "<h2>JARVIS connected to Google.</h2><p>You may close this window.</p>"
        "<script>setTimeout(() => window.close(), 1200)</script></body></html>"
    )


@oauth_router.delete("/google")
async def disconnect_google():
    await delete(GOOGLE_ACCOUNT)
    return {"disconnected": True}


@oauth_router.post("/github/token")
async def save_github_token(body: GithubTokenRequest):
    from jarvis_orchestrator.capabilities.github import save_token

    token = body.token.strip()
    if not token:
        raise HTTPException(status_code=400, detail="GitHub token is empty")
    await save_token(token)
    return {"connected": True}


@oauth_router.delete("/github")
async def disconnect_github():
    from jarvis_orchestrator.capabilities.github import clear_token

    await clear_token()
    return {"disconnected": True}


@oauth_router.get("/gmail/messages")
async def recent_gmail(limit: int = 10):
    token = await _access_token()
    limit = min(25, max(1, limit))
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(timeout=20, headers=headers) as client:
        listing = await client.get(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages",
            params={"maxResults": limit},
        )
        if listing.status_code != 200:
            raise HTTPException(status_code=listing.status_code, detail="Gmail request failed")
        messages = []
        for item in listing.json().get("messages", []):
            detail = await client.get(
                f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{item['id']}",
                params={
                    "format": "metadata",
                    "metadataHeaders": ["From", "Subject", "Date"],
                },
            )
            if detail.status_code != 200:
                continue
            payload = detail.json()
            metadata = {
                header["name"].lower(): header["value"]
                for header in payload.get("payload", {}).get("headers", [])
            }
            messages.append(
                {
                    "id": payload.get("id"),
                    "thread_id": payload.get("threadId"),
                    "from": metadata.get("from"),
                    "subject": metadata.get("subject"),
                    "date": metadata.get("date"),
                    "snippet": payload.get("snippet"),
                }
            )
    return {"messages": messages}


@oauth_router.get("/calendar/events")
async def upcoming_events(limit: int = 10):
    token = await _access_token()
    limit = min(25, max(1, limit))
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(
            "https://www.googleapis.com/calendar/v3/calendars/primary/events",
            headers={"Authorization": f"Bearer {token}"},
            params={
                "maxResults": limit,
                "singleEvents": "true",
                "orderBy": "startTime",
                "timeMin": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            },
        )
    if response.status_code != 200:
        raise HTTPException(status_code=response.status_code, detail="Calendar request failed")
    events = [
        {
            "id": event.get("id"),
            "summary": event.get("summary", "(untitled)"),
            "start": event.get("start", {}).get("dateTime")
            or event.get("start", {}).get("date"),
            "end": event.get("end", {}).get("dateTime")
            or event.get("end", {}).get("date"),
            "location": event.get("location"),
        }
        for event in response.json().get("items", [])
    ]
    return {"events": events}


async def search_gmail(query: str, *, limit: int = 10) -> dict[str, Any]:
    cleaned = query.strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Gmail search query is required")
    token = await _access_token()
    limit = min(25, max(1, limit))
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(timeout=20, headers=headers) as client:
        listing = await client.get(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages",
            params={"maxResults": limit, "q": query},
        )
        if listing.status_code != 200:
            raise HTTPException(status_code=listing.status_code, detail="Gmail search failed")
        messages = []
        for item in listing.json().get("messages", []):
            detail = await client.get(
                f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{item['id']}",
                params={
                    "format": "metadata",
                    "metadataHeaders": ["From", "Subject", "Date"],
                },
            )
            if detail.status_code != 200:
                continue
            payload = detail.json()
            metadata = {
                header["name"].lower(): header["value"]
                for header in payload.get("payload", {}).get("headers", [])
            }
            messages.append(
                {
                    "id": payload.get("id"),
                    "thread_id": payload.get("threadId"),
                    "from": metadata.get("from"),
                    "subject": metadata.get("subject"),
                    "date": metadata.get("date"),
                    "snippet": payload.get("snippet"),
                }
            )
    return {"messages": messages, "query": query}


async def read_gmail(message_id: str) -> dict[str, Any]:
    cleaned = message_id.strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Gmail message id is required")
    token = await _access_token()
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(timeout=20, headers=headers) as client:
        detail = await client.get(
            f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{message_id}",
            params={"format": "full"},
        )
    if detail.status_code != 200:
        raise HTTPException(status_code=detail.status_code, detail="Gmail message read failed")
    payload = detail.json()
    metadata = {
        header["name"].lower(): header["value"]
        for header in payload.get("payload", {}).get("headers", [])
    }
    body = payload.get("snippet") or ""
    return {
        "id": payload.get("id"),
        "from": metadata.get("from"),
        "subject": metadata.get("subject"),
        "date": metadata.get("date"),
        "body": body[:4000],
    }


async def events_today(*, limit: int = 15) -> dict[str, Any]:
    from datetime import datetime, timezone

    token = await _access_token()
    limit = min(25, max(1, limit))
    now = datetime.now(timezone.utc)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start.replace(hour=23, minute=59, second=59)
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(
            "https://www.googleapis.com/calendar/v3/calendars/primary/events",
            headers={"Authorization": f"Bearer {token}"},
            params={
                "maxResults": limit,
                "singleEvents": "true",
                "orderBy": "startTime",
                "timeMin": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "timeMax": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
        )
    if response.status_code != 200:
        raise HTTPException(status_code=response.status_code, detail="Calendar request failed")
    events = [
        {
            "id": event.get("id"),
            "summary": event.get("summary", "(untitled)"),
            "start": event.get("start", {}).get("dateTime")
            or event.get("start", {}).get("date"),
            "end": event.get("end", {}).get("dateTime")
            or event.get("end", {}).get("date"),
            "location": event.get("location"),
        }
        for event in response.json().get("items", [])
    ]
    return {"events": events}
