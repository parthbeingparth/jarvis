#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec "$ROOT/.venv/bin/python" -m uvicorn jarvis_orchestrator.main:app --host 127.0.0.1 --port 8765
