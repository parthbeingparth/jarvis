"""Isolate orchestrator tests from the live ~/.jarvis home."""

from __future__ import annotations

import pytest

from jarvis_core.config import JarvisConfig, save_config


@pytest.fixture(autouse=True)
def _isolate_jarvis_home(tmp_path, monkeypatch):
    home = tmp_path / "jarvis-home"
    home.mkdir()
    monkeypatch.setenv("JARVIS_HOME", str(home))
    save_config(
        JarvisConfig(
            user_name="Parth",
            model="gemma4:e4b",
            quick_model="qwen3:4b-instruct",
            fallback_model="qwen3:4b-instruct",
            quick_routing=True,
        )
    )
    yield
