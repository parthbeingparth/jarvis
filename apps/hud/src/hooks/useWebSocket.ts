import { useEffect, useRef, useCallback } from 'react';
import { useJarvisStore, type AgentTask, type CapabilityInfo, type HealthData, type OurAlert, type SelfDevTask, type VoiceState, type DiagRun, type BootLogEntry } from '../store/jarvisStore';
import { orchestratorHttp, orchestratorWs } from '../lib/api';

/**
 * One socket and one message handler for the whole HUD.
 *
 * Every component that called this hook used to open its own socket and attach
 * its own handler, so a single wake transcript was painted once per consumer —
 * and React StrictMode doubled that again. Events are handled here, outside the
 * component tree, so the count cannot depend on how many components subscribe.
 */
let socket: WebSocket | null = null;
let consumers = 0;
let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

function handleEvent(msg: Record<string, unknown>): void {
  const store = useJarvisStore.getState();
  switch (msg.type) {
    case 'health':
      store.setHealth(msg.data as HealthData);
      break;
    case 'voice_state':
      store.setVoiceState(msg.state as VoiceState);
      break;
    case 'response_partial':
    case 'subtitle':
      store.setSubtitle(typeof msg.text === 'string' ? msg.text : '');
      break;
    case 'chat_response':
      if (typeof msg.response === 'string') store.addMessage('assistant', msg.response);
      if (typeof msg.expects_input === 'boolean') store.setExpectingInput(msg.expects_input);
      break;
    case 'transcript':
      if (!msg.partial && typeof msg.text === 'string') store.addMessage('user', msg.text);
      break;
    case 'transcript_partial':
      store.setPartialTranscript(typeof msg.text === 'string' ? msg.text : '');
      break;
    case 'speech_envelope':
      if (Array.isArray(msg.frames)) {
        store.setSpeechEnvelope(msg.frames as number[], Number(msg.hop_ms) || 40);
      }
      break;
    case 'muted':
      store.setMuted(Boolean(msg.muted));
      break;
    case 'onboarding_complete':
      // Name and flags only. The client that completed onboarding shows the
      // greeting itself; broadcasting it is how test runs used to write their
      // greetings into a live HUD.
      if (typeof msg.user_name === 'string') store.setUserName(msg.user_name);
      store.setOnboardingComplete(true);
      break;
    case 'self_dev_progress':
      if (msg.task && typeof msg.task === 'object') {
        store.setSelfDevTask(msg.task as SelfDevTask);
      }
      break;
    case 'expect_input':
      store.setExpectingInput(Boolean(msg.value));
      break;
    case 'our_alert':
      if (Array.isArray(msg.alerts)) {
        store.setOurAlerts(msg.alerts as OurAlert[]);
        if (typeof msg.summary === 'string') {
          store.addMessage('system', `OUR: ${msg.summary}`);
        }
      }
      break;
    case 'our_clear':
      store.setOurAlerts([]);
      break;
    case 'diag_progress':
      store.setDiagRun({
        active: Boolean(msg.active),
        total: Number(msg.total) || 0,
        done: Number(msg.done) || 0,
        eta_s: Number(msg.eta_s) || 0,
        current: typeof msg.current === 'string' ? msg.current : '',
        summary: typeof msg.summary === 'string' ? msg.summary : '',
        checks: Array.isArray(msg.checks) ? (msg.checks as DiagRun['checks']) : [],
      });
      break;
    case 'capabilities':
      if (Array.isArray(msg.capabilities)) {
        store.setCapabilities(msg.capabilities as CapabilityInfo[]);
      }
      break;
    case 'agent_tasks':
      if (Array.isArray(msg.tasks)) {
        store.setAgentTasks(msg.tasks as AgentTask[]);
      }
      break;
    case 'boot_log':
      if (typeof msg.line === 'string') {
        store.appendBootLog({
          t: Number(msg.t) || Date.now() / 1000,
          subsystem: typeof msg.subsystem === 'string' ? msg.subsystem : 'core',
          line: msg.line,
        } as BootLogEntry);
      }
      break;
  }
}

function openSocket(): WebSocket {
  const ws = new WebSocket(orchestratorWs());
  socket = ws;

  ws.onopen = () => useJarvisStore.getState().setConnected(true);
  ws.onmessage = (event) => {
    try {
      handleEvent(JSON.parse(String(event.data)));
    } catch (err) {
      console.error(`[ws] unreadable message: ${String(err)}`);
    }
  };
  ws.onclose = () => {
    if (socket === ws) socket = null;
    useJarvisStore.getState().setConnected(false);
    if (consumers > 0 && reconnectTimer === null) {
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        if (consumers > 0) openSocket();
      }, 3000);
    }
  };
  return ws;
}

export function useWebSocket() {
  const wsRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    consumers += 1;
    wsRef.current = socket ?? openSocket();

    return () => {
      consumers -= 1;
      if (consumers <= 0) {
        consumers = 0;
        if (reconnectTimer !== null) {
          clearTimeout(reconnectTimer);
          reconnectTimer = null;
        }
        socket?.close();
        socket = null;
      }
    };
  }, []);

  const sendChat = useCallback((message: string) => {
    if (socket?.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ type: 'chat', message }));
    }
  }, []);

  const apiFetch = useCallback(async (path: string, options?: RequestInit) => {
    const resp = await fetch(`${orchestratorHttp()}${path}`, options);
    return resp.json();
  }, []);

  return { sendChat, apiFetch, ws: wsRef };
}
