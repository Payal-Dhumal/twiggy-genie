import { useCallback, useEffect, useRef, useState } from "react";
import { Mic, MicOff, PhoneOff, Radio, Square } from "lucide-react";
import { speakBrowserChunked } from "../utils/speech";

export type VoiceCallState = "connecting" | "listening" | "thinking" | "speaking" | "error";

interface VoiceCallBarProps {
  conversationId: string | null;
  stopSignal?: number;
  onUserTranscript: (text: string) => void;
  onGenieEvent: (event: string, data: any) => void;
  onVoiceAudioBlob?: (blob: Blob) => void;
  onTurnLockChange: (locked: boolean) => void;
  onStateChange?: (state: VoiceCallState) => void;
  onEnd: () => void;
  onError: (msg: string) => void;
}

const TARGET_SAMPLE_RATE = 16000;
const SPEECH_RMS_THRESHOLD = 0.018;
const SILENCE_MS_TO_END = 1000;
const MIN_SPEECH_MS = 280;

function downsampleToInt16(buffer: Float32Array, inputRate: number, targetRate: number): Int16Array {
  if (inputRate === targetRate) {
    const out = new Int16Array(buffer.length);
    for (let i = 0; i < buffer.length; i++) {
      const s = Math.max(-1, Math.min(1, buffer[i]));
      out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return out;
  }
  const ratio = inputRate / targetRate;
  const newLength = Math.round(buffer.length / ratio);
  const out = new Int16Array(newLength);
  for (let i = 0; i < newLength; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.min(buffer.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    let count = 0;
    for (let j = start; j < end; j++) {
      sum += buffer[j];
      count++;
    }
    const avg = count > 0 ? sum / count : 0;
    const s = Math.max(-1, Math.min(1, avg));
    out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return out;
}

function formatDuration(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export function VoiceCallBar({
  conversationId,
  stopSignal = 0,
  onUserTranscript,
  onGenieEvent,
  onVoiceAudioBlob,
  onTurnLockChange,
  onStateChange,
  onEnd,
  onError,
}: VoiceCallBarProps) {
  const [state, setState] = useState<VoiceCallState>("connecting");
  const [elapsed, setElapsed] = useState(0);
  const [muted, setMuted] = useState(false);

  useEffect(() => {
    onStateChange?.(state);
  }, [onStateChange, state]);

  const wsRef = useRef<WebSocket | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);
  const currentAudioRef = useRef<HTMLAudioElement | null>(null);
  const currentObjectUrlRef = useRef<string | null>(null);
  const cancelBrowserSpeechRef = useRef<(() => void) | null>(null);
  const speechCancelledRef = useRef(false);
  const fallbackFlushTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const micLockedRef = useRef(false);
  const userMutedRef = useRef(false);
  const inSpeechRef = useRef(false);
  const lastVoiceAtRef = useRef(0);
  const speechStartedAtRef = useRef(0);
  const closedRef = useRef(false);
  const pendingEventsRef = useRef<Array<{ event: string; data: any }>>([]);

  const clearFallbackTimer = useCallback(() => {
    if (fallbackFlushTimerRef.current) {
      clearTimeout(fallbackFlushTimerRef.current);
      fallbackFlushTimerRef.current = null;
    }
  }, []);

  const setTurnLock = useCallback(
    (locked: boolean) => {
      micLockedRef.current = locked;
      if (locked) {
        inSpeechRef.current = false;
      }
      onTurnLockChange(locked);
    },
    [onTurnLockChange]
  );

  const flushPendingEvents = useCallback(() => {
    clearFallbackTimer();
    const events = pendingEventsRef.current;
    pendingEventsRef.current = [];
    for (const ev of events) {
      onGenieEvent(ev.event, ev.data);
    }
  }, [clearFallbackTimer, onGenieEvent]);

  const stopPlayback = useCallback(() => {
    clearFallbackTimer();
    speechCancelledRef.current = true;
    if (cancelBrowserSpeechRef.current) {
      cancelBrowserSpeechRef.current();
      cancelBrowserSpeechRef.current = null;
    }
    if (currentAudioRef.current) {
      currentAudioRef.current.onended = null;
      currentAudioRef.current.onerror = null;
      currentAudioRef.current.pause();
      currentAudioRef.current.src = "";
      currentAudioRef.current = null;
    }
    if (currentObjectUrlRef.current) {
      URL.revokeObjectURL(currentObjectUrlRef.current);
      currentObjectUrlRef.current = null;
    }
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
  }, [clearFallbackTimer]);

  const finishPlaybackAndReactivate = useCallback(() => {
    flushPendingEvents();
    stopPlayback();
    setTurnLock(false);
    setState("listening");
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "tts_playback_done" }));
    }
  }, [flushPendingEvents, setTurnLock, stopPlayback]);

  // Allow ChatView to stop active voice narration when the user clicks a chat Sound button
  useEffect(() => {
    if (stopSignal > 0 && (currentAudioRef.current || cancelBrowserSpeechRef.current)) {
      finishPlaybackAndReactivate();
    }
  }, [finishPlaybackAndReactivate, stopSignal]);

  const cleanup = useCallback(() => {
    if (closedRef.current) return;
    closedRef.current = true;
    clearFallbackTimer();
    stopPlayback();
    setTurnLock(false);
    if (processorRef.current) {
      processorRef.current.disconnect();
      processorRef.current = null;
    }
    if (audioCtxRef.current) {
      audioCtxRef.current.close().catch(() => {});
      audioCtxRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    if (wsRef.current) {
      if (wsRef.current.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type: "end" }));
      }
      wsRef.current.close();
      wsRef.current = null;
    }
  }, [clearFallbackTimer, setTurnLock, stopPlayback]);

  const toggleMute = useCallback(() => {
    setMuted((prev) => {
      const next = !prev;
      userMutedRef.current = next;
      if (next) {
        inSpeechRef.current = false;
      }
      return next;
    });
  }, []);

  const handleEnd = useCallback(() => {
    cleanup();
    onEnd();
  }, [cleanup, onEnd]);

  useEffect(() => {
    const timer = setInterval(() => setElapsed((e) => e + 1), 1000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    closedRef.current = false;
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const qs = conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}` : "";
    const ws = new WebSocket(`${protocol}//${window.location.host}/api/voice/ws${qs}`);
    ws.binaryType = "arraybuffer";
    wsRef.current = ws;

    ws.onmessage = async (evt) => {
      if (evt.data instanceof ArrayBuffer) {
        clearFallbackTimer();
        stopPlayback();
        const blob = new Blob([evt.data], { type: "audio/wav" });
        // Share WAV blob with ChatView so replaying the reply uses client cache
        onVoiceAudioBlob?.(blob);
        const url = URL.createObjectURL(blob);
        currentObjectUrlRef.current = url;
        const audio = new Audio(url);
        currentAudioRef.current = audio;

        audio.onended = () => {
          if (currentAudioRef.current !== audio) return;
          finishPlaybackAndReactivate();
        };
        audio.onerror = () => {
          if (currentAudioRef.current !== audio) return;
          onError("Audio playback failed for Genie's reply.");
          finishPlaybackAndReactivate();
        };

        setState("speaking");
        flushPendingEvents();
        try {
          await audio.play();
        } catch {
          onError("Browser blocked audio autoplay. Click the speaker icon on the message to play.");
          finishPlaybackAndReactivate();
        }
        return;
      }

      let msg: any;
      try {
        msg = JSON.parse(evt.data);
      } catch {
        return;
      }

      switch (msg.type) {
        case "ready":
          setTurnLock(false);
          setState("listening");
          break;
        case "status":
          if (msg.state === "thinking") {
            setTurnLock(true);
            setState("thinking");
          } else if (msg.state === "speaking") {
            setTurnLock(true);
            setState("speaking");
          } else if (msg.state === "listening") {
            if (!currentAudioRef.current && !cancelBrowserSpeechRef.current) {
              setTurnLock(false);
              setState("listening");
            }
          }
          break;
        case "transcript":
          if (msg.role === "user" && msg.text) {
            onUserTranscript(msg.text);
          }
          break;
        case "genie_event":
          // State-mutation events (cart/preview/order_status/tool_*) apply immediately;
          // token & done buffer briefly until TTS audio begins.
          if (msg.event === "token" || msg.event === "done") {
            pendingEventsRef.current.push({ event: msg.event, data: msg.data });
          } else {
            onGenieEvent(msg.event, msg.data);
          }
          break;
        case "tts_start":
          if (msg.engine === "browser" && msg.text && "speechSynthesis" in window) {
            clearFallbackTimer();
            stopPlayback();
            speechCancelledRef.current = false;
            setState("speaking");
            flushPendingEvents();
            cancelBrowserSpeechRef.current = speakBrowserChunked(String(msg.text), {
              rate: 1.05,
              cancelledRef: speechCancelledRef,
              onDone: () => {
                cancelBrowserSpeechRef.current = null;
                finishPlaybackAndReactivate();
              },
            });
          } else if (msg.engine === "browser") {
            flushPendingEvents();
            finishPlaybackAndReactivate();
          }
          break;
        case "tts_end":
          if (!currentAudioRef.current && !cancelBrowserSpeechRef.current) {
            clearFallbackTimer();
            fallbackFlushTimerRef.current = setTimeout(() => {
              if (!closedRef.current && !currentAudioRef.current && pendingEventsRef.current.length > 0) {
                flushPendingEvents();
              }
            }, 300);
          }
          break;
        case "error":
          flushPendingEvents();
          onError(msg.message || "Voice error");
          break;
      }
    };

    ws.onerror = () => {
      setState("error");
      setTurnLock(false);
      onError("Could not connect voice call.");
    };

    ws.onclose = (evt) => {
      setTurnLock(false);
      if (!closedRef.current && evt.code === 4401) {
        onError("Please log in again to start a voice call.");
        onEnd();
      }
    };

    (async () => {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          },
        });
        if (closedRef.current) {
          stream.getTracks().forEach((t) => t.stop());
          return;
        }
        streamRef.current = stream;
        const audioCtx = new AudioContext();
        if (audioCtx.state === "suspended") {
          audioCtx.resume().catch(() => {});
        }
        audioCtxRef.current = audioCtx;
        const source = audioCtx.createMediaStreamSource(stream);
        const processor = audioCtx.createScriptProcessor(4096, 1, 1);
        processorRef.current = processor;

        processor.onaudioprocess = (e) => {
          if (closedRef.current || micLockedRef.current || userMutedRef.current) return;
          if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;

          const input = e.inputBuffer.getChannelData(0);
          let sumSq = 0;
          for (let i = 0; i < input.length; i++) {
            sumSq += input[i] * input[i];
          }
          const rms = Math.sqrt(sumSq / input.length);
          const now = performance.now();

          if (rms > SPEECH_RMS_THRESHOLD) {
            if (!inSpeechRef.current) {
              inSpeechRef.current = true;
              speechStartedAtRef.current = now;
            }
            lastVoiceAtRef.current = now;
          }

          if (inSpeechRef.current) {
            const pcm16 = downsampleToInt16(input, audioCtx.sampleRate, TARGET_SAMPLE_RATE);
            wsRef.current.send(pcm16.buffer);

            if (now - lastVoiceAtRef.current > SILENCE_MS_TO_END) {
              const duration = now - speechStartedAtRef.current;
              inSpeechRef.current = false;
              if (duration > MIN_SPEECH_MS) {
                setTurnLock(true);
                setState("thinking");
                wsRef.current.send(JSON.stringify({ type: "utterance_end" }));
              }
            }
          }
        };

        source.connect(processor);
        processor.connect(audioCtx.destination);
      } catch (err) {
        onError(
          err instanceof Error
            ? `Microphone access failed: ${err.message}`
            : "Could not access microphone."
        );
        handleEnd();
      }
    })();

    return () => {
      cleanup();
    };
  }, [
    cleanup,
    clearFallbackTimer,
    conversationId,
    finishPlaybackAndReactivate,
    flushPendingEvents,
    handleEnd,
    onEnd,
    onError,
    onGenieEvent,
    onUserTranscript,
    onVoiceAudioBlob,
    setTurnLock,
    stopPlayback,
  ]);

  return (
    <div className="px-4 py-2.5 bg-gradient-to-r from-twiggy-600 to-orange-500 text-white flex flex-wrap items-center justify-between gap-2 shadow-sm">
      <div className="flex items-center gap-2.5">
        <span
          className={`w-2.5 h-2.5 rounded-full transition-all ${
            state === "listening"
              ? "bg-emerald-300 animate-pulse"
              : state === "speaking"
              ? "bg-white animate-pulse"
              : "bg-orange-200"
          }`}
        />
        <div className="flex items-center gap-2 text-xs font-semibold">
          <Radio className="w-3.5 h-3.5" />
          <span>
            {state === "connecting"
              ? "Connecting..."
              : state === "thinking"
              ? "Thinking..."
              : state === "speaking"
              ? "Speaking..."
              : state === "error"
              ? "Connection error"
              : "Listening..."}
          </span>
          <span className="font-mono text-orange-100">{formatDuration(elapsed)}</span>
        </div>
      </div>

      <div className="flex items-center gap-2">
        {state === "speaking" && (
          <button
            type="button"
            onClick={finishPlaybackAndReactivate}
            className="px-2.5 py-1 rounded-lg bg-white/20 hover:bg-white/30 text-white text-xs font-medium flex items-center gap-1"
            title="Stop narration"
          >
            <Square className="w-3 h-3" />
            Stop Narration
          </button>
        )}
        <button
          type="button"
          onClick={toggleMute}
          className={`px-2.5 py-1 rounded-lg text-xs font-medium flex items-center gap-1 transition ${
            muted ? "bg-amber-200 text-amber-900" : "bg-white/20 hover:bg-white/30 text-white"
          }`}
        >
          {muted ? <MicOff className="w-3.5 h-3.5" /> : <Mic className="w-3.5 h-3.5" />}
          {muted ? "Unmute" : "Mute"}
        </button>
        <button
          type="button"
          onClick={handleEnd}
          className="px-3 py-1 rounded-lg bg-red-600 hover:bg-red-700 text-white text-xs font-semibold flex items-center gap-1"
        >
          <PhoneOff className="w-3.5 h-3.5" />
          End
        </button>
      </div>
    </div>
  );
}
