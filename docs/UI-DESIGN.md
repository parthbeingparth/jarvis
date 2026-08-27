# JARVIS HUD design

The interface takes its visual language from the Age of Ultron JARVIS neural
representation rather than reproducing a literal arc reactor.

## Visual hierarchy

1. The central gold neural core is JARVIS: cognition, speech, and identity.
2. Cyan is operational chrome: telemetry, listening, controls, and containment.
3. Near-black is the canvas. Panels remain subordinate to the core.
4. Gold text is reserved for JARVIS responses; user and system information use
   cyan variants.

## Motion language

- `idle`: slow neural drift; when always-on voice is enabled, the status reads
  `SAY “HEY JARVIS”`.
- `wake_detected`: a short cyan activation pulse.
- `listening`: live cyan waveform and partial transcript.
- `processing`: faster core rotation and a cyan thinking sweep.
- `speaking`: gold waveform and stronger core energy.

Motion should communicate state before decoration. New effects must not obscure
the transcript, input, or system health.

## Voice-first behavior

- Push-to-talk remains available even while wake spotting is active.
- Spoken onboarding fills the visible name field but does not save it until the
  user confirms; recognition errors must never silently become identity.
- Permission copy says that recognition runs on the Mac and explains why macOS
  prompts appear.
- Every voice state has a text label; the waveform is never the sole indicator.

## Components

- `JarvisCore.tsx`: animated central neural system.
- `VoiceWaveform.tsx`: state-specific waveform.
- `VoiceStatus.tsx`: explicit state and partial transcript.
- `ChatPanel.tsx`: persistent conversational record.
- `SystemVitals.tsx`: local runtime health.
- `OnboardingModal.tsx`: text and spoken name capture.

## Accessibility

- Controls remain keyboard reachable and have visible focus states.
- Status changes are expressed in text and color, not color alone.
- Decorative scanlines, grids, and sweeps must preserve text contrast.
- Reduced-motion support should disable ornamental loops while retaining state
  changes and progress feedback.
