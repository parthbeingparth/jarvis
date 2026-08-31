import { create } from 'zustand';

export type VoiceState = 'idle' | 'listening' | 'processing' | 'speaking' | 'wake_detected';
export type AppPhase = 'boot' | 'onboarding' | 'ready';

export interface Message {
  id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  timestamp: number;
}

/** Per-frame loudness of the line currently being spoken, with the moment
 * playback began, so visuals can follow the words rather than merely pulse. */
export interface SpeechEnvelope {
  frames: number[];
  hopMs: number;
  startedAt: number;
}

export interface PermissionItem {
  id: string;
  name: string;
  granted: boolean;
  required: boolean;
  detail: string;
  settings?: string;
}

export interface BootLogEntry {
  t: number;
  subsystem: string;
  line: string;
}

function mergeBootLog(local: BootLogEntry[], incoming: BootLogEntry[]): BootLogEntry[] {
  const map = new Map<string, BootLogEntry>();
  for (const entry of [...local, ...incoming]) {
    map.set(`${entry.t}|${entry.line}`, entry);
  }
  return [...map.values()].sort((a, b) => a.t - b.t).slice(-80);
}

export interface BootModule {
  id: string;
  name: string;
  slot: string;
  status: 'online' | 'warming' | 'offline' | 'needs_auth';
  detail: string;
  group: string;
  critical?: boolean;
}

export interface CapabilityInfo {
  id: string;
  name: string;
  description: string;
  status: 'live' | 'needs_auth' | 'stub';
  tools: string[];
}

export interface AgentTask {
  id: string;
  agent_id: string;
  status: string;
  error?: string | null;
}

export interface SelfDevTask {
  id?: string;
  goal?: string;
  status?: string;
  phase?: string;
  updated_at?: string;
  tests_passed?: boolean | null;
  restarted?: boolean;
  error?: string | null;
  kind?: string;
  workspace?: string;
  log_tail?: string[];
}

export interface HealthData {
  ollama_available: boolean;
  model_loaded: string;
  cpu_percent: number;
  memory_percent: number;
  memory_used_gb: number;
  memory_total_gb: number;
  voice_connected: boolean;
  orchestrator_status: string;
  net_ok?: boolean;
  net_usable?: boolean;
  net_mbps?: number;
  net_status?: string;
}

export interface PreflightIssue {
  id: string;
  severity: 'critical' | 'high' | 'medium' | 'low' | string;
  title: string;
  detail: string;
  fix?: string;
}

export interface OurAlert {
  id: string;
  source?: string;
  severity: string;
  kind?: string;
  title: string;
  detail: string;
  fix?: string;
  at?: number;
}

export interface DiagCheck {
  id: string;
  cap?: string;
  name?: string;
  status: string;
  detail?: string;
  ms?: number;
}

export interface DiagRun {
  active: boolean;
  total: number;
  done: number;
  eta_s: number;
  current?: string;
  summary?: string;
  checks: DiagCheck[];
}

interface JarvisStore {
  phase: AppPhase;
  bootStep: number;
  bootMessages: string[];
  bootModules: BootModule[];
  bootNominal: boolean;
  bootLog: BootLogEntry[];
  bootNeuralReady: boolean;
  permissions: PermissionItem[];
  permissionsReady: boolean;
  messages: Message[];
  voiceState: VoiceState;
  health: HealthData | null;
  userName: string | null;
  onboardingComplete: boolean;
  isConnected: boolean;
  inputText: string;
  voiceError: string | null;
  micLevel: number;
  /** Live recognition text, shown while the user is still speaking. */
  partialTranscript: string;
  speechEnvelope: SpeechEnvelope | null;
  muted: boolean;
  latestReply: string;
  /** Full caption of the line currently being spoken; cleared when speech ends. */
  subtitle: string;
  capabilities: CapabilityInfo[];
  agentTasks: AgentTask[];
  selfDevTask: SelfDevTask | null;
  expectingInput: boolean;
  preflightReady: boolean;
  preflightSummary: string;
  preflightIssues: PreflightIssue[];
  ourAlerts: OurAlert[];
  diagRun: DiagRun | null;
  settingsFocus: string | null;

  setPhase: (phase: AppPhase) => void;
  setBootStep: (step: number) => void;
  setBootMessages: (messages: string[]) => void;
  setBootSnapshot: (snapshot: {
    messages?: string[];
    modules?: BootModule[];
    nominal?: boolean;
    log?: BootLogEntry[];
    neuralReady?: boolean;
  }) => void;
  appendBootLog: (entry: BootLogEntry) => void;
  setPermissions: (items: PermissionItem[], ready: boolean) => void;
  addMessage: (role: Message['role'], content: string) => void;
  setVoiceState: (state: VoiceState) => void;
  setHealth: (health: HealthData) => void;
  setUserName: (name: string) => void;
  setOnboardingComplete: (complete: boolean) => void;
  setConnected: (connected: boolean) => void;
  setInputText: (text: string) => void;
  setVoiceError: (error: string | null) => void;
  setMicLevel: (level: number) => void;
  setPartialTranscript: (text: string) => void;
  setSpeechEnvelope: (frames: number[], hopMs: number) => void;
  setMuted: (muted: boolean) => void;
  setLatestReply: (text: string) => void;
  setSubtitle: (text: string) => void;
  setCapabilities: (capabilities: CapabilityInfo[]) => void;
  setAgentTasks: (tasks: AgentTask[]) => void;
  setSelfDevTask: (task: SelfDevTask | null) => void;
  setExpectingInput: (value: boolean) => void;
  setPreflight: (ready: boolean, issues: PreflightIssue[], summary: string) => void;
  setOurAlerts: (alerts: OurAlert[]) => void;
  setDiagRun: (run: DiagRun | null) => void;
  setSettingsFocus: (section: string | null) => void;
}

