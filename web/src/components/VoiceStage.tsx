import { type ReactNode, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { MessageSquare, Mic, MicOff, PhoneOff, Send, Square, X } from "lucide-react";

export type VoicePhase = "connecting" | "listening" | "thinking" | "speaking" | "error";
export type PanelKey = "dishes" | "cart" | "checkout" | "order";

const TABS: Record<PanelKey, string> = {
  dishes: "Dishes",
  cart: "Cart",
  checkout: "Checkout",
  order: "Order",
};

const STATUS: Record<VoicePhase, string> = {
  connecting: "Connecting…",
  listening: "Listening",
  thinking: "Thinking…",
  speaking: "Genie is speaking",
  error: "Connection lost. End the call and start again.",
};

interface Props {
  phase: VoicePhase;
  level: number; // mic level, 0 to 1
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

  const keys = (Object.keys(TABS) as PanelKey[]).filter((k) => p.panels[k]);
  const shown = keys.includes(p.active) ? p.active : keys[0];
  const off = p.muted || p.phase === "error";
  const level = off ? 0 : Math.min(Math.max(p.level, 0), 1);
  const busy = p.phase === "thinking" || p.phase === "speaking";
  const round = "grid h-12 w-12 place-items-center rounded-full";

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Voice ordering"
      className="fixed inset-0 z-50 flex flex-col bg-slate-50"
    >
      <header className="flex items-center gap-2 px-4 py-3">
        <nav className="flex flex-1 gap-1 overflow-x-auto">
          {keys.map((k) => (
            <button
              key={k}
              type="button"
              onClick={() => p.onSelect(k)}
              aria-pressed={k === shown}
              className={`shrink-0 rounded-full px-4 py-2 text-sm font-medium focus:outline-none focus:ring-2 focus:ring-orange-500 ${
                k === shown ? "bg-slate-900 text-white" : "text-slate-600 hover:bg-slate-200"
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
          aria-label="Show chat"
          className="rounded-full border border-slate-200 bg-white p-2.5 text-slate-600 hover:text-[#c2410c] focus:outline-none focus:ring-2 focus:ring-orange-500"
        >
          <MessageSquare size={18} />
        </button>
      </header>

      <main className="flex-1 overflow-y-auto px-4 pb-6">
        <div className="mx-auto max-w-4xl">
          {shown ? (
            p.panels[shown]
          ) : (
            <div className="pt-[18vh] text-center">
              <h2 className="text-2xl font-semibold text-slate-900">What are you craving?</h2>
              <p className="mt-2 text-slate-500">Try saying “veg dosa under ₹200”.</p>
            </div>
          )}
        </div>
      </main>

      <footer className="border-t border-slate-200 bg-white px-4 pt-5 pb-[max(1rem,env(safe-area-inset-bottom))]">
        <div className="mx-auto grid max-w-xs grid-cols-3 items-center justify-items-center">
          <button
            type="button"
            onClick={p.onToggleMute}
            aria-label={p.muted ? "Unmute" : "Mute"}
            className={`${round} bg-slate-100 text-slate-700 hover:bg-slate-200 focus:outline-none focus:ring-2 focus:ring-orange-500`}
          >
            {p.muted ? <MicOff size={20} /> : <Mic size={20} />}
          </button>
          <div aria-hidden className="relative grid h-20 w-20 place-items-center">
            <span
              className={`absolute inset-0 rounded-full transition-transform duration-100 motion-reduce:hidden ${
                off ? "bg-slate-200" : "bg-orange-200"
              }`}
              style={{ transform: `scale(${1 + level * 0.35})` }}
            />
            <span
              className={`relative h-14 w-14 rounded-full ${off ? "bg-slate-400" : "bg-[#c2410c]"} ${
                busy ? "motion-safe:animate-pulse" : ""
              }`}
            />
          </div>
          <button
            type="button"
            onClick={p.onEnd}
            aria-label="End call"
            className={`${round} bg-red-600 text-white hover:bg-red-700 focus:outline-none focus:ring-2 focus:ring-red-500`}
          >
            <PhoneOff size={20} />
          </button>
        </div>
        <p role="status" className="mt-3 text-center text-sm text-slate-600">
          {p.muted && p.phase === "listening" ? "Muted" : STATUS[p.phase]}
        </p>
        {(p.onSend || p.onStop) && (
          <div className="mt-3 flex justify-center gap-2">
            {p.onSend && (
              <button
                type="button"
                onClick={p.onSend}
                className="flex items-center gap-2 rounded-full bg-[#c2410c] px-4 py-2 text-sm text-white hover:bg-[#9a3412] focus:outline-none focus:ring-2 focus:ring-orange-500"
              >
                <Send size={16} /> Send
              </button>
            )}
            {p.onStop && (
              <button
                type="button"
                onClick={p.onStop}
                className="flex items-center gap-2 rounded-full border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-orange-500"
              >
                <Square size={16} /> Stop narration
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
            <h2 className="font-semibold text-slate-900">Chat</h2>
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
