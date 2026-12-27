import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import type { Order, SavedCard } from "../types";
import { speakBrowserChunked } from "../utils/speech";
import { TEN_VAD_SAMPLE_RATE, TenVadProcessor } from "../utils/tenVad";
import VoiceStage, { type PanelKey } from "./VoiceStage";

export type VoiceCallState = "connecting" | "listening" | "thinking" | "speaking" | "error";

interface VoiceCallBarProps {
  conversationId: string | null;
  stopSignal?: number;
  paymentPaused?: boolean;
  cardSavedSignal?: { seq: number; card: SavedCard } | null;
  orderPaidSignal?: { seq: number; order: Order; paymentLabel: string } | null;
  theme?: "light" | "dark";
  onToggleTheme?: (e?: React.MouseEvent<HTMLButtonElement>) => void;
  panels: Partial<Record<PanelKey, ReactNode>>;
  active: PanelKey;
  onSelect: (key: PanelKey) => void;
  cartCount?: number;
  chat: ReactNode;
  onUserTranscript: (text: string) => void;
  onGenieEvent: (event: string, data: any) => void;
  onVoiceAudioBlob?: (blob: Blob) => void;
  onTurnLockChange: (locked: boolean) => void;
  onStateChange?: (state: VoiceCallState) => void;
  onEnd: () => void;
  onError: (msg: string) => void;
}

