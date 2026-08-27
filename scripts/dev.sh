#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

ORCH_PID=""
HUD_PID=""

cleanup() {
  if [[ -n "$ORCH_PID" ]]; then kill "$ORCH_PID" 2>/dev/null || true; fi
  if [[ -n "$HUD_PID" ]]; then kill "$HUD_PID" 2>/dev/null || true; fi
}
trap cleanup EXIT

echo "🚀 Starting JARVIS development stack…"

# Start orchestrator
cd "$ROOT/apps/orchestrator"
PYTHONPATH="$ROOT/packages/jarvis-core:$ROOT/apps/orchestrator" \
  "$ROOT/.venv/bin/python" -m uvicorn jarvis_orchestrator.main:app --reload --port 8765 &
ORCH_PID=$!
echo "   Orchestrator PID: $ORCH_PID (http://127.0.0.1:8765)"

sleep 2

# Start HUD (Vite dev server for browser testing, or electron)
cd "$ROOT/apps/hud"
npm run dev &
HUD_PID=$!
echo "   HUD PID: $HUD_PID"

echo ""
echo "✅ JARVIS is running:"
echo "   HUD:          http://localhost:5174"
echo "   Orchestrator: http://127.0.0.1:8765"
echo "   Health:       http://127.0.0.1:8765/api/health"
echo ""
echo "Press Ctrl+C to stop."

wait