export const useJarvisStore = create<JarvisStore>((set) => ({
  phase: 'boot',
  bootStep: 0,
  bootMessages: [],
  bootModules: [],
  bootNominal: true,
  bootLog: [],
  bootNeuralReady: false,
  permissions: [],
  permissionsReady: false,
  messages: [],
  voiceState: 'idle',
  health: null,
  userName: null,
  onboardingComplete: false,
  isConnected: false,
  inputText: '',
  voiceError: null,
  micLevel: 0,
  partialTranscript: '',
  speechEnvelope: null,
  muted: false,
  latestReply: '',
  subtitle: '',
  capabilities: [],
  agentTasks: [],
  selfDevTask: null,
  expectingInput: false,
  preflightReady: true,
  preflightSummary: '',
  preflightIssues: [],
  ourAlerts: [],
  diagRun: null,
  settingsFocus: null,

  setPhase: (phase) => set({ phase }),
  setBootStep: (bootStep) => set({ bootStep }),
  setBootMessages: (bootMessages) => set({ bootMessages }),
  setBootSnapshot: (snapshot) =>
    set((s) => ({
      bootMessages: snapshot.messages ?? s.bootMessages,
      bootModules: snapshot.modules ?? s.bootModules,
      bootNominal: snapshot.nominal !== undefined ? snapshot.nominal !== false : s.bootNominal,
      bootLog: snapshot.log ? mergeBootLog(s.bootLog, snapshot.log) : s.bootLog,
      bootNeuralReady: snapshot.neuralReady ?? s.bootNeuralReady,
    })),
  appendBootLog: (entry) =>
    set((s) => {
      const last = s.bootLog[s.bootLog.length - 1];
      if (last && last.line === entry.line && Math.abs(last.t - entry.t) < 0.05) {
        return s;
      }
      return { bootLog: [...s.bootLog, entry].slice(-80) };
    }),
  setPermissions: (permissions, permissionsReady) => set({ permissions, permissionsReady }),
  addMessage: (role, content) =>
    set((s) => {
      const trimmed = content.trim();
      if (!trimmed) return s;
      const last = s.messages[s.messages.length - 1];
      // Collapse identical back-to-back lines (double WS / StrictMode / local+broadcast).
      if (
        last &&
        last.role === role &&
        last.content === trimmed &&
        Date.now() - last.timestamp < 2500
      ) {
        return s;
      }
      return {
        messages: [
          ...s.messages,
          { id: `${Date.now()}-${s.messages.length}`, role, content: trimmed, timestamp: Date.now() },
        ],
        latestReply: role === 'assistant' ? trimmed : s.latestReply,
      };
    }),
  setVoiceState: (voiceState) =>
    set((s) => ({
      voiceState,
      subtitle:
        voiceState === 'idle' || voiceState === 'listening' ? '' : s.subtitle,
    })),
  setHealth: (health) => set({ health }),
  setUserName: (userName) => set({ userName }),
  setOnboardingComplete: (onboardingComplete) => set({ onboardingComplete }),
  setConnected: (isConnected) => set({ isConnected }),
  setInputText: (inputText) => set({ inputText }),
  setVoiceError: (voiceError) => set({ voiceError }),
  setMicLevel: (micLevel) => set({ micLevel }),
  setPartialTranscript: (partialTranscript) => set({ partialTranscript }),
  setSpeechEnvelope: (frames, hopMs) =>
    set({ speechEnvelope: { frames, hopMs, startedAt: Date.now() } }),
  setMuted: (muted) => set({ muted }),
  setLatestReply: (latestReply) => set({ latestReply }),
  setSubtitle: (subtitle) => set({ subtitle }),
  setCapabilities: (capabilities) => set({ capabilities }),
  setAgentTasks: (agentTasks) => set({ agentTasks }),
  setSelfDevTask: (selfDevTask) => set({ selfDevTask }),
  setExpectingInput: (expectingInput) => set({ expectingInput }),
  setPreflight: (preflightReady, preflightIssues, preflightSummary) =>
    set({ preflightReady, preflightIssues, preflightSummary }),
  setOurAlerts: (ourAlerts) => set({ ourAlerts }),
  setDiagRun: (diagRun) => set({ diagRun }),
  setSettingsFocus: (settingsFocus) => set({ settingsFocus }),
}));
