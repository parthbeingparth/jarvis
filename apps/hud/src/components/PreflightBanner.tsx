import { useEffect, useRef, useState } from 'react';
import { useJarvisStore } from '../store/jarvisStore';

/** Orchestrator routinely takes a few seconds to come up after launch. */
const STARTUP_GRACE_MS = 5000;

function severityClass(severity: string): string {
  if (severity === 'critical') return 'border-red-500/60 bg-red-950/40 text-red-200';
  if (severity === 'high') return 'border-amber-500/50 bg-amber-950/30 text-amber-100';
  return 'border-jarvis-cyan/30 bg-jarvis-cyan/5 text-jarvis-bright';
}

export function PreflightBanner() {
  const { preflightIssues, ourAlerts, isConnected, phase } = useJarvisStore();
  const [graceElapsed, setGraceElapsed] = useState(false);
  const sawHealthy = useRef(false);

  useEffect(() => {
    const timer = window.setTimeout(() => setGraceElapsed(true), STARTUP_GRACE_MS);
    return () => window.clearTimeout(timer);
  }, []);

  useEffect(() => {
    if (isConnected) sawHealthy.current = true;
  }, [isConnected]);

  const showOffline =
    graceElapsed && phase !== 'boot' && !isConnected && sawHealthy.current;

  const orchestratorIssue = showOffline
    ? {
        id: 'orchestrator_offline',
        severity: 'critical',
        title: 'Orchestrator offline',
        detail: 'The local JARVIS backend is not responding.',
        fix: 'Quit and reopen JARVIS, or run: npm run bootstrap',
      }
    : null;

  const settled = graceElapsed && phase !== 'boot';
  const combined = [
    ...(orchestratorIssue ? [orchestratorIssue] : []),
    ...(settled ? preflightIssues : []),
    ...(settled
      ? ourAlerts.filter((a) => !preflightIssues.some((p) => p.id === a.id))
      : []),
  ];

  if (!combined.length) return null;

  const critical = combined.filter((i) => i.severity === 'critical').length;

  return (
    <div
      className="absolute top-0 left-0 right-0 z-50 px-4 pt-3 pointer-events-none"
      data-testid="preflight-banner"
    >
      <div className="pointer-events-auto hud-block border border-red-500/40 rounded-sm p-3 max-h-40 overflow-y-auto">
        <div className="flex items-center justify-between gap-3 mb-2">
          <p className="font-orbitron text-[10px] tracking-[0.25em] text-jarvis-cyan uppercase">
            OUR — Ongoing Reliability Watch
          </p>
          <span className="font-mono text-[10px] text-red-300/90">
            {critical > 0 ? `${critical} critical` : `${combined.length} advisory`}
          </span>
        </div>
        <ul className="space-y-2">
          {combined.slice(0, 5).map((issue) => (
            <li
              key={issue.id}
              className={`border rounded-sm px-3 py-2 text-xs font-mono ${severityClass(
                issue.severity,
              )}`}
            >
              <p className="font-orbitron text-[10px] tracking-wider uppercase mb-1">
                {issue.title}
              </p>
              <p className="text-[11px] opacity-90">{issue.detail}</p>
              {issue.fix && (
                <p className="text-[10px] mt-1 text-jarvis-cyan/70">Fix: {issue.fix}</p>
              )}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
