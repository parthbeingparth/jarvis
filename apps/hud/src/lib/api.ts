/** Local orchestrator endpoints. E2E uses port 8766 via `?test=1`. */

const DEFAULT_PORT = 8765;
const E2E_PORT = 8766;

export function orchestratorPort(): number {
  if (typeof window === 'undefined') return DEFAULT_PORT;
  const params = new URLSearchParams(window.location.search);
  if (params.get('test') === '1' || params.get('e2e') === '1') return E2E_PORT;
  const override = params.get('orchestrator');
  if (override && /^\d+$/.test(override)) return Number(override);
  return DEFAULT_PORT;
}

export function orchestratorHttp(): string {
  return `http://127.0.0.1:${orchestratorPort()}`;
}

export function orchestratorWs(): string {
  return `ws://127.0.0.1:${orchestratorPort()}/ws`;
}
