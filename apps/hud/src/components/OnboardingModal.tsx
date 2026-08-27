import { useState } from 'react';
import { motion } from 'framer-motion';
import { orchestratorHttp } from '../lib/api';

interface OnboardingModalProps {
  greeting: string;
  onComplete: (name: string) => void;
}

export function OnboardingModal({ greeting, onComplete }: OnboardingModalProps) {
  const [name, setName] = useState('');
  const [isListening, setIsListening] = useState(false);
  const [voiceError, setVoiceError] = useState<string | null>(null);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (name.trim()) onComplete(name.trim());
  };

  const captureName = async () => {
    setIsListening(true);
    setVoiceError(null);
    try {
      const response = await fetch(`${orchestratorHttp()}/api/onboarding/listen`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ timeout: 12 }),
      });
      const result = await response.json();
      if (result.name) {
        // Keep confirmation explicit: speech recognition may be wrong, and the
        // user's identity should not be persisted invisibly.
        setName(result.name);
      } else {
        setVoiceError(result.reason || 'I did not catch your name. Please try again.');
      }
    } catch {
      setVoiceError('Voice setup is unavailable. You can still type your name.');
    } finally {
      setIsListening(false);
    }
  };

  return (
    <motion.div
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      className="fixed inset-0 z-40 flex items-center justify-center bg-black/80 backdrop-blur-sm"
      data-testid="onboarding-modal"
    >
      <motion.div
        initial={{ scale: 0.9, y: 20 }}
        animate={{ scale: 1, y: 0 }}
        className="hud-block rounded-sm p-8 max-w-md w-full mx-4 shadow-glow-lg"
      >
        <h2 className="font-orbitron text-lg tracking-[0.25em] glow-text text-jarvis-cyan mb-2">
          JARVIS
        </h2>
        <p className="font-body text-jarvis-bright/80 mb-6 leading-relaxed">{greeting}</p>

        <form onSubmit={handleSubmit} className="space-y-4">
          <button
            type="button"
            onClick={() => void captureName()}
            disabled={isListening}
            className="w-full py-3 font-orbitron text-xs tracking-[0.2em]
                       bg-jarvis-gold/10 border border-jarvis-gold/50 rounded-sm text-jarvis-gold
                       hover:bg-jarvis-gold/20 transition-all disabled:opacity-50"
            data-testid="onboarding-voice-button"
          >
            {isListening ? 'LISTENING — SAY YOUR NAME' : 'SPEAK MY NAME'}
          </button>
          <p className="font-mono text-[10px] leading-relaxed text-jarvis-cyan/55">
            Voice recognition runs on this Mac. The first attempt may open macOS microphone and
            speech-recognition permission prompts.
          </p>
          {voiceError && (
            <p className="font-mono text-xs text-red-300/80" role="alert">
              {voiceError}
            </p>
          )}
          <input
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Enter your name…"
            className="w-full bg-black/70 border border-jarvis-cyan/30 rounded-sm px-4 py-3
                       font-body text-jarvis-bright placeholder-jarvis-cyan/30
                       focus:outline-none focus:border-jarvis-cyan focus:shadow-glow"
            data-testid="onboarding-name-input"
            autoFocus={!isListening}
          />
          <button
            type="submit"
            disabled={!name.trim()}
            className="w-full py-3 font-orbitron text-sm tracking-[0.25em]
                       bg-jarvis-cyan/10 border border-jarvis-cyan/50 rounded-sm text-jarvis-bright
                       hover:bg-jarvis-cyan/20 hover:shadow-glow transition-all
                       disabled:opacity-30 disabled:cursor-not-allowed"
            data-testid="onboarding-submit"
          >
            CONFIRM
          </button>
        </form>
      </motion.div>
    </motion.div>
  );
}
