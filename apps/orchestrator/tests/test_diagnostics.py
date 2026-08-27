"""Network probe and full diagnostics."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from jarvis_orchestrator.capabilities.diagnostics import DiagnosticsCapability, _FULL_PROBES
from jarvis_orchestrator.health import network as net


class _FakeClient:
    def __init__(self, response=None, error: Exception | None = None):
        self._response = response
        self._error = error

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, url):
        if self._error:
            raise self._error
        return self._response


@pytest.fixture(autouse=True)
def _clear_network_cache():
    net._cached = None
    net._cached_at = 0.0
    yield
    net._cached = None
    net._cached_at = 0.0


@pytest.mark.asyncio
async def test_network_probe_reports_throughput(monkeypatch):
    response = SimpleNamespace(status_code=200, content=b"x" * 65536)
    monkeypatch.setattr(net.httpx, "AsyncClient", lambda **kwargs: _FakeClient(response=response))
    result = await net.probe_network(force=True)
    assert result["usable"] is True
    assert result["mbps"] > 0
    assert result["status"] in {"online", "degraded"}


@pytest.mark.asyncio
async def test_network_probe_offline_on_error(monkeypatch):
    monkeypatch.setattr(
        net.httpx,
        "AsyncClient",
        lambda **kwargs: _FakeClient(error=ConnectionError("down")),
    )
    result = await net.probe_network(force=True)
    assert result["usable"] is False
    assert result["status"] == "offline"
    assert result["mbps"] == 0.0


@pytest.mark.asyncio
async def test_full_diagnostics_runs_every_capability(monkeypatch):
    called: list[tuple[str, str]] = []

    async def fake_execute(cap_id: str, tool: str, **kwargs):
        called.append((cap_id, tool))
        if cap_id == "gmail":
            return {"error": "Gmail is not connected. Add Google in CONFIG first."}
        return {"ok": True, "summary": f"{cap_id} ok"}

    async def fake_net(*, force: bool = False):
        return {"ok": True, "usable": True, "mbps": 18.4, "status": "online"}

    async def fake_infra():
        return {"healthy": True, "issues": []}

    monkeypatch.setattr("jarvis_orchestrator.capabilities.catalog.execute", fake_execute)
    monkeypatch.setattr("jarvis_orchestrator.capabilities.diagnostics.probe_network", fake_net)
    monkeypatch.setattr(
        "jarvis_orchestrator.capabilities.diagnostics.infra_diagnostics", fake_infra
    )

    emitted: list[dict] = []

    async def _capture(payload: dict) -> None:
        emitted.append(payload)

    from jarvis_orchestrator.self_dev import tasks as task_bus

    task_bus.set_notifier(_capture)

    report = await DiagnosticsCapability().run("run_full_diagnostics", profile="full")
    expected = {(item["cap"], item["tool"]) for item in _FULL_PROBES}
    assert expected <= set(called)
    assert [cap for cap, _tool in called] == [item["cap"] for item in _FULL_PROBES]
    assert "board" not in report["summary"].lower()
    assert report["net_status"] == "online"
    gmail = next(item for item in report["checks"] if item["id"] == "gmail")
    assert gmail["status"] == "needs_auth"
    assert "skipped" not in {item.get("status") for item in report["checks"]}
    assert any(item["id"] == "vitals" for item in report["checks"])
    assert any(item["id"] == "internet" for item in report["checks"])
    assert any(item.get("type") == "diag_progress" and item.get("active") for item in emitted)
    assert any(item.get("type") == "diag_progress" and item.get("active") is False for item in emitted)
