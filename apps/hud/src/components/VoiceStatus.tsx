import { useEffect, useState } from 'react';
import { useJarvisStore } from '../store/jarvisStore';
import { orchestratorHttp } from '../lib/api';

const LABELS: Record<string, string> = {
  listening: 'LISTENING',
  processing: 'THINKING',
  speaking: 'SPEAKING',
  wake_detected: 'WAKE WORD',
};

/**
 * States the voice pipeline in words directly beneath the core, alongside the
 * live transcript. The waveform alone left it ambiguous whether JARVIS had heard
 * anything or was still working.
 */
export function VoiceStatus() {
  const voiceState = useJarvisStore((s) => s.voiceState);
  const partialTranscript = useJarvisStore((s) => s.partialTranscript);
  const subtitle = useJarvisStore((s) => s.subtitle);
  const muted = useJarvisStore((s) => s.muted);
  const selfDevTask = useJarvisStore((s) => s.selfDevTask);
  const diagRun = useJarvisStore((s) => s.diagRun);
  const [wakeEnabled, setWakeEnabled] = useState(false);

  useEffect(() => {
    fetch(`${orchestratorHttp()}/api/wake/status`)
      .then((response) => response.json())
      .then((status) => setWakeEnabled(Boolean(status.enabled)))
      .catch(() => setWakeEnabled(false));
  }, []);

  const label =
    LABELS[voiceState] ||
    (muted ? 'MUTED' : voiceState === 'idle' && wakeEnabled ? 'SAY “HEY JARVIS”' : '');

  const caption = partialTranscript || subtitle;
  const showCaption = Boolean(caption) && voiceState !== 'idle';

  const diagLive = Boolean(diagRun?.active);
  if (!label && !showCaption && !(selfDevTask && selfDevTask.status === 'running') && !diagLive) {
    return <div data-testid="voice-status" />;
  }

  const gold = voiceState === 'speaking';
  const dormant = voiceState === 'idle';
  const accent = gold ? 'text-jarvis-gold' : 'text-jarvis-bright';
  const dot = gold ? 'bg-jarvis-gold' : 'bg-jarvis-cyan';

  return (
    <div
      className="min-h-14 flex flex-col items-center justify-center gap-1.5"
      data-testid="voice-status"
    >
      {label && (
      <div className="flex items-center gap-2">
        <span className={`w-1.5 h-1.5 ${dot} ${dormant ? 'opacity-40' : 'animate-pulse'}`} />
        <span
          className={`font-orbitron text-[11px] tracking-[0.35em] ${accent} ${
            gold ? 'glow-text-gold' : 'glow-text'
          } ${dormant ? 'opacity-45' : ''}`}
        >
          {label}
        </span>
        {voiceState === 'processing' && (
          <span className="flex gap-1">
            {[0, 1, 2].map((i) => (
              <span
                key={i}
                className="w-1 h-1 bg-jarvis-cyan animate-pulse"
                style={{ animationDelay: `${i * 180}ms` }}
              />
            ))}
          </span>
        )}
      </div>
      )}

      {showCaption && (
        <p
          className={`max-w-2xl px-6 text-center font-body text-sm leading-relaxed ${
            partialTranscript ? 'text-jarvis-bright/90' : 'text-jarvis-gold/95'
          }`}
          data-testid={partialTranscript ? 'partial-transcript' : 'latest-reply'}
        >
          {caption}
        </p>
      )}
      {diagRun?.active && (
        <p className="max-w-xl px-4 text-center font-mono text-[10px] text-jarvis-gold/80" data-testid="diag-status">
          {`DIAG · ${diagRun.done}/${diagRun.total}${diagRun.current ? ` · ${diagRun.current}` : ''}${
            diagRun.eta_s ? ` · ${diagRun.eta_s}s` : ''
          }`}
        </p>
      )}
      {selfDevTask && selfDevTask.status === 'running' && (
        <p
          className="max-w-xl px-4 text-center font-mono text-[10px] text-jarvis-cyan/70 truncate"
          data-testid="self-dev-status"
        >
          {selfDevTask.kind === 'workshop' ? 'BUILDING' : 'SELF-DEV'} ·{' '}
          {(selfDevTask.phase || 'working').toUpperCase()}
          {selfDevTask.goal ? ` · ${selfDevTask.goal}` : ''}
        </p>
      )}
    </div>
  );
}
