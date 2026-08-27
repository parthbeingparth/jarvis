"""Adaptive local model selection based on available RAM."""

from dataclasses import dataclass
import platform
import subprocess


@dataclass
class ModelConfig:
    primary: str
    fallback: str
    ram_gb: float
    # Answers conversation, where time to first word is the whole point.
    quick: str = "llama3.2:3b"


def detect_ram_gb() -> float:
    if platform.system() == "Darwin":
        try:
            result = subprocess.run(
                ["sysctl", "-n", "hw.memsize"],
                capture_output=True,
                text=True,
                check=True,
            )
            return int(result.stdout.strip()) / (1024**3)
        except (subprocess.CalledProcessError, ValueError):
            pass
    return 16.0


def select_model(ram_gb: float | None = None) -> ModelConfig:
    """Choose the pair of models JARVIS runs: one for thinking, one for talking.

    Two resident models only pay off when there is memory to spare for both.
    Ollama's scheduler goes by *free* system memory, not installed, so on a
    16–18GB Mac with an editor and a browser open it evicts one model to load
    the other — and the reload lands in the middle of a conversation. Below the
    threshold where both comfortably fit, the same small model therefore serves
    both roles, and the difference between a passing remark and a real question
    is carried by the prompt rather than by swapping weights.
    """
    ram = ram_gb if ram_gb is not None else detect_ram_gb()

    if ram >= 32:
        primary, fallback, quick = "qwen2.5:32b", "qwen2.5:7b", "qwen3:4b-instruct"
    elif ram >= 24:
        primary, fallback, quick = "qwen2.5:7b", "llama3.2:3b", "qwen3:4b-instruct"
    elif ram >= 14:
        # Voice stays on the 4B. Gemma E4B is the tool/deliberate model and is
        # loaded lazily — Ollama will not keep both resident on 18GB.
        primary, fallback, quick = (
            "gemma4:e4b",
            "qwen3:4b-instruct",
            "qwen3:4b-instruct",
        )
    else:
        primary = fallback = quick = "llama3.2:3b"

    return ModelConfig(primary=primary, fallback=fallback, ram_gb=ram, quick=quick)
