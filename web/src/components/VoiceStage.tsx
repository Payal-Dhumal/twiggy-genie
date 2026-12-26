import { type ReactNode, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ArrowLeft, MessageSquare, Mic, MicOff, Send, Square, X } from "lucide-react";

export type VoicePhase = "connecting" | "listening" | "thinking" | "speaking" | "error";
export type PanelKey = "dishes" | "cart" | "checkout" | "order";

const TABS: Record<PanelKey, string> = {
  dishes: "Dishes",
  cart: "Cart",
  checkout: "Checkout",
  order: "Track Order",
};

const STATUS: Record<VoicePhase, string> = {
  connecting: "Starting Genie voice…",
  listening: "Listening — speak anytime",
  thinking: "Genie is thinking…",
  speaking: "Genie is speaking",
  error: "Connection lost. Return to chat and try again.",
};

interface Props {
  phase: VoicePhase;
  level: number; // mic level, 0 to 1
  vadActive?: boolean;
  vadEngine?: "ten" | "rms";
  muted: boolean;
  panels: Partial<Record<PanelKey, ReactNode>>;
  active: PanelKey;
  onSelect: (key: PanelKey) => void;
  cartCount?: number;
  chat: ReactNode;
  onToggleMute: () => void;
  onEnd: () => void;
  onSend?: () => void; // pass only when the button should show
  onStop?: () => void; // pass only when the button should show
}

