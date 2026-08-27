import { useEffect, useRef, useState } from 'react';
import { motion } from 'framer-motion';
import { orchestratorHttp } from '../lib/api';
import { useJarvisStore } from '../store/jarvisStore';

interface Provider {
  id: string;
  name: string;
  status: 'needs_configuration' | 'ready' | 'connected';
}

interface SettingsPanelProps {
  onClose: () => void;
  focusSection?: string | null;
}

export function SettingsPanel({ onClose, focusSection }: SettingsPanelProps) {
  const setSettingsFocus = useJarvisStore((s) => s.setSettingsFocus);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [clientId, setClientId] = useState('');
  const [githubToken, setGithubToken] = useState('');
  const [wakeEnabled, setWakeEnabled] = useState(false);
  const [wakeWord, setWakeWord] = useState('hey jarvis');
  const [workshopPath, setWorkshopPath] = useState('');
  const [jarvisRepo, setJarvisRepo] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const API = orchestratorHttp();
  const googleRef = useRef<HTMLElement | null>(null);
  const githubRef = useRef<HTMLElement | null>(null);
  const spotifyRef = useRef<HTMLElement | null>(null);
  const linkedinRef = useRef<HTMLElement | null>(null);
  const selfDevRef = useRef<HTMLElement | null>(null);

  const refresh = async () => {
    const [providerResponse, wakeResponse, configResponse] = await Promise.all([
      fetch(`${API}/api/integrations/providers`),
      fetch(`${API}/api/wake/status`),
      fetch(`${API}/api/config`),
    ]);
    const providerData = await providerResponse.json();
    const wakeData = await wakeResponse.json();
    const configData = await configResponse.json();
    setProviders(providerData.providers || []);
    setWakeEnabled(Boolean(wakeData.enabled));
    setWakeWord(wakeData.wake_word || 'hey jarvis');
    setWorkshopPath(configData.workshop_path || '');
    setJarvisRepo(configData.jarvis_repo || '');
  };

  useEffect(() => {
    void refresh().catch(() => setMessage('Settings service is unavailable.'));
  }, []);

  useEffect(() => {
    const target =
      focusSection === 'google' || focusSection === 'gmail' || focusSection === 'calendar'
        ? googleRef.current
        : focusSection === 'github'
          ? githubRef.current
          : focusSection === 'spotify'
            ? spotifyRef.current
            : focusSection === 'linkedin'
              ? linkedinRef.current
              : focusSection === 'selfdev' || focusSection === 'self_dev'
                ? selfDevRef.current
                : null;
    target?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, [focusSection]);

  const close = () => {
    setSettingsFocus(null);
    onClose();
  };

  const saveClientId = async () => {
    const response = await fetch(`${API}/api/integrations/google/config`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ client_id: clientId.trim() }),
    });
    const result = await response.json();
    if (!response.ok) {
      setMessage(result.detail || 'Could not save the Google client ID.');
      return;
    }
    setMessage('Google OAuth client configured.');
    await refresh();
  };

  const connectGoogle = async () => {
    const response = await fetch(`${API}/api/integrations/start`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ provider: 'google', open_browser: true }),
    });
    const result = await response.json();
    setMessage(
      result.status === 'authorization_required'
        ? 'Complete authorization in your browser, then return to JARVIS.'
        : result.message,
    );
  };

  const disconnectGoogle = async () => {
    await fetch(`${API}/api/integrations/google`, { method: 'DELETE' });
    setMessage('Google disconnected and its tokens removed from Keychain.');
    await refresh();
  };

  const saveGithubToken = async () => {
    const response = await fetch(`${API}/api/integrations/github/token`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token: githubToken.trim() }),
    });
    const result = await response.json();
    if (!response.ok) {
      setMessage(result.detail || 'Could not save the GitHub token.');
      return;
    }
    setGithubToken('');
    setMessage('GitHub token stored in Keychain.');
    await refresh();
  };

  const disconnectGithub = async () => {
    await fetch(`${API}/api/integrations/github`, { method: 'DELETE' });
    setMessage('GitHub token removed from Keychain. gh auth login still counts as connected.');
    await refresh();
  };

  const openSpotify = async () => {
    await fetch(`${API}/api/integrations/spotify/open`, { method: 'POST' });
    setMessage('Opened Spotify. Install it from spotify.com if the app is missing.');
    await refresh();
  };

  const saveWake = async (enabled: boolean) => {
    setWakeEnabled(enabled);
    const response = await fetch(`${API}/api/wake/config`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled, wake_word: wakeWord }),
    });
    if (!response.ok) setMessage('Could not update wake-word settings.');
  };

  const saveWorkshop = async () => {
    const response = await fetch(`${API}/api/config`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ workshop_path: workshopPath.trim() }),
    });
    if (!response.ok) {
      setMessage('Could not update the workshop folder.');
      return;
    }
    const config = await response.json();
    setWorkshopPath(config.workshop_path || workshopPath.trim());
    setMessage('Workshop folder updated.');
  };

  const saveJarvisRepo = async () => {
    const response = await fetch(`${API}/api/config`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ jarvis_repo: jarvisRepo.trim() }),
    });
    if (!response.ok) {
      setMessage('Could not update the self-development repo path.');
      return;
    }
    const config = await response.json();
    setJarvisRepo(config.jarvis_repo || jarvisRepo.trim());
    setMessage('Self-development repo path updated.');
  };

  const googleStatus = providers.find((provider) => provider.id === 'gmail')?.status;
  const calendarStatus = providers.find((provider) => provider.id === 'calendar')?.status;
  const githubStatus = providers.find((provider) => provider.id === 'github')?.status;
  const spotifyStatus = providers.find((provider) => provider.id === 'spotify')?.status;
  const linkedinStatus = providers.find((provider) => provider.id === 'linkedin')?.status;

  return (
    <motion.div
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/85 backdrop-blur-md"
      data-testid="settings-panel"
    >
      <motion.div
        initial={{ scale: 0.96, y: 12 }}
        animate={{ scale: 1, y: 0 }}
        className="hud-block w-full max-w-2xl mx-4 p-6 max-h-[85vh] overflow-y-auto"
      >
        <div className="flex items-start justify-between mb-6">
          <div>
            <h2 className="font-orbitron text-jarvis-cyan tracking-[0.25em]">SYSTEM CONFIG</h2>
            <p className="font-mono text-[10px] text-jarvis-cyan/45 mt-1">
              LOCAL VOICE AND SECURE INTEGRATIONS
            </p>
          </div>
          <button
            onClick={close}
            className="font-mono text-jarvis-cyan/60 hover:text-jarvis-bright"
            aria-label="Close settings"
          >
            CLOSE
          </button>
        </div>

        <section className="border border-jarvis-cyan/20 p-4 mb-4">
          <h3 className="font-orbitron text-xs tracking-[0.2em] text-jarvis-bright mb-4">
            ALWAYS-ON VOICE
          </h3>
          <label className="flex items-center justify-between gap-4 font-body text-sm text-jarvis-bright/80">
            Listen locally for “{wakeWord}”
            <input
              type="checkbox"
              checked={wakeEnabled}
              onChange={(event) => void saveWake(event.target.checked)}
              data-testid="wake-toggle"
            />
          </label>
          <input
            value={wakeWord}
            onChange={(event) => setWakeWord(event.target.value)}
            onBlur={() => void saveWake(wakeEnabled)}
            className="mt-3 w-full bg-black/70 border border-jarvis-cyan/25 px-3 py-2
                       font-mono text-sm text-jarvis-bright focus:outline-none focus:border-jarvis-cyan"
            aria-label="Wake phrase"
          />
        </section>

        <section ref={selfDevRef} className="border border-jarvis-cyan/20 p-4 mb-4">
          <h3 className="font-orbitron text-xs tracking-[0.2em] text-jarvis-bright mb-4">
            WORKSHOP + SELF-DEV
          </h3>
          <p className="font-body text-sm text-jarvis-bright/70 mb-3">
            Workshop builds new apps. Self-development needs the JARVIS git checkout for Cursor Agent.
          </p>
          <input
            value={workshopPath}
            onChange={(event) => setWorkshopPath(event.target.value)}
            placeholder="~/Jarvis/Workshop"
            className="w-full bg-black/70 border border-jarvis-cyan/25 px-3 py-2 mb-3
                       font-mono text-xs text-jarvis-bright focus:outline-none focus:border-jarvis-cyan"
            data-testid="workshop-path"
            aria-label="Workshop folder"
          />
          <button
            onClick={() => void saveWorkshop()}
            disabled={!workshopPath.trim()}
            className="mb-4 px-4 py-2 border border-jarvis-cyan/40 font-orbitron text-[10px]
                       tracking-[0.15em] text-jarvis-bright disabled:opacity-30"
          >
            SAVE WORKSHOP FOLDER
          </button>
          <input
            value={jarvisRepo}
            onChange={(event) => setJarvisRepo(event.target.value)}
            placeholder="~/Desktop/work/github_personal_projects/JARVIS"
            className="w-full bg-black/70 border border-jarvis-cyan/25 px-3 py-2
                       font-mono text-xs text-jarvis-bright focus:outline-none focus:border-jarvis-cyan"
            data-testid="jarvis-repo"
            aria-label="JARVIS repo path"
          />
          <button
            onClick={() => void saveJarvisRepo()}
            disabled={!jarvisRepo.trim()}
            className="mt-3 px-4 py-2 border border-jarvis-cyan/40 font-orbitron text-[10px]
                       tracking-[0.15em] text-jarvis-bright disabled:opacity-30"
          >
            SAVE REPO PATH
          </button>
        </section>

        <section ref={googleRef} className="border border-jarvis-cyan/20 p-4 mb-4">
          <div className="flex justify-between gap-4 mb-4">
            <div>
              <h3 className="font-orbitron text-xs tracking-[0.2em] text-jarvis-bright">
                GOOGLE
              </h3>
              <p className="font-mono text-[10px] text-jarvis-cyan/45 mt-1">
                GMAIL + CALENDAR · READ ONLY
              </p>
            </div>
            <span className="font-mono text-[10px] uppercase text-jarvis-gold">
              {googleStatus?.replace('_', ' ') || 'checking'}
            </span>
          </div>
          <p className="font-mono text-[10px] text-jarvis-cyan/45 mb-3">
            Calendar status: {calendarStatus?.replace('_', ' ') || 'checking'}
          </p>

          {googleStatus === 'needs_configuration' && (
            <div className="space-y-3">
              <input
                value={clientId}
                onChange={(event) => setClientId(event.target.value)}
                placeholder="…apps.googleusercontent.com"
                className="w-full bg-black/70 border border-jarvis-cyan/25 px-3 py-2
                           font-mono text-xs text-jarvis-bright focus:outline-none focus:border-jarvis-cyan"
                data-testid="google-client-id"
              />
              <button
                onClick={() => void saveClientId()}
                disabled={!clientId.trim()}
                className="px-4 py-2 border border-jarvis-cyan/40 font-orbitron text-[10px]
                           tracking-[0.15em] text-jarvis-bright disabled:opacity-30"
              >
                SAVE CLIENT ID
              </button>
            </div>
          )}

          {googleStatus === 'ready' && (
            <button
              onClick={() => void connectGoogle()}
              className="px-4 py-2 border border-jarvis-gold/50 bg-jarvis-gold/10
                         font-orbitron text-[10px] tracking-[0.15em] text-jarvis-gold"
              data-testid="connect-google"
            >
              CONNECT IN SECURE BROWSER
            </button>
          )}

          {googleStatus === 'connected' && (
            <button
              onClick={() => void disconnectGoogle()}
              className="px-4 py-2 border border-red-300/30 font-orbitron text-[10px]
                         tracking-[0.15em] text-red-200/70"
            >
              DISCONNECT AND REMOVE TOKENS
            </button>
          )}
        </section>

        <section ref={githubRef} className="border border-jarvis-cyan/20 p-4 mb-4">
          <div className="flex justify-between gap-4 mb-4">
            <div>
              <h3 className="font-orbitron text-xs tracking-[0.2em] text-jarvis-bright">GITHUB</h3>
              <p className="font-mono text-[10px] text-jarvis-cyan/45 mt-1">
                PULL REQUESTS · REPOS · ISSUES
              </p>
            </div>
            <span className="font-mono text-[10px] uppercase text-jarvis-gold">
              {githubStatus?.replace('_', ' ') || 'checking'}
            </span>
          </div>
          {githubStatus !== 'connected' && (
            <div className="space-y-3">
              <input
                type="password"
                value={githubToken}
                onChange={(event) => setGithubToken(event.target.value)}
                placeholder="ghp_…"
                className="w-full bg-black/70 border border-jarvis-cyan/25 px-3 py-2
                           font-mono text-xs text-jarvis-bright focus:outline-none focus:border-jarvis-cyan"
                data-testid="github-token"
              />
              <button
                onClick={() => void saveGithubToken()}
                disabled={!githubToken.trim()}
                className="px-4 py-2 border border-jarvis-cyan/40 font-orbitron text-[10px]
                           tracking-[0.15em] text-jarvis-bright disabled:opacity-30"
              >
                SAVE TOKEN
              </button>
            </div>
          )}
          {githubStatus === 'connected' && (
            <button
              onClick={() => void disconnectGithub()}
              className="px-4 py-2 border border-red-300/30 font-orbitron text-[10px]
                         tracking-[0.15em] text-red-200/70"
            >
              REMOVE SAVED TOKEN
            </button>
          )}
        </section>

        <section ref={spotifyRef} className="border border-jarvis-cyan/20 p-4 mb-4">
          <div className="flex justify-between gap-4">
            <div>
              <h3 className="font-orbitron text-xs tracking-[0.2em] text-jarvis-bright">SPOTIFY</h3>
              <p className="font-mono text-[10px] text-jarvis-cyan/45 mt-1">LOCAL APP PLAYBACK</p>
            </div>
            <span className="font-mono text-[10px] uppercase text-jarvis-gold">
              {spotifyStatus?.replace('_', ' ') || 'checking'}
            </span>
          </div>
          {spotifyStatus !== 'connected' && (
            <button
              onClick={() => void openSpotify()}
              className="mt-3 px-4 py-2 border border-jarvis-cyan/40 font-orbitron text-[10px]
                         tracking-[0.15em] text-jarvis-bright"
            >
              OPEN SPOTIFY APP
            </button>
          )}
        </section>

        <section ref={linkedinRef} className="border border-jarvis-cyan/20 p-4">
          <div className="flex justify-between gap-4">
            <div>
              <h3 className="font-orbitron text-xs tracking-[0.2em] text-jarvis-bright">LINKEDIN</h3>
              <p className="font-mono text-[10px] text-jarvis-cyan/45 mt-1">SIGNED-IN BROWSER</p>
            </div>
            <span className="font-mono text-[10px] uppercase text-jarvis-gold">
              {linkedinStatus?.replace('_', ' ') || 'checking'}
            </span>
          </div>
          <p className="font-body text-sm text-jarvis-bright/70 mt-3">
            Sign in to LinkedIn in your browser first. JARVIS can then open profiles and read public pages.
          </p>
        </section>

        {message && <p className="font-mono text-xs text-jarvis-gold mt-4">{message}</p>}
      </motion.div>
    </motion.div>
  );
}
