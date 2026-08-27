# JARVIS architecture

JARVIS is a local-first macOS application with three cooperating runtimes:

```text
Electron/React HUD  ⇄  FastAPI orchestrator  ⇄  Ollama
                            ⇅
                  Swift SpeechAnalyzer daemon
                            ⇅
                       MLX/Kokoro TTS
```

## Runtime ownership

- `apps/hud` owns presentation, user gestures, live voice state, and Electron
  process supervision.
- `apps/orchestrator` owns conversation state, model routing, tool execution,
  wake-word coordination, STT/TTS arbitration, and health APIs.
- `apps/voice/jarvis-listen.swift` exclusively owns microphone capture. It is a
  resident background app because macOS TCC permissions require a bundle and a
  stable signing identity.
- `packages/jarvis-core` owns persisted configuration, model selection, and the
  JARVIS persona shared by bootstrap and the orchestrator.

## Voice lifecycle

The Swift helper serves newline-delimited JSON over
`~/.jarvis/run/stt.sock`. Only one capture is permitted at a time.

1. The wake coordinator opens repeated on-device recognition windows.
2. Ambient transcripts are discarded unless they contain the configured wake
   phrase.
3. “Hey JARVIS” moves the HUD to `wake_detected`; speech after the phrase is
   treated as the command. If no command followed, one additional utterance is
   captured.
4. The wake coordinator pauses before push-to-talk, onboarding, or TTS takes the
   microphone/speakers.
5. LLM output streams to the HUD and complete sentences are rendered by Kokoro
   while later tokens are still being generated.
6. Wake spotting resumes only after the speech queue is empty.

Cancellation is distinct from finalization. A hand-off sends `cancel`, which
abandons the analyzer immediately; push-to-talk release sends `stop`, which
finalizes speech already captured.

## Local model routing

`llm/router.py` uses a deterministic length/intent heuristic. It does not spend
another model call deciding which model to call. Conversational turns receive a
compact spoken persona prompt and strict response budget; substantive turns get
the full prompt. On memory-constrained Macs both routes intentionally use one
model so Ollama does not evict and reload weights between turns.

## Persistence and security boundaries

- User configuration: `~/.jarvis/config.json`
- Conversation sessions: `~/.jarvis/sessions/`
- Logs: `~/.jarvis/logs/`
- Runtime Python environment: `~/.jarvis/venv`
- No microphone audio is sent off-device.
- Secrets must never enter prompts, logs, or voice output. Future OAuth tokens
  belong in Keychain-backed integration adapters, not the JSON configuration.

## Packaging

Electron embeds `JarvisListen.app` under
`JARVIS.app/Contents/Resources/voice/`. The main process passes that path to the
orchestrator as `JARVIS_VOICE_APP`; development falls back to
`~/.jarvis/bin/JarvisListen.app`.

Local builds are ad-hoc signed. With `CSC_LINK`, `APPLE_ID`,
`APPLE_APP_SPECIFIC_PASSWORD`, and `APPLE_TEAM_ID`, electron-builder applies
Developer ID signing and the `afterSign` hook submits and staples notarization.
