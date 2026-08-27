import { useEffect, useState } from 'react';
import { useJarvisStore, type DiagCheck } from '../store/jarvisStore';

type Beam = {
  id: string;
  status: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
};

function targetFor(check: DiagCheck): string {
  const id = check.cap || check.id;
  if (id === 'core') return 'vital-orchestrator';
  if (id === 'vitals') return 'metric-rings';
  if (id === 'internet') return 'metric-net';
  if (id === 'registry') return 'capability-diagnostics';
  return `capability-${id}`;
}

function stroke(status: string): string {
  if (status === 'pass') return '#4ade80';
  if (status === 'running') return '#ffb545';
  if (status === 'needs_auth') return 'rgba(255,181,69,0.8)';
  if (status === 'fail') return '#f87171';
  return 'rgba(0,212,255,0.35)';
}

function measure(): { core: DOMRect | null; byTestId: (id: string) => DOMRect | null } {
  const core = document.querySelector('[data-testid="jarvis-core"]');
  return {
    core: core ? core.getBoundingClientRect() : null,
    byTestId: (id: string) => {
      const el = document.querySelector(`[data-testid="${id}"]`);
      return el ? el.getBoundingClientRect() : null;
    },
  };
}

export function DiagnosticBeams() {
  const run = useJarvisStore((s) => s.diagRun);
  const setDiagRun = useJarvisStore((s) => s.setDiagRun);
  const [beams, setBeams] = useState<Beam[]>([]);

  useEffect(() => {
    if (!run || run.active) return;
    const hide = window.setTimeout(() => setDiagRun(null), 8000);
    return () => window.clearTimeout(hide);
  }, [run, setDiagRun]);

  useEffect(() => {
    if (!run) {
      setBeams([]);
      return;
    }

    const tick = () => {
      const { core, byTestId } = measure();
      if (!core) return;
      const x1 = core.left + core.width / 2;
      const y1 = core.top + core.height / 2;
      const next: Beam[] = [];
      for (const check of run.checks) {
        if (check.status === 'queued') continue;
        const rect = byTestId(targetFor(check));
        if (!rect) continue;
        next.push({
          id: check.id,
          status: check.status,
          x1,
          y1,
          x2: rect.left + rect.width / 2,
          y2: rect.top + rect.height / 2,
        });
      }
      setBeams(next);
    };

    tick();
    const interval = window.setInterval(tick, 80);
    window.addEventListener('resize', tick);
    return () => {
      window.clearInterval(interval);
      window.removeEventListener('resize', tick);
    };
  }, [run]);

  if (!run || beams.length === 0) return null;

  return (
    <svg
      className="pointer-events-none fixed inset-0 z-[15] h-full w-full"
      data-testid="diag-orbit"
    >
      {beams.map((beam) => (
        <line
          key={beam.id}
          x1={beam.x1}
          y1={beam.y1}
          x2={beam.x2}
          y2={beam.y2}
          stroke={stroke(beam.status)}
          strokeWidth={beam.status === 'running' ? 1.8 : 1.1}
          strokeDasharray={beam.status === 'running' ? '5 7' : undefined}
          opacity={0.9}
        />
      ))}
    </svg>
  );
}
