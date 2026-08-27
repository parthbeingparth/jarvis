#!/usr/bin/env python
"""Play the same line in each of Kokoro's British male voices, for comparison.

Run against a live orchestrator so it uses the same synthesis path JARVIS does:

    npm run dev            # or launch JARVIS.app
    .venv/bin/python scripts/audition-voices.py
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8765"
VOICES = ["bm_daniel", "bm_fable", "bm_lewis", "bm_george"]
LINE = (
    "Good evening, Parth. All systems are online and operating within normal "
    "parameters. I am at your disposal."
)


def post(path: str, payload: dict) -> dict:
    request = urllib.request.Request(
        f"{BASE}{path}",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.load(response)


def main() -> int:
    try:
        for voice in VOICES:
            print(f"→ {voice}")
            result = post("/api/voice/preview", {"text": LINE, "voice": voice})
            if not result.get("spoken"):
                print(f"  not spoken: {result}")
    except urllib.error.URLError as exc:
        print(f"Orchestrator unreachable at {BASE}: {exc}", file=sys.stderr)
        return 1

    print("\nTo keep one of them:")
    print(
        "  curl -X POST localhost:8765/api/voice/config \\\n"
        "    -H 'Content-Type: application/json' -d '{\"voice\":\"bm_daniel\"}'"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
