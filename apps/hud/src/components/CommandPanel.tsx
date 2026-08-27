import { useEffect } from 'react';
import { useJarvisStore, type CapabilityInfo } from '../store/jarvisStore';
import { orchestratorHttp } from '../lib/api';
import { IconButton, StatusPip, SvgIcon, capabilityIcon, statusTone } from './HudIcons';

const AUTH_CAP_MAP: Record<string, string> = {
  gmail: 'google',
  calendar: 'google',
  github: 'github',
  spotify: 'spotify',
  linkedin: 'linkedin',
  self_dev: 'selfdev',
};

interface CommandPanelProps {
  onOpenSettings?: (section?: string) => void;
}

export function CommandPanel({ onOpenSettings }: CommandPanelProps) {
  const capabilities = useJarvisStore((s) => s.capabilities);
  const setCapabilities = useJarvisStore((s) => s.setCapabilities);
  const setMuted = useJarvisStore((s) => s.setMuted);
  const diagRun = useJarvisStore((s) => s.diagRun);

  useEffect(() => {
    let cancelled = false;

    const loadConfig = async () => {
      try {
        const response = await fetch(`${orchestratorHttp()}/api/config`);
        if (!response.ok || cancelled) return;
        const config = await response.json();
        if (!cancelled) setMuted(Boolean(config.muted));
      } catch {
        // retry is handled by the capability polling loop
      }
    };

    const loadCapabilities = async () => {
      try {
        const response = await fetch(`${orchestratorHttp()}/api/capabilities`);
        if (!response.ok || cancelled) return false;
        const body = await response.json();
        if (!cancelled) setCapabilities((body.capabilities || []) as CapabilityInfo[]);
        return true;
      } catch {
        return false;
      }
    };

    void loadConfig();
    const poll = () => {
      if (!cancelled) void loadCapabilities();
    };
    poll();
    const interval = setInterval(poll, 2500);

    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [setMuted, setCapabilities]);

  return (
    <div
      className="absolute left-3 top-1/2 z-20 flex max-h-[72vh] w-11 -translate-y-1/2 flex-col items-center gap-2 overflow-y-auto py-1"
      data-testid="command-panel"
    >
      {capabilities.map((cap) => {
        const probe = diagRun?.checks.find((item) => item.cap === cap.id || item.id === cap.id);
        const status = probe?.status === 'pass' ? 'live' : probe?.status === 'fail' ? 'offline' : probe?.status === 'running' ? 'warming' : probe?.status === 'needs_auth' ? 'needs_auth' : cap.status;
        const needsSetup = status === 'needs_auth';
        return (
        <IconButton
          key={cap.id}
          title={`${cap.name}${probe?.status ? ` · ${probe.status}` : ''}${needsSetup ? ' · open CONFIG' : ''}`}
          testId={`capability-${cap.id}`}
          tipSide="right"
          active={probe?.status === 'running'}
          onClick={needsSetup ? () => onOpenSettings?.(AUTH_CAP_MAP[cap.id] || cap.id) : undefined}
        >
          <SvgIcon d={capabilityIcon(cap.id)} />
          <StatusPip tone={statusTone(status)} />
        </IconButton>
        );
      })}
    </div>
  );
}
