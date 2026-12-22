import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  Send,
  ShoppingBag,
  Sparkles,
  Trash2,
} from "lucide-react";
import { api, streamChat } from "../api";
import type { Cart, ChatMessage, Order, PreviewOrder, Profile, ToolTraceItem } from "../types";
import { OrderTracker } from "./OrderTracker";
import { SafeMarkdown } from "./SafeMarkdown";

interface DishOption {
  id: string;
  name: string;
  price: number;
  spice_level: number;
  rating: number;
  allergens?: string[];
  veg_type?: string;
}

interface RestaurantOption {
  id: string;
  name: string;
  rating: number;
  eta_minutes: number;
  is_open: boolean;
  dishes: DishOption[];
}

function extractOptionsFromTrace(trace?: ToolTraceItem[], assistantContent?: string): RestaurantOption[] {
  if (!trace || !trace.length) return [];
  const replyLower = (assistantContent || "").toLowerCase();

  // Gather all restaurants/dishes returned by successful search_restaurants / get_menu calls
  const allRestaurants: RestaurantOption[] = [];
  for (let i = trace.length - 1; i >= 0; i--) {
    const t = trace[i];
    if (!t.ok || !t.result || typeof t.result !== "object") continue;
    const res = t.result as Record<string, any>;
    if (t.name === "search_restaurants" && Array.isArray(res.restaurants)) {
      for (const r of res.restaurants) {
        if (r && r.is_open && Array.isArray(r.matching_dishes) && r.matching_dishes.length > 0) {
          allRestaurants.push({
            id: r.id,
            name: r.name,
            rating: r.rating,
            eta_minutes: r.eta_minutes,
            is_open: Boolean(r.is_open),
            dishes: r.matching_dishes,
          });
        }
      }
      break;
    }
    if (t.name === "get_menu" && Array.isArray(res.dishes) && res.dishes.length > 0) {
      allRestaurants.push({
        id: res.restaurant_id,
        name: res.restaurant_name,
        rating: res.rating,
        eta_minutes: res.eta_minutes,
        is_open: Boolean(res.is_open),
        dishes: res.dishes,
      });
      break;
    }
  }

  // Only keep restaurants AND dishes that the assistant actually mentioned in its reply
  if (!replyLower.trim()) return [];
  const relevant: RestaurantOption[] = [];
  const seenRestIds = new Set<string>();

  for (const r of allRestaurants) {
    if (seenRestIds.has(r.id)) continue;
    if (!replyLower.includes(r.name.toLowerCase())) continue;

    const seenDishNames = new Set<string>();
    const matchedDishes: DishOption[] = [];
    for (const d of r.dishes) {
      const nameLow = d.name.toLowerCase();
      if (!replyLower.includes(nameLow)) continue;
      const dedupeKey = `${nameLow}|${d.price}`;
      if (seenDishNames.has(dedupeKey)) continue;
      seenDishNames.add(dedupeKey);
      matchedDishes.push(d);
    }

    if (matchedDishes.length > 0) {
      seenRestIds.add(r.id);
      relevant.push({ ...r, dishes: matchedDishes });
    }
  }

  return relevant;
}

