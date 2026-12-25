import { useCallback, useEffect, useRef, useState } from "react";
import { Mic, MicOff, PhoneOff, Radio, Send, Square } from "lucide-react";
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
const BASE_SPEECH_RMS_THRESHOLD = 0.008;
const MAX_SPEECH_RMS_THRESHOLD = 0.03;
const MAX_NOISE_FLOOR = 0.01;
const SILENCE_MS_TO_END = 1500;
const MIN_SPEECH_MS = 200;
const MAX_UTTERANCE_MS = 15000;
const STT_TIMEOUT_MS = 20000;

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
  const [muted, setMuted] = useState(false);
  const [micActive, setMicActive] = useState(false);
  const [micLevel, setMicLevel] = useState(0);

  // Store callbacks in refs so the WebSocket + AudioContext effect never tears down on parent re-renders
  const cbRef = useRef({
    onUserTranscript,
    onGenieEvent,
    onVoiceAudioBlob,
    onTurnLockChange,
    onStateChange,
    onEnd,
    onError,
  });
  useEffect(() => {
    cbRef.current = {
      onUserTranscript,
      onGenieEvent,
      onVoiceAudioBlob,
      onTurnLockChange,
      onStateChange,
      onEnd,
      onError,
    };
  });

  useEffect(() => {
    cbRef.current.onStateChange?.(state);
  }, [state]);

  const wsRef = useRef<WebSocket | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const sourceNodeRef = useRef<MediaStreamAudioSourceNode | null>(null);
  const zeroGainRef = useRef<GainNode | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);
  const lastLevelUpdateRef = useRef(0);
  const capturedBytesRef = useRef(0);
  const silenceLoggedRef = useRef(false);
  const sttInFlightRef = useRef(false);
  const sttTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const stateRef = useRef<VoiceCallState>("connecting");

  const transitionState = useCallback((next: VoiceCallState) => {
    if (stateRef.current !== next) {
      console.info(`[Voice] State transition: ${stateRef.current} -> ${next}`);
      stateRef.current = next;
    }
    setState(next);
  }, []);

  const clearSttTimeout = useCallback(() => {
    if (sttTimeoutRef.current) {
      clearTimeout(sttTimeoutRef.current);
      sttTimeoutRef.current = null;
    }
    sttInFlightRef.current = false;
  }, []);
  const currentAudioRef = useRef<HTMLAudioElement | null>(null);
  const currentObjectUrlRef = useRef<string | null>(null);
  const currentBufferSourceRef = useRef<AudioBufferSourceNode | null>(null);
  const playbackCtxRef = useRef<AudioContext | null>(null);
  const cancelBrowserSpeechRef = useRef<(() => void) | null>(null);
  const speechCancelledRef = useRef(false);
  const fallbackFlushTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const micLockedRef = useRef(false);
  const userMutedRef = useRef(false);
  const inSpeechRef = useRef(false);
  const lastVoiceAtRef = useRef(0);
  const speechStartedAtRef = useRef(0);
  const noiseFloorRef = useRef(0.003);
  const preRollRef = useRef<ArrayBufferLike[]>([]);
  const closedRef = useRef(false);
  const pendingEventsRef = useRef<Array<{ event: string; data: any }>>([]);

  const clearFallbackTimer = useCallback(() => {
    if (fallbackFlushTimerRef.current) {
      clearTimeout(fallbackFlushTimerRef.current);
      fallbackFlushTimerRef.current = null;
    }
  }, []);

  const setTurnLock = useCallback((locked: boolean) => {
    micLockedRef.current = locked;
    if (locked) {
      inSpeechRef.current = false;
      preRollRef.current = [];
      capturedBytesRef.current = 0;
      silenceLoggedRef.current = false;
    } else {
      // Reset adaptive floor after playback so speaker echo never raises the threshold
      noiseFloorRef.current = 0.003;
      preRollRef.current = [];
      capturedBytesRef.current = 0;
      silenceLoggedRef.current = false;
      clearSttTimeout();
      if (audioCtxRef.current && audioCtxRef.current.state === "suspended") {
        audioCtxRef.current.resume().catch(() => {});
      }
    }
    cbRef.current.onTurnLockChange(locked);
  }, [clearSttTimeout]);

  const flushPendingEvents = useCallback(() => {
    clearFallbackTimer();
    const events = pendingEventsRef.current;
    pendingEventsRef.current = [];
    for (const ev of events) {
      cbRef.current.onGenieEvent(ev.event, ev.data);
    }
  }, [clearFallbackTimer]);

  const stopPlayback = useCallback(() => {
    clearFallbackTimer();
    speechCancelledRef.current = true;
    if (cancelBrowserSpeechRef.current) {
      cancelBrowserSpeechRef.current();
      cancelBrowserSpeechRef.current = null;
    }
    if (currentBufferSourceRef.current) {
      try {
        currentBufferSourceRef.current.onended = null;
        currentBufferSourceRef.current.stop();
        currentBufferSourceRef.current.disconnect();
      } catch {
        // already stopped
      }
      currentBufferSourceRef.current = null;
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
    clearSttTimeout();
    setTurnLock(false);
    transitionState("listening");
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "tts_playback_done" }));
    }
  }, [clearSttTimeout, flushPendingEvents, setTurnLock, stopPlayback, transitionState]);

  // Allow ChatView to stop active voice narration when clicking a chat Sound button
  useEffect(() => {
    if (stopSignal > 0 && (currentBufferSourceRef.current || currentAudioRef.current || cancelBrowserSpeechRef.current)) {
      finishPlaybackAndReactivate();
    }
  }, [finishPlaybackAndReactivate, stopSignal]);

  const cleanup = useCallback(() => {
    if (closedRef.current) return;
    closedRef.current = true;
    clearFallbackTimer();
    clearSttTimeout();
    stopPlayback();
    setTurnLock(false);
    if (processorRef.current) {
      processorRef.current.onaudioprocess = null;
      processorRef.current.disconnect();
      processorRef.current = null;
    }
    if (sourceNodeRef.current) {
      sourceNodeRef.current.disconnect();
      sourceNodeRef.current = null;
    }
    if (zeroGainRef.current) {
      zeroGainRef.current.disconnect();
      zeroGainRef.current = null;
    }
    if (playbackCtxRef.current && playbackCtxRef.current !== audioCtxRef.current) {
      playbackCtxRef.current.close().catch(() => {});
      playbackCtxRef.current = null;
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
  }, [clearFallbackTimer, clearSttTimeout, setTurnLock, stopPlayback]);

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

  const submitUtterance = useCallback(
    (reason: "silence" | "max_duration" | "manual") => {
      if (closedRef.current || micLockedRef.current || sttInFlightRef.current) return;
      if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;

      const bytes = capturedBytesRef.current;
      inSpeechRef.current = false;
      silenceLoggedRef.current = false;
      setMicActive(false);

      console.info(`[Voice] Recording stopped (reason=${reason})`);
      console.info(`[Voice] Audio buffer generated (size=${bytes} bytes, format=pcm16/${TARGET_SAMPLE_RATE}Hz)`);

      if (bytes <= 0) {
        console.info("[Voice] Empty audio buffer, returning to listening");
        capturedBytesRef.current = 0;
        return;
      }

      sttInFlightRef.current = true;
      setTurnLock(true);
      transitionState("thinking");
      console.info("[Voice] STT request started");
      wsRef.current.send(JSON.stringify({ type: "utterance_end" }));

      if (sttTimeoutRef.current) clearTimeout(sttTimeoutRef.current);
      sttTimeoutRef.current = setTimeout(() => {
        if (!closedRef.current && sttInFlightRef.current) {
          console.warn("[Voice] STT/LLM request timed out; resetting to listening");
          cbRef.current.onError("Voice request timed out. Please try speaking again.");
          setTurnLock(false);
          transitionState("listening");
        }
      }, STT_TIMEOUT_MS);
    },
    [setTurnLock, transitionState]
  );

  const flushUtteranceNow = useCallback(() => {
    submitUtterance("manual");
  }, [submitUtterance]);

  const handleEnd = useCallback(() => {
    cleanup();
    cbRef.current.onEnd();
  }, [cleanup]);

  const initialConvIdRef = useRef<string | null>(conversationId);

  useEffect(() => {
    closedRef.current = false;
    // Warm up browser voice list immediately so the female greeting picks the best voice
    if ("speechSynthesis" in window) {
      window.speechSynthesis.getVoices();
    }
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const startConvId = initialConvIdRef.current;
    const qs = startConvId ? `?conversation_id=${encodeURIComponent(startConvId)}` : "";
    const ws = new WebSocket(`${protocol}//${window.location.host}/api/voice/ws${qs}`);
    ws.binaryType = "arraybuffer";
    wsRef.current = ws;

    ws.onmessage = async (evt) => {
      if (evt.data instanceof ArrayBuffer) {
        clearFallbackTimer();
        stopPlayback();
        // Copy bytes before decodeAudioData detaches the buffer
        const wavCopy = evt.data.slice(0);
        const blob = new Blob([wavCopy], { type: "audio/wav" });
        cbRef.current.onVoiceAudioBlob?.(blob);

        setState("speaking");
        flushPendingEvents();

        // Play via the already-unlocked AudioContext (bypasses Chrome autoplay block)
        try {
          let ctx = audioCtxRef.current || playbackCtxRef.current;
          if (!ctx || ctx.state === "closed") {
            ctx = new AudioContext();
            playbackCtxRef.current = ctx;
          }
          if (ctx.state === "suspended") {
            await ctx.resume();
          }
          const audioBuffer = await ctx.decodeAudioData(evt.data.slice(0));
          const source = ctx.createBufferSource();
          source.buffer = audioBuffer;
          source.connect(ctx.destination);
          currentBufferSourceRef.current = source;
          source.onended = () => {
            if (currentBufferSourceRef.current !== source) return;
            currentBufferSourceRef.current = null;
            finishPlaybackAndReactivate();
          };
          source.start(0);
          return;
        } catch {
          // Fallback to HTMLAudioElement if AudioContext decode/play fails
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
            finishPlaybackAndReactivate();
          };
          try {
            await audio.play();
          } catch {
            finishPlaybackAndReactivate();
          }
          return;
        }
      }

      let msg: any;
      try {
        msg = JSON.parse(evt.data);
      } catch {
        return;
      }

      switch (msg.type) {
        case "ready":
          clearSttTimeout();
          setTurnLock(false);
          transitionState("listening");
          break;
        case "stt_result":
          clearSttTimeout();
          console.info(
            `[Voice] STT response received (empty=${Boolean(msg.empty)}, text=${JSON.stringify(msg.text || "")})`
          );
          if (msg.empty) {
            setTurnLock(false);
            transitionState("listening");
          }
          break;
        case "status":
          if (msg.state === "thinking") {
            setTurnLock(true);
            transitionState("thinking");
          } else if (msg.state === "speaking") {
            clearSttTimeout();
            setTurnLock(true);
            transitionState("speaking");
          } else if (msg.state === "listening") {
            if (!currentBufferSourceRef.current && !currentAudioRef.current && !cancelBrowserSpeechRef.current) {
              clearSttTimeout();
              setTurnLock(false);
              transitionState("listening");
            }
          }
          break;
        case "transcript":
          if (msg.role === "user" && msg.text) {
            cbRef.current.onUserTranscript(msg.text);
          }
          break;
        case "genie_event":
          if (msg.event === "token" || msg.event === "done") {
            pendingEventsRef.current.push({ event: msg.event, data: msg.data });
          } else {
            cbRef.current.onGenieEvent(msg.event, msg.data);
          }
          break;
        case "tts_start":
          if (msg.engine === "browser" && msg.text && "speechSynthesis" in window) {
            clearFallbackTimer();
            // Do NOT call window.speechSynthesis.cancel() twice; speakBrowserChunked handles it with a 50ms delay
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
            speechCancelledRef.current = false;
            setState("speaking");
            flushPendingEvents();
            cancelBrowserSpeechRef.current = speakBrowserChunked(String(msg.text), {
              rate: 0.96,
              pitch: 1.06,
              locale: typeof msg.locale === "string" && msg.locale ? msg.locale : "en-IN",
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
          if (!currentBufferSourceRef.current && !currentAudioRef.current && !cancelBrowserSpeechRef.current) {
            clearFallbackTimer();
            fallbackFlushTimerRef.current = setTimeout(() => {
              if (!closedRef.current && !currentBufferSourceRef.current && !currentAudioRef.current && pendingEventsRef.current.length > 0) {
                flushPendingEvents();
              }
            }, 300);
          }
          break;
        case "error":
          flushPendingEvents();
          cbRef.current.onError(msg.message || "Voice error");
          break;
      }
    };

    ws.onerror = () => {
      setState("error");
      setTurnLock(false);
      cbRef.current.onError("Could not connect voice call.");
    };

    ws.onclose = (evt) => {
      setTurnLock(false);
      if (!closedRef.current && evt.code === 4401) {
        cbRef.current.onError("Please log in again to start voice mode.");
        cbRef.current.onEnd();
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
          await audioCtx.resume().catch(() => {});
        }
        audioCtxRef.current = audioCtx;
        const source = audioCtx.createMediaStreamSource(stream);
        const processor = audioCtx.createScriptProcessor(2048, 1, 1);
        const zeroGain = audioCtx.createGain();
        zeroGain.gain.value = 0;
        // Keep strong references in refs so Chrome never GCs the live audio graph
        sourceNodeRef.current = source;
        zeroGainRef.current = zeroGain;
        processorRef.current = processor;

        const track = stream.getAudioTracks()[0];
        console.info(
          `[Voice] Microphone initialized (sampleRate=${audioCtx.sampleRate}Hz, label=${track?.label || "default"}, muted=${track?.muted})`
        );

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

          // Update live mic level meter ~10 Hz so user sees mic input immediately
          if (now - lastLevelUpdateRef.current > 100) {
            lastLevelUpdateRef.current = now;
            setMicLevel(Math.min(1, rms * 18));
          }

          // Adaptive noise floor with upper cap so loud echo/bumps can never lock out speech
          if (!inSpeechRef.current) {
            const nextFloor = noiseFloorRef.current * 0.92 + rms * 0.08;
            noiseFloorRef.current = Math.min(MAX_NOISE_FLOOR, nextFloor);
          }
          const dynamicThreshold = Math.min(
            MAX_SPEECH_RMS_THRESHOLD,
            Math.max(BASE_SPEECH_RMS_THRESHOLD, noiseFloorRef.current * 2.2)
          );

          const pcm16 = downsampleToInt16(input, audioCtx.sampleRate, TARGET_SAMPLE_RATE);

          if (rms > dynamicThreshold) {
            if (!inSpeechRef.current) {
              inSpeechRef.current = true;
              silenceLoggedRef.current = false;
              speechStartedAtRef.current = now;
              capturedBytesRef.current = 0;
              setMicActive(true);
              console.info(
                `[Voice] Speech detected (rms=${rms.toFixed(4)}, threshold=${dynamicThreshold.toFixed(4)})`
              );
              // Flush pre-roll frames so the first syllable isn't clipped
              for (const buf of preRollRef.current) {
                wsRef.current.send(buf);
                capturedBytesRef.current += buf.byteLength;
              }
              preRollRef.current = [];
            }
            lastVoiceAtRef.current = now;
          }

          if (inSpeechRef.current) {
            wsRef.current.send(pcm16.buffer);
            capturedBytesRef.current += pcm16.buffer.byteLength;

            const elapsedMs = now - speechStartedAtRef.current;
            const silenceMs = now - lastVoiceAtRef.current;

            if (silenceMs >= 400 && !silenceLoggedRef.current) {
              silenceLoggedRef.current = true;
              console.info(`[Voice] Silence detected (silenceMs=${Math.round(silenceMs)}, elapsedMs=${Math.round(elapsedMs)})`);
            } else if (silenceMs < 200) {
              silenceLoggedRef.current = false;
            }

            if (silenceMs >= SILENCE_MS_TO_END) {
              if (elapsedMs >= MIN_SPEECH_MS) {
                submitUtterance("silence");
              } else {
                inSpeechRef.current = false;
                setMicActive(false);
                capturedBytesRef.current = 0;
              }
            } else if (elapsedMs >= MAX_UTTERANCE_MS) {
              submitUtterance("max_duration");
            }
          } else {
            // Keep ~250 ms rolling pre-roll while idle
            preRollRef.current.push(pcm16.buffer);
            if (preRollRef.current.length > 4) {
              preRollRef.current.shift();
            }
          }
        };

        source.connect(processor);
        processor.connect(zeroGain);
        zeroGain.connect(audioCtx.destination);
      } catch (err) {
        cbRef.current.onError(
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
    // Keep the live call WebSocket open across the first turn (when conversationId transitions null -> id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div className="px-4 py-2.5 bg-gradient-to-r from-twiggy-600 to-orange-500 text-white flex flex-wrap items-center justify-between gap-2 shadow-sm">
      <div className="flex items-center gap-2.5">
        <span
          className={`w-2.5 h-2.5 rounded-full transition-all ${
            state === "listening"
              ? micActive
                ? "bg-emerald-300 ring-4 ring-emerald-300/60 scale-110"
                : "bg-emerald-300 animate-pulse"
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
          {state === "listening" && !muted && (
            <span
              className="w-12 h-1.5 rounded-full bg-white/25 overflow-hidden inline-block"
              aria-hidden="true"
              title="Live microphone level"
            >
              <span
                className="block h-full bg-emerald-300 transition-all duration-75"
                style={{ width: `${Math.round(micLevel * 100)}%` }}
              />
            </span>
          )}
        </div>
      </div>

      <div className="flex items-center gap-2">
        {state === "listening" && micActive && (
          <button
            type="button"
            onClick={flushUtteranceNow}
            className="px-2.5 py-1 rounded-lg bg-emerald-500 hover:bg-emerald-600 text-white text-xs font-semibold flex items-center gap-1"
            title="Send voice prompt now"
          >
            <Send className="w-3 h-3" />
            Send
          </button>
        )}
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
