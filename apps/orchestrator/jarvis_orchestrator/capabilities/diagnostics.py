"""Runtime diagnostics capability: probe systems and integrations live."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import psutil

from jarvis_orchestrator.capabilities.base import Capability, Status, ToolSpec
from jarvis_orchestrator.health.network import probe_network
from jarvis_orchestrator.integrations.auto_heal import run_diagnostics as infra_diagnostics
from jarvis_orchestrator.self_dev import tasks as task_bus

_AUTH_HINTS = ("not connected", "sign in", "add google", "needs_auth", "authorization")
_PROBE_SECONDS = 3.0

_FULL_PROBES: list[dict[str, Any]] = [
    {"cap": "browser", "tool": "read_page", "name": "Browser", "payload": {"url": "https://example.com"}},
    {"cap": "browser", "tool": "search_web", "name": "Web search", "payload": {"query": "JARVIS assistant", "max_results": 1}},
    {"cap": "desktop", "tool": "list_apps", "name": "Desktop"},
    {"cap": "spotify", "tool": "spotify_now_playing", "name": "Spotify"},
    {"cap": "github", "tool": "list_pull_requests", "name": "GitHub"},
    {"cap": "gmail", "tool": "recent_mail", "name": "Gmail", "payload": {"limit": 1}},
    {"cap": "calendar", "tool": "upcoming_events", "name": "Calendar", "payload": {"limit": 1}},
    {
        "cap": "linkedin",
        "tool": "read_linkedin",
        "name": "LinkedIn",
        "payload": {"url": "https://www.linkedin.com"},
    },
    {"cap": "self_dev", "tool": "self_dev_status", "name": "Agents"},
    {"cap": "workshop", "tool": "workshop_status", "name": "Workshop"},
]


def _row(
    cap: str,
    name: str,
    status: str,
    detail: str,
    **extra: Any,
) -> dict[str, Any]:
    return {"id": cap, "cap": cap, "name": name, "status": status, "detail": detail, **extra}


async def _publish(
    checks: list[dict[str, Any]],
    *,
    active: bool,
    summary: str = "",
    current: str = "",
) -> None:
    pending = sum(1 for item in checks if item.get("status") in {"queued", "running"})
    done = len(checks) - pending
    await task_bus.emit(
        {
            "type": "diag_progress",
            "active": active,
            "total": len(checks),
            "done": done,
            "eta_s": int(pending * _PROBE_SECONDS),
            "current": current,
            "summary": summary,
            "checks": list(checks),
        }
    )


class DiagnosticsCapability(Capability):
    id = "diagnostics"
    name = "Diagnostics"
    description = (
        "Run live systems and integration diagnostics, then return a concise report."
    )

    def tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="run_full_diagnostics",
                description=(
                    "Run every capability and core probe: AI, voice, CPU, memory, "
                    "internet speed, desktop, mail, calendar, GitHub, Spotify, "
                    "LinkedIn, workshop, and self-development. Use for a full "
                    "capability check or full diagnostics. Results appear on the HUD board."
                ),
                parameters={
                    "profile": {
                        "type": "string",
                        "description": "quick or full",
                        "default": "full",
                    }
                },
            )
        ]

    async def status(self) -> Status:
        return "live"

    async def run(self, tool: str, **kwargs: Any) -> dict[str, Any]:
        if tool != "run_full_diagnostics":
            return {"error": f"Unknown diagnostics tool: {tool}"}
        profile = str(kwargs.get("profile") or "full").strip().lower()
        profile = "quick" if profile == "quick" else "full"
        try:
            report = await self._diagnose(profile)
        except Exception as exc:
            self.learn(tool, kwargs, ok=False)
            return {"error": str(exc)}
        self.learn(tool, kwargs, ok=report.get("healthy", False))
        return report

    async def _diagnose(self, profile: str) -> dict[str, Any]:
        from jarvis_orchestrator.capabilities.catalog import execute, list_public

        probes = _FULL_PROBES if profile == "full" else _FULL_PROBES[:1]
        checks: list[dict[str, Any]] = [
            _row("core", "Core", "queued", "AI, voice, disk"),
            _row("vitals", "Vitals", "queued", "CPU and memory"),
            _row("internet", "Internet", "queued", "Reachability and speed"),
            _row("registry", "Registry", "queued", "Capability list"),
            *[_row(item["cap"], item["name"], "queued", "Waiting") for item in probes],
        ]
        by_id = {item["id"]: item for item in checks}
        await _publish(checks, active=True, current="Starting")

        async def finish(cap: str, status: str, detail: str, **extra: Any) -> None:
            row = by_id[cap]
            row.update({"status": status, "detail": detail, **extra})
            running = next((item["name"] for item in checks if item["status"] == "running"), "")
            await _publish(checks, active=True, current=running or cap)

        by_id["core"]["status"] = "running"
        await _publish(checks, active=True, current="Core")
        infra = await infra_diagnostics()
        await finish(
            "core",
            "pass" if infra.get("healthy") else "fail",
            "Core diagnostics from AI, voice, disk, and memory.",
            issues=infra.get("issues", []),
        )

        by_id["vitals"]["status"] = "running"
        await _publish(checks, active=True, current="Vitals")
        cpu = psutil.cpu_percent(interval=0.1)
        mem = psutil.virtual_memory()
        await finish(
            "vitals",
            "fail" if mem.percent >= 95 else "pass",
            f"CPU {cpu:.0f} percent, memory {mem.percent:.0f} percent.",
            cpu_percent=cpu,
            memory_percent=mem.percent,
        )

        by_id["internet"]["status"] = "running"
        await _publish(checks, active=True, current="Internet")
        network = await probe_network(force=True)
        mbps = float(network.get("mbps") or 0)
        await finish(
            "internet",
            "pass" if network.get("usable") else "fail",
            (
                f"Internet {network.get('status')}, {mbps:.2f} megabits per second."
                if network.get("usable")
                else "Internet is offline or too slow to use."
            ),
            mbps=mbps,
            net_status=network.get("status"),
        )

        by_id["registry"]["status"] = "running"
        await _publish(checks, active=True, current="Registry")
        caps = await list_public()
        auth_waiting = [cap["name"] for cap in caps if cap.get("status") == "needs_auth"]
        await finish(
            "registry",
            "pass",
            f"{len(caps)} capabilities registered.",
            awaiting_auth=auth_waiting,
        )

        async def probe(item: dict[str, Any]) -> None:
            cap_id = item["cap"]
            name = item["name"]
            by_id[cap_id]["status"] = "running"
            await _publish(checks, active=True, current=name)
            started = time.perf_counter()
            try:
                result = await asyncio.wait_for(
                    execute(cap_id, item["tool"], **(item.get("payload") or {})),
                    timeout=20.0,
                )
            except TimeoutError:
                await finish(cap_id, "fail", f"{name} timed out.")
                return
            except Exception as exc:
                await finish(cap_id, "fail", f"{name} failed: {exc}")
                return
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            if isinstance(result, dict) and result.get("error"):
                error = str(result["error"])
                auth = any(hint in error.lower() for hint in _AUTH_HINTS)
                await finish(
                    cap_id,
                    "needs_auth" if auth else "fail",
                    f"{name}: {error}",
                    ms=elapsed_ms,
                )
                return
            summary = (result or {}).get("summary") if isinstance(result, dict) else None
            await finish(cap_id, "pass", f"{name} passed.", summary=summary, ms=elapsed_ms)

        for item in probes:
            await probe(item)

        passed = sum(1 for check in checks if check.get("status") == "pass")
        failed = sum(1 for check in checks if check.get("status") == "fail")
        auth = sum(1 for check in checks if check.get("status") == "needs_auth")
        healthy = failed == 0
        parts = [f"Diagnostics complete. {passed} passed"]
        if failed:
            parts.append(f"{failed} failed")
        if auth:
            parts.append(f"{auth} waiting on sign-in")
        if healthy and not auth:
            summary = f"{parts[0]}. All tested systems are nominal."
        elif len(parts) == 1:
            summary = f"{parts[0]}."
        else:
            summary = f"{parts[0]}, {', '.join(parts[1:])}."

        await _publish(checks, active=False, summary=summary, current="")
        return {
            "healthy": healthy,
            "profile": profile,
            "summary": summary,
            "checks": checks,
            "core": infra,
            "awaiting_auth": auth_waiting,
            "cpu_percent": cpu,
            "memory_percent": mem.percent,
            "net_mbps": mbps,
            "net_status": network.get("status"),
        }
