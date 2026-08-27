"""Stable JarvisListen path for TCC."""

from __future__ import annotations

from pathlib import Path

from jarvis_orchestrator.voice import listen_app as la


def test_listen_app_prefers_home_install(tmp_path, monkeypatch):
    home = tmp_path / "home"
    stable = home / ".jarvis" / "bin" / "JarvisListen.app"
    stable.mkdir(parents=True)
    bundled = tmp_path / "bundled" / "JarvisListen.app"
    bundled.mkdir(parents=True)

    monkeypatch.setattr(la, "STABLE_APP", stable)
    monkeypatch.setenv("JARVIS_VOICE_APP", str(bundled))

    assert la.listen_app() == stable


def test_seed_stable_only_when_missing(tmp_path, monkeypatch):
    home = tmp_path / "home"
    stable = home / ".jarvis" / "bin" / "JarvisListen.app"
    monkeypatch.setattr(la, "STABLE_APP", stable)

    bundled = tmp_path / "bundled" / "JarvisListen.app"
    bundled.mkdir(parents=True)
    (bundled / "Contents").mkdir(parents=True)
    (bundled / "Contents" / "Info.plist").write_text("ok", encoding="utf-8")

    target = la.seed_stable_from(bundled)
    assert target.exists()
    assert (target / "Contents" / "Info.plist").read_text(encoding="utf-8") == "ok"

    bundled2 = tmp_path / "bundled2" / "JarvisListen.app"
    bundled2.mkdir(parents=True)
    (bundled2 / "Contents").mkdir(parents=True)
    (bundled2 / "Contents" / "Info.plist").write_text("new", encoding="utf-8")
    again = la.seed_stable_from(bundled2)
    assert (again / "Contents" / "Info.plist").read_text(encoding="utf-8") == "ok"
