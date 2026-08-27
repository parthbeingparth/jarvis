"""Lightweight internet reachability and throughput probe."""

from __future__ import annotations

import time
from typing import Any

import httpx

# 64 KiB is enough to estimate throughput without saturating the line.
_PROBE_URL = "https://speed.cloudflare.com/__down?bytes=65536"
_TIMEOUT = 4.0
# Below this, typical HTTPS APIs and pages stall enough to be unusable.
UNUSABLE_MBPS = 0.25
_CACHE_SECONDS = 20.0

_cached_at = 0.0
_cached: dict[str, Any] | None = None


def _status(ok: bool, mbps: float) -> str:
    if not ok and mbps <= 0:
        return "offline"
    if mbps < UNUSABLE_MBPS:
        return "offline"
    if mbps < 1.0:
        return "degraded"
    return "online"


async def probe_network(*, force: bool = False) -> dict[str, Any]:
    """Return cached network vitals; `force` always measures again."""
    global _cached_at, _cached
    now = time.monotonic()
    if not force and _cached is not None and now - _cached_at < _CACHE_SECONDS:
        return _cached
    result = await _measure()
    _cached = result
    _cached_at = now
    return result


async def _measure() -> dict[str, Any]:
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=True) as client:
            response = await client.get(_PROBE_URL)
        elapsed = max(time.perf_counter() - started, 0.001)
        nbytes = len(response.content or b"")
        mbps = (nbytes * 8 / elapsed) / 1_000_000
        reachable = 200 <= response.status_code < 400 and nbytes > 0
        status = _status(reachable, mbps if reachable else 0.0)
        return {
            "ok": status == "online",
            "usable": status != "offline",
            "mbps": round(mbps if reachable else 0.0, 2),
            "latency_ms": round(elapsed * 1000),
            "status": status,
        }
    except Exception:
        return {
            "ok": False,
            "usable": False,
            "mbps": 0.0,
            "latency_ms": None,
            "status": "offline",
        }
