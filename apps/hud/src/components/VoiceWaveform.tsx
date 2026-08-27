import { useEffect, useRef, useState } from 'react';
import { useJarvisStore } from '../store/jarvisStore';

const BARS = 28;

export function VoiceWaveform() {
  const voiceState = useJarvisStore((s) => s.voiceState);
  const micLevel = useJarvisStore((s) => s.micLevel);
  const isActive =
    voiceState === 'listening' || voiceState === 'speaking' || voiceState === 'processing';
  const [heights, setHeights] = useState<number[]>(() => Array(BARS).fill(3));
  const frameRef = useRef<number>(0);
  // Read live so the animation loop doesn't restart on every level update
  const micLevelRef = useRef(micLevel);
  micLevelRef.current = micLevel;

  useEffect(() => {
    if (!isActive) {
      setHeights(Array(BARS).fill(3));
      return;
    }

    const listening = voiceState === 'listening';
    const processing = voiceState === 'processing';
    const speed = listening ? 0.005 : processing ? 0.004 : 0.009;
    const start = performance.now();

    const tick = (now: number) => {
      const t = (now - start) * speed;

      if (processing) {
        // A pulse sweeping back and forth reads unmistakably as "working on it",
        // where an idle-looking waveform did not.
        const centre = (Math.sin(t * 0.9) * 0.5 + 0.5) * (BARS - 1);
        setHeights(
          Array.from({ length: BARS }, (_, i) => {
            const distance = Math.abs(i - centre);
            const bump = Math.exp(-(distance * distance) / 8);
            return 3 + bump * 26;
          }),
        );
      } else {
        // While listening the envelope tracks real mic amplitude; while speaking
        // there is no input signal, so fall back to a synthetic envelope.
        const amplitude = listening ? 4 + micLevelRef.current * 26 : 20;
        setHeights(
          Array.from({ length: BARS }, (_, i) => {
            const envelope = Math.sin((i / BARS) * Math.PI);
            const wave = Math.sin(t + i * 0.55) * 0.6 + Math.sin(t * 1.7 + i * 0.23) * 0.4;
            return 3 + Math.abs(wave) * amplitude * envelope;
          }),
        );
      }
      frameRef.current = requestAnimationFrame(tick);
    };

    frameRef.current = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frameRef.current);
  }, [isActive, voiceState]);

  const color =
    voiceState === 'speaking' ? '#ffb545' : voiceState === 'processing' ? '#7fe9ff' : '#00d4ff';

  return (
    <div className="flex items-center justify-center gap-1 h-10" data-testid="voice-waveform">
      {heights.map((height, i) => (
        <div
          key={i}
          className="w-1 rounded-full"
          style={{
            height: `${height}px`,
            backgroundColor: color,
            opacity: isActive ? 0.55 + (height / 24) * 0.45 : 0.18,
            boxShadow: isActive ? `0 0 8px ${color}` : 'none',
            transition: 'opacity 200ms ease',
          }}
        />
      ))}
    </div>
  );
}
