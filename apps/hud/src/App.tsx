import { useEffect, useRef, useState } from 'react';
import { useJarvisStore } from './store/jarvisStore';
import { useWebSocket } from './hooks/useWebSocket';
import { useVoice } from './hooks/useVoice';
import { BootSequence } from './components/BootSequence';
import { OnboardingModal } from './components/OnboardingModal';
import { JarvisCore } from './components/JarvisCore';
import { CommandPanel } from './components/CommandPanel';
import { SystemVitals } from './components/SystemVitals';
import { VoiceWaveform } from './components/VoiceWaveform';
import { VoiceStatus } from './components/VoiceStatus';
import { InputBar } from './components/InputBar';
import { SettingsPanel } from './components/SettingsPanel';
import { AgentPanel } from './components/AgentPanel';
import { PreflightBanner } from './components/PreflightBanner';
import { HeaderBar } from './components/HeaderBar';
import { MetricRings } from './components/MetricRings';
import { DiagnosticBeams } from './components/DiagnosticBeams';
import { usePreflight } from './hooks/usePreflight';

export default function App() {
  const {
    phase,
    setPhase,
    setBootStep,
    setBootSnapshot,
    appendBootLog,
    onboardingComplete,
    setOnboardingComplete,
    setUserName,
    addMessage,
    userName,
    setPermissions,
  } = useJarvisStore();

  const settingsFocus = useJarvisStore((s) => s.settingsFocus);
  const setSettingsFocus = useJarvisStore((s) => s.setSettingsFocus);

  const { apiFetch } = useWebSocket();
  const { speak } = useVoice();
  const [onboardingGreeting, setOnboardingGreeting] = useState('');
  const [settingsOpen, setSettingsOpen] = useState(false);
  // StrictMode double-invokes effects; without this JARVIS greets twice
  const bootStartedRef = useRef(false);

  usePreflight(phase === 'boot' || phase === 'ready');

  useEffect(() => {
    async function runBoot() {
      const isTestMode = new URLSearchParams(window.location.search).has('test');

      try {
        const applyBoot = (boot: {
          messages?: string[];
          modules?: Parameters<typeof setBootSnapshot>[0]['modules'];
          nominal?: boolean;
          log?: Parameters<typeof setBootSnapshot>[0]['log'];
          neural_ready?: boolean;
        }) => {
          setBootSnapshot({
            messages: boot.messages || [],
            modules: boot.modules || [],
            nominal: boot.nominal !== false,
            log: Array.isArray(boot.log) ? boot.log : undefined,
            neuralReady: Boolean(boot.neural_ready),
          });
        };

        const pollBootOnce = async () => {
          try {
            applyBoot(await apiFetch('/api/boot'));
          } catch {
            // overlay stays on client log until the snapshot lands
          }
        };

        appendBootLog({
          t: Date.now() / 1000,
          subsystem: 'hud',
          line: 'HUD  display online — awaiting orchestrator',
        });

        const retryFetch = async (path: string, deadlineMs: number) => {
          const deadline = Date.now() + deadlineMs;
          let lastError: unknown;
          while (Date.now() < deadline) {
            try {
              return await apiFetch(path);
            } catch (error) {
              lastError = error;
              await new Promise((resolve) => setTimeout(resolve, 400));
            }
          }
          throw lastError ?? new Error(`JARVIS startup timed out at ${path}`);
        };

        // Do not start the 15s boot/greeting clock until the orchestrator is
        // actually up. The window paints immediately; uvicorn often needs ~20s.
        const healthDeadline = Date.now() + (isTestMode ? 3000 : 30000);
        let healthOk = false;
        let attempt = 0;
        while (Date.now() < healthDeadline) {
          try {
            await apiFetch('/api/health');
            healthOk = true;
            appendBootLog({
              t: Date.now() / 1000,
              subsystem: 'core',
              line: 'ORCHESTRATOR  handshake complete',
            });
            break;
          } catch {
            attempt += 1;
            if (attempt === 1 || attempt % 8 === 0) {
              appendBootLog({
                t: Date.now() / 1000,
                subsystem: 'core',
                line: `ORCHESTRATOR  bringing runtime online · probe ${attempt}`,
              });
            }
            await new Promise((r) => setTimeout(r, 400));
          }
        }
        if (!healthOk) {
          throw new Error('JARVIS startup timed out at /api/health');
        }

        if (!isTestMode) {
          appendBootLog({
            t: Date.now() / 1000,
            subsystem: 'core',
            line: 'PERMISSIONS  checking macOS grants',
          });
          try {
            const initial = await apiFetch('/api/permissions');
            setPermissions(initial.items || [], Boolean(initial.ready));
          } catch {
            setPermissions(
              [
                { id: 'microphone', name: 'MICROPHONE', granted: false, required: true, detail: 'Awaiting status' },
                { id: 'speech', name: 'SPEECH RECOGNITION', granted: false, required: true, detail: 'Awaiting status' },
                { id: 'accessibility', name: 'ACCESSIBILITY', granted: false, required: true, detail: 'Awaiting status' },
              ],
              false,
            );
          }
          if (!useJarvisStore.getState().permissionsReady) {
            void apiFetch('/api/permissions/request', { method: 'POST' })
              .then((perms) => {
                if (!perms?.items || useJarvisStore.getState().permissionsReady) return;
                setPermissions(perms.items, Boolean(perms.ready));
              })
              .catch(() => undefined);
            await pollBootOnce();
            while (!useJarvisStore.getState().permissionsReady) {
              try {
                const perms = await apiFetch('/api/permissions');
                setPermissions(perms.items || [], Boolean(perms.ready));
                if (perms.ready) break;
              } catch {
                appendBootLog({
                  t: Date.now() / 1000,
                  subsystem: 'core',
                  line: 'PERMISSIONS  helper busy — retrying',
                });
              }
              await pollBootOnce();
              if (useJarvisStore.getState().permissionsReady) break;
              await new Promise((r) => setTimeout(r, 900));
            }
          }
          appendBootLog({
            t: Date.now() / 1000,
            subsystem: 'core',
            line: 'PERMISSIONS  required grants confirmed — assembling subsystems',
          });
        } else {
          setPermissions([], true);
        }

        const [boot, onboarding] = await Promise.all([
          retryFetch('/api/boot', isTestMode ? 3000 : 15000),
          retryFetch('/api/onboarding/greeting', isTestMode ? 3000 : 15000),
        ]);
        applyBoot(boot);
        setOnboardingGreeting(onboarding.greeting);

        const overlayUntil = Date.now() + (isTestMode ? 400 : 22000);
        const overlayMinUntil = Date.now() + (isTestMode ? 0 : 8000);
        let step = 0;
        while (Date.now() < overlayUntil) {
          try {
            const snap = await apiFetch('/api/boot');
            applyBoot(snap);
            const count = Math.max(
              (snap.modules || []).length,
              (snap.log || []).length,
              (snap.messages || []).length,
              1,
            );
            step = Math.min(step + 1, count);
            setBootStep(step);
            if (isTestMode) break;
            const logReady = (snap.log || []).length >= 4 || (snap.modules || []).length >= 4;
            const voiceSettled = Boolean(snap.neural_ready || snap.neural_failed);
            if (Date.now() >= overlayMinUntil && logReady && voiceSettled) break;
          } catch {
            // keep the overlay alive while the snapshot catches up
          }
          await new Promise((r) => setTimeout(r, isTestMode ? 40 : 650));
        }

        // Speak on the overlay so the greeting is heard with the subsystem trail.
        if (!isTestMode) await speak(onboarding.greeting, { neuralOnly: true });

        if (onboarding.complete) {
          if (onboarding.user_name) setUserName(onboarding.user_name);
          setOnboardingComplete(true);
          setPhase('ready');
          addMessage('assistant', onboarding.greeting);
        } else {
          setPhase('onboarding');
        }
      } catch {
        setBootSnapshot({ messages: ['JARVIS online.'], modules: [], nominal: false });
        setBootStep(0);
        setPhase('ready');
        if (!isTestMode) {
          try {
            const onboarding = await apiFetch('/api/onboarding/greeting');
            if (onboarding?.greeting) {
              addMessage('assistant', onboarding.greeting);
              void speak(onboarding.greeting, { neuralOnly: true });
            }
          } catch {
            // HUD is up; greeting can still fail if the backend never started
          }
        }
      }
    }

    if (phase === 'boot' && !bootStartedRef.current) {
      bootStartedRef.current = true;
      runBoot();
    }
  }, [
    phase,
    apiFetch,
    setBootSnapshot,
    setBootStep,
    setPhase,
    setOnboardingComplete,
    setUserName,
    addMessage,
    speak,
    appendBootLog,
    setPermissions,
  ]);

  const handleOnboardingComplete = async (name: string) => {
    try {
      const result = await apiFetch('/api/onboarding', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_name: name }),
      });
      setUserName(name);
      setOnboardingComplete(true);
      setPhase('ready');
      addMessage('assistant', result.greeting);
      void speak(result.greeting);
    } catch {
      setUserName(name);
      setOnboardingComplete(true);
      setPhase('ready');
    }
  };

  return (
    <div
      className="relative w-full h-full bg-black hud-grid sweep scanlines overflow-hidden"
      data-testid="jarvis-app"
    >
      {phase === 'boot' && <BootSequence />}

      {phase === 'onboarding' && !onboardingComplete && (
        <OnboardingModal greeting={onboardingGreeting} onComplete={handleOnboardingComplete} />
      )}

      <PreflightBanner />

      <HeaderBar userName={userName} onOpenSettings={() => setSettingsOpen(true)} />
      <CommandPanel
        onOpenSettings={(section) => {
          setSettingsFocus(section || null);
          setSettingsOpen(true);
        }}
      />
      <AgentPanel />
      <SystemVitals />
      <DiagnosticBeams />

      <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center">
        <div className="pointer-events-auto flex -translate-y-[4vh] flex-col items-center gap-2">
          <div className="hud-core-scale relative">
            <JarvisCore />
          </div>
          <MetricRings />
          <VoiceWaveform />
          <VoiceStatus />
        </div>
      </div>

      <div className="absolute bottom-6 left-1/2 z-20 w-[min(36rem,calc(100%-7rem))] -translate-x-1/2">
        <InputBar />
      </div>

      {settingsOpen && (
        <SettingsPanel
          focusSection={settingsFocus}
          onClose={() => {
            setSettingsFocus(null);
            setSettingsOpen(false);
          }}
        />
      )}

      <div className="absolute inset-0 pointer-events-none opacity-40">
        {Array.from({ length: 30 }).map((_, i) => (
          <div
            key={i}
            className="absolute w-[3px] h-[3px] bg-jarvis-cyan rounded-full animate-pulse"
            style={{
              left: `${Math.random() * 100}%`,
              top: `${Math.random() * 100}%`,
              animationDelay: `${Math.random() * 3}s`,
              opacity: Math.random() * 0.5,
            }}
          />
        ))}
      </div>
    </div>
  );
}
