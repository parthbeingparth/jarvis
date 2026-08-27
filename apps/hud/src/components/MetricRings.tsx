import { HoverTip, useHoverTip } from './HudIcons';
import { useJarvisStore } from '../store/jarvisStore';

function toneFor(percent: number, invert = false): string {
  const load = invert ? 100 - percent : percent;
  if (load >= 90) return 'text-red-400';
  if (load >= 75) return 'text-jarvis-gold';
  return 'text-jarvis-cyan';
}

function Ring({
  label,
  value,
  percent,
  hint,
  alert,
}: {
  label: string;
  value: string;
  percent: number;
  hint: string;
  alert?: boolean;
}) {
  const { tip, show, hide } = useHoverTip('bottom');
  const radius = 22;
  const circ = 2 * Math.PI * radius;
  const clamped = Math.max(0, Math.min(100, percent));
  const dash = (clamped / 100) * circ;
  const color = alert ? 'text-red-400' : toneFor(clamped);

  return (
    <div
      className={`relative flex flex-col items-center ${color}`}
      data-testid={`metric-${label.toLowerCase()}`}
      onPointerEnter={(event) => show(event.currentTarget)}
      onPointerLeave={hide}
    >
      <svg width="64" height="64" viewBox="0 0 64 64" aria-hidden>
        <circle
          cx="32"
          cy="32"
          r={radius}
          fill="none"
          stroke="rgba(0,212,255,0.14)"
          strokeWidth="3"
        />
        <circle
          cx="32"
          cy="32"
          r={radius}
          fill="none"
          stroke="currentColor"
          strokeWidth="3"
          strokeLinecap="round"
          strokeDasharray={`${dash} ${circ}`}
          transform="rotate(-90 32 32)"
        />
        <text
          x="32"
          y="34"
          textAnchor="middle"
          fill="currentColor"
          fontSize="9"
          fontFamily="Orbitron, sans-serif"
        >
          {value}
        </text>
      </svg>
      <span className="font-orbitron text-[8px] tracking-[0.28em] text-jarvis-cyan/70">
        {label}
      </span>
      <HoverTip text={hint} tip={tip} />
    </div>
  );
}

export function MetricRings() {
  const health = useJarvisStore((s) => s.health);
  const cpu = health?.cpu_percent ?? 0;
  const ram = health?.memory_percent ?? 0;
  const mbps = health?.net_mbps ?? 0;
  const netStatus = health?.net_status || (health ? 'offline' : '…');
  const netUsable = health?.net_usable !== false && health?.net_status !== 'offline';
  const netPercent = netUsable ? Math.min(100, (mbps / 25) * 100) : 0;
  const netValue = !health
    ? '—'
    : netStatus === 'offline' || !netUsable
      ? 'OFF'
      : mbps >= 10
        ? `${mbps.toFixed(0)}`
        : `${mbps.toFixed(1)}`;

  return (
    <div className="flex items-center justify-center gap-4" data-testid="metric-rings">
      <Ring
        label="CPU"
        value={`${cpu.toFixed(0)}%`}
        percent={cpu}
        hint={`CPU ${cpu.toFixed(0)} percent`}
      />
      <Ring
        label="MEM"
        value={`${ram.toFixed(0)}%`}
        percent={ram}
        hint={
          health
            ? `Memory ${health.memory_used_gb}/${health.memory_total_gb} GB`
            : 'Memory'
        }
      />
      <Ring
        label="NET"
        value={netValue}
        percent={netPercent}
        alert={!netUsable}
        hint={
          !health
            ? 'Network'
            : netUsable
              ? `Internet ${mbps.toFixed(1)} Mbps`
              : 'Internet offline or too slow'
        }
      />
    </div>
  );
}
