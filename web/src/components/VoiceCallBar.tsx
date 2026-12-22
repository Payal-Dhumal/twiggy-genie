import { useCallback, useEffect, useRef, useState } from "react";
import { Mic, MicOff, PhoneOff, Radio, Square } from "lucide-react";

export type VoiceCallState =
  | "connecting"
  | "listening"
  | "transcribing"
  | "thinking"
  | "speaking"
  | "muted"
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
  const [elapsed, setElapsed] = useState(0);
  const [ttsEngine, setTtsEngine] = useState<"piper" | "browser">("browser");

  const wsRef = useRef<WebSocket | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);
  const currentAudioRef = useRef<HTMLAudioElement | null>(null);
  const mutedRef = useRef(false);
  const isSpeakingRef = useRef(false);
  const inSpeechRef = useRef(false);
  const lastVoiceAtRef = useRef(0);
  const speechStartedAtRef = useRef(0);
  const closedRef = useRef(false);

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
    setState(mutedRef.current ? "muted" : "listening");
  }, [stopPlayback]);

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
    const next = !muted;
    setMuted(next);
    mutedRef.current = next;
    if (next) {
      inSpeechRef.current = false;
    }
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "mute", muted: next }));
    }
    setState(next ? "muted" : "listening");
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
        // Piper WAV audio bytes
        stopPlayback();
        const blob = new Blob([evt.data], { type: "audio/wav" });
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        currentAudioRef.current = audio;
        isSpeakingRef.current = true;
        audio.onended = () => {
          URL.revokeObjectURL(url);
          if (currentAudioRef.current === audio) {
            currentAudioRef.current = null;
          }
          isSpeakingRef.current = false;
          setState(mutedRef.current ? "muted" : "listening");
        };
        audio.onerror = () => {
          URL.revokeObjectURL(url);
          isSpeakingRef.current = false;
        };
        try {
          await audio.play();
        } catch {
          isSpeakingRef.current = false;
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
          if (msg.tts === "piper" || msg.tts === "browser") {
            setTtsEngine(msg.tts);
          }
          setState("listening");
          break;
        case "status":
          if (msg.state === "speaking") isSpeakingRef.current = true;
          if (msg.state === "listening" || msg.state === "interrupted") isSpeakingRef.current = false;
          setState(mutedRef.current && msg.state === "listening" ? "muted" : msg.state);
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
          if (msg.engine === "browser" && msg.text && "speechSynthesis" in window) {
            stopPlayback();
            const utter = new SpeechSynthesisUtterance(String(msg.text).replace(/[*#`]/g, ""));
            utter.rate = 1.05;
            isSpeakingRef.current = true;
            utter.onend = () => {
              isSpeakingRef.current = false;
              setState(mutedRef.current ? "muted" : "listening");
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
      setState("error");
      onError("Could not connect voice call WebSocket.");
    };

    ws.onclose = (evt) => {
      if (!closedRef.current && evt.code === 4401) {
        onError("Please log in again to start a voice call.");
        onEnd();
      }
    };

    // Start microphone capture with VAD & barge-in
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
          if (closedRef.current || mutedRef.current) return;
          if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;

          const input = e.inputBuffer.getChannelData(0);
          let sumSq = 0;
          for (let i = 0; i < input.length; i++) {
            sumSq += input[i] * input[i];
          }
          const rms = Math.sqrt(sumSq / input.length);
          const now = performance.now();

          // Barge-in: if user speaks clearly while Genie is speaking, interrupt immediately!
          if (isSpeakingRef.current && rms > INTERRUPT_RMS_THRESHOLD) {
            sendInterrupt();
            inSpeechRef.current = true;
            speechStartedAtRef.current = now;
            lastVoiceAtRef.current = now;
          }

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
  }, [cleanup, conversationId, handleEnd, onEnd, onError, onGenieEvent, onUserTranscript, sendInterrupt, stopPlayback]);

  const statusLabel: Record<VoiceCallState, string> = {
    connecting: "Connecting...",
    listening: "Listening...",
    transcribing: "Hearing you...",
    thinking: "Thinking...",
    speaking: "Genie speaking...",
    muted: "Muted",
    interrupted: "Listening...",
    error: "Connection error",
  };

  return (
    <div className="px-4 py-2.5 bg-gradient-to-r from-twiggy-600 to-orange-500 text-white flex flex-wrap items-center justify-between gap-2 shadow-sm">
      <div className="flex items-center gap-2.5">
        <span
          className={`w-2.5 h-2.5 rounded-full ${
            state === "listening"
              ? "bg-emerald-300 animate-pulse"
              : state === "speaking"
              ? "bg-white animate-pulse"
              : state === "muted"
              ? "bg-amber-200"
              : "bg-orange-200"
          }`}
        />
        <div className="flex items-center gap-2 text-xs font-semibold">
          <Radio className="w-3.5 h-3.5" />
          <span>{statusLabel[state]}</span>
          <span className="font-mono text-orange-100">{formatDuration(elapsed)}</span>
          <span className="hidden sm:inline px-1.5 py-0.5 rounded bg-white/15 text-[10px] font-medium">
            {ttsEngine === "piper" ? "Piper TTS" : "Browser TTS"}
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
          End Call
        </button>
      </div>
    </div>
  );
}
