# JARVIS

Iron Man-inspired, voice-first local AI assistant for macOS.

## Features

- **Iron Man HUD** — animated neural core in gold, cyan HUD chrome, cinematic boot sequence
- **Voice interaction** — on-device recognition and a neural voice, conversational follow-ups
- **Local LLM** — auto-installs Ollama and picks models to suit your RAM, routing
  conversation to a fast one and real questions to a capable one
- **Agent tools** — Weather, web search, Gmail, Calendar, GitHub, Spotify, desktop control, and more via the capability registry
- **Self-testing** — Playwright E2E tests with screenshot capture

## Quick Start

```bash
# Install dependencies
npm install
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e packages/jarvis-core -e apps/orchestrator

# Bootstrap Ollama + model (first run)
npm run bootstrap

# Build and launch the desktop app
npm run package:app   # builds JARVIS.app via electron-builder
npm run install:app   # replaces ~/Desktop/JARVIS.app
open ~/Desktop/JARVIS.app

# Or dev mode
npm run dev
```

## Troubleshooting

Every stage of startup is logged to `~/.jarvis/logs/`:

- `hud.log` — Electron main process: asset loading, window lifecycle, renderer
  console output, orchestrator health, and a `render-check` DOM probe that
  reports whether the HUD actually painted
- `orchestrator.log` — FastAPI/uvicorn output

```bash
npm run logs   # tail both logs
```

To capture the boot sequence as PNGs (works without screen-recording
permission, since Electron captures its own window):

```bash
JARVIS_SCREENSHOT="$PWD/screenshots/boot.png" ~/Desktop/JARVIS.app/Contents/MacOS/JARVIS
```

Set `JARVIS_DEVTOOLS=1` to open DevTools against the packaged app.

## Voice

JARVIS speaks with an on-device neural voice: [Kokoro-82M][kokoro] running on
the GPU through Apple's MLX, at roughly 2.5x realtime with nothing leaving the
machine. The default is `bm_daniel`, a British male voice, at 0.92 speed.

Replies are synthesised a sentence at a time, so the first sentence starts
playing (~0.2s) while the rest is still rendering.

If MLX isn't available — a non-Apple-Silicon Mac, or the optional dependencies
weren't installed — he falls back to the macOS `say` voices, tuned with a
lowered pitch base and near-flat modulation. That fallback is noticeably more
robotic; macOS only ships compact voices unless you download better ones from
**System Settings → Accessibility → Spoken Content → Manage Voices**.

Audition the four British male voices and keep the one you like:

```bash
.venv/bin/python scripts/audition-voices.py   # plays each in turn

curl -X POST localhost:8765/api/voice/config \
  -H 'Content-Type: application/json' \
  -d '{"voice":"bm_lewis","speed":0.9}'
```

```bash
curl localhost:8765/api/voice/status    # engine, voice, and whether MLX loaded
curl localhost:8765/api/voice/voices    # both engines' voices
```

To switch engines entirely, post `{"engine":"system"}` or `{"engine":"neural"}`
to `/api/voice/config`. For the system engine, `rate` is words per minute,
`pitch` is the base pitch (lower is deeper), and `modulation` is pitch variance.

[kokoro]: https://huggingface.co/hexgrad/Kokoro-82M

## Listening

Recognition runs in a resident daemon (`apps/voice/jarvis-listen.swift`) built on
macOS 26's `SpeechAnalyzer`, talking to the orchestrator over a Unix socket.

The daemon decides for itself when a turn has ended, from a pause in the audio
rather than a fixed window, so a short answer doesn't wait out a timeout. Silence
before you begin is held back from the recognizer — neural recognisers invent
words from ambient quiet — but everything from your first syllable to the end of
the turn is passed through continuously. Gating out the quiet *between* words is
what previously forced slow, deliberate dictation: ordinary speech drops below
any threshold on every unvoiced consonant, and cutting those frames splices
unrelated moments of audio together.

Measured against played-back speech, transcription is accurate up to about 260
words per minute — comfortably faster than anyone speaks — and the end of a turn
is recognised within about 0.6s.

```bash
tail -f ~/.jarvis/logs/stt.log   # recognizer lifecycle and per-turn decisions
```

## Models and response time

Two models are configured. `quick_model` answers conversation and `model`
handles anything with substance to it, chosen per turn by keyword and length in
`apps/orchestrator/jarvis_orchestrator/llm/router.py`. Small talk also gets a
much shorter system prompt, since the model must read every token of the persona
before it can say anything, and that reading was most of the wait for "good
evening".

On a 16–18GB Mac both settle on the same model. Ollama's scheduler goes by *free*
memory rather than installed, so with an editor and a browser open it evicts one
model to load the other, and that reload lands mid-conversation — worse than
using one slightly smaller model throughout. Machines with real headroom get a
separate, larger model for thinking; see `select_model` in
`packages/jarvis-core/jarvis_core/model_selector.py`.

Measured warm, from the moment you stop speaking to JARVIS's first word: about
0.8s for a conversational reply, around 2s when the prompt cache turns over or a
tool has to fetch something.

```bash
rg "converse:" ~/.jarvis/logs/orchestrator.log   # per-turn time to first token
```

## Architecture

```
Electron HUD (React)  ←→  Python Orchestrator (FastAPI)  ←→  Ollama
        ↑                           ↑
   Swift VoiceHelper          Tool Registry / Agents
```

Detailed design: [architecture](docs/ARCHITECTURE.md) · [HUD design](docs/UI-DESIGN.md)

## Integrations and agents

Open **CONFIG** in the HUD to control always-on voice and connect Google.
Google integration uses a Desktop OAuth client, PKCE, and read-only Gmail and
Calendar scopes. Tokens are stored in macOS Keychain; they are never written to
configuration, logs, prompts, or spoken output.

The agent registry now has a persistent SQLite-backed task queue at
`~/.jarvis/tasks.db`. Weather runs immediately; Gmail and Calendar agents become
available after OAuth authorization.

```bash
curl -X POST localhost:8765/api/agents/weather/run \
  -H 'Content-Type: application/json' \
  -d '{"input":{"city":"London"},"background":true}'

curl localhost:8765/api/agents/tasks
```

Voice acceptance phrases: [docs/CAPABILITIES.md](docs/CAPABILITIES.md)

The system supervisor checks Ollama, the native listener, disk, and memory every
30 seconds. It requires two consecutive failures before attempting an
allow-listed restart and applies a cooldown to prevent restart loops.

## Testing

```bash
# Unit tests (Python)
npm run test:unit

# E2E tests with Playwright + screenshots
npm run test:e2e

# Full self-test suite
npm run self-test
```

## Project Structure

- `apps/hud` — Electron + React Iron Man interface
- `apps/orchestrator` — FastAPI backend, agent loop, tools
- `apps/voice` — Swift native voice helper
- `packages/jarvis-core` — Shared persona, bootstrap, protocols
- `scripts/bootstrap` — First-run Ollama setup
- `tests/e2e` — Playwright tests

## Requirements

- macOS 14+ (Apple Silicon recommended)
- Node.js 20+
- Python 3.12+
- 16 GB RAM (recommended)
