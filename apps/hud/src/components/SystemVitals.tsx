import { useJarvisStore } from '../store/jarvisStore';
import { IconButton, StatusPip, SvgIcon, ICONS } from './HudIcons';

export function SystemVitals() {
  const { health, isConnected, voiceState, ourAlerts, preflightReady } = useJarvisStore();
  const ourActive = ourAlerts.length > 0 || !preflightReady;
  const cpu = health ? `${health.cpu_percent.toFixed(0)}% CPU` : '';
  const ram = health ? `${health.memory_used_gb}/${health.memory_total_gb} GB` : '';

  return (
    <div
      className="absolute right-3 top-1/2 z-20 flex w-11 -translate-y-1/2 flex-col items-center gap-2 py-1"
      data-testid="system-vitals"
    >
      <IconButton
        title={isConnected ? `Orchestrator${cpu ? ` · ${cpu}` : ''}` : 'Orchestrator offline'}
        testId="vital-orchestrator"
        tipSide="left"
      >
        <SvgIcon d={ICONS.chip} />
        <StatusPip tone={isConnected ? 'live' : 'alert'} />
      </IconButton>

      <IconButton
        title={
          health?.ollama_available
            ? `Ollama${health.model_loaded ? ` · ${health.model_loaded}` : ''}${ram ? ` · ${ram}` : ''}`
            : 'Ollama offline'
        }
        testId="vital-ollama"
        tipSide="left"
      >
        <SvgIcon d={ICONS.brain} />
        <StatusPip tone={health?.ollama_available ? 'live' : 'alert'} />
      </IconButton>

      <IconButton title={ourActive ? 'OUR alert' : 'OUR'} testId="vital-our" tipSide="left">
        <SvgIcon d={ICONS.shield} />
        <StatusPip tone={ourActive ? 'alert' : 'live'} />
      </IconButton>

      <IconButton title={`Voice · ${voiceState}`} testId="vital-voice" tipSide="left">
        <SvgIcon d={ICONS.wave} />
        <StatusPip
          tone={
            voiceState === 'speaking' || voiceState === 'listening'
              ? 'live'
              : voiceState === 'processing'
                ? 'auth'
                : 'off'
          }
        />
        <span className="sr-only" data-testid="voice-state">
          {voiceState}
        </span>
      </IconButton>
    </div>
  );
}
