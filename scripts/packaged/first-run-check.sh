#!/usr/bin/env bash
# Post-install helper for JARVIS.app — run bootstrap if runtime missing
set -euo pipefail

JARVIS_HOME="$HOME/.jarvis"

if [[ ! -x "$JARVIS_HOME/run-orchestrator.sh" ]]; then
  osascript -e 'display dialog "JARVIS needs a one-time setup. Open Terminal and run:\n\ncd ~/Desktop/work/github_personal_projects/JARVIS\nnpm run bootstrap\n\nThen double-click JARVIS again." buttons {"OK"} default button "OK" with title "JARVIS Setup Required"'
fi
