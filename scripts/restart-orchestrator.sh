#!/usr/bin/env bash
# Detached orchestrator restart — invoked by JARVIS self-development.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${JARVIS_ORCHESTRATOR_PORT:-8765}"
sleep 1
if command -v lsof >/dev/null 2>&1; then
  pids="$(lsof -ti :"$PORT" 2>/dev/null || true)"
  if [ -n "$pids" ]; then
    kill $pids 2>/dev/null || true
    sleep 1
  fi
fi
if [ -f "$HOME/.jarvis/run-orchestrator.sh" ]; then
  exec bash "$HOME/.jarvis/run-orchestrator.sh"
fi
exec bash "$ROOT/scripts/run-orchestrator-dev.sh"
