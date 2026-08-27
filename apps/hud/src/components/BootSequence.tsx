import { useEffect, useRef } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { useJarvisStore, type BootModule, type BootLogEntry, type PermissionItem } from '../store/jarvisStore';
import { orchestratorHttp } from '../lib/api';

const RAIL_IDS = ['power', 'memory', 'inference', 'audio', 'wake', 'network'];

function stamp(t: number): string {
  const ms = t > 1e12 ? t : t * 1000;
  const date = new Date(ms);
  const pad = (n: number, w = 2) => String(n).padStart(w, '0');
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}.${pad(date.getMilliseconds(), 3)}`;
}

function statusTone(status: BootModule['status']): string {
  if (status === 'online') return 'text-jarvis-cyan';
  if (status === 'warming') return 'text-jarvis-gold';
  if (status === 'needs_auth') return 'text-jarvis-gold/80';
  return 'text-red-300';
}

function statusLabel(status: BootModule['status']): string {
  if (status === 'needs_auth') return 'AUTH';
  return status.toUpperCase();
}

function logTone(subsystem: string, latest: boolean): string {
  if (latest) return 'text-jarvis-gold';
  if (subsystem === 'audio' || subsystem === 'stt' || subsystem === 'wake') {
    return 'text-jarvis-cyan';
  }
  if (subsystem === 'hud') return 'text-jarvis-gold/70';
  return 'text-jarvis-cyan/55';
}

function SystemLog({ entries }: { entries: BootLogEntry[] }) {
  const endRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [entries.length]);

  return (
    <div
      className="absolute top-[10%] bottom-[12%] left-[3.5%] w-[min(28rem,32%)] pointer-events-none"
      data-testid="boot-log"
    >
      <div className="mb-3 flex items-center gap-3">
        <p className="font-orbitron text-[10px] tracking-[0.42em] text-jarvis-cyan">SYSTEM LOG</p>
        <span className="h-px flex-1 bg-jarvis-cyan/25" />
      </div>
      <div className="h-full overflow-hidden border border-jarvis-cyan/20 bg-black/40 px-3 py-3 shadow-[0_0_40px_rgba(0,212,255,0.08)]">
        <div className="flex h-full flex-col justify-end gap-[3px] overflow-hidden font-mono text-[10px] leading-relaxed tracking-[0.08em]">
          {entries.length === 0 && (
            <p className="text-jarvis-cyan/40">awaiting runtime telemetry…</p>
          )}
          {entries.map((entry, index) => {
            const latest = index === entries.length - 1;
            return (
              <motion.p
                key={`${entry.t}-${entry.line}-${index}`}
                initial={{ opacity: 0, x: -8 }}
                animate={{ opacity: latest ? 1 : 0.72, x: 0 }}
                className={logTone(entry.subsystem, latest)}
              >
                <span className="text-jarvis-cyan/35">{stamp(entry.t)}</span>
                <span className="mx-2 text-jarvis-cyan/25">▸</span>
                <span className="uppercase tracking-[0.16em] text-jarvis-cyan/45">
                  {entry.subsystem}
                </span>
                <span className="mx-2 text-jarvis-cyan/20">/</span>
                <span>{entry.line}</span>
                {latest && <span className="ml-1 animate-pulse text-jarvis-gold">█</span>}
              </motion.p>
            );
          })}
          <div ref={endRef} />
        </div>
      </div>
    </div>
  );
}

function SubsystemRail({ modules, revealed }: { modules: BootModule[]; revealed: number }) {
  const rail = RAIL_IDS.map((id) => modules.find((module) => module.id === id)).filter(
    (module): module is BootModule => Boolean(module),
  );
  const extras = modules.filter(
    (module) => !RAIL_IDS.includes(module.id) && module.group === 'capability',
  );

  return (
    <div className="absolute top-[10%] bottom-[12%] right-[3.5%] w-[min(22rem,26%)] pointer-events-none">
      <div className="mb-3 flex items-center gap-3">
        <span className="h-px flex-1 bg-jarvis-cyan/25" />
        <p className="font-orbitron text-[10px] tracking-[0.42em] text-jarvis-cyan">SUBSYSTEMS</p>
      </div>
      <div className="space-y-2">
        {rail.map((module, index) => {
          const visible = index < revealed;
          return (
            <motion.div
              key={module.id}
              initial={{ opacity: 0, x: 12 }}
              animate={{ opacity: visible ? 1 : 0.15, x: 0 }}
              transition={{ duration: 0.28, delay: Math.min(index * 0.04, 0.2) }}
              className="border border-jarvis-cyan/20 bg-black/35 px-3 py-2"
              data-testid={`boot-module-${module.id}`}
            >
              <div className="flex items-baseline justify-between gap-3">
                <p className="font-orbitron text-[10px] tracking-[0.28em] text-jarvis-bright">
                  {module.name}
                </p>
                <p className={`font-mono text-[10px] tracking-[0.18em] ${statusTone(module.status)}`}>
                  {visible ? statusLabel(module.status) : '…'}
                </p>
              </div>
              {visible && (
                <p className="mt-1 truncate font-mono text-[10px] tracking-[0.12em] text-jarvis-cyan/50">
                  {module.detail}
                </p>
              )}
            </motion.div>
          );
        })}
        {extras.slice(0, Math.max(0, revealed - rail.length)).map((module) => (
          <div
            key={module.id}
            className="flex items-baseline justify-between border border-jarvis-cyan/10 px-3 py-1.5"
            data-testid={`boot-module-${module.id}`}
          >
            <p className="font-orbitron text-[9px] tracking-[0.22em] text-jarvis-cyan/70">
              {module.name}
            </p>
            <p className={`font-mono text-[9px] tracking-[0.16em] ${statusTone(module.status)}`}>
              {statusLabel(module.status)}
            </p>
          </div>
        ))}
      </div>
    </div>
  );
}

function PermissionGate({ items, ready }: { items: PermissionItem[]; ready: boolean }) {
  if (!items.length || ready) return null;
  const waiting = items.filter((item) => item.required && !item.granted);
  const openSettings = (id?: string) => {
    void fetch(`${orchestratorHttp()}/api/permissions/open`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: id || waiting[0]?.id || 'accessibility' }),
    });
  };

  return (
    <div
      className="absolute bottom-[8%] left-1/2 z-20 w-[min(36rem,86%)] -translate-x-1/2 pointer-events-auto"
      data-testid="permission-gate"
    >
      <div className="border border-jarvis-gold/35 bg-black/70 px-5 py-4 shadow-[0_0_40px_rgba(255,181,69,0.12)]">
        <div className="mb-3 flex items-center justify-between gap-3">
          <p className="font-orbitron text-[10px] tracking-[0.42em] text-jarvis-gold">
            AUTHORIZATION
          </p>
          <p className="font-mono text-[10px] tracking-[0.18em] text-jarvis-cyan/70">
            {ready
              ? 'ALL GRANTS CONFIRMED'
              : `AWAITING ${waiting.length} APPROVAL${waiting.length === 1 ? '' : 'S'}`}
          </p>
        </div>
        <div className="space-y-1.5">
          {items.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => openSettings(item.id)}
              className="flex w-full items-baseline justify-between gap-3 border border-jarvis-cyan/15 bg-black/40 px-3 py-1.5 text-left hover:border-jarvis-gold/40"
            >
              <span className="font-orbitron text-[10px] tracking-[0.22em] text-jarvis-bright">
                {item.name}
              </span>
              <span
                className={`font-mono text-[10px] tracking-[0.16em] ${
                  item.granted ? 'text-jarvis-cyan' : 'animate-pulse text-jarvis-gold'
                }`}
              >
                {item.granted ? 'GRANTED' : item.required ? 'AWAITING' : 'OPTIONAL'}
              </span>
            </button>
          ))}
        </div>
        {!ready && (
          <p className="mt-3 font-mono text-[10px] tracking-[0.14em] text-jarvis-gold/80">
            Approve the macOS dialogs, then enable any remaining toggles in System Settings.
            Boot waits here.
          </p>
        )}
      </div>
    </div>
  );
}

export function BootSequence() {
  const {
    bootStep,
    bootMessages,
    bootModules,
    bootNominal,
    bootLog,
    bootNeuralReady,
    permissions,
    permissionsReady,
    subtitle,
    voiceState,
  } = useJarvisStore();
  const core = bootModules.find((module) => module.slot === 'center');
  const assembled = bootModules.length > 0 && bootStep >= Math.min(bootModules.length, 6);
  const currentMessage = bootMessages[Math.min(bootStep, Math.max(bootMessages.length - 1, 0))];
  const latestLog = bootLog[bootLog.length - 1]?.line;
  const audio = bootModules.find((module) => module.id === 'audio');
  const voiceLine =
    audio?.status === 'warming' || !bootNeuralReady
      ? 'VOICE ENGINE  synthesis in progress'
      : audio?.status === 'offline'
        ? 'VOICE ENGINE  offline'
        : 'VOICE ENGINE  Daniel online';

  return (
    <div
      className="fixed inset-0 z-50 bg-black hud-grid scanlines overflow-hidden"
      data-testid="boot-sequence"
    >
      <svg className="absolute inset-0 w-full h-full pointer-events-none" viewBox="0 0 100 100" preserveAspectRatio="none">
        <motion.circle
          cx="50"
          cy="50"
          r="11"
          fill="none"
          stroke="rgba(0,212,255,0.2)"
          strokeWidth="0.15"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
        />
        <motion.circle
          cx="50"
          cy="50"
          r="16"
          fill="none"
          stroke="rgba(255,181,69,0.18)"
          strokeWidth="0.1"
          animate={{ opacity: [0.35, 0.8, 0.35] }}
          transition={{ duration: 3.6, repeat: Infinity }}
        />
        <motion.circle
          cx="50"
          cy="50"
          r="22"
          fill="none"
          stroke="rgba(0,212,255,0.08)"
          strokeWidth="0.08"
          animate={{ opacity: [0.2, 0.45, 0.2] }}
          transition={{ duration: 5.2, repeat: Infinity }}
        />
      </svg>

      <div className="absolute left-6 top-6 h-10 w-10 border-l border-t border-jarvis-cyan/40" />
      <div className="absolute right-6 top-6 h-10 w-10 border-r border-t border-jarvis-cyan/40" />
      <div className="absolute bottom-6 left-6 h-10 w-10 border-b border-l border-jarvis-cyan/40" />
      <div className="absolute bottom-6 right-6 h-10 w-10 border-b border-r border-jarvis-cyan/40" />

      <SystemLog entries={bootLog} />
      <SubsystemRail modules={bootModules} revealed={Math.max(bootStep, bootLog.length ? 2 : 0)} />
      <PermissionGate items={permissions} ready={permissionsReady} />

      <div className="absolute inset-0 flex flex-col items-center justify-center pointer-events-none">
        <motion.div
          initial={{ opacity: 0, scale: 0.7 }}
          animate={{ opacity: 1, scale: 1 }}
          className="font-orbitron text-4xl font-bold tracking-[0.45em] glow-text text-jarvis-cyan"
        >
          J.A.R.V.I.S
        </motion.div>
        {core && (
          <p className={`mt-3 font-mono text-[10px] tracking-[0.35em] ${statusTone(core.status)}`}>
            {core.name} · {statusLabel(core.status)}
            <span className="text-jarvis-cyan/50"> · {core.detail}</span>
          </p>
        )}
        <p className="mt-2 font-mono text-[10px] tracking-[0.32em] text-jarvis-gold/80">
          {voiceLine}
        </p>
        {permissions.length > 0 && !permissionsReady && (
          <p className="mt-3 font-orbitron text-[10px] tracking-[0.42em] text-jarvis-gold">
            AWAITING AUTHORIZATION
          </p>
        )}
        {voiceState === 'speaking' && subtitle && (
          <p
            className="mt-6 max-w-[36rem] px-6 text-center font-mono text-xs tracking-[0.16em] text-jarvis-gold glow-text-gold"
            data-testid="boot-greeting"
          >
            {subtitle}
          </p>
        )}
        <AnimatePresence mode="wait">
          {latestLog || currentMessage ? (
            <motion.p
              key={latestLog || currentMessage}
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -8 }}
              className="mt-8 max-w-[36rem] px-6 text-center font-mono text-xs tracking-[0.18em] text-jarvis-bright/70"
              data-testid="boot-message"
            >
              {latestLog || currentMessage}
            </motion.p>
          ) : (
            <p className="mt-8 h-4" data-testid="boot-message" />
          )}
        </AnimatePresence>
        {assembled && (
          <motion.p
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            className={`mt-4 font-orbitron text-xs tracking-[0.4em] ${
              bootNominal ? 'text-jarvis-cyan glow-text' : 'text-red-300'
            }`}
            data-testid="boot-verdict"
          >
            {bootNominal
              ? permissionsReady
                ? bootNeuralReady
                  ? '● ONLINE'
                  : '● SYSTEMS ASSEMBLING'
                : '● AWAITING AUTHORIZATION'
              : 'WARNING  SYSTEM DEGRADED'}
          </motion.p>
        )}
      </div>
    </div>
  );
}
