import { useEffect, useRef, useCallback } from 'react';
import { useJarvisStore } from '../store/jarvisStore';
import { orchestratorHttp } from '../lib/api';

export function useVoice() {
  type SpeakOptions = {
    neuralOnly?: boolean;
  };

  const streamRef = useRef<MediaStream | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const meterFrameRef = useRef<number>(0);

  const setVoiceState = useJarvisStore((s) => s.setVoiceState);
  const setVoiceError = useJarvisStore((s) => s.setVoiceError);
  const setMicLevel = useJarvisStore((s) => s.setMicLevel);
  const setPartialTranscript = useJarvisStore((s) => s.setPartialTranscript);
  const setExpectingInput = useJarvisStore((s) => s.setExpectingInput);
  const setSubtitle = useJarvisStore((s) => s.setSubtitle);
  const addMessage = useJarvisStore((s) => s.addMessage);
  const voiceState = useJarvisStore((s) => s.voiceState);
  const voiceError = useJarvisStore((s) => s.voiceError);

  const speakInBrowser = useCallback(
    (text: string) => {
      if (!window.speechSynthesis) return;
      setVoiceState('speaking');
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = 'en-GB';
      utterance.rate = 0.95;

      const voices = window.speechSynthesis.getVoices();
      const british = voices.find((v) => v.lang.startsWith('en-GB') || v.name.includes('Daniel'));
      if (british) utterance.voice = british;

      utterance.onend = () => setVoiceState('idle');
      utterance.onerror = () => setVoiceState('idle');
      window.speechSynthesis.speak(utterance);
    },
    [setVoiceState],
  );

  /**
   * Prefers the orchestrator's native macOS voice — Chromium mutes speech that
   * isn't tied to a user gesture, which would swallow the launch greeting.
   */
  const speak = useCallback(
    async (text: string, options?: SpeakOptions) => {
      if (!text.trim()) return;
      const line = text.trim();
      setSubtitle(line);
      setVoiceState('speaking');
      const neuralOnly = Boolean(options?.neuralOnly);
      const attempts = neuralOnly ? 12 : 1;
      for (let attempt = 0; attempt < attempts; attempt++) {
        try {
          const resp = await fetch(`${orchestratorHttp()}/api/speak`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ text, neural_only: neuralOnly }),
          });
          const result = await resp.json();
          console.log(
            `[voice] speak attempt=${attempt + 1} spoken=${Boolean(result.spoken)} queued=${Boolean(result.queued)} reason=${result.reason || ''} engine=${result.engine || ''}`,
          );
          if (result.queued) return;
          if (result.spoken) {
            setVoiceState('idle');
            return;
          }
        } catch {
          // handled below
        }
        if (!neuralOnly) break;
        await new Promise((resolve) => setTimeout(resolve, 1500));
      }
      if (neuralOnly) {
        setVoiceState('idle');
        return;
      }
      speakInBrowser(text);
    },
    [speakInBrowser, setSubtitle, setVoiceState],
  );

  const processTranscript = useCallback(
    async (transcript: string) => {
      const text = transcript.trim();
      if (!text) return;

      addMessage('user', text);
      setPartialTranscript('');
      setVoiceState('processing');
      try {
        // Reply text is pushed over the shared WebSocket as chat_response so the
        // HUD does not also paint it from this HTTP body (which would duplicate).
        const resp = await fetch(`${orchestratorHttp()}/api/converse`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ message: text }),
        });
        const result = await resp.json();
        if (result.response) {
          // Wake path paints via WS; PTT may use this if the socket missed it.
          addMessage('assistant', result.response);
          setExpectingInput(Boolean(result.expects_input));
        } else {
          setExpectingInput(false);
          setVoiceState('idle');
        }
      } catch (err) {
        console.error(`[voice] failed to process transcript: ${String(err)}`);
        setVoiceError('could not process spoken command');
        setExpectingInput(false);
        setVoiceState('idle');
      }
    },
    [addMessage, setVoiceError, setVoiceState, setPartialTranscript, setExpectingInput],
  );

  const teardownMic = useCallback(() => {
    cancelAnimationFrame(meterFrameRef.current);
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    void audioCtxRef.current?.close().catch(() => undefined);
    audioCtxRef.current = null;
    setMicLevel(0);
  }, [setMicLevel]);

  /** Ends the utterance early; the recognizer returns what it has so far. */
  const stopListening = useCallback(() => {
    void fetch(`${orchestratorHttp()}/api/listen/stop`, { method: 'POST' }).catch(
      () => undefined,
    );
    teardownMic();
  }, [teardownMic]);

  /**
   * Drives a level meter from Chromium's capture purely for the waveform, and
   * delegates recognition to the orchestrator's on-device service.
   *
   * Web Speech is deliberately not attempted: Electron carries no Google Speech
   * credentials, so it always fails with a `network` error. Trying it first cost
   * half a second and, worse, held the microphone open — the native recognizer
   * then opened the device late and missed the start of the sentence.
   */
  const startListening = useCallback(async () => {
    setVoiceError(null);
    setPartialTranscript('');

    // Do not open Chromium capture here. Native JarvisListen already owns the
    // microphone; a second getUserMedia session was holding the device after
    // push-to-talk and leaving always-on wake deaf.
    setVoiceState('listening');

    try {
      const resp = await fetch(`${orchestratorHttp()}/api/listen`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ timeout: 20 }),
      });
      const result = await resp.json();
      teardownMic();

      if (result.transcript) {
        console.log(`[voice] transcript: ${result.transcript}`);
        void processTranscript(result.transcript);
        return;
      }

      const reason = result.reason || 'no speech detected';
      console.warn(`[voice] nothing recognized — ${reason}`);
      setVoiceError(reason);
      setVoiceState('idle');
    } catch (err) {
      console.error(`[voice] recognition request failed: ${String(err)}`);
      setVoiceError('speech recognition unavailable');
      teardownMic();
      setVoiceState('idle');
    }
  },     [
    setVoiceState,
    setVoiceError,
    setPartialTranscript,
    teardownMic,
    processTranscript,
  ]);

  useEffect(() => {
    window.speechSynthesis?.getVoices();
    return () => teardownMic();
  }, [teardownMic]);

  return { speak, startListening, stopListening, voiceState, voiceError };
}
