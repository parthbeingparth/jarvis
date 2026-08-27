"""JARVIS configuration management."""

from pathlib import Path
import json
from dataclasses import dataclass, asdict
from typing import Any

from jarvis_core.paths import jarvis_home


def _config_paths() -> tuple[Path, Path]:
    config_dir = jarvis_home()
    return config_dir, config_dir / "config.json"


# Resolved at import for callers that still read the module attributes; reload
# after changing JARVIS_HOME in-process if you ever need that (tests set env first).
CONFIG_DIR, CONFIG_FILE = _config_paths()


@dataclass
class JarvisConfig:
    user_name: str | None = None
    model: str = "qwen2.5:7b"
    fallback_model: str = "llama3.2:3b"
    wake_word: str = "hey jarvis"
    wake_word_sensitivity: float = 0.5
    # Continuously spot the wake phrase with Apple's on-device recognizer.
    # It is paused whenever JARVIS speaks or push-to-talk owns the microphone.
    always_on_wake_enabled: bool = True
    onboarding_complete: bool = False
    ollama_host: str = "http://127.0.0.1:11434"
    orchestrator_port: int = 8765

    # Conversation runs on the quick model and anything that needs thinking runs
    # on `model`. The quick model reaches its first word in about a third of the
    # time, which is most of what makes spoken replies feel immediate.
    quick_model: str = "llama3.2:3b"
    quick_routing: bool = True
    # Both stay resident in Ollama, so switching between them costs no reload.
    model_keep_alive: str = "30m"
    # Spoken replies want to be short; this is a ceiling, not a target.
    max_reply_tokens: int = 160

    # Public OAuth application identifier (not a client secret). Tokens are
    # stored in macOS Keychain, never in this JSON file.
    google_client_id: str | None = None

    # "neural" uses on-device Kokoro; "system" uses the macOS `say` voices.
    # Neural falls back to system automatically if MLX is unavailable.
    voice_engine: str = "neural"
    neural_model: str = "mlx-community/Kokoro-82M-bf16"
    neural_voice: str = "bm_daniel"
    # Conversational pace. Below about 1.0 Kokoro over-articulates and starts to
    # sound synthetic. Kokoro's speed is not quite linear in the resulting
    # duration — measured on a two-sentence line, 1.2 is what actually delivers
    # a fifth more words per second than the old 0.92.
    neural_speed: float = 1.2

    # System-voice settings: None auto-picks the best installed British voice.
    # Pitch/modulation are tuned low and flat for JARVIS's composure.
    voice: str | None = None
    voice_rate: int = 200
    voice_pitch: int = 36
    voice_modulation: int = 2
    # When True, replies are still generated but never spoken.
    muted: bool = False
    # Folder JARVIS uses when asked to build applications by voice.
    workshop_path: str | None = None
    # Git checkout used by self-development tasks (defaults to auto-detect).
    jarvis_repo: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "JarvisConfig":
        known = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in known}
        return cls(**filtered)


def load_config() -> JarvisConfig:
    _, config_file = _config_paths()
    if config_file.exists():
        data = json.loads(config_file.read_text())
        return JarvisConfig.from_dict(data)
    return JarvisConfig()


def save_config(config: JarvisConfig) -> None:
    config_dir, config_file = _config_paths()
    config_dir.mkdir(parents=True, exist_ok=True)
    config_file.write_text(json.dumps(config.to_dict(), indent=2))
