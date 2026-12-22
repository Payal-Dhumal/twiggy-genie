import { useCallback, useEffect, useRef, useState } from "react";
import { Mic, MicOff, PhoneOff, Radio, Square } from "lucide-react";
import { CookingIndicator } from "./CookingIndicator";

export type VoiceCallState =
  | "connecting"
  | "listening"
  | "transcribing"
  | "thinking"
  | "speaking"
  | "muted"
  | "auto_muted"
  | "interrupted"
  | "error";

interface VoiceCallBarProps {
  conversationId: string | null;
  onUserTranscript: (text: string) => void;
  onGenieEvent: (event: string, data: any) => void;
  onEnd: () => void;
  onError: (msg: string) => void;
}

const TARGET_SAMPLE_RATE = 16000;
const SPEECH_RMS_THRESHOLD = 0.022;
const INTERRUPT_RMS_THRESHOLD = 0.045;
const SILENCE_MS_TO_END = 1100;
const IDLE_MS_TO_AUTO_MUTE = 4000;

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
  onUserTranscript,
  onGenieEvent,
  onEnd,
  onError,
}: VoiceCallBarProps) {
  const [state, setState] = useState<VoiceCallState>("connecting");
  const [muted, setMuted] = useState(false);
  const [autoMuted, setAutoMuted] = useState(false);
  const [micFlash, setMicFlash] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [ttsEngine, setTtsEngine] = useState<"gemini" | "piper" | "browser">("gemini");

  const wsRef = useRef<WebSocket | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);
  const currentAudioRef = useRef<HTMLAudioElement | null>(null);
  const mutedRef = useRef(false);
  const autoMutedRef = useRef(false);
  const stateRef = useRef<VoiceCallState>("connecting");
  const isSpeakingRef = useRef(false);
  const inSpeechRef = useRef(false);
  const lastVoiceAtRef = useRef(performance.now());
  const speechStartedAtRef = useRef(0);
  const closedRef = useRef(false);
  const pendingAutoReactivateRef = useRef(false);

  const setCallState = useCallback((next: VoiceCallState) => {
    stateRef.current = next;
    setState(next);
  }, []);

  const flashMicActive = useCallback(() => {
    setMicFlash(true);
    setTimeout(() => setMicFlash(false), 1600);
  }, []);

  const activateMic = useCallback(() => {
    mutedRef.current = false;
    autoMutedRef.current = false;
    setMuted(false);
    setAutoMuted(false);
    lastVoiceAtRef.current = performance.now();
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "mute", muted: false }));
    }
    setCallState("listening");
    flashMicActive();
  }, [flashMicActive, setCallState]);

  const stopPlayback = useCallback(() => {
    if (currentAudioRef.current) {
      currentAudioRef.current.pause();
      currentAudioRef.current.src = "";
      currentAudioRef.current = null;
    }
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    isSpeakingRef.current = false;
  }, []);

  const sendInterrupt = useCallback(() => {
    stopPlayback();
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "interrupt" }));
    }
    activateMic();
  }, [activateMic, stopPlayback]);

  const cleanup = useCallback(() => {
    if (closedRef.current) return;
    closedRef.current = true;
    stopPlayback();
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
  }, [stopPlayback]);

  const handleEnd = useCallback(() => {
    cleanup();
    onEnd();
  }, [cleanup, onEnd]);

  const toggleMute = () => {
    if (muted || autoMuted) {
      activateMic();
      return;
    }
    setMuted(true);
    setAutoMuted(false);
    mutedRef.current = true;
    autoMutedRef.current = false;
    inSpeechRef.current = false;
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "mute", muted: true }));
    }
    setCallState("muted");
  };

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
        // Gemini / Piper WAV audio bytes
        stopPlayback();
        pendingAutoReactivateRef.current = true;
        const blob = new Blob([evt.data], { type: "audio/wav" });
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        currentAudioRef.current = audio;
        isSpeakingRef.current = true;
        setCallState("speaking");
        audio.onended = () => {
          URL.revokeObjectURL(url);
          if (currentAudioRef.current === audio) {
            currentAudioRef.current = null;
          }
          isSpeakingRef.current = false;
          pendingAutoReactivateRef.current = false;
          activateMic();
        };
        audio.onerror = () => {
          URL.revokeObjectURL(url);
          isSpeakingRef.current = false;
          pendingAutoReactivateRef.current = false;
          activateMic();
        };
        try {
          await audio.play();
        } catch {
          isSpeakingRef.current = false;
          pendingAutoReactivateRef.current = false;
          activateMic();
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
          if (msg.tts === "gemini" || msg.tts === "piper" || msg.tts === "browser") {
            setTtsEngine(msg.tts);
          }
          lastVoiceAtRef.current = performance.now();
          setCallState("listening");
          break;
        case "status":
          if (msg.state === "speaking") {
            isSpeakingRef.current = true;
            setCallState("speaking");
          } else if (msg.state === "thinking" || msg.state === "transcribing") {
            pendingAutoReactivateRef.current = true;
            setCallState(msg.state);
          } else if (msg.state === "listening") {
            // Only auto-reactivate when not actively playing audio
            if (!isSpeakingRef.current && !currentAudioRef.current) {
              if (pendingAutoReactivateRef.current) {
                pendingAutoReactivateRef.current = false;
                activateMic();
              } else if (!mutedRef.current && !autoMutedRef.current) {
                lastVoiceAtRef.current = performance.now();
                setCallState("listening");
              }
            }
          } else if (msg.state === "interrupted") {
            isSpeakingRef.current = false;
            pendingAutoReactivateRef.current = false;
            activateMic();
          } else if (msg.state === "muted") {
            setCallState(autoMutedRef.current ? "auto_muted" : "muted");
          }
          break;
        case "transcript":
          if (msg.role === "user" && msg.text) {
            onUserTranscript(msg.text);
          }
          break;
        case "genie_event":
          onGenieEvent(msg.event, msg.data);
          break;
        case "tts_start":
          if (msg.engine === "gemini" || msg.engine === "piper" || msg.engine === "browser") {
            setTtsEngine(msg.engine);
          }
          if (msg.engine === "browser" && msg.text && "speechSynthesis" in window) {
            stopPlayback();
            pendingAutoReactivateRef.current = true;
            const utter = new SpeechSynthesisUtterance(String(msg.text).replace(/[*#`]/g, ""));
            utter.rate = 1.05;
            isSpeakingRef.current = true;
            setCallState("speaking");
            utter.onend = () => {
              isSpeakingRef.current = false;
              pendingAutoReactivateRef.current = false;
              activateMic();
            };
            window.speechSynthesis.speak(utter);
          }
          break;
        case "error":
          onError(msg.message || "Voice error");
          break;
      }
    };

    ws.onerror = () => {
      setCallState("error");
      onError("Could not connect voice call WebSocket.");
    };

    ws.onclose = (evt) => {
      if (!closedRef.current && evt.code === 4401) {
        onError("Please log in again to start a voice call.");
        onEnd();
      }
    };

    // Start microphone capture with VAD, 4s auto-mute, and barge-in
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
        audioCtxRef.current = audioCtx;
        const source = audioCtx.createMediaStreamSource(stream);
        const processor = audioCtx.createScriptProcessor(4096, 1, 1);
        processorRef.current = processor;

        processor.onaudioprocess = (e) => {
          if (closedRef.current) return;
          if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;

          const input = e.inputBuffer.getChannelData(0);
          let sumSq = 0;
          for (let i = 0; i < input.length; i++) {
            sumSq += input[i] * input[i];
          }
          const rms = Math.sqrt(sumSq / input.length);
          const now = performance.now();

          // Barge-in: if user speaks clearly while Genie is speaking, interrupt immediately!
          if (isSpeakingRef.current && rms > INTERRUPT_RMS_THRESHOLD && !mutedRef.current) {
            sendInterrupt();
            inSpeechRef.current = true;
            speechStartedAtRef.current = now;
            lastVoiceAtRef.current = now;
          }

          if (mutedRef.current || autoMutedRef.current) return;

          if (rms > SPEECH_RMS_THRESHOLD) {
            if (!inSpeechRef.current) {
              inSpeechRef.current = true;
              speechStartedAtRef.current = now;
            }
            lastVoiceAtRef.current = now;
          } else if (
            !inSpeechRef.current &&
            !isSpeakingRef.current &&
            stateRef.current === "listening" &&
            now - lastVoiceAtRef.current > IDLE_MS_TO_AUTO_MUTE
          ) {
            // 4 seconds of silence -> auto-mute mic with visual feedback
            autoMutedRef.current = true;
            setAutoMuted(true);
            setCallState("auto_muted");
            wsRef.current.send(JSON.stringify({ type: "mute", muted: true }));
            return;
          }

          if (inSpeechRef.current) {
            const pcm16 = downsampleToInt16(input, audioCtx.sampleRate, TARGET_SAMPLE_RATE);
            wsRef.current.send(pcm16.buffer);

            if (now - lastVoiceAtRef.current > SILENCE_MS_TO_END) {
              const duration = now - speechStartedAtRef.current;
              inSpeechRef.current = false;
              if (duration > 350) {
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
    activateMic,
    cleanup,
    conversationId,
    handleEnd,
    onEnd,
    onError,
    onGenieEvent,
    onUserTranscript,
    sendInterrupt,
    setCallState,
    stopPlayback,
  ]);

  const ttsBadge =
    ttsEngine === "gemini" ? "Gemini TTS" : ttsEngine === "piper" ? "Piper TTS" : "Browser TTS";

  return (
    <div className="px-4 py-2.5 bg-gradient-to-r from-twiggy-600 to-orange-500 text-white flex flex-wrap items-center justify-between gap-2 shadow-sm">
      <div className="flex items-center gap-2.5">
        <span
          className={`w-2.5 h-2.5 rounded-full transition-all ${
            state === "listening"
              ? micFlash
                ? "bg-emerald-300 ring-4 ring-emerald-300/50 animate-pulse"
                : "bg-emerald-300 animate-pulse"
              : state === "speaking"
              ? "bg-white animate-pulse"
              : state === "auto_muted" || state === "muted"
              ? "bg-amber-300"
              : "bg-orange-200"
          }`}
        />
        <div className="flex items-center gap-2 text-xs font-semibold">
          <Radio className="w-3.5 h-3.5" />
          {state === "thinking" || state === "transcribing" ? (
            <CookingIndicator variant="onOrange" />
          ) : (
            <span>
              {state === "connecting"
                ? "Connecting..."
                : state === "listening"
                ? micFlash
                  ? "Mic reactivated — Listening!"
                  : "Listening..."
                : state === "speaking"
                ? "Genie speaking..."
                : state === "auto_muted"
                ? "Mic auto-muted (4s idle)"
                : state === "muted"
                ? "Muted"
                : state === "interrupted"
                ? "Listening..."
                : "Connection error"}
            </span>
          )}
          <span className="font-mono text-orange-100">{formatDuration(elapsed)}</span>
          <span className="hidden sm:inline px-1.5 py-0.5 rounded bg-white/15 text-[10px] font-medium">
            {ttsBadge}
          </span>
        </div>
      </div>

      <div className="flex items-center gap-2">
        {state === "speaking" && (
          <button
            type="button"
            onClick={sendInterrupt}
            className="px-2.5 py-1 rounded-lg bg-white/20 hover:bg-white/30 text-xs font-medium flex items-center gap-1"
            title="Interrupt Genie"
          >
            <Square className="w-3 h-3" />
            Stop
          </button>
        )}
        <button
          type="button"
          onClick={toggleMute}
          className={`px-2.5 py-1 rounded-lg text-xs font-medium flex items-center gap-1 transition ${
            muted || autoMuted ? "bg-amber-200 text-amber-900" : "bg-white/20 hover:bg-white/30 text-white"
          }`}
        >
          {muted || autoMuted ? <MicOff className="w-3.5 h-3.5" /> : <Mic className="w-3.5 h-3.5" />}
          {muted || autoMuted ? "Unmute" : "Mute"}
        </button>
        <button
          type="button"
          onClick={handleEnd}
          className="px-3 py-1 rounded-lg bg-red-600 hover:bg-red-700 text-white text-xs font-semibold flex items-center gap-1"
        >
          <PhoneOff className="w-3.5 h-3.5" />
          End Call
        </button>
      </div>
    </div>
  );
}