export default function VoiceStage(p: Props) {
  const [chatOpen, setChatOpen] = useState(false);
  const mainRef = useRef<HTMLElement>(null);

  // Block keyboard and screen reader access to the app behind the overlay.
  useEffect(() => {
    const root = document.getElementById("root");
    root?.setAttribute("inert", "");
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setChatOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => {
      root?.removeAttribute("inert");
      window.removeEventListener("keydown", onKey);
    };
  }, []);

  // Scroll the active panel to the top when auto-switching to tracking / checkout
  useEffect(() => {
    if (p.active === "order" || p.active === "checkout") {
      mainRef.current?.scrollTo({ top: 0, behavior: "smooth" });
    }
  }, [p.active]);

  const keys = (Object.keys(TABS) as PanelKey[]).filter((k) => p.panels[k]);
  const shown = keys.includes(p.active) ? p.active : keys[0];
  const off = p.muted || p.phase === "error";
  const level = off ? 0 : Math.min(Math.max(p.level, 0), 1);
  const isHearing = !off && p.phase === "listening" && Boolean(p.vadActive);
  const isThinking = p.phase === "thinking";
  const isSpeaking = p.phase === "speaking";
  const isConnecting = p.phase === "connecting";

  const orbGradient = off
    ? "from-slate-300 via-slate-400 to-slate-500"
    : isSpeaking
    ? "from-orange-400 via-[#ea580c] to-amber-500"
    : isThinking
    ? "from-amber-400 via-orange-500 to-rose-500"
    : isHearing
    ? "from-emerald-400 via-teal-500 to-orange-500"
    : "from-orange-400 via-[#c2410c] to-amber-500";

  const barMultipliers = [0.55, 0.9, 1.0, 0.85, 0.5];

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Voice ordering"
      className="fixed inset-0 z-50 flex flex-col bg-gradient-to-b from-slate-50 via-white to-orange-50/40"
    >
      <header className="flex items-center gap-2 border-b border-slate-200/70 bg-white/80 px-4 py-3 backdrop-blur">
        <nav className="flex flex-1 gap-1.5 overflow-x-auto">
          {keys.map((k) => (
            <button
              key={k}
              type="button"
              onClick={() => p.onSelect(k)}
              aria-pressed={k === shown}
              className={`shrink-0 rounded-full px-4 py-2 text-sm font-medium transition focus:outline-none focus:ring-2 focus:ring-orange-500 ${
                k === shown
                  ? "bg-slate-900 text-white shadow-sm"
                  : "text-slate-600 hover:bg-slate-100"
              }`}
            >
              {TABS[k]}
              {k === "cart" && p.cartCount ? ` (${p.cartCount})` : ""}
            </button>
          ))}
        </nav>
        <button
          type="button"
          onClick={() => setChatOpen(true)}
          aria-label="Show transcript"
          title="Show chat transcript"
          className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-600 transition hover:border-orange-200 hover:text-[#c2410c] focus:outline-none focus:ring-2 focus:ring-orange-500"
        >
          <MessageSquare size={15} />
          <span className="hidden sm:inline">Transcript</span>
        </button>
      </header>

      <main ref={mainRef} className="flex-1 overflow-y-auto px-4 py-5">
        <div className="mx-auto max-w-4xl">
          {shown ? (
            p.panels[shown]
          ) : (
            <div className="pt-[16vh] text-center">
              <div className="mx-auto mb-3 inline-flex items-center gap-1.5 rounded-full bg-orange-50 px-3 py-1 text-xs font-medium text-[#c2410c]">
                Voice Assistant Ready
              </div>
              <h2 className="text-2xl font-semibold tracking-tight text-slate-900 sm:text-3xl">
                What are you craving?
              </h2>
              <p className="mt-2 text-sm text-slate-500">
                Try saying “veg dosa under ₹200” or “order my last dish”.
              </p>
            </div>
          )}
        </div>
      </main>

      <footer className="border-t border-slate-200/80 bg-white/95 px-4 pt-5 pb-[max(1rem,env(safe-area-inset-bottom))] shadow-[0_-8px_30px_-15px_rgba(15,23,42,0.12)] backdrop-blur">
        <div className="mx-auto grid max-w-md grid-cols-3 items-center justify-items-center gap-2">
          {/* Mute toggle */}
          <button
            type="button"
            onClick={p.onToggleMute}
            aria-label={p.muted ? "Unmute microphone" : "Mute microphone"}
            aria-pressed={p.muted}
            className={`inline-flex h-12 items-center gap-2 rounded-full border px-4 text-xs font-medium transition focus:outline-none focus:ring-2 focus:ring-orange-500 ${
              p.muted
                ? "border-amber-300 bg-amber-50 text-amber-800 hover:bg-amber-100"
                : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
            }`}
          >
            {p.muted ? <MicOff size={18} /> : <Mic size={18} />}
            <span className="hidden sm:inline">{p.muted ? "Muted" : "Mute"}</span>
          </button>

          {/* Animated Genie voice orb */}
          <div aria-hidden className="relative grid h-24 w-24 place-items-center">
            {/* Soft outer breathing glow */}
            {!off && (
              <span
                className={`absolute inset-1 rounded-full bg-gradient-to-tr blur-md transition-opacity duration-300 ${
                  isHearing
                    ? "from-emerald-300/70 to-orange-300/60 opacity-100"
                    : isSpeaking
                    ? "from-orange-400/70 to-amber-300/70 voice-orb-breathe"
                    : "from-orange-300/45 to-amber-200/45 voice-orb-breathe"
                }`}
              />
            )}

            {/* Expanding concentric ripples during active speech / Genie speaking */}
            {!off && (isSpeaking || isHearing) && (
              <>
                <span
                  className={`absolute h-16 w-16 rounded-full border-2 voice-orb-ripple ${
                    isHearing ? "border-emerald-400/70" : "border-orange-400/70"
                  }`}
                />
                <span
                  className={`absolute h-16 w-16 rounded-full border voice-orb-ripple ${
                    isHearing ? "border-teal-300/60" : "border-amber-400/60"
                  }`}
                  style={{ animationDelay: "0.7s" }}
                />
              </>
            )}

            {/* Rotating conic shimmer ring while thinking / connecting */}
            {(isThinking || isConnecting) && (
              <span
                className="voice-orb-spin absolute h-[74px] w-[74px] rounded-full p-[3px]"
                style={{
                  background:
                    "conic-gradient(from 0deg, transparent 0deg, #f97316 140deg, #f59e0b 240deg, transparent 360deg)",
                  WebkitMask:
                    "radial-gradient(farthest-side, transparent calc(100% - 3px), #000 calc(100% - 2px))",
                  mask:
                    "radial-gradient(farthest-side, transparent calc(100% - 3px), #000 calc(100% - 2px))",
                }}
              />
            )}

            {/* Live mic energy ring */}
            <span
              className={`absolute h-16 w-16 rounded-full transition-transform duration-100 ${
                off ? "bg-slate-200" : isHearing ? "bg-emerald-200/80" : "bg-orange-200/70"
              }`}
              style={{ transform: `scale(${1 + level * 0.42})` }}
            />

            {/* Core glowing orb with 5-bar animated waveform */}
            <div
              className={`relative flex h-16 w-16 items-center justify-center gap-[3px] rounded-full bg-gradient-to-br shadow-lg transition-transform duration-150 ${orbGradient} ${
                isHearing ? "scale-105" : isSpeaking ? "scale-[1.03]" : ""
              }`}
            >
              {barMultipliers.map((mult, idx) => {
                const heightPx = off
                  ? 5
                  : isSpeaking
                  ? 26 * mult
                  : isHearing
                  ? Math.max(8, Math.min(28, (10 + level * 26) * mult))
                  : isThinking
                  ? 14 * mult
                  : Math.max(6, Math.min(18, (6 + level * 18) * mult));
                return (
                  <span
                    key={idx}
                    className={`w-[3.5px] rounded-full bg-white/95 transition-all duration-100 ${
                      isSpeaking || isThinking ? "voice-eq-bar" : ""
                    }`}
                    style={{
                      height: `${Math.round(heightPx)}px`,
                      animationDelay: `${idx * 110}ms`,
                      animationDuration: isThinking ? "1.15s" : "0.7s",
                    }}
                  />
                );
              })}
            </div>
          </div>

          {/* Calm, relevant Exit Voice / Back to Chat button (replaces harsh red hang-up button) */}
          <button
            type="button"
            onClick={p.onEnd}
            aria-label="Back to chat"
            className="inline-flex h-12 items-center gap-1.5 rounded-full border border-slate-200 bg-slate-900 px-4 text-xs font-medium text-white shadow-sm transition hover:bg-slate-800 focus:outline-none focus:ring-2 focus:ring-orange-500"
          >
            <ArrowLeft size={16} />
            <span>Back to chat</span>
          </button>
        </div>

        <div className="mt-2.5 flex flex-wrap items-center justify-center gap-2">
          <p role="status" className="text-center text-sm font-medium text-slate-700">
            {p.muted && p.phase === "listening"
              ? "Microphone muted"
              : isHearing
              ? "Hearing you…"
              : STATUS[p.phase]}
          </p>
          {p.vadEngine && !off && p.phase === "listening" && (
            <span
              className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${
                isHearing
                  ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200"
                  : "bg-slate-100 text-slate-500"
              }`}
            >
              {p.vadEngine === "ten" ? "TEN VAD" : "RMS VAD"}
            </span>
          )}
        </div>

        {(p.onSend || p.onStop) && (
          <div className="mt-3 flex justify-center gap-2">
            {p.onSend && (
              <button
                type="button"
                onClick={p.onSend}
                className="flex items-center gap-2 rounded-full bg-[#c2410c] px-4 py-2 text-xs font-medium text-white shadow-sm transition hover:bg-[#9a3412] focus:outline-none focus:ring-2 focus:ring-orange-500"
              >
                <Send size={14} /> Send now
              </button>
            )}
            {p.onStop && (
              <button
                type="button"
                onClick={p.onStop}
                className="flex items-center gap-2 rounded-full border border-slate-300 bg-white px-4 py-2 text-xs font-medium text-slate-700 transition hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-orange-500"
              >
                <Square size={14} /> Interrupt
              </button>
            )}
          </div>
        )}
      </footer>

      {chatOpen && (
        <aside
          aria-label="Chat"
          className="absolute inset-y-0 right-0 flex w-full max-w-md flex-col border-l border-slate-200 bg-white shadow-xl"
        >
          <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3">
            <h2 className="font-semibold text-slate-900">Chat Transcript</h2>
            <button
              type="button"
              autoFocus
              onClick={() => setChatOpen(false)}
              aria-label="Hide chat"
              className="rounded-lg p-2 text-slate-600 hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-orange-500"
            >
              <X size={18} />
            </button>
          </div>
          <div className="flex-1 overflow-y-auto p-4">{p.chat}</div>
        </aside>
      )}
    </div>,
    document.body
  );
}
