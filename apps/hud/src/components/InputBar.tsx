import { useEffect } from 'react';
import { useJarvisStore } from '../store/jarvisStore';
import { useWebSocket } from '../hooks/useWebSocket';
import { useVoice } from '../hooks/useVoice';
import { ICONS, IconButton, SvgIcon } from './HudIcons';

export function InputBar() {
  const {
    inputText,
    setInputText,
    addMessage,
    voiceState,
    partialTranscript,
    expectingInput,
    setExpectingInput,
  } = useJarvisStore();
  const { sendChat, apiFetch } = useWebSocket();
  const { startListening, stopListening, voiceError } = useVoice();

  const isListening = voiceState === 'listening';
  const isProcessing = voiceState === 'processing';

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const text = inputText.trim();
    if (!text) return;

    addMessage('user', text);
    setInputText('');

    try {
      const result = await apiFetch('/api/converse', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: text }),
      });
      if (result.response) addMessage('assistant', result.response);
      setExpectingInput(Boolean(result.expects_input));
    } catch {
      setExpectingInput(false);
      sendChat(text);
    }
  };

  useEffect(() => {
    if (!expectingInput || voiceState !== 'idle') return;
    setExpectingInput(false);
    void startListening();
  }, [expectingInput, voiceState, startListening, setExpectingInput]);

  const handleVoiceButton = async () => {
    if (isListening) {
      setExpectingInput(false);
      stopListening();
      return;
    }
    setExpectingInput(false);
    if (voiceState === 'speaking') {
      await apiFetch('/api/speak/stop', { method: 'POST' }).catch(() => undefined);
    }
    void startListening();
  };

  const placeholder = isListening
    ? partialTranscript || 'Listening…'
    : voiceState === 'processing'
      ? 'Thinking…'
      : voiceState === 'speaking'
        ? 'Speaking…'
        : 'Address JARVIS…';

  return (
    <div className="w-full" data-testid="input-bar">
      <form onSubmit={handleSubmit} className="flex items-center gap-2">
        <IconButton
          title={isListening ? 'Stop listening' : voiceState === 'speaking' ? 'Interrupt' : 'Listen'}
          testId="voice-button"
          onClick={() => void handleVoiceButton()}
          tipSide="top"
          className={isListening ? 'text-jarvis-bright' : isProcessing ? 'opacity-40 pointer-events-none' : ''}
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden>
            <path d="M12 14c1.66 0 3-1.34 3-3V5c0-1.66-1.34-3-3-3S9 3.34 9 5v6c0 1.66 1.34 3 3 3z" />
            <path d="M17 11c0 2.76-2.24 5-5 5s-5-2.24-5-5H5c0 3.53 2.61 6.43 6 6.92V21h2v-3.08c3.39-.49 6-3.39 6-6.92h-2z" />
          </svg>
          {isListening && (
            <span className="absolute right-0.5 bottom-0.5 h-1.5 w-1.5 rounded-full bg-green-400 shadow-[0_0_6px_#4ade80]" />
          )}
        </IconButton>

        <input
          type="text"
          value={inputText}
          onChange={(e) => setInputText(e.target.value)}
          placeholder={placeholder}
          className="flex-1 bg-transparent border-none outline-none font-body text-jarvis-bright
                     placeholder-jarvis-cyan/30 text-sm"
          data-testid="chat-input"
        />

        <IconButton title="Send" testId="send-button" buttonType="submit" tipSide="top" className={isProcessing ? 'opacity-40 pointer-events-none' : ''}>
          <SvgIcon d={ICONS.send} />
        </IconButton>
      </form>

      {voiceError && (
        <p className="mt-2 font-mono text-[10px] text-red-400/80" data-testid="voice-error">
          {voiceError}
        </p>
      )}
    </div>
  );
}
