"""OUR log tail must not replay leftover errors from earlier boots."""

from __future__ import annotations

from pathlib import Path

from jarvis_orchestrator.watch import our


def _reset(tmp_path: Path, monkeypatch) -> Path:
    our._file_offsets.clear()
    our._seen_alerts.clear()
    our._active.clear()
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    monkeypatch.setattr(our, "_log_dir", lambda: log_dir)
    return log_dir


def test_first_scan_ignores_historical_missing_dependency(tmp_path, monkeypatch):
    log_dir = _reset(tmp_path, monkeypatch)
    (log_dir / "orchestrator.log").write_text(
        "ModuleNotFoundError: No module named 'langchain_core'\n"
        "INFO: Application startup complete.\n",
        encoding="utf-8",
    )

    our._prime_log_offsets()
    assert our._scan_logs() == []


def test_new_missing_dependency_after_prime_is_reported(tmp_path, monkeypatch):
    log_dir = _reset(tmp_path, monkeypatch)
    log = log_dir / "orchestrator.log"
    log.write_text("INFO: Application startup complete.\n", encoding="utf-8")

    our._prime_log_offsets()
    assert our._scan_logs() == []

    with log.open("a", encoding="utf-8") as handle:
        handle.write("ModuleNotFoundError: No module named 'langchain_core'\n")

    alerts = our._scan_logs()
    assert len(alerts) == 1
    assert alerts[0]["kind"] == "python_dependency"


def test_unprimed_tail_starts_at_eof(tmp_path, monkeypatch):
    log_dir = _reset(tmp_path, monkeypatch)
    (log_dir / "orchestrator.log").write_text(
        "ModuleNotFoundError: No module named 'httpx'\n",
        encoding="utf-8",
    )

    assert our._scan_logs() == []


def test_startup_quiet_covers_greeting_window(monkeypatch):
    from jarvis_orchestrator.voice import neural_tts

    neural_tts._pending_greeting = None
    our._started_at = 0.0
    assert our.in_startup_quiet() is True
    our._started_at = our.time.time()
    assert our.in_startup_quiet() is True
    our._started_at = our.time.time() - (our._STARTUP_QUIET_SECONDS + 1)
    assert our.in_startup_quiet() is False


def test_startup_quiet_holds_while_greeting_queued():
    from jarvis_orchestrator.voice import neural_tts

    neural_tts._pending_greeting = "Good morning, Parth."
    our._started_at = our.time.time() - (our._STARTUP_QUIET_SECONDS + 5)
    try:
        assert our.in_startup_quiet() is True
        neural_tts._pending_greeting = None
        assert our.in_startup_quiet() is False
    finally:
        neural_tts._pending_greeting = None
