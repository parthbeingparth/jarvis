import { useEffect } from 'react';
import { useJarvisStore } from '../store/jarvisStore';
import { orchestratorHttp } from '../lib/api';

const STARTUP_GRACE_MS = 5000;
const WARMUP_POLL_MS = 1500;
const STEADY_POLL_MS = 45000;

/**
 * Launch preflight: orchestrator deps via API.
 * Microphone grant is owned by JarvisListen — never Chromium getUserMedia.
 */
export function usePreflight(enabled: boolean) {
  const setPreflight = useJarvisStore((s) => s.setPreflight);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    let timeout: ReturnType<typeof setTimeout> | null = null;
    const startedAt = Date.now();

    const scheduleNext = () => {
      const delay = Date.now() - startedAt < STARTUP_GRACE_MS ? WARMUP_POLL_MS : STEADY_POLL_MS;
      timeout = setTimeout(() => void load(), delay);
    };

    const load = async () => {
      const warming = Date.now() - startedAt < STARTUP_GRACE_MS;

      try {
        const resp = await fetch(`${orchestratorHttp()}/api/preflight`);
        if (!resp.ok) {
          if (!cancelled) scheduleNext();
          return;
        }
        const data = await resp.json();
        if (!cancelled) {
          setPreflight(Boolean(data.ready), data.issues || [], data.summary || '');
        }
      } catch {
        if (!cancelled && !warming) {
          setPreflight(false, [], 'Could not reach orchestrator preflight.');
        }
      }
      if (!cancelled) scheduleNext();
    };

    void load();
    return () => {
      cancelled = true;
      if (timeout) clearTimeout(timeout);
    };
  }, [enabled, setPreflight]);
}
