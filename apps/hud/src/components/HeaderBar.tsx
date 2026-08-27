import { ICONS, IconButton, StatusPip, SvgIcon } from './HudIcons';
import { useJarvisStore } from '../store/jarvisStore';
import { orchestratorHttp } from '../lib/api';

export function HeaderBar({
  userName,
  onOpenSettings,
}: {
  userName: string | null;
  onOpenSettings: () => void;
}) {
  const muted = useJarvisStore((s) => s.muted);
  const setMuted = useJarvisStore((s) => s.setMuted);

  const toggleMute = async () => {
    const next = !muted;
    setMuted(next);
    try {
      await fetch(`${orchestratorHttp()}/api/mute`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ muted: next }),
      });
    } catch {
      setMuted(!next);
    }
  };

  return (
    <header
      className="absolute inset-x-0 top-0 z-20 flex items-center justify-between pl-20 pr-5 pt-3"
      data-testid="header"
    >
      <h1 className="font-orbitron text-lg font-bold tracking-[0.35em] glow-text text-jarvis-cyan">
        J.A.R.V.I.S
      </h1>
      <div className="flex items-center gap-1">
        {userName && (
          <IconButton title={userName} testId="user-greeting" tipSide="bottom" className="mr-1 h-8 w-8">
            <span className="font-orbitron text-[11px] text-jarvis-bright">
              {userName.slice(0, 1).toUpperCase()}
            </span>
            <span className="sr-only">USER: {userName.toUpperCase()}</span>
            <StatusPip tone="live" />
          </IconButton>
        )}
        <IconButton
          title={muted ? 'Unmute' : 'Mute'}
          testId="mute-button"
          onClick={() => void toggleMute()}
          active={muted}
          tipSide="bottom"
        >
          <SvgIcon d={muted ? ICONS.speakerOff : ICONS.speakerOn} />
          <StatusPip tone={muted ? 'alert' : 'live'} />
        </IconButton>
        <IconButton title="Settings" testId="settings-button" onClick={onOpenSettings} tipSide="bottom">
          <SvgIcon d={ICONS.gear} />
        </IconButton>
      </div>
    </header>
  );
}
