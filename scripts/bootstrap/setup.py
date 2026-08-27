#!/usr/bin/env python3
"""First-run bootstrap: detect/install Ollama, pull model, write config."""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages" / "jarvis-core"))

from jarvis_core.config import JarvisConfig, save_config, load_config
from jarvis_core.model_selector import select_model


def emit(event: dict) -> None:
    print(json.dumps(event), flush=True)


def ollama_installed() -> bool:
    return shutil.which("ollama") is not None


def ollama_running() -> bool:
    try:
        import httpx
        resp = httpx.get("http://127.0.0.1:11434/api/tags", timeout=3.0)
        return resp.status_code == 200
    except Exception:
        return False


def start_ollama() -> None:
    if ollama_running():
        return
    emit({"type": "bootstrap", "step": "starting_ollama", "message": "Starting Ollama daemon…"})
    subprocess.Popen(
        ["ollama", "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(15):
        if ollama_running():
            return
        time.sleep(1)
    raise RuntimeError("Ollama failed to start within 15 seconds")


def pull_model(model: str) -> bool:
    emit({"type": "bootstrap", "step": "pulling_model", "message": f"Pulling {model}…", "model": model})
    proc = subprocess.Popen(
        ["ollama", "pull", model],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    for line in proc.stdout or []:
        emit({"type": "bootstrap", "step": "pull_progress", "message": line.strip()})
    proc.wait()
    if proc.returncode != 0:
        emit({"type": "bootstrap", "step": "pull_failed", "message": f"Failed to pull {model}"})
        return False
    return True


def install_playwright_chromium() -> None:
    """Optional: richer browser reads for JS-heavy pages."""
    try:
        import playwright  # noqa: F401
    except ImportError:
        emit(
            {
                "type": "bootstrap",
                "step": "playwright_skip",
                "message": "Playwright not installed; browser reads use HTTP fallback.",
            }
        )
        return
    emit({"type": "bootstrap", "step": "playwright", "message": "Ensuring Playwright Chromium…"})
    proc = subprocess.run(
        [sys.executable, "-m", "playwright", "install", "chromium"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        emit(
            {
                "type": "bootstrap",
                "step": "playwright_skip",
                "message": "Playwright Chromium install skipped.",
            }
        )
        return
    emit({"type": "bootstrap", "step": "playwright_ready", "message": "Playwright Chromium ready."})


    """Stop Ollama from unloading the model between remarks.

    The keep-alive matters most: Ollama unloads after five minutes idle by
    default, so the first thing said after a lull cost a two-to-four second
    reload. Raising the resident limit only helps on machines with memory to
    spare — the scheduler goes by free system memory and will evict regardless —
    but it costs nothing to ask.

    The desktop app reads its environment from launchd at login, so these are set
    there. They apply from the next Ollama restart onwards.
    """
    settings = {
        "OLLAMA_MAX_LOADED_MODELS": "2",
        "OLLAMA_KEEP_ALIVE": "30m",
        "OLLAMA_FLASH_ATTENTION": "1",
    }
    for key, value in settings.items():
        subprocess.run(["launchctl", "setenv", key, value], check=False)
    emit({
        "type": "bootstrap",
        "step": "ollama_tuned",
        "message": "Ollama tuned to keep both models warm.",
    })


def install_ollama() -> None:
    emit({"type": "bootstrap", "step": "installing_ollama", "message": "Installing Ollama…"})
    subprocess.run(
        ["curl", "-fsSL", "https://ollama.com/install.sh"],
        stdout=subprocess.PIPE,
        check=True,
    )
    emit({"type": "bootstrap", "step": "install_manual", "message": "Please install Ollama from https://ollama.com if not present."})


def setup_packaged_runtime() -> None:
    """Install orchestrator into ~/.jarvis/venv for double-click .app launches."""
    jarvis_home = Path.home() / ".jarvis"
    venv = jarvis_home / "venv"
    jarvis_home.mkdir(parents=True, exist_ok=True)

    emit({"type": "bootstrap", "step": "runtime_venv", "message": "Setting up JARVIS runtime…"})

    if not venv.exists():
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)

    pip = venv / "bin" / "pip"
    subprocess.run(
        [str(pip), "install", "-e", str(ROOT / "packages/jarvis-core"), "-e", str(ROOT / "apps/orchestrator")],
        check=True,
        capture_output=True,
    )

    install_neural_voice(pip)

    run_script = jarvis_home / "run-orchestrator.sh"
    run_script.write_text(
        f"""#!/bin/bash
set -euo pipefail
exec "{venv / 'bin/python'}" -m uvicorn jarvis_orchestrator.main:app --host 127.0.0.1 --port 8765
"""
    )
    run_script.chmod(0o755)
    emit({"type": "bootstrap", "step": "runtime_ready", "message": f"Runtime installed at {jarvis_home}"})


SPACY_MODEL_URL = (
    "https://github.com/explosion/spacy-models/releases/download/"
    "en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"
)


def install_neural_voice(pip: Path) -> None:
    """Install on-device neural speech. Optional — `say` covers the fallback.

    Apple Silicon only, since it runs on MLX. The spaCy model that misaki's
    phoniser needs isn't published to PyPI, so it's fetched from its release URL
    rather than via `spacy download`, whose compatibility endpoint rate-limits.
    """
    if platform.machine() != "arm64":
        emit({
            "type": "bootstrap",
            "step": "neural_voice_skipped",
            "message": "Neural voice needs Apple Silicon — using system voice.",
        })
        return

    emit({"type": "bootstrap", "step": "neural_voice", "message": "Installing neural voice…"})
    try:
        subprocess.run(
            [str(pip), "install", f"{ROOT / 'apps/orchestrator'}[voice]", SPACY_MODEL_URL],
            check=True,
            capture_output=True,
        )
        emit({"type": "bootstrap", "step": "neural_voice_ready", "message": "Neural voice ready."})
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode(errors="replace").strip() if exc.stderr else str(exc)
        emit({
            "type": "bootstrap",
            "step": "neural_voice_failed",
            "message": f"Neural voice unavailable, using system voice: {detail[-200:]}",
        })


def build_voice_helper() -> None:
    """Compile the on-device STT helper used when Web Speech is unavailable."""
    if shutil.which("swiftc") is None:
        emit({
            "type": "bootstrap",
            "step": "voice_skipped",
            "message": "swiftc not found — voice input will be unavailable. Run: xcode-select --install",
        })
        return

    emit({"type": "bootstrap", "step": "voice_build", "message": "Building voice recognizer…"})
    script = ROOT / "scripts" / "build-voice.sh"
    try:
        subprocess.run(["bash", str(script)], check=True, capture_output=True)
        emit({"type": "bootstrap", "step": "voice_ready", "message": "Voice recognizer ready."})
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode(errors="replace").strip() if exc.stderr else str(exc)
        emit({"type": "bootstrap", "step": "voice_failed", "message": f"Voice build failed: {detail}"})


def main() -> int:
    emit({"type": "bootstrap", "step": "start", "message": "JARVIS bootstrap initiated."})

    model_cfg = select_model()
    emit({"type": "bootstrap", "step": "detect_ram", "ram_gb": model_cfg.ram_gb, "model": model_cfg.primary})

    config = load_config()
    config.model = model_cfg.primary
    config.fallback_model = model_cfg.fallback
    config.quick_model = model_cfg.quick

    if not ollama_installed():
        emit({"type": "bootstrap", "step": "ollama_missing", "message": "Ollama not found."})
        try:
            install_ollama()
        except Exception as exc:
            emit({"type": "bootstrap", "step": "install_error", "message": str(exc)})
            emit({"type": "bootstrap", "step": "manual_install", "message": "Install Ollama: brew install ollama OR https://ollama.com/download"})
    else:
        emit({"type": "bootstrap", "step": "ollama_found", "message": "Ollama detected."})

    if ollama_installed():
        configure_ollama_memory()
        start_ollama()
        try:
            pull_model(model_cfg.primary)
        except Exception as exc:
            emit({"type": "bootstrap", "step": "fallback_pull", "message": str(exc)})
            pull_model(model_cfg.fallback)
            config.model = model_cfg.fallback
        if model_cfg.quick != config.model and not pull_model(model_cfg.quick):
            # Conversation must never point at weights that aren't there
            config.quick_model = config.model

    save_config(config)
    setup_packaged_runtime()
    build_voice_helper()
    install_playwright_chromium()
    emit({"type": "bootstrap", "step": "complete", "message": "Bootstrap complete.", "config": config.to_dict()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