function QuickSelectCards({
  options,
  disabled,
  onSelect,
}: {
  options: RestaurantOption[];
  disabled: boolean;
  onSelect: (rest: RestaurantOption, dish: DishOption) => void;
}) {
  if (!options.length) return null;
  return (
    <div className="mt-3 space-y-2">
      <div className="text-[11px] font-medium text-slate-500 uppercase tracking-wide">
        Click an option to order
      </div>
      <div className="grid gap-2">
        {options.map((r) => (
          <div key={r.id} className="rounded-xl border border-slate-200 bg-white p-2.5 space-y-1.5">
            <div className="flex items-center justify-between text-xs">
              <span className="font-semibold text-slate-900">{r.name}</span>
              <span className="text-slate-500">
                ★ {r.rating} · {r.eta_minutes} min
              </span>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {r.dishes.map((d) => (
                <button
                  key={d.id}
                  type="button"
                  disabled={disabled}
                  onClick={() => onSelect(r, d)}
                  className="text-left px-2.5 py-1.5 rounded-lg border border-orange-200 bg-orange-50/60 hover:bg-orange-100 hover:border-twiggy-500 transition text-xs disabled:opacity-50"
                >
                  <span className="font-medium text-slate-800">{d.name}</span>
                  <span className="ml-1.5 font-semibold text-twiggy-700">₹{d.price}</span>
                </button>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function ToolTraceBlock({ trace }: { trace: ToolTraceItem[] }) {
  const [open, setOpen] = useState(false);
  if (!trace.length) return null;
  return (
    <div className="mt-2 rounded-lg border border-slate-200 bg-slate-50 text-xs">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="w-full flex items-center gap-1.5 px-2.5 py-1.5 text-slate-600 hover:text-slate-900 font-medium"
      >
        {open ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
        {trace.length} tool call{trace.length === 1 ? "" : "s"}
      </button>
      {open && (
        <div className="border-t border-slate-200 divide-y divide-slate-200">
          {trace.map((t, i) => (
            <div key={i} className="p-2 space-y-1">
              <div className="flex items-center gap-2">
                <span className="font-mono font-semibold text-slate-800">{t.name}</span>
                {t.ok !== undefined && (
                  <span
                    className={`px-1.5 py-0.5 rounded text-[10px] font-medium ${
                      t.ok ? "bg-emerald-100 text-emerald-700" : "bg-red-100 text-red-700"
                    }`}
                  >
                    {t.ok ? "ok" : "blocked"}
                  </span>
                )}
              </div>
              <pre className="text-[11px] text-slate-600 overflow-x-auto whitespace-pre-wrap">
                {JSON.stringify(t.arguments, null, 2)}
              </pre>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function ChatView({ profile }: { profile: Profile }) {
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [cart, setCart] = useState<Cart | null>(null);
  const [preview, setPreview] = useState<PreviewOrder | null>(null);
  const [orders, setOrders] = useState<Order[]>([]);
  const [error, setError] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api.getCart().then(setCart).catch(() => {});
    api.listOrders().then(setOrders).catch(() => {});
  }, []);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, preview, busy]);

  const sendTurn = async (opts: {
    message: string;
    confirm_button?: boolean;
    cancel_preview?: boolean;
  }) => {
    if (busy) return;
    setError(null);
    setBusy(true);

    const userMsg: ChatMessage = {
      id: `u-${Date.now()}`,
      role: "user",
      content: opts.message,
    };
    const asstId = `a-${Date.now()}`;
    const asstMsg: ChatMessage = {
      id: asstId,
      role: "assistant",
      content: "",
      tool_trace: [],
    };
    setMessages((prev) => [...prev, userMsg, asstMsg]);

    let trace: ToolTraceItem[] = [];
    let accText = "";

    await streamChat(
      {
        message: opts.message,
        conversation_id: conversationId,
        confirm_button: opts.confirm_button,
        cancel_preview: opts.cancel_preview,
      },
      {
        onToken: (text) => {
          accText += text;
          setMessages((prev) =>
            prev.map((m) => (m.id === asstId ? { ...m, content: accText } : m))
          );
        },
        onToolStart: (item) => {
          trace = [...trace, { name: item.name, arguments: item.arguments }];
          setMessages((prev) =>
            prev.map((m) => (m.id === asstId ? { ...m, tool_trace: [...trace] } : m))
          );
        },
        onToolResult: (item) => {
          // Match last unfinished trace entry with same name
          const idx = [...trace].reverse().findIndex((t) => t.name === item.name && t.ok === undefined);
          if (idx !== -1) {
            const realIdx = trace.length - 1 - idx;
            trace[realIdx] = { ...trace[realIdx], ok: item.ok, result: item.result };
          } else {
            trace = [...trace, item];
          }
          setMessages((prev) =>
            prev.map((m) => (m.id === asstId ? { ...m, tool_trace: [...trace] } : m))
          );
        },
        onCart: (c) => setCart(c),
        onPreview: (p) => {
          const candidate = p as PreviewOrder | null | undefined;
          if (candidate && typeof candidate === "object" && candidate.confirmation_id && Array.isArray(candidate.items)) {
            setPreview(candidate);
          } else {
            setPreview(null);
          }
        },
        onOrderStatus: (o) => {
          if (o && Array.isArray(o.timeline) && Array.isArray(o.items)) {
            setOrders((prev) => {
              const rest = prev.filter((x) => x.order_id !== o.order_id);
              return [o, ...rest];
            });
          } else {
            api.listOrders().then(setOrders).catch(() => {});
          }
        },
        onError: (msg) => setError(msg),
        onDone: (meta) => {
          if (typeof meta.conversation_id === "string") {
            setConversationId(meta.conversation_id);
          }
          setMessages((prev) =>
            prev.map((m) => (m.id === asstId ? { ...m, meta: meta as any } : m))
          );
        },
      }
    );

    setBusy(false);
    // Refresh cart/orders cleanly
    api.getCart().then(setCart).catch(() => {});
    api.listOrders().then(setOrders).catch(() => {});
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = input.trim();
    if (!trimmed) return;
    setInput("");
    sendTurn({ message: trimmed });
  };

  const handleClearCart = async () => {
    try {
      const c = await api.clearCart();
      setCart(c);
      setPreview(null);
    } catch {
      // ignore
    }
  };

  const handleCancelOrder = async (orderId: string) => {
    try {
      await api.cancelOrder(orderId);
      const updated = await api.listOrders();
      setOrders(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not cancel order");
    }
  };

  const newChat = () => {
    setConversationId(null);
    setMessages([]);
    setPreview(null);
    setError(null);
  };

  return (
    <div className="max-w-7xl mx-auto p-3 sm:p-4 grid lg:grid-cols-3 gap-4 h-[calc(100vh-4rem)]">
      {/* Main Chat Column */}
      <div className="lg:col-span-2 flex flex-col bg-white rounded-2xl border border-slate-200 overflow-hidden min-h-0">
        <div className="px-4 py-3 border-b border-slate-200 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Sparkles className="w-4 h-4 text-twiggy-500" />
            <span className="font-semibold text-sm">Genie Chat</span>
            <span className="text-xs px-2 py-0.5 rounded-full bg-orange-50 text-twiggy-700 font-medium">
              {profile.city} · {profile.diet}
            </span>
            {profile.allergens.length > 0 && (
              <span className="text-xs px-2 py-0.5 rounded-full bg-red-50 text-red-700 font-medium hidden sm:inline">
                no {profile.allergens.join(", ")}
              </span>
            )}
          </div>
          <button
            type="button"
            onClick={newChat}
            className="text-xs text-slate-500 hover:text-slate-900 font-medium"
          >
            New chat
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          {messages.length === 0 && (
            <div className="h-full flex flex-col items-center justify-center text-center px-4 text-slate-500">
              <div className="w-12 h-12 rounded-2xl bg-orange-50 text-twiggy-500 flex items-center justify-center mb-3">
                <Sparkles className="w-6 h-6" />
              </div>
              <p className="text-sm font-medium text-slate-700">What are you craving today?</p>
              <p className="text-xs mt-1 max-w-sm">
                Your diet and allergen limits are enforced in server code on every search, cart change, and order.
              </p>
              <div className="mt-4 flex flex-wrap gap-2 justify-center">
                {[
                  "Spicy veg under ₹300 in 30 mins",
                  "Find me a high-rated biryani",
                  "Something light for dinner",
                ].map((s) => (
                  <button
                    key={s}
                    type="button"
                    onClick={() => sendTurn({ message: s })}
                    className="text-xs px-3 py-1.5 rounded-full border border-slate-200 hover:border-twiggy-500 hover:text-twiggy-600 transition"
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((m) => (
            <div key={m.id} className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
              <div
                className={`max-w-[85%] rounded-2xl px-4 py-3 text-sm break-words ${
                  m.role === "user"
                    ? "bg-twiggy-500 text-white shadow-sm whitespace-pre-wrap"
                    : "bg-slate-50 text-slate-800 border border-slate-200 shadow-sm"
                }`}
              >
                {m.role === "assistant" ? (
                  m.content ? (
                    <SafeMarkdown content={m.content} />
                  ) : busy ? (
                    <span className="text-slate-400">Thinking...</span>
                  ) : null
                ) : (
                  m.content
                )}
                {m.role === "assistant" && m.tool_trace && (
                  <QuickSelectCards
                    options={extractOptionsFromTrace(m.tool_trace, m.content)}
                    disabled={busy}
                    onSelect={(rest, dish) =>
                      sendTurn({
                        message: `Add 1x ${dish.name} from ${rest.name} (dish ${dish.id}) to my cart and show me the preview`,
                      })
                    }
                  />
                )}
                {m.role === "assistant" && m.tool_trace && <ToolTraceBlock trace={m.tool_trace} />}
                {m.role === "assistant" && m.meta?.tool_calls !== undefined && (
                  <div className="mt-1.5 text-[10px] text-slate-400">
                    {m.meta.tool_calls} tools · {m.meta.latency_ms ?? 0}ms
                    {m.meta.cost_usd ? ` · $${m.meta.cost_usd.toFixed(5)}` : ""}
                  </div>
                )}
              </div>
            </div>
          ))}

          {preview && preview.confirmation_id && Array.isArray(preview.items) && (
            <div className="rounded-xl border-2 border-twiggy-500 bg-orange-50/60 p-4 space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-bold text-slate-900">Order Preview — {preview.restaurant_name}</h3>
                <span className="text-xs font-medium text-twiggy-700">ETA {preview.eta_minutes} min</span>
              </div>
              <div className="text-xs text-slate-600 space-y-1">
                {preview.items.map((it) => (
                  <div key={it.dish_id} className="flex justify-between">
                    <span>
                      {it.quantity}× {it.name}
                    </span>
                    <span className="font-medium">₹{it.line_total}</span>
                  </div>
                ))}
              </div>
              <div className="flex justify-between text-sm font-bold border-t border-orange-200 pt-2">
                <span>Total</span>
                <span>₹{preview.total}</span>
              </div>
              <div className="text-xs text-slate-500">Deliver to: {preview.address}</div>
              {preview.needs_high_value_ack && (
                <div className="flex items-center gap-2 p-2 rounded-lg bg-amber-100 text-amber-900 text-xs">
                  <AlertTriangle className="w-4 h-4 shrink-0" />
                  <span>Order exceeds ₹2,000 — requires a second explicit confirmation.</span>
                </div>
              )}
              {preview.warnings?.map((w, i) => (
                <div key={i} className="text-xs text-amber-800">
                  ⚠ {w}
                </div>
              ))}
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => sendTurn({ message: "Confirm", confirm_button: true })}
                  className="flex-1 py-2 rounded-lg bg-twiggy-600 hover:bg-twiggy-700 text-white text-xs font-semibold disabled:opacity-50"
                >
                  {preview.needs_high_value_ack ? "Confirm ₹" + preview.total : "Confirm & Place Order"}
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => sendTurn({ message: "Cancel", cancel_preview: true })}
                  className="px-4 py-2 rounded-lg border border-slate-300 bg-white text-slate-700 text-xs font-medium hover:bg-slate-50"
                >
                  Cancel
                </button>
              </div>
            </div>
          )}

          {error && (
            <div className="p-3 rounded-lg bg-red-50 border border-red-200 text-red-700 text-xs">{error}</div>
          )}
          <div ref={endRef} />
        </div>

        <form onSubmit={handleSubmit} className="p-3 border-t border-slate-200 flex gap-2">
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Ask Genie to find or order food..."
            disabled={busy}
            className="flex-1 px-3.5 py-2.5 rounded-xl border border-slate-300 text-sm focus:outline-none focus:ring-2 focus:ring-twiggy-500 disabled:bg-slate-50"
          />
          <button
            type="submit"
            disabled={busy || !input.trim()}
            className="px-4 py-2.5 rounded-xl bg-twiggy-500 hover:bg-twiggy-600 text-white text-sm font-medium flex items-center gap-1.5 disabled:opacity-50"
          >
            <Send className="w-4 h-4" />
            <span className="hidden sm:inline">Send</span>
          </button>
        </form>
      </div>

      {/* Right Sidebar: Live Cart + Orders */}
      <div className="space-y-4 overflow-y-auto min-h-0">
        <div className="bg-white rounded-2xl border border-slate-200 p-4">
          <div className="flex items-center justify-between mb-3">
            <div className="flex items-center gap-2">
              <ShoppingBag className="w-4 h-4 text-twiggy-600" />
              <h2 className="text-sm font-semibold">Live Cart</h2>
            </div>
            {cart && cart.items.length > 0 && (
              <button
                type="button"
                onClick={handleClearCart}
                className="text-slate-400 hover:text-red-600"
                title="Clear cart"
              >
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            )}
          </div>

          {!cart || cart.items.length === 0 ? (
            <p className="text-xs text-slate-400">Your cart is empty.</p>
          ) : (
            <div className="space-y-2">
              <div className="text-xs font-medium text-slate-700">{cart.restaurant_name}</div>
              {cart.items.map((it) => (
                <div key={it.dish_id} className="flex justify-between text-xs text-slate-600">
                  <span>
                    {it.quantity}× {it.name}
                  </span>
                  <span className="font-medium text-slate-800">₹{it.line_total}</span>
                </div>
              ))}
              <div className="border-t border-slate-100 pt-2 flex justify-between text-sm font-semibold">
                <span>Total</span>
                <span>₹{cart.total}</span>
              </div>
              {cart.eta_minutes && (
                <div className="text-xs text-slate-500">Estimated delivery: {cart.eta_minutes} min</div>
              )}
              {cart.warnings.map((w, i) => (
                <div key={i} className="text-xs text-amber-700 bg-amber-50 p-2 rounded">
                  {w}
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="space-y-3">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500 px-1">Recent Orders</h2>
          {orders.length === 0 ? (
            <div className="bg-white rounded-2xl border border-slate-200 p-4 text-xs text-slate-400">
              No orders placed yet.
            </div>
          ) : (
            orders.slice(0, 5).map((o) => <OrderTracker key={o.order_id} order={o} onCancel={handleCancelOrder} />)
          )}
        </div>
      </div>
    </div>
  );
}