const TARGET_SAMPLE_RATE = TEN_VAD_SAMPLE_RATE;
const TEN_VAD_NEAR_THRESHOLD = 0.55;
const BASE_SPEECH_RMS_THRESHOLD = 0.009;
const MAX_SPEECH_RMS_THRESHOLD = 0.024;
const MAX_NOISE_FLOOR = 0.009;
const NEAR_SPEAKER_PEAK_RATIO = 0.25;
const NEAR_SPEAKER_PEAK_CAP = 0.028;
const HIGHPASS_CUTOFF_HZ = 100; // Strip low-frequency rumble / fan / desk thumps
const LOWPASS_ANTIALIAS_HZ = 7500; // Anti-alias filter before downsampling to 16 kHz (Nyquist 8 kHz)
const SILENCE_MS_TO_END = 650;
const MIN_SPEECH_MS = 180;
const MAX_UTTERANCE_MS = 15000;
const STT_TIMEOUT_MS = 35000; // Room for cold-start STT + multi-tool LLM + TTS
const ECHO_GUARD_MS = 200; // Ignore speaker reverb tail immediately after Genie finishes speaking
const TEN_VAD_START_FRAMES = 2; // Leaky streak of 2 confident 16 ms frames (~32 ms)
const PRE_ROLL_MAX_BYTES = TARGET_SAMPLE_RATE * 2 * 0.32; // Exact 320 ms at 16 kHz PCM16 (10,240 bytes)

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
  paymentPaused = false,
  cardSavedSignal = null,
  orderPaidSignal = null,
  theme = "light",
  onToggleTheme,
  panels,
  active,
  onSelect,
  cartCount,
  chat,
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
  const [autoPausedPayment, setAutoPausedPayment] = useState(false);
  const [bargeInActive, setBargeInActive] = useState(false);
  const [isFillerPlaying, setIsFillerPlaying] = useState(false);
  const [micActive, setMicActive] = useState(false);
  const [micLevel, setMicLevel] = useState(0);
  const [ttsError, setTtsError] = useState<string | null>(null);
  const wasMutedBeforePaymentRef = useRef(false);
  const lastCardSavedSeqRef = useRef(0);
  const lastOrderPaidSeqRef = useRef(0);
  const bargeInActiveRef = useRef(false);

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
  const highPassRef = useRef<BiquadFilterNode | null>(null);
  const lowPassRef = useRef<BiquadFilterNode | null>(null);
  const zeroGainRef = useRef<GainNode | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const workletNodeRef = useRef<AudioWorkletNode | null>(null);
  const processorRef = useRef<ScriptProcessorNode | null>(null);
  const lastLevelUpdateRef = useRef(0);
  const capturedBytesRef = useRef(0);
  const silenceLoggedRef = useRef(false);
  const sttInFlightRef = useRef(false);
  const sttTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const stateRef = useRef<VoiceCallState>("connecting");
  const mutedRef = useRef(false); // Used ONLY to pause ambient noise floor decay during mute
  const echoGuardUntilRef = useRef(0);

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
  const inSpeechRef = useRef(false);
  const lastVoiceAtRef = useRef(0);
  const speechStartedAtRef = useRef(0);
  const noiseFloorRef = useRef(0.003);
  const utterancePeakRmsRef = useRef(0);
  const preRollRef = useRef<ArrayBufferLike[]>([]);
  const preRollBytesRef = useRef(0);
  const tenVadRef = useRef<TenVadProcessor | null>(null);
  const vadVoiceStreakRef = useRef(0);
  const closedRef = useRef(false);
  const pendingEventsRef = useRef<Array<{ event: string; data: any }>>([]);
  const incomingAudioKindRef = useRef<"filler" | "main">("main");
  const playingKindRef = useRef<null | "filler" | "main">(null);
  const queuedMainAudioRef = useRef<{ raw: ArrayBuffer; blob: Blob; endCall: boolean } | null>(null);
  const currentTurnEndCallRef = useRef(false);
  const pendingAutoEndRef = useRef(false);
  const playWavRef = useRef<((raw: ArrayBuffer, blob: Blob, kind: "filler" | "main") => Promise<void>) | null>(null);

  const clearFallbackTimer = useCallback(() => {
    if (fallbackFlushTimerRef.current) {
      clearTimeout(fallbackFlushTimerRef.current);
      fallbackFlushTimerRef.current = null;
    }
  }, []);

  const clearPreRoll = useCallback(() => {
    preRollRef.current = [];
    preRollBytesRef.current = 0;
  }, []);

  const setTurnLock = useCallback(
    (locked: boolean) => {
      micLockedRef.current = locked;
      inSpeechRef.current = false;
      vadVoiceStreakRef.current = 0;
      utterancePeakRmsRef.current = 0;
      clearPreRoll();
      capturedBytesRef.current = 0;
      silenceLoggedRef.current = false;
      tenVadRef.current?.resetPending();
      if (!locked) {
        clearSttTimeout();
        if (audioCtxRef.current && audioCtxRef.current.state === "suspended") {
          audioCtxRef.current.resume().catch(() => {});
        }
      }
      cbRef.current.onTurnLockChange(locked);
    },
    [clearPreRoll, clearSttTimeout]
  );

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
    playingKindRef.current = null;
    queuedMainAudioRef.current = null;
    setIsFillerPlaying(false);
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
    // Brief echo guard so speaker reverb tail doesn't trigger a phantom self-turn
    echoGuardUntilRef.current = performance.now() + ECHO_GUARD_MS;
    setTurnLock(false);
    transitionState("listening");
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "tts_playback_done" }));
    }
  }, [clearSttTimeout, flushPendingEvents, setTurnLock, stopPlayback, transitionState]);

  // Explicit click-gated barge-in: stops narration, cancels active turn server-side,
  // opens mic for ONE barge-in utterance (auto-disabled when the user finishes speaking).
  const handleBargeIn = useCallback(() => {
    flushPendingEvents();
    stopPlayback();
    clearSttTimeout();
    pendingAutoEndRef.current = false;
    currentTurnEndCallRef.current = false;
    echoGuardUntilRef.current = 0;
    setAutoPausedPayment(false);
    mutedRef.current = false;
    setMuted(false);
    if (streamRef.current) {
      for (const track of streamRef.current.getAudioTracks()) {
        track.enabled = true;
      }
    }
    bargeInActiveRef.current = true;
    setBargeInActive(true);
    setTurnLock(false);
    transitionState("listening");
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "interrupt" }));
    }
  }, [clearSttTimeout, flushPendingEvents, setTurnLock, stopPlayback, transitionState]);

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
    if (workletNodeRef.current) {
      workletNodeRef.current.port.onmessage = null;
      workletNodeRef.current.disconnect();
      workletNodeRef.current = null;
    }
    if (processorRef.current) {
      processorRef.current.onaudioprocess = null;
      processorRef.current.disconnect();
      processorRef.current = null;
    }
    if (tenVadRef.current) {
      tenVadRef.current.destroy();
      tenVadRef.current = null;
    }
    if (sourceNodeRef.current) {
      sourceNodeRef.current.disconnect();
      sourceNodeRef.current = null;
    }
    if (highPassRef.current) {
      highPassRef.current.disconnect();
      highPassRef.current = null;
    }
    if (lowPassRef.current) {
      lowPassRef.current.disconnect();
      lowPassRef.current = null;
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
    setAutoPausedPayment(false);
    setMuted((prev) => {
      const next = !prev;
      mutedRef.current = next;
      // Mute the actual MediaStreamTrack so genuine silence frames flow into TEN VAD
      // (TEN VAD naturally detects the silence break instead of a mechanical mute bypass).
      if (streamRef.current) {
        for (const track of streamRef.current.getAudioTracks()) {
          track.enabled = !next;
        }
      }
      return next;
    });
  }, []);

  // Auto-pause mic while the user is filling card details or scanning/paying via UPI QR.
  useEffect(() => {
    if (paymentPaused) {
      if (!autoPausedPayment) {
        wasMutedBeforePaymentRef.current = mutedRef.current;
        setAutoPausedPayment(true);
        mutedRef.current = true;
        setMuted(true);
        inSpeechRef.current = false;
        vadVoiceStreakRef.current = 0;
        utterancePeakRmsRef.current = 0;
        capturedBytesRef.current = 0;
        setMicActive(false);
        clearPreRoll();
        if (streamRef.current) {
          for (const track of streamRef.current.getAudioTracks()) {
            track.enabled = false;
          }
        }
      }
    } else if (autoPausedPayment) {
      setAutoPausedPayment(false);
      const restoreMuted = wasMutedBeforePaymentRef.current;
      mutedRef.current = restoreMuted;
      setMuted(restoreMuted);
      if (streamRef.current) {
        for (const track of streamRef.current.getAudioTracks()) {
          track.enabled = !restoreMuted;
        }
      }
    }
  }, [autoPausedPayment, clearPreRoll, paymentPaused]);

  // Ask backend to thank the user for adding their card & confirm whether to use it via TTS.
  useEffect(() => {
    if (!cardSavedSignal || cardSavedSignal.seq <= lastCardSavedSeqRef.current) return;
    lastCardSavedSeqRef.current = cardSavedSignal.seq;
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      setTurnLock(true);
      transitionState("thinking");
      wsRef.current.send(JSON.stringify({ type: "card_saved", card: cardSavedSignal.card }));
    }
  }, [cardSavedSignal, setTurnLock, transitionState]);

  // Ask backend to verbally acknowledge payment received (UPI / Card / COD) and order placed!
  useEffect(() => {
    if (!orderPaidSignal || orderPaidSignal.seq <= lastOrderPaidSeqRef.current) return;
    lastOrderPaidSeqRef.current = orderPaidSignal.seq;
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      setTurnLock(true);
      transitionState("thinking");
      wsRef.current.send(
        JSON.stringify({
          type: "order_paid",
          order: orderPaidSignal.order,
          payment_label: orderPaidSignal.paymentLabel,
        })
      );
    }
  }, [orderPaidSignal, setTurnLock, transitionState]);

  const submitUtterance = useCallback(
    (reason: "silence" | "max_duration" | "manual") => {
      if (closedRef.current || micLockedRef.current || sttInFlightRef.current) return;
      if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;

      const bytes = capturedBytesRef.current;
      inSpeechRef.current = false;
      vadVoiceStreakRef.current = 0;
      utterancePeakRmsRef.current = 0;
      silenceLoggedRef.current = false;
      setMicActive(false);

      console.info(`[Voice] Recording stopped (reason=${reason})`);
      console.info(`[Voice] Audio buffer generated (size=${bytes} bytes, format=pcm16/${TARGET_SAMPLE_RATE}Hz)`);

      if (bytes <= 0) {
        capturedBytesRef.current = 0;
        return;
      }

      // Auto-disable barge-in once the user finishes their barge-in utterance.
      if (bargeInActiveRef.current) {
        bargeInActiveRef.current = false;
        setBargeInActive(false);
      }

      sttInFlightRef.current = true;
      setTurnLock(true);
      transitionState("thinking");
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
    if ("speechSynthesis" in window) {
      window.speechSynthesis.getVoices();
    }
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const startConvId = initialConvIdRef.current;
    const qs = startConvId ? `?conversation_id=${encodeURIComponent(startConvId)}` : "";
    const ws = new WebSocket(`${protocol}//${window.location.host}/api/voice/ws${qs}`);
    ws.binaryType = "arraybuffer";
    wsRef.current = ws;

    const handleAudioEnded = (kind: "filler" | "main") => {
      if (closedRef.current) return;
      playingKindRef.current = null;
      if (kind === "filler") {
        setIsFillerPlaying(false);
        // Filler finished completely — now play queued main TTS immediately with ZERO cutoff!
        const queued = queuedMainAudioRef.current;
        if (queued) {
          queuedMainAudioRef.current = null;
          pendingAutoEndRef.current = queued.endCall;
          void playWavRef.current?.(queued.raw, queued.blob, "main");
        } else {
          // Main audio still generating — keep mic locked & orb in thinking state
          transitionState("thinking");
        }
        return;
      }
      // Main audio finished
      if (pendingAutoEndRef.current) {
        pendingAutoEndRef.current = false;
        flushPendingEvents();
        cleanup();
        cbRef.current.onEnd();
        return;
      }
      finishPlaybackAndReactivate();
    };

    const playWav = async (raw: ArrayBuffer, blob: Blob, kind: "filler" | "main") => {
      clearFallbackTimer();
      // Only stop current source when nothing else should finish first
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

      playingKindRef.current = kind;
      if (kind === "main") {
        setIsFillerPlaying(false);
        cbRef.current.onVoiceAudioBlob?.(blob);
        setTtsError(null);
        setState("speaking");
        flushPendingEvents();
      } else {
        setIsFillerPlaying(true);
        // Keep status in thinking while filler plays softly so user knows Genie is working
        setState("thinking");
      }

      try {
        let ctx = audioCtxRef.current || playbackCtxRef.current;
        if (!ctx || ctx.state === "closed") {
          ctx = new AudioContext();
          playbackCtxRef.current = ctx;
        }
        if (ctx.state === "suspended") {
          await ctx.resume();
        }
        const audioBuffer = await ctx.decodeAudioData(raw.slice(0));
        if (closedRef.current || playingKindRef.current !== kind) return;
        const source = ctx.createBufferSource();
        source.buffer = audioBuffer;
        source.connect(ctx.destination);
        currentBufferSourceRef.current = source;
        source.onended = () => {
          if (currentBufferSourceRef.current !== source) return;
          currentBufferSourceRef.current = null;
          handleAudioEnded(kind);
        };
        source.start(0);
        return;
      } catch {
        const url = URL.createObjectURL(blob);
        currentObjectUrlRef.current = url;
        const audio = new Audio(url);
        currentAudioRef.current = audio;
        audio.onended = () => {
          if (currentAudioRef.current !== audio) return;
          handleAudioEnded(kind);
        };
        audio.onerror = () => {
          if (currentAudioRef.current !== audio) return;
          handleAudioEnded(kind);
        };
        try {
          await audio.play();
        } catch {
          handleAudioEnded(kind);
        }
      }
    };
    playWavRef.current = playWav;

    ws.onmessage = async (evt) => {
      if (evt.data instanceof ArrayBuffer) {
        const kind = incomingAudioKindRef.current;
        const rawCopy = evt.data.slice(0);
        const blob = new Blob([rawCopy.slice(0)], { type: "audio/wav" });

        if (kind === "filler") {
          // Only start filler if nothing is currently playing and main audio hasn't arrived
          if (!playingKindRef.current && !queuedMainAudioRef.current) {
            await playWav(rawCopy, blob, "filler");
          }
          return;
        }

        // Main TTS audio arrived
        if (playingKindRef.current === "filler") {
          // NEVER cut off a playing filler! Queue main audio until filler finishes cleanly.
          queuedMainAudioRef.current = {
            raw: rawCopy,
            blob,
            endCall: currentTurnEndCallRef.current,
          };
          return;
        }
        pendingAutoEndRef.current = currentTurnEndCallRef.current;
        await playWav(rawCopy, blob, "main");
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
        case "filler_start":
          incomingAudioKindRef.current = "filler";
          break;
        case "filler_end":
          incomingAudioKindRef.current = "main";
          break;
        case "status":
          if (msg.state === "thinking") {
            setTurnLock(true);
            transitionState("thinking");
          } else if (msg.state === "speaking") {
            clearSttTimeout();
            setTurnLock(true);
            if (playingKindRef.current !== "filler") {
              transitionState("speaking");
            }
          } else if (msg.state === "listening") {
            if (
              !playingKindRef.current &&
              !queuedMainAudioRef.current &&
              !currentBufferSourceRef.current &&
              !currentAudioRef.current &&
              !cancelBrowserSpeechRef.current
            ) {
              clearSttTimeout();
              setTurnLock(false);
              transitionState("listening");
            }
          }
          break;
        case "transcript":
          clearSttTimeout();
          if (msg.role === "user" && msg.text) {
            setTtsError(null);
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
        case "tts_error":
          clearSttTimeout();
          flushPendingEvents();
          const errText =
            typeof msg.message === "string" && msg.message.trim()
              ? msg.message.trim()
              : "There is an error in the TTS model. Please switch to chat mode.";
          setTtsError(errText);
          transitionState("error");
          if (msg.end_call) {
            cleanup();
            cbRef.current.onEnd();
          }
          break;
        case "tts_start":
          incomingAudioKindRef.current = "main";
          currentTurnEndCallRef.current = Boolean(msg.end_call);
          if (msg.engine === "browser" && msg.text && "speechSynthesis" in window) {
            clearFallbackTimer();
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
                if (currentTurnEndCallRef.current) {
                  cleanup();
                  cbRef.current.onEnd();
                } else {
                  finishPlaybackAndReactivate();
                }
              },
            });
          } else if (msg.engine === "browser") {
            flushPendingEvents();
            finishPlaybackAndReactivate();
          }
          break;
        case "tts_end":
          if (!playingKindRef.current && !queuedMainAudioRef.current && !currentBufferSourceRef.current && !currentAudioRef.current && !cancelBrowserSpeechRef.current) {
            clearFallbackTimer();
            fallbackFlushTimerRef.current = setTimeout(() => {
              if (
                !closedRef.current &&
                !playingKindRef.current &&
                !currentBufferSourceRef.current &&
                !currentAudioRef.current &&
                pendingEventsRef.current.length > 0
              ) {
                flushPendingEvents();
              }
            }, 300);
          }
          break;
        case "error":
          clearSttTimeout();
          flushPendingEvents();
          cbRef.current.onError(msg.message || "Voice error");
          break;
      }
    };

    ws.onerror = () => {
      if (!closedRef.current) {
        transitionState("error");
        setTurnLock(false);
        cbRef.current.onError("Could not connect voice session.");
      }
    };

    ws.onclose = (evt) => {
      setTurnLock(false);
      if (!closedRef.current) {
        if (evt.code === 4401) {
          cbRef.current.onError("Please log in again to start voice mode.");
          cbRef.current.onEnd();
        } else {
          // Unexpected disconnect — reflect error state instead of staying stuck on "Listening"
          transitionState("error");
        }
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

        // Band-limit audio to human speech range (100 Hz – 7.5 kHz) before downsampling to 16 kHz
        const highPass = audioCtx.createBiquadFilter();
        highPass.type = "highpass";
        highPass.frequency.value = HIGHPASS_CUTOFF_HZ;
        highPass.Q.value = 0.7;

        const lowPass = audioCtx.createBiquadFilter();
        lowPass.type = "lowpass";
        lowPass.frequency.value = Math.min(LOWPASS_ANTIALIAS_HZ, audioCtx.sampleRate * 0.45);
        lowPass.Q.value = 0.7;

        const zeroGain = audioCtx.createGain();
        zeroGain.gain.value = 0;

        sourceNodeRef.current = source;
        highPassRef.current = highPass;
        lowPassRef.current = lowPass;
        zeroGainRef.current = zeroGain;

        try {
          const vad = await TenVadProcessor.create(TEN_VAD_NEAR_THRESHOLD);
          if (closedRef.current) {
            vad.destroy();
            return;
          }
          tenVadRef.current = vad;
          console.info("[Voice] TEN VAD (WASM) initialized successfully");
        } catch (vadErr) {
          console.warn("[Voice] TEN VAD unavailable, falling back to RMS:", vadErr);
        }

        const handleAudioChunk = (input: Float32Array) => {
          // Do NOT bypass on mute: muted track feeds genuine silence straight into TEN VAD.
          if (closedRef.current || micLockedRef.current) return;
          if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;

          const now = performance.now();
          if (now < echoGuardUntilRef.current) return;

          let sumSq = 0;
          for (let i = 0; i < input.length; i++) {
            sumSq += input[i] * input[i];
          }
          const chunkRms = Math.sqrt(sumSq / input.length);

          if (now - lastLevelUpdateRef.current > 65) {
            lastLevelUpdateRef.current = now;
            setMicLevel(Math.min(1, chunkRms * 18));
          }

          // Do NOT decay noiseFloorRef while muted (prevents false triggers right after unmute)
          if (!inSpeechRef.current && !mutedRef.current) {
            const nextFloor = noiseFloorRef.current * 0.92 + chunkRms * 0.08;
            noiseFloorRef.current = Math.min(MAX_NOISE_FLOOR, nextFloor);
          }

          const ambientGate = Math.min(
            MAX_SPEECH_RMS_THRESHOLD,
            Math.max(BASE_SPEECH_RMS_THRESHOLD, noiseFloorRef.current * 2.5)
          );

          const pcm16 = downsampleToInt16(input, audioCtx.sampleRate, TARGET_SAMPLE_RATE);

          let speechDetectedInChunk = false;
          let peakFrameRms = chunkRms;
          let maxProb = 0;
          const tenVad = tenVadRef.current;

          if (tenVad) {
            const frames = tenVad.processChunk(pcm16);
            for (const f of frames) {
              const gate = inSpeechRef.current
                ? Math.max(
                    ambientGate,
                    Math.min(NEAR_SPEAKER_PEAK_CAP, utterancePeakRmsRef.current * NEAR_SPEAKER_PEAK_RATIO)
                  )
                : ambientGate;

              if (f.probability > maxProb) maxProb = f.probability;
              if (f.rms > peakFrameRms) peakFrameRms = f.rms;

              const isCloseVoiceFrame =
                f.isVoice && f.probability >= TEN_VAD_NEAR_THRESHOLD && f.rms >= gate;

              if (isCloseVoiceFrame) {
                vadVoiceStreakRef.current = Math.min(TEN_VAD_START_FRAMES, vadVoiceStreakRef.current + 1);
                if (vadVoiceStreakRef.current >= TEN_VAD_START_FRAMES) {
                  speechDetectedInChunk = true;
                  lastVoiceAtRef.current = now;
                  if (inSpeechRef.current) {
                    utterancePeakRmsRef.current = Math.max(f.rms, utterancePeakRmsRef.current * 0.992);
                  }
                }
              } else {
                // Leaky decrement prevents a single dipped consonant from resetting speech onset
                vadVoiceStreakRef.current = Math.max(0, vadVoiceStreakRef.current - 1);
              }
            }
          } else {
            const gate = inSpeechRef.current
              ? Math.max(
                  ambientGate,
                  Math.min(NEAR_SPEAKER_PEAK_CAP, utterancePeakRmsRef.current * NEAR_SPEAKER_PEAK_RATIO)
                )
              : ambientGate;
            if (chunkRms >= gate) {
              speechDetectedInChunk = true;
              lastVoiceAtRef.current = now;
            }
          }

          if (speechDetectedInChunk && !inSpeechRef.current) {
            inSpeechRef.current = true;
            silenceLoggedRef.current = false;
            speechStartedAtRef.current = now;
            utterancePeakRmsRef.current = peakFrameRms;
            capturedBytesRef.current = 0;
            setMicActive(true);
            console.info(
              tenVad
                ? `[Voice] Close human speech start (prob=${maxProb.toFixed(3)}, rms=${peakFrameRms.toFixed(4)})`
                : `[Voice] Speech start (rms=${peakFrameRms.toFixed(4)})`
            );
            for (const buf of preRollRef.current) {
              wsRef.current.send(buf);
              capturedBytesRef.current += buf.byteLength;
            }
            clearPreRoll();
          }

          if (inSpeechRef.current) {
            wsRef.current.send(pcm16.buffer);
            capturedBytesRef.current += pcm16.buffer.byteLength;

            const elapsedMs = now - speechStartedAtRef.current;
            const silenceMs = now - lastVoiceAtRef.current;

            if (silenceMs >= 420 && !silenceLoggedRef.current) {
              silenceLoggedRef.current = true;
              console.info(
                `[Voice] Silence detected (silenceMs=${Math.round(silenceMs)}, elapsedMs=${Math.round(elapsedMs)})`
              );
            } else if (silenceMs < 200) {
              silenceLoggedRef.current = false;
            }

            if (silenceMs >= SILENCE_MS_TO_END) {
              if (elapsedMs >= MIN_SPEECH_MS) {
                submitUtterance("silence");
              } else {
                inSpeechRef.current = false;
                vadVoiceStreakRef.current = 0;
                utterancePeakRmsRef.current = 0;
                setMicActive(false);
                capturedBytesRef.current = 0;
              }
            } else if (elapsedMs >= MAX_UTTERANCE_MS) {
              submitUtterance("max_duration");
            }
          } else {
            // Exact byte-based 320 ms rolling pre-roll regardless of hardware sample rate
            preRollRef.current.push(pcm16.buffer);
            preRollBytesRef.current += pcm16.buffer.byteLength;
            while (preRollBytesRef.current > PRE_ROLL_MAX_BYTES && preRollRef.current.length > 1) {
              const removed = preRollRef.current.shift();
              if (removed) preRollBytesRef.current -= removed.byteLength;
            }
          }
        };

        source.connect(highPass);
        highPass.connect(lowPass);

        // Prefer off-main-thread AudioWorkletNode; fall back cleanly to ScriptProcessorNode
        let workletReady = false;
        if (audioCtx.audioWorklet) {
          try {
            await audioCtx.audioWorklet.addModule("/vad/pcm-worklet.js");
            if (closedRef.current) return;
            const worklet = new AudioWorkletNode(audioCtx, "pcm-capture-processor");
            worklet.port.onmessage = (ev: MessageEvent<Float32Array>) => {
              if (ev.data) handleAudioChunk(ev.data);
            };
            workletNodeRef.current = worklet;
            lowPass.connect(worklet);
            worklet.connect(zeroGain);
            zeroGain.connect(audioCtx.destination);
            workletReady = true;
          } catch (workletErr) {
            console.warn("[Voice] AudioWorklet unavailable, falling back to ScriptProcessor:", workletErr);
          }
        }

        if (!workletReady) {
          const processor = audioCtx.createScriptProcessor(2048, 1, 1);
          processorRef.current = processor;
          processor.onaudioprocess = (e) => handleAudioChunk(e.inputBuffer.getChannelData(0));
          lowPass.connect(processor);
          processor.connect(zeroGain);
          zeroGain.connect(audioCtx.destination);
        }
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
    <VoiceStage
      phase={state}
      level={micLevel}
      vadActive={micActive}
      muted={muted}
      micPausedReason={autoPausedPayment ? "Mic paused during payment" : null}
      bargeInActive={bargeInActive}
      theme={theme}
      onToggleTheme={onToggleTheme}
      panels={panels}
      active={active}
      onSelect={onSelect}
      cartCount={cartCount}
      chat={chat}
      onToggleMute={toggleMute}
      onEnd={handleEnd}
      onSend={state === "listening" && micActive ? flushUtteranceNow : undefined}
      onBargeIn={state === "speaking" || isFillerPlaying ? handleBargeIn : undefined}
      ttsError={ttsError}
    />
  );
}
