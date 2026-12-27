import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Flame,
  Loader2,
  Mic,
  Minus,
  Plus,
  Send,
  ShoppingBag,
  Sparkles,
  Square,
  Trash2,
  Volume2,
} from "lucide-react";
import { ApiError, api, streamChat, subscribeOrdersStream } from "../api";
import type { Cart, ChatMessage, FoodCardItem, Order, PaymentUIState, PreviewOrder, Profile, SavedCard, ToolTraceItem } from "../types";
import { OrderTracker } from "./OrderTracker";
import { PaymentPanel } from "./PaymentPanel";
import { SafeMarkdown } from "./SafeMarkdown";
import { VoiceCallBar, type VoiceCallState } from "./VoiceCallBar";
import type { PanelKey } from "./VoiceStage";
import { CookingIndicator } from "./CookingIndicator";
import { speakBrowserChunked } from "../utils/speech";

interface DishOption {
  id: string;
  name: string;
  price: number;
  spice_level: number;
  prep_minutes?: number;
  eta_minutes?: number | null;
  rating: number;
  jain_friendly?: boolean;
  allergens?: string[];
  veg_type?: string;
}

interface FlatFoodCard {
  restaurantId: string;
  restaurantName: string;
  restaurantRating: number;
  dish: DishOption;
  etaMinutes: number;
  isOpen: boolean;
  openHours?: string;
}

function dietBadge(dish: DishOption): { label: string; cls: string } | null {
  if (dish.jain_friendly) return { label: "Jain", cls: "bg-emerald-50 text-emerald-700 border-emerald-200" };
  if (dish.veg_type === "veg") return { label: "Veg", cls: "bg-emerald-50 text-emerald-700 border-emerald-200" };
  if (dish.veg_type === "egg") return { label: "Egg", cls: "bg-amber-50 text-amber-700 border-amber-200" };
  if (dish.veg_type === "nonveg") return { label: "Non-veg", cls: "bg-rose-50 text-rose-700 border-rose-200" };
  return null;
}

function spiceLabel(level: number): string | null {
  if (level <= 0) return null;
  if (level <= 1) return "Mild";
  if (level === 2) return "Medium";
  if (level === 3) return "Spicy";
  return "Very spicy";
}

function foodItemToCard(item: FoodCardItem): FlatFoodCard {
  return {
    restaurantId: item.restaurant_id,
    restaurantName: item.restaurant,
    restaurantRating: typeof item.rating === "number" ? item.rating : 0,
    dish: {
      id: item.dish_id,
      name: item.name,
      price: item.price,
      spice_level: item.spice ?? 0,
      eta_minutes: item.eta_min ?? null,
      rating: typeof item.rating === "number" ? item.rating : 0,
      jain_friendly: Boolean(item.jain_friendly),
      allergens: Array.isArray(item.allergens) ? item.allergens : undefined,
      veg_type: item.diet,
    },
    etaMinutes: typeof item.eta_min === "number" ? item.eta_min : 30,
    isOpen: Boolean(item.open),
    openHours: item.opens_at || undefined,
  };
}

function FoodRecommendationCards({
  cards,
  disabled,
  addedDishIds,
  onAddToCart,
}: {
  cards: FlatFoodCard[];
  disabled: boolean;
  addedDishIds: Record<string, boolean>;
  onAddToCart: (card: FlatFoodCard) => void;
}) {
  if (!cards.length) return null;
  return (
    <div className="mt-3 grid sm:grid-cols-2 gap-2.5">
      {cards.map((card, idx) => {
        const d = card.dish;
        const diet = dietBadge(d);
        const spice = spiceLabel(d.spice_level);
        const isAdded = Boolean(addedDishIds[d.id]);
        const allergens = Array.isArray(d.allergens) ? d.allergens : null;

        return (
          <div
            key={d.id}
            style={{ animationDelay: `${idx * 45}ms` }}
            className="animate-fade-in-up rounded-xl border-[1.5px] border-slate-600/80 dark:border-slate-400/65 bg-white dark:bg-slate-900/95 p-3 flex flex-col justify-between gap-2.5 hover:border-orange-500 dark:hover:border-violet-400 hover:-translate-y-0.5 hover:shadow-md dark:hover:shadow-violet-950/40 transition-all duration-200"
          >
            <div className="space-y-1.5">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="font-semibold text-sm text-slate-900 dark:text-white leading-tight truncate">{d.name}</div>
                  <div className="text-xs text-slate-500 dark:text-slate-400 mt-0.5 truncate">
                    {card.restaurantName} · ★ {card.restaurantRating.toFixed(1)}
                  </div>
                </div>
                <div className="text-sm font-bold text-slate-900 dark:text-white shrink-0">₹{d.price}</div>
              </div>

              <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                {!card.isOpen && (
                  <span className="px-1.5 py-0.5 rounded border border-amber-200 bg-amber-50 text-amber-800 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-300 font-medium">
                    {card.openHours ? `Opens ${card.openHours}` : "Closed"}
                  </span>
                )}
                {diet && (
                  <span className={`px-1.5 py-0.5 rounded border font-medium ${diet.cls}`}>{diet.label}</span>
                )}
                <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 dark:bg-cyan-950/50 dark:text-cyan-300 font-medium">
                  <Clock className="w-3 h-3 text-slate-500 dark:text-cyan-400" />
                  {card.etaMinutes} min
                </span>
                {spice && (
                  <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-orange-50 text-[#c2410c] dark:bg-fuchsia-950/50 dark:text-fuchsia-300 font-medium">
                    <Flame className="w-3 h-3" />
                    {spice}
                  </span>
                )}
              </div>

              {(allergens === null || allergens.length > 0) && (
                <div className="text-[11px] text-slate-600 dark:text-slate-400">
                  {allergens === null
                    ? "Allergen info unavailable"
                    : `Contains: ${allergens.join(", ")}`}
                </div>
              )}
            </div>

            <button
              type="button"
              disabled={disabled || !card.isOpen}
              onClick={() => onAddToCart(card)}
              className={`w-full min-h-[36px] py-1.5 px-3 rounded-lg text-xs font-semibold flex items-center justify-center gap-1.5 transition-all duration-200 active:scale-[0.97] disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-orange-500 dark:focus:ring-violet-500 ${
                !card.isOpen
                  ? "bg-slate-200 text-slate-600 dark:bg-slate-800 dark:text-slate-500 cursor-not-allowed"
                  : isAdded
                  ? "bg-emerald-700 text-white"
                  : "bg-[#c2410c] hover:bg-[#9a3412] dark:bg-gradient-to-r dark:from-violet-600 dark:to-indigo-600 dark:hover:from-violet-500 dark:hover:to-indigo-500 text-white shadow-sm"
              }`}
            >
              {!card.isOpen ? (
                <>Currently closed</>
              ) : isAdded ? (
                <>
                  <Check className="w-3.5 h-3.5" />
                  Added
                </>
              ) : (
                <>
                  <Plus className="w-3.5 h-3.5" />
                  Add to cart
                </>
              )}
            </button>
          </div>
        );
      })}
    </div>
  );
}

function summarizeToolResult(item: ToolTraceItem): string | null {
  const res = item.result as Record<string, any> | undefined;
  if (!res || typeof res !== "object") return null;
  if (item.ok === false) {
    const code = res.code ? `${res.code}: ` : "";
    const msg = typeof res.message === "string" ? res.message : "Blocked";
    return `${code}${msg}`.slice(0, 140);
  }
  switch (item.name) {
    case "search_restaurants": {
      const rests = Array.isArray(res.restaurants) ? res.restaurants : [];
      const dishCount = rests.reduce(
        (sum: number, r: any) => sum + (Array.isArray(r?.matching_dishes) ? r.matching_dishes.length : 0),
        0
      );
      return `${rests.length} restaurant${rests.length === 1 ? "" : "s"}, ${dishCount} dish${dishCount === 1 ? "" : "es"}${res.city ? ` in ${res.city}` : ""}`;
    }
    case "get_menu": {
      const dishes = Array.isArray(res.dishes) ? res.dishes : [];
      const hidden = typeof res.hidden_count === "number" && res.hidden_count > 0 ? ` (${res.hidden_count} hidden)` : "";
      return `${res.restaurant_name || res.restaurant_id || "Menu"}: ${dishes.length} dish${dishes.length === 1 ? "" : "es"}${hidden}`;
    }
    case "add_to_cart":
    case "view_cart": {
      const items = Array.isArray(res.items) ? res.items : [];
      if (items.length === 0) return "Cart is empty";
      const qty = items.reduce((sum: number, it: any) => sum + Number(it?.quantity || 0), 0);
      return `${qty} item${qty === 1 ? "" : "s"} · ₹${res.total ?? 0}${res.restaurant_name ? ` from ${res.restaurant_name}` : ""}`;
    }
    case "preview_order": {
      const ref = typeof res.confirmation_id === "string" ? res.confirmation_id.slice(0, 8) : "";
      const hv = res.needs_high_value_ack ? " · > ₹2,000" : "";
      return `Preview ₹${res.total ?? 0} · ETA ${res.eta_minutes ?? "?"} min${ref ? ` (ref ${ref})` : ""}${hv}`;
    }
    case "place_order": {
      const ref = typeof res.order_id === "string" ? res.order_id.slice(0, 8) : "";
      return `Order ${ref || "placed"}: ${res.status || "PLACED"} · ₹${res.total ?? 0}`;
    }
    case "track_order": {
      const ref = typeof res.order_id === "string" ? res.order_id.slice(0, 8) : "";
      return `Order ${ref}: ${res.status || "unknown"} · ETA ${res.eta_minutes ?? "?"} min`;
    }
    case "cancel_order": {
      const ref = typeof res.order_id === "string" ? res.order_id.slice(0, 8) : "";
      return `Order ${ref}: ${res.status || "CANCELLED"}`;
    }
    default:
      return null;
  }
}

function ToolTraceBlock({ trace }: { trace: ToolTraceItem[] }) {
  const [open, setOpen] = useState(false);
  if (!trace.length) return null;
  return (
    <div className="mt-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-slate-50 dark:bg-slate-900/60 text-xs">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="w-full flex items-center gap-1.5 px-2.5 py-1.5 text-slate-600 dark:text-slate-300 hover:text-slate-900 dark:hover:text-white font-medium"
      >
        {open ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
        {trace.length} tool call{trace.length === 1 ? "" : "s"}
      </button>
      {open && (
        <div className="border-t border-slate-300 dark:border-slate-600 divide-y divide-slate-200 dark:divide-slate-700">
          {trace.map((t, i) => {
            const summary = summarizeToolResult(t);
            return (
              <div key={i} className="p-2 space-y-1">
                <div className="flex items-center gap-2">
                  <span className="font-mono font-semibold text-slate-800 dark:text-slate-100">{t.name}</span>
                  {t.ok !== undefined && (
                    <span
                      className={`px-1.5 py-0.5 rounded text-[10px] font-medium ${
                        t.ok ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300" : "bg-red-100 text-red-700 dark:bg-red-950/60 dark:text-red-300"
                      }`}
                    >
                      {t.ok ? "ok" : "blocked"}
                    </span>
                  )}
                </div>
                <pre className="text-[11px] text-slate-600 dark:text-slate-300 overflow-x-auto whitespace-pre-wrap">
                  {JSON.stringify(t.arguments, null, 2)}
                </pre>
                {summary && (
                  <div
                    className={`text-[11px] ${
                      t.ok === false ? "text-red-600 dark:text-red-300" : "text-slate-500 dark:text-slate-400"
                    }`}
                  >
                    → {summary}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function ChatView({
  profile,
  cart: externalCart,
  theme = "light",
  onToggleTheme,
  onCartChange,
  checkoutTrigger = 0,
  onCheckoutHandled,
  cartMutatedSeq = 0,
  onOrderPlaced,
  onOrderUpdated,
}: {
  profile: Profile;
  cart?: Cart | null;
  theme?: "light" | "dark";
  onToggleTheme?: (e?: React.MouseEvent<HTMLButtonElement>) => void;
  onCartChange?: (c: Cart | null) => void;
  checkoutTrigger?: number;
  onCheckoutHandled?: () => void;
  cartMutatedSeq?: number;
  onOrderPlaced?: (orderId: string) => void;
  onOrderUpdated?: (order: Order) => void;
}) {
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [localCart, setLocalCart] = useState<Cart | null>(externalCart ?? null);
  const cart = externalCart !== undefined ? externalCart : localCart;
  const setCart = useCallback(
    (next: Cart | null) => {
      setLocalCart(next);
      onCartChange?.(next);
    },
    [onCartChange]
  );
  const [preview, setPreview] = useState<PreviewOrder | null>(null);
  const [paymentUI, setPaymentUI] = useState<PaymentUIState | null>(null);
  const [cardSavedSignal, setCardSavedSignal] = useState<{ seq: number; card: SavedCard } | null>(null);
  const [orderPaidSignal, setOrderPaidSignal] = useState<{ seq: number; order: Order; paymentLabel: string } | null>(null);
  const [orders, setOrders] = useState<Order[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [pendingReplaceCard, setPendingReplaceCard] = useState<FlatFoodCard | null>(null);
  const [addedDishIds, setAddedDishIds] = useState<Record<string, boolean>>({});
  const [cartBusy, setCartBusy] = useState(false);
  const [highValueAckStep, setHighValueAckStep] = useState(false);
  const [lastPlacedOrder, setLastPlacedOrder] = useState<Order | null>(null);
  const [highlightedOrderId, setHighlightedOrderId] = useState<string | null>(null);
  const [suggestionChips, setSuggestionChips] = useState<string[]>([
    "Spicy veg under ₹300 in 30 mins",
    "Find me a high-rated biryani",
    "Something light for dinner",
  ]);
  const [usual, setUsual] = useState<{
    found: boolean;
    restaurant_name?: string;
    is_open?: boolean;
    items: Array<{ dish_id: string; name: string; price: number }>;
  } | null>(null);
  const [inCall, setInCall] = useState(false);
  const [voicePanel, setVoicePanel] = useState<PanelKey>("dishes");
  const [voiceDishes, setVoiceDishes] = useState<FoodCardItem[]>([]);
  const [voiceEmptySearch, setVoiceEmptySearch] = useState(false);
  const [voiceTurnLocked, setVoiceTurnLocked] = useState(false);
  const [voiceState, setVoiceState] = useState<VoiceCallState>("connecting");
  const [speakingMsgId, setSpeakingMsgId] = useState<string | null>(null);
  const [loadingAudioMsgId, setLoadingAudioMsgId] = useState<string | null>(null);
  const [voiceStopSignal, setVoiceStopSignal] = useState(0);
  const audioCacheRef = useRef<Map<string, string>>(new Map());
  const dictateAudioRef = useRef<HTMLAudioElement | null>(null);
  const dictateAbortRef = useRef<AbortController | null>(null);
  const dictateReqIdRef = useRef(0);
  const cancelDictateBrowserRef = useRef<(() => void) | null>(null);
  const dictateBrowserCancelledRef = useRef(false);
  const voiceAsstIdRef = useRef<string | null>(null);
  const voiceTraceRef = useRef<ToolTraceItem[]>([]);
  const voiceTextRef = useRef<string>("");
  const voicePreviewInTurnRef = useRef(false);
  const endRef = useRef<HTMLDivElement>(null);
  const ordersRef = useRef<HTMLDivElement>(null);
  const seenOrderStatusRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    api.getCart().then(setCart).catch(() => {});
    api
      .listOrders()
      .then((list) => {
        for (const o of list) {
          seenOrderStatusRef.current.add(`${o.order_id}:${o.status}`);
        }
        setOrders(list);
      })
      .catch(() => {});
    api.getUsualOrder().then(setUsual).catch(() => {});
  }, []);

  useEffect(() => {
    api
      .getSuggestions(profile.city)
      .then((res) => {
        if (Array.isArray(res.chips) && res.chips.length > 0) {
          setSuggestionChips(res.chips.filter((c) => c.toLowerCase() !== "my usual"));
        }
      })
      .catch(() => {});
  }, [profile.city]);

  // Push live updates over SSE into Orders, Cart drawer, and Chat feed (deduplicated across reconnects)
  const hasActiveOrder = orders.some(
    (o) => o.status !== "DELIVERED" && o.status !== "CANCELLED"
  );
  useEffect(() => {
    if (!hasActiveOrder) return;
    const unsubscribe = subscribeOrdersStream({
      onOrderStatus: (updated) => {
        setOrders((prev) => {
          const rest = prev.filter((x) => x.order_id !== updated.order_id);
          return [updated, ...rest];
        });
        onOrderUpdated?.(updated);
        const key = `${updated.order_id}:${updated.status}`;
        if (!seenOrderStatusRef.current.has(key)) {
          seenOrderStatusRef.current.add(key);
          if (updated.status !== "PLACED") {
            const etaSuffix =
              updated.status !== "DELIVERED" && updated.status !== "CANCELLED"
                ? ` · ETA ${updated.eta_minutes} min`
                : "";
            setMessages((prev) => [
              ...prev,
              {
                id: `ord-upd-${updated.order_id}-${updated.status}`,
                role: "assistant",
                content: `Order update (${updated.order_id.slice(0, 8)}): ${updated.restaurant_name} is now **${updated.status}**${etaSuffix}.`,
              },
            ]);
          }
        }
      },
    });
    return unsubscribe;
  }, [hasActiveOrder, onOrderUpdated]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, preview, busy, voiceState]);

  const inputLocked = busy || voiceTurnLocked;

  const sendTurn = async (opts: {
    message: string;
    confirm_button?: boolean;
    cancel_preview?: boolean;
  }) => {
    if (inputLocked) return;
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
        onCards: (items) => {
          setMessages((prev) =>
            prev.map((m) => (m.id === asstId ? { ...m, cards: items } : m))
          );
        },
        onCart: (c) => setCart(c),
        onPreview: (p) => {
          const candidate = p as PreviewOrder | null | undefined;
          if (candidate && typeof candidate === "object" && candidate.confirmation_id && Array.isArray(candidate.items)) {
            setPreview(candidate);
          } else {
            setPreview(null);
            setPaymentUI(null);
          }
        },
        onPaymentUI: (pui) => {
          setPaymentUI(pui);
        },
        onOrderStatus: (o) => {
          if (o && Array.isArray(o.timeline) && Array.isArray(o.items)) {
            seenOrderStatusRef.current.add(`${o.order_id}:${o.status}`);
            setOrders((prev) => {
              const rest = prev.filter((x) => x.order_id !== o.order_id);
              return [o, ...rest];
            });
            setLastPlacedOrder(o);
            setHighlightedOrderId(o.order_id);
            setPreview(null);
            setPaymentUI(null);
            onOrderUpdated?.(o);
            onOrderPlaced?.(o.order_id);
          } else {
            api.listOrders().then((list) => {
              setOrders(list);
              if (list[0]) onOrderUpdated?.(list[0]);
            }).catch(() => {});
          }
        },
        onError: (msg) => setError(msg),
        onDone: (meta) => {
          if (typeof meta.conversation_id === "string") {
            setConversationId(meta.conversation_id);
          }
          setMessages((prev) =>
            prev.map((m) =>
              m.id === asstId
                ? {
                    ...m,
                    meta: meta as any,
                    cards:
                      Array.isArray(meta?.cards) && meta.cards.length > 0
                        ? (meta.cards as FoodCardItem[])
                        : m.cards,
                  }
                : m
            )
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

  const handleAddDishCard = async (card: FlatFoodCard, replaceCart = false) => {
    setError(null);
    setNotice(null);
    setCartBusy(true);
    try {
      const updated = await api.addCartItem(card.dish.id, 1, replaceCart);
      setCart(updated);
      setPreview(null);
      setPendingReplaceCard(null);
      setAddedDishIds((prev) => ({ ...prev, [card.dish.id]: true }));
      setTimeout(() => {
        setAddedDishIds((prev) => {
          const next = { ...prev };
          delete next[card.dish.id];
          return next;
        });
      }, 1500);
    } catch (err) {
      if (err instanceof ApiError && err.code === "DIFFERENT_RESTAURANT") {
        setPendingReplaceCard(card);
      } else {
        setError(err instanceof Error ? err.message : "Could not add item to cart");
      }
    } finally {
      setCartBusy(false);
    }
  };

  const handleUpdateQty = async (dishId: string, nextQty: number) => {
    setError(null);
    setCartBusy(true);
    try {
      const updated = await api.setCartItem(dishId, Math.max(0, nextQty));
      setCart(updated);
      setPreview(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update cart");
    } finally {
      setCartBusy(false);
    }
  };

  const handleProceedToCheckout = async () => {
    setError(null);
    setNotice(null);
    setLastPlacedOrder(null);
    setHighValueAckStep(false);
    setCartBusy(true);
    try {
      const prev = await api.previewCheckout();
      setPreview(prev);
      if (inCall) setVoicePanel("checkout");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not generate order preview");
    } finally {
      setCartBusy(false);
    }
  };

  useEffect(() => {
    if (checkoutTrigger > 0) {
      onCheckoutHandled?.();
      void handleProceedToCheckout();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [checkoutTrigger]);

  // Clear stale preview if the user mutated/cleared the cart from the top-right drawer
  useEffect(() => {
    if (cartMutatedSeq > 0) {
      setPreview(null);
      setHighValueAckStep(false);
    }
  }, [cartMutatedSeq]);

  const handleCardSaved = useCallback(
    (card: SavedCard, allCards: SavedCard[]) => {
      const amt = preview?.total ?? paymentUI?.amount ?? 0;
      setPaymentUI({
        mode: "select_card",
        amount: amt,
        selected_card: card,
        cards: allCards,
        confirmation_id: preview?.confirmation_id,
      });
      if (inCall) {
        // Prepare a fresh assistant bubble for the spoken thank-you & confirm question
        const newAsstId = `va-card-${Date.now()}`;
        voiceAsstIdRef.current = newAsstId;
        voiceTextRef.current = "";
        voiceTraceRef.current = [];
        setMessages((prev) => [
          ...prev,
          { id: newAsstId, role: "assistant", content: "", tool_trace: [] },
        ]);
        setCardSavedSignal((prev) => ({ seq: (prev?.seq ?? 0) + 1, card }));
      } else {
        const msg = `Thanks for adding your card '${card.nickname}' ending in ${card.last4}. Would you like to use this card to confirm your order${amt > 0 ? ` for ₹${amt}` : ""}?`;
        setMessages((prev) => [
          ...prev,
          { id: `sys-card-${Date.now()}`, role: "assistant", content: msg },
        ]);
      }
    },
    [inCall, paymentUI?.amount, preview?.confirmation_id, preview?.total]
  );

  const handleConfirmPlaceOrder = async (paymentLabel?: string) => {
    if (!preview) return;
    setError(null);
    setNotice(null);

    // High-value order (> ₹2,000) requires a second explicit confirmation click
    if (preview.needs_high_value_ack && !highValueAckStep) {
      setHighValueAckStep(true);
      setNotice(
        `This order is ₹${preview.total} (above ₹2,000). Click "Confirm ₹${preview.total} and Place Order" to proceed.`
      );
      return;
    }

    setCartBusy(true);
    try {
      const ackTotal = preview.needs_high_value_ack ? preview.total : undefined;
      const placed = await api.placeCheckout(preview.confirmation_id, ackTotal);
      setPreview(null);
      setPaymentUI(null);
      setHighValueAckStep(false);
      seenOrderStatusRef.current.add(`${placed.order_id}:${placed.status}`);
      setLastPlacedOrder(placed);
      setHighlightedOrderId(placed.order_id);
      onOrderUpdated?.(placed);
      if (inCall) {
        // Prepare a fresh assistant bubble and trigger verbal payment-received TTS ack!
        const newAsstId = `va-paid-${Date.now()}`;
        voiceAsstIdRef.current = newAsstId;
        voiceTextRef.current = "";
        voiceTraceRef.current = [];
        setMessages((prev) => [
          ...prev,
          { id: newAsstId, role: "assistant", content: "", tool_trace: [] },
        ]);
        setOrderPaidSignal((prev) => ({
          seq: (prev?.seq ?? 0) + 1,
          order: placed,
          paymentLabel: paymentLabel || "UPI",
        }));
        setVoicePanel("order");
      } else {
        const itemsText = (placed.items ?? []).map((i) => `${i.quantity} ${i.name}`).join(", ");
        const payText = paymentLabel ? `Payment received via ${paymentLabel}! ` : "";
        const summaryMsg = `${payText}Order placed! Your order of ${itemsText || "your meal"} from ${placed.restaurant_name} is confirmed for ₹${placed.total}. It should arrive in about ${placed.eta_minutes} minutes. Your order reference is ${placed.order_id.slice(0, 8)}.`;
        setMessages((prev) => [
          ...prev,
          { id: `sys-ord-${Date.now()}`, role: "assistant", content: summaryMsg },
        ]);
        onOrderPlaced?.(placed.order_id);
      }
      setOrders((prev) => {
        const rest = prev.filter((x) => x.order_id !== placed.order_id);
        return [placed, ...rest];
      });
      const freshCart = await api.getCart();
      setCart(freshCart);
    } catch (err) {
      const apiErr = err instanceof ApiError ? err : null;
      if (
        apiErr &&
        (apiErr.code === "CONFIRMATION_EXPIRED" ||
          apiErr.code === "CONFIRMATION_INVALID" ||
          apiErr.code === "CART_CHANGED")
      ) {
        // Automatically refresh preview so user can confirm the new valid confirmation ID
        try {
          const freshPreview = await api.previewCheckout();
          setPreview(freshPreview);
          setHighValueAckStep(false);
          setNotice(
            "Your previous preview expired or your cart changed. A fresh preview is ready — please confirm to place your order."
          );
          return;
        } catch {
          // Fall through to showing original error
        }
      }
      setError(err instanceof Error ? err.message : "Could not place order");
    } finally {
      setCartBusy(false);
    }
  };

  const handleTrackOrderClick = (orderId: string) => {
    setHighlightedOrderId(orderId);
    ordersRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    setTimeout(() => setHighlightedOrderId((cur) => (cur === orderId ? null : cur)), 2500);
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

  const handleVoiceTranscript = useCallback((text: string) => {
    const asstId = `va-${Date.now()}`;
    voiceAsstIdRef.current = asstId;
    voiceTraceRef.current = [];
    voiceTextRef.current = "";
    voicePreviewInTurnRef.current = false;
    setMessages((prev) => [
      ...prev,
      { id: `vu-${Date.now()}`, role: "user", content: text },
      { id: asstId, role: "assistant", content: "", tool_trace: [] },
    ]);
  }, []);

  const handleVoiceGenieEvent = useCallback((eventName: string, data: any) => {
    const asstId = voiceAsstIdRef.current;
    switch (eventName) {
      case "token": {
        let targetId = voiceAsstIdRef.current;
        if (!targetId) {
          // Capture initial voice greeting in the Transcript drawer
          targetId = `va-greet-${Date.now()}`;
          voiceAsstIdRef.current = targetId;
          voiceTextRef.current = "";
          voiceTraceRef.current = [];
          const newId = targetId;
          setMessages((prev) => [
            ...prev,
            { id: newId, role: "assistant", content: "", tool_trace: [] },
          ]);
        }
        voiceTextRef.current += data?.text ?? "";
        const snapshot = voiceTextRef.current;
        setMessages((prev) =>
          prev.map((m) => (m.id === targetId ? { ...m, content: snapshot } : m))
        );
        break;
      }
      case "tool_start":
        if (!asstId) return;
        voiceTraceRef.current = [
          ...voiceTraceRef.current,
          { name: data?.name ?? "", arguments: data?.arguments ?? {} },
        ];
        setMessages((prev) =>
          prev.map((m) => (m.id === asstId ? { ...m, tool_trace: [...voiceTraceRef.current] } : m))
        );
        break;
      case "tool_result": {
        if (!asstId) return;
        const trace = [...voiceTraceRef.current];
        const idx = [...trace].reverse().findIndex((t) => t.name === data?.name && t.ok === undefined);
        if (idx !== -1) {
          const realIdx = trace.length - 1 - idx;
          trace[realIdx] = { ...trace[realIdx], ok: data?.ok, result: data?.result };
        } else {
          trace.push({ name: data?.name ?? "", arguments: {}, ok: data?.ok, result: data?.result });
        }
        voiceTraceRef.current = trace;
        setMessages((prev) =>
          prev.map((m) => (m.id === asstId ? { ...m, tool_trace: [...trace] } : m))
        );

        // Switch VoiceStage panel on assistant tool outcomes
        if (data?.ok) {
          if (data.name === "search_restaurants") {
            const rests = Array.isArray(data.result?.restaurants) ? data.result.restaurants : [];
            const dishCount = rests.reduce(
              (n: number, r: any) => n + (Array.isArray(r?.matching_dishes) ? r.matching_dishes.length : 0),
              0
            );
            if (dishCount === 0) {
              setVoiceDishes([]);
              setVoiceEmptySearch(true);
              setVoicePanel("dishes");
            }
          } else if (data.name === "get_menu") {
            const dishes = Array.isArray(data.result?.dishes) ? data.result.dishes : [];
            if (dishes.length === 0) {
              setVoiceDishes([]);
              setVoiceEmptySearch(true);
              setVoicePanel("dishes");
            }
          } else if (data.name === "add_to_cart" || data.name === "view_cart") {
            if (!voicePreviewInTurnRef.current) {
              setVoicePanel("cart");
            }
          } else if (data.name === "track_order") {
            setVoicePanel("order");
          }
        }
        break;
      }
      case "cards":
        if (asstId && data && Array.isArray(data.items) && data.items.length > 0) {
          setMessages((prev) =>
            prev.map((m) => (m.id === asstId ? { ...m, cards: data.items } : m))
          );
          setVoiceDishes(data.items);
          setVoiceEmptySearch(false);
          setVoicePanel("dishes");
        }
        break;
      case "cart":
        if (data && Array.isArray(data.items)) {
          setCart(data as Cart);
        }
        break;
      case "preview":
        if (data && typeof data === "object" && data.confirmation_id && Array.isArray(data.items)) {
          voicePreviewInTurnRef.current = true;
          setPreview(data as PreviewOrder);
          setVoicePanel("checkout");
        } else {
          voicePreviewInTurnRef.current = false;
          setPreview(null);
          setPaymentUI(null);
        }
        break;
      case "payment_ui":
        if (data && typeof data === "object" && data.mode) {
          setPaymentUI(data as PaymentUIState);
          setVoicePanel("checkout");
        } else {
          setPaymentUI(null);
        }
        break;
      case "order_status":
        if (data && Array.isArray(data.timeline) && Array.isArray(data.items)) {
          const placed = data as Order;
          seenOrderStatusRef.current.add(`${placed.order_id}:${placed.status}`);
          setOrders((prev) => [placed, ...prev.filter((x) => x.order_id !== placed.order_id)]);
          setLastPlacedOrder(placed);
          setHighlightedOrderId(placed.order_id);
          setPreview(null);
          setPaymentUI(null);
          onOrderUpdated?.(placed);
        } else {
          api.listOrders().then((list) => {
            setOrders(list);
            if (list[0]) onOrderUpdated?.(list[0]);
          }).catch(() => {});
        }
        setVoicePanel("order");
        break;
      case "error":
        setError(data?.message ?? "Voice error");
        break;
      case "done":
        voicePreviewInTurnRef.current = false;
        if (typeof data?.conversation_id === "string") {
          setConversationId(data.conversation_id);
        }
        if (asstId) {
          setMessages((prev) =>
            prev.map((m) =>
              m.id === asstId
                ? {
                    ...m,
                    meta: data,
                    cards:
                      Array.isArray(data?.cards) && data.cards.length > 0
                        ? data.cards
                        : m.cards,
                  }
                : m
            )
          );
        }
        if (Array.isArray(data?.cards) && data.cards.length > 0) {
          setVoiceDishes(data.cards);
          setVoiceEmptySearch(false);
        }
        api.getCart().then(setCart).catch(() => {});
        api.listOrders().then(setOrders).catch(() => {});
        break;
    }
  }, []);

  const stopDictation = useCallback(() => {
    dictateReqIdRef.current += 1;
    dictateBrowserCancelledRef.current = true;
    if (dictateAbortRef.current) {
      dictateAbortRef.current.abort();
      dictateAbortRef.current = null;
    }
    if (cancelDictateBrowserRef.current) {
      cancelDictateBrowserRef.current();
      cancelDictateBrowserRef.current = null;
    }
    if (dictateAudioRef.current) {
      dictateAudioRef.current.onended = null;
      dictateAudioRef.current.onerror = null;
      dictateAudioRef.current.pause();
      dictateAudioRef.current.currentTime = 0;
      dictateAudioRef.current = null;
    }
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    setSpeakingMsgId(null);
    setLoadingAudioMsgId(null);
  }, []);

  const handleVoiceAudioBlob = useCallback((blob: Blob) => {
    const asstId = voiceAsstIdRef.current;
    if (!asstId) return;
    const prev = audioCacheRef.current.get(asstId);
    if (prev) URL.revokeObjectURL(prev);
    audioCacheRef.current.set(asstId, URL.createObjectURL(blob));
  }, []);

  const handleDictateMessage = useCallback(
    async (msgId: string, text: string) => {
      if (!text.trim()) return;
      if (speakingMsgId === msgId || loadingAudioMsgId === msgId) {
        stopDictation();
        return;
      }
      // Stop any active voice-call playback & prior dictation so only one audio source plays
      setVoiceStopSignal((n) => n + 1);
      stopDictation();

      const reqId = ++dictateReqIdRef.current;
      const playBlobUrl = async (url: string) => {
        if (dictateReqIdRef.current !== reqId) return;
        const audio = new Audio(url);
        dictateAudioRef.current = audio;
        setLoadingAudioMsgId(null);
        setSpeakingMsgId(msgId);
        audio.onended = () => {
          if (dictateAudioRef.current === audio) {
            dictateAudioRef.current = null;
            setSpeakingMsgId(null);
          }
        };
        audio.onerror = () => {
          if (dictateAudioRef.current === audio) {
            dictateAudioRef.current = null;
            setSpeakingMsgId(null);
            setError("Could not play generated audio.");
          }
        };
        try {
          await audio.play();
        } catch {
          if (dictateAudioRef.current === audio) {
            dictateAudioRef.current = null;
            setSpeakingMsgId(null);
            setError("Browser blocked audio playback. Click the speaker button again.");
          }
        }
      };

      // Instant replay from local cache (zero network call)
      const cachedUrl = audioCacheRef.current.get(msgId);
      if (cachedUrl) {
        await playBlobUrl(cachedUrl);
        return;
      }

      const controller = new AbortController();
      dictateAbortRef.current = controller;
      setLoadingAudioMsgId(msgId);

      let result: { blob: Blob | null; engine: string | null };
      try {
        result = await api.speak(text, controller.signal);
      } catch (err) {
        if (controller.signal.aborted || dictateReqIdRef.current !== reqId) return;
        setLoadingAudioMsgId(null);
        if (err instanceof ApiError && err.status === 401) {
          setError("Please log in again to use voice playback.");
          return;
        }
        setError(err instanceof Error ? err.message : "Could not synthesize audio.");
        return;
      } finally {
        if (dictateAbortRef.current === controller) {
          dictateAbortRef.current = null;
        }
      }

      if (dictateReqIdRef.current !== reqId) return;

      if (result.blob) {
        const url = URL.createObjectURL(result.blob);
        audioCacheRef.current.set(msgId, url);
        await playBlobUrl(url);
        return;
      }

      // Clean chunked browser speechSynthesis fallback (204 No Content)
      setLoadingAudioMsgId(null);
      dictateBrowserCancelledRef.current = false;
      setSpeakingMsgId(msgId);
      cancelDictateBrowserRef.current = speakBrowserChunked(text, {
        rate: 1.05,
        cancelledRef: dictateBrowserCancelledRef,
        onDone: () => {
          cancelDictateBrowserRef.current = null;
          if (dictateReqIdRef.current === reqId) {
            setSpeakingMsgId(null);
          }
        },
      });
    },
    [loadingAudioMsgId, speakingMsgId, stopDictation]
  );

  useEffect(() => {
    return () => {
      stopDictation();
      audioCacheRef.current.forEach((url) => URL.revokeObjectURL(url));
      audioCacheRef.current.clear();
    };
  }, [stopDictation]);

  const handleVoiceEnd = useCallback(() => {
    setInCall(false);
    setVoiceTurnLocked(false);
    setVoiceState("connecting");
  }, []);
  const handleVoiceError = useCallback((msg: string) => setError(msg), []);
  const handleVoiceTurnLock = useCallback((locked: boolean) => setVoiceTurnLocked(locked), []);
  const handleVoiceStateChange = useCallback((next: VoiceCallState) => setVoiceState(next), []);

  const newChat = () => {
    stopDictation();
    audioCacheRef.current.forEach((url) => URL.revokeObjectURL(url));
    audioCacheRef.current.clear();
    setInCall(false);
    setVoiceTurnLocked(false);
    setVoiceState("connecting");
    setVoiceDishes([]);
    setVoiceEmptySearch(false);
    setVoicePanel("dishes");
    setConversationId(null);
    setMessages([]);
    setPreview(null);
    setPaymentUI(null);
    setError(null);
  };

  const cartCount = cart ? cart.items.reduce((sum, it) => sum + it.quantity, 0) : 0;

  const errorBannerNode = error ? (
    <div className="p-2.5 rounded-lg bg-red-50 border border-red-200 text-red-700 text-xs flex items-center justify-between gap-2">
      <span>{error}</span>
      <button type="button" onClick={() => setError(null)} className="text-red-500 hover:text-red-800 font-semibold">
        ×
      </button>
    </div>
  ) : null;

  const noticeBannerNode = notice ? (
    <div className="p-3 rounded-lg bg-amber-50 border border-amber-200 text-amber-800 text-xs">{notice}</div>
  ) : null;

  const replaceCartBannerNode = pendingReplaceCard ? (
    <div className="p-3 rounded-xl bg-amber-50 border border-amber-300 flex flex-wrap items-center justify-between gap-2 text-xs">
      <div className="text-amber-900">
        Your cart has items from <span className="font-semibold">{cart?.restaurant_name || "another restaurant"}</span>. Replace cart with{" "}
        <span className="font-semibold">{pendingReplaceCard.dish.name}</span> from{" "}
        <span className="font-semibold">{pendingReplaceCard.restaurantName}</span>?
      </div>
      <div className="flex gap-2 shrink-0">
        <button
          type="button"
          disabled={cartBusy}
          onClick={() => handleAddDishCard(pendingReplaceCard, true)}
          className="px-3 py-1.5 rounded-lg bg-[#c2410c] hover:bg-[#9a3412] text-white font-semibold disabled:opacity-50"
        >
          Replace cart
        </button>
        <button
          type="button"
          disabled={cartBusy}
          onClick={() => setPendingReplaceCard(null)}
          className="px-3 py-1.5 rounded-lg bg-white border border-amber-300 text-amber-900 font-medium hover:bg-amber-100"
        >
          Keep cart
        </button>
      </div>
    </div>
  ) : null;

  const previewCardNode =
    preview && preview.confirmation_id && Array.isArray(preview.items) ? (
      <div className="animate-pop-in rounded-xl border-2 border-twiggy-500 bg-orange-50/70 dark:bg-slate-900/95 dark:border-violet-500/70 p-4 space-y-3 shadow-sm dark:shadow-violet-950/40">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-bold text-slate-900 dark:text-white">Order Preview — {preview.restaurant_name}</h3>
            <p className="text-[11px] text-slate-500 dark:text-slate-400">Deliver to: {preview.address}</p>
          </div>
          <span className="text-xs font-semibold px-2 py-0.5 rounded-full bg-white dark:bg-cyan-950/60 border border-orange-200 dark:border-cyan-500/40 text-twiggy-700 dark:text-cyan-300 shrink-0">
            ETA {preview.eta_minutes} min
          </span>
        </div>

        <div className="rounded-lg bg-white dark:bg-slate-800/80 border border-orange-100 dark:border-slate-700 p-2.5 text-xs text-slate-700 dark:text-slate-200 space-y-1.5">
          {preview.items.map((it) => (
            <div key={it.dish_id} className="flex justify-between gap-2">
              <span>
                {it.quantity}× {it.name}
              </span>
              <span className="font-medium text-slate-900 dark:text-white">₹{it.line_total}</span>
            </div>
          ))}
        </div>

        <div className="space-y-1 text-xs border-t border-orange-200 dark:border-slate-700 pt-2">
          <div className="flex justify-between text-sm font-bold text-slate-900 dark:text-white">
            <span>Total</span>
            <span>₹{preview.total}</span>
          </div>
        </div>

        {preview.needs_high_value_ack && (
          <div className="flex items-center gap-2 p-2.5 rounded-lg bg-amber-100 text-amber-900 text-xs">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <span>
              {highValueAckStep
                ? `Confirm ₹${preview.total} once more.`
                : "Above ₹2,000 — needs a second confirmation."}
            </span>
          </div>
        )}
        {preview.warnings?.map((w, i) => (
          <div key={i} className="text-xs text-amber-800 bg-amber-50 p-2 rounded">
            ⚠ {w}
          </div>
        ))}

        <PaymentPanel
          paymentUI={paymentUI}
          amount={preview.total}
          busy={busy || cartBusy}
          onSelectMethod={(method) => {
            if (method === "cod") {
              void handleConfirmPlaceOrder("Cash on Delivery");
            }
          }}
          onConfirmPayment={(label) => void handleConfirmPlaceOrder(label)}
          onCardSaved={handleCardSaved}
          onModeChange={setPaymentUI}
        />

        <div className="flex justify-end">
          <button
            type="button"
            disabled={busy || cartBusy}
            onClick={() => {
              setPreview(null);
              setPaymentUI(null);
              setHighValueAckStep(false);
              setNotice(null);
            }}
            className="px-4 py-1.5 rounded-lg border border-slate-300 bg-white text-slate-600 text-xs font-medium hover:bg-slate-50"
          >
            Cancel preview
          </button>
        </div>
      </div>
    ) : null;

  const lastPlacedOrderNode = lastPlacedOrder ? (
    <div className="animate-pop-in rounded-xl border border-emerald-300 dark:border-emerald-700/70 bg-emerald-50 dark:bg-emerald-950/40 p-4 space-y-2.5">
      <div className="flex items-center gap-2 text-emerald-800 dark:text-emerald-300">
        <CheckCircle2 className="w-5 h-5 shrink-0" />
        <div>
          <div className="text-sm font-bold">Order placed successfully!</div>
          <div className="text-xs text-emerald-700 dark:text-emerald-400">
            Ref {lastPlacedOrder.order_id.slice(0, 8)} · {lastPlacedOrder.restaurant_name} · ETA{" "}
            {lastPlacedOrder.eta_minutes} min
          </div>
        </div>
      </div>
      <div className="text-xs text-emerald-900 dark:text-emerald-200">
        {(lastPlacedOrder.items ?? []).map((i) => `${i.quantity}× ${i.name}`).join(", ")} ·{" "}
        <span className="font-semibold">₹{lastPlacedOrder.total}</span>
      </div>
      {!inCall && (
        <button
          type="button"
          onClick={() => handleTrackOrderClick(lastPlacedOrder.order_id)}
          className="px-4 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold transition"
        >
          Track Order
        </button>
      )}
    </div>
  ) : null;

  const cartCardNode = (
    <div className="bg-white dark:bg-slate-900 rounded-2xl border-[1.5px] border-slate-600/80 dark:border-slate-400/65 p-4 shadow-sm">
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-2">
          <ShoppingBag className="w-4 h-4 text-[#c2410c] dark:text-orange-400" />
          <h2 className="text-sm font-semibold dark:text-white">Live Cart</h2>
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
        <div className="space-y-3">
          <div className="text-xs font-semibold text-slate-800">{cart.restaurant_name}</div>
          <div className="space-y-2">
            {cart.items.map((it) => (
              <div key={it.dish_id} className="flex items-center justify-between gap-2 text-xs">
                <div className="min-w-0 flex-1">
                  <div className="text-slate-800 font-medium truncate">{it.name}</div>
                  <div className="text-[11px] text-slate-400">₹{it.unit_price} each</div>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    disabled={cartBusy}
                    onClick={() => handleUpdateQty(it.dish_id, it.quantity - 1)}
                    className="w-6 h-6 rounded-md border border-slate-200 flex items-center justify-center text-slate-600 hover:bg-slate-100 disabled:opacity-50"
                    title={it.quantity === 1 ? "Remove item" : "Decrease quantity"}
                  >
                    <Minus className="w-3 h-3" />
                  </button>
                  <span className="w-4 text-center font-semibold text-slate-800">{it.quantity}</span>
                  <button
                    type="button"
                    disabled={cartBusy}
                    onClick={() => handleUpdateQty(it.dish_id, it.quantity + 1)}
                    className="w-6 h-6 rounded-md border border-slate-200 flex items-center justify-center text-slate-600 hover:bg-slate-100 disabled:opacity-50"
                    title="Increase quantity"
                  >
                    <Plus className="w-3 h-3" />
                  </button>
                </div>
                <div className="w-12 text-right font-semibold text-slate-900 shrink-0">
                  ₹{it.line_total}
                </div>
              </div>
            ))}
          </div>

          <div className="border-t border-slate-100 pt-2">
            <div className="flex justify-between text-sm font-bold text-slate-900">
              <span>Total</span>
              <span>₹{cart.total}</span>
            </div>
          </div>

          {cart.eta_minutes && (
            <div className="text-xs text-slate-500 flex items-center gap-1">
              <Clock className="w-3.5 h-3.5 text-slate-400" />
              Estimated delivery: {cart.eta_minutes} min
            </div>
          )}
          {cart.warnings.map((w, i) => (
            <div key={i} className="text-xs text-amber-700 bg-amber-50 p-2 rounded">
              {w}
            </div>
          ))}
          {!preview && (
            <button
              type="button"
              disabled={busy || cartBusy}
              onClick={handleProceedToCheckout}
              className="w-full py-2.5 rounded-lg bg-[#c2410c] hover:bg-[#9a3412] text-white text-xs font-semibold transition disabled:opacity-50 shadow-sm"
            >
              {cartBusy ? "Preparing..." : "Checkout"}
            </button>
          )}
        </div>
      )}

      {(lastPlacedOrder || orders[0]) && (
        <div className="mt-4 pt-3 border-t border-slate-100 space-y-2">
          <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            <span>Latest Order</span>
            <span className="text-[#c2410c]">{(lastPlacedOrder || orders[0]).status}</span>
          </div>
          <div className="text-xs text-slate-800 font-medium">
            {(lastPlacedOrder || orders[0]).restaurant_name} · ₹{(lastPlacedOrder || orders[0]).total}
          </div>
          <div className="text-[11px] text-slate-500">
            {((lastPlacedOrder || orders[0]).items ?? []).map((i) => `${i.quantity}× ${i.name}`).join(", ")}
          </div>
        </div>
      )}
    </div>
  );

  const ordersListNode = (
    <div ref={ordersRef} className="space-y-3">
      <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500 px-1">Recent Orders</h2>
      {orders.length === 0 ? (
        <div className="bg-white rounded-2xl border border-slate-200 p-4 text-xs text-slate-400">
          No orders placed yet.
        </div>
      ) : (
        orders.slice(0, 5).map((o) => (
          <div
            key={o.order_id}
            className={
              highlightedOrderId === o.order_id
                ? "rounded-xl ring-2 ring-emerald-400 transition"
                : ""
            }
          >
            <OrderTracker order={o} onCancel={handleCancelOrder} />
          </div>
        ))
      )}
    </div>
  );

  const messageListNode = (
    <div className="space-y-4">
      {messages.length === 0 && (
        <div className="animate-fade-in-up h-full flex flex-col items-center justify-center text-center px-4 py-14 text-slate-500 dark:text-slate-400">
          <div className="animate-gentle-float mb-4 flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-orange-100 to-amber-100 text-[#c2410c] shadow-sm dark:from-violet-600/25 dark:to-cyan-500/20 dark:text-cyan-300 dark:ring-1 dark:ring-violet-500/30">
            <Sparkles className="w-6 h-6" />
          </div>
          <p className="text-xl font-semibold text-slate-900 dark:text-white tracking-tight">What are you craving?</p>
          <p className="mt-1.5 text-xs text-slate-400 dark:text-slate-500">Order by chat or tap Voice to talk to Genie</p>
          <div className="mt-5 flex flex-wrap gap-2 justify-center">
            {usual?.found && usual.is_open && usual.items.length > 0 && usual.restaurant_name && (
              <button
                key="usual"
                type="button"
                onClick={() =>
                  sendTurn({
                    message: `Order my usual from ${usual.restaurant_name}: ${usual.items
                      .slice(0, 2)
                      .map((it) => it.name)
                      .join(", ")}`,
                  })
                }
                className="text-xs px-3 py-1.5 rounded-full border-[1.5px] border-slate-600/80 bg-orange-50 text-[#c2410c] dark:border-slate-400/65 dark:bg-violet-500/15 dark:text-violet-300 font-medium hover:bg-orange-100 dark:hover:bg-violet-500/25 transition-all duration-200 active:scale-[0.96]"
              >
                Your usual from {usual.restaurant_name}?
              </button>
            )}
            {suggestionChips.map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => sendTurn({ message: s })}
                className="text-xs px-3 py-1.5 rounded-full border-[1.5px] border-slate-600/80 dark:border-slate-400/65 bg-white dark:bg-slate-800/80 text-slate-700 dark:text-slate-200 hover:border-[#c2410c] hover:text-[#c2410c] dark:hover:border-cyan-400 dark:hover:text-cyan-300 hover:-translate-y-0.5 transition-all duration-200 active:scale-[0.96]"
              >
                {s}
              </button>
            ))}
          </div>
        </div>
      )}

      {messages.map((m, idx) => {
        const foodCards =
          m.role === "assistant" && Array.isArray(m.cards) && m.cards.length > 0
            ? m.cards.map(foodItemToCard)
            : [];
        const displayText = m.content;
        const isLastAssistant = idx === messages.length - 1 && m.role === "assistant";

        return (
          <div key={m.id} className={`animate-fade-in-up flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
            <div
              className={`max-w-[88%] rounded-2xl px-4 py-3 text-sm break-words transition-all duration-200 ${
                m.role === "user"
                  ? "bg-[#c2410c] dark:bg-gradient-to-br dark:from-violet-600 dark:to-indigo-600 text-white shadow-sm dark:shadow-violet-950/50 whitespace-pre-wrap"
                  : "bg-white text-slate-800 border-[1.5px] border-slate-600/80 dark:bg-slate-800/90 dark:text-slate-100 dark:border-slate-400/65 shadow-sm"
              }`}
            >
              {m.role === "assistant" ? (
                displayText ? (
                  <SafeMarkdown content={displayText} />
                ) : foodCards.length > 0 ? (
                  <p className="text-sm text-slate-700">Here are some matching options for you:</p>
                ) : isLastAssistant && inputLocked ? (
                  <CookingIndicator />
                ) : null
              ) : (
                m.content
              )}
              {foodCards.length > 0 && (
                <FoodRecommendationCards
                  cards={foodCards}
                  disabled={busy || cartBusy}
                  addedDishIds={addedDishIds}
                  onAddToCart={handleAddDishCard}
                />
              )}
              {m.role === "assistant" && m.tool_trace && <ToolTraceBlock trace={m.tool_trace} />}
              {m.role === "assistant" && (displayText || m.content) && (
                <div className="mt-2 flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => handleDictateMessage(m.id, m.content || displayText)}
                    className={`inline-flex items-center gap-1 px-2 py-1 rounded-lg text-[11px] font-medium border transition ${
                      speakingMsgId === m.id
                        ? "bg-[#c2410c] border-[#c2410c] text-white"
                        : "bg-white border-[1.5px] border-slate-600/80 text-slate-600 hover:text-[#c2410c] hover:border-orange-500 dark:bg-slate-900 dark:border-slate-400/65 dark:text-slate-300 dark:hover:text-cyan-300 dark:hover:border-cyan-400"
                    }`}
                    title={speakingMsgId === m.id ? "Stop audio" : "Listen"}
                    aria-label={speakingMsgId === m.id ? "Stop audio playback" : "Listen to reply"}
                    aria-pressed={speakingMsgId === m.id}
                  >
                    {loadingAudioMsgId === m.id ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : speakingMsgId === m.id ? (
                      <Square className="w-3 h-3" />
                    ) : (
                      <Volume2 className="w-3.5 h-3.5" />
                    )}
                  </button>
                </div>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );

  const openVoiceMode = () => {
    setError(null);
    stopDictation();
    if (!inCall) {
      // Seed dishes from latest chat message with cards so voice view feels instant
      const lastCardMsg = [...messages]
        .reverse()
        .find((m) => m.role === "assistant" && Array.isArray(m.cards) && m.cards.length > 0);
      setVoiceDishes(lastCardMsg?.cards ?? []);
      setVoiceEmptySearch(false);
      setVoicePanel(
        preview ? "checkout" : lastCardMsg?.cards?.length ? "dishes" : cartCount > 0 ? "cart" : "dishes"
      );
      setInCall(true);
    } else {
      setInCall(false);
    }
  };

  // While a voice call is active, render ONLY VoiceCallBar (which portals VoiceStage).
  // Do NOT render chat/cards/preview/OrderTracker behind the overlay.
  if (inCall) {
    const voicePanels: Partial<Record<PanelKey, React.ReactNode>> = {
      dishes:
        voiceDishes.length > 0 ? (
          <div className="space-y-3">
            {errorBannerNode}
            {noticeBannerNode}
            {replaceCartBannerNode}
            <FoodRecommendationCards
              cards={voiceDishes.map(foodItemToCard)}
              disabled={busy || cartBusy}
              addedDishIds={addedDishIds}
              onAddToCart={handleAddDishCard}
            />
          </div>
        ) : voiceEmptySearch ? (
          <div className="space-y-3 pt-12 text-center">
            {errorBannerNode}
            <p className="text-sm font-medium text-slate-700">
              No matching dishes. Try another name or a higher budget.
            </p>
          </div>
        ) : error ? (
          <div className="space-y-3 pt-12">{errorBannerNode}</div>
        ) : undefined,
      cart:
        (cart && cart.items.length > 0) || lastPlacedOrder || orders.length > 0 ? (
          <div className="space-y-3">
            {errorBannerNode}
            {noticeBannerNode}
            {replaceCartBannerNode}
            {cartCardNode}
          </div>
        ) : undefined,
      checkout: previewCardNode ? (
        <div className="space-y-3">
          {errorBannerNode}
          {noticeBannerNode}
          {previewCardNode}
        </div>
      ) : undefined,
      order:
        orders.length > 0 || lastPlacedOrder ? (
          <div className="space-y-3">
            {errorBannerNode}
            {lastPlacedOrderNode}
            {ordersListNode}
          </div>
        ) : undefined,
    };

    return (
      <VoiceCallBar
        conversationId={conversationId}
        stopSignal={voiceStopSignal}
        paymentPaused={Boolean(paymentUI && (paymentUI.mode === "add_card" || paymentUI.mode === "upi_qr"))}
        cardSavedSignal={cardSavedSignal}
        orderPaidSignal={orderPaidSignal}
        theme={theme}
        onToggleTheme={onToggleTheme}
        panels={voicePanels}
        active={voicePanel}
        onSelect={setVoicePanel}
        cartCount={cartCount}
        chat={messageListNode}
        onUserTranscript={handleVoiceTranscript}
        onGenieEvent={handleVoiceGenieEvent}
        onVoiceAudioBlob={handleVoiceAudioBlob}
        onTurnLockChange={handleVoiceTurnLock}
        onStateChange={handleVoiceStateChange}
        onEnd={handleVoiceEnd}
        onError={handleVoiceError}
      />
    );
  }

  return (
    <div className="max-w-4xl mx-auto p-3 sm:p-4 h-full flex flex-col">
      <div className="relative flex-1 flex flex-col bg-white dark:bg-slate-900 rounded-2xl border-[1.5px] border-slate-600/85 dark:border-slate-400/70 shadow-sm overflow-hidden min-h-0">
        {/* Constant subtle ambient aurora animation inside Chat UI */}
        <div aria-hidden className="pointer-events-none absolute inset-0 overflow-hidden">
          <div className="chat-ambient-blob-1 animate-ambient-drift absolute -top-24 -left-20 h-72 w-72 rounded-full blur-2xl" />
          <div className="chat-ambient-blob-2 animate-ambient-drift-alt absolute -bottom-24 -right-16 h-80 w-80 rounded-full blur-2xl" />
        </div>

        <div className="relative z-10 px-4 py-2.5 border-b border-slate-600/75 dark:border-slate-400/60 bg-white dark:bg-slate-900 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <span className="text-xs px-2.5 py-0.5 rounded-full bg-orange-50 border border-orange-200 text-[#c2410c] dark:bg-violet-500/15 dark:border-violet-500/35 dark:text-violet-300 font-medium truncate">
              {profile.city} · {profile.diet}
            </span>
            {profile.allergens.length > 0 && (
              <span className="text-[11px] px-2 py-0.5 rounded-full bg-red-50 border border-red-200 text-red-700 dark:bg-rose-950/60 dark:border-rose-500/35 dark:text-rose-300 font-medium hidden sm:inline truncate">
                no {profile.allergens.join(", ")}
              </span>
            )}
          </div>
          <button
            type="button"
            onClick={newChat}
            className="text-xs text-slate-500 hover:text-slate-900 dark:text-slate-400 dark:hover:text-cyan-300 font-medium shrink-0 transition-colors"
          >
            New chat
          </button>
        </div>

        <div className="relative z-10 flex-1 overflow-y-auto p-4 space-y-4">
          {messageListNode}
          {previewCardNode}
          {lastPlacedOrderNode}
          {noticeBannerNode}
          <div ref={endRef} />
        </div>

        {pendingReplaceCard && <div className="relative z-10 mx-3 mb-2">{replaceCartBannerNode}</div>}
        {error && <div className="relative z-10 mx-3 mb-2">{errorBannerNode}</div>}

        <form onSubmit={handleSubmit} className="relative z-10 p-3 border-t border-slate-600/75 dark:border-slate-400/60 bg-white dark:bg-slate-900 flex gap-2">
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={inputLocked ? "Thinking..." : "Ask or order..."}
            disabled={inputLocked}
            className="flex-1 px-3.5 py-2.5 rounded-xl border-[1.5px] border-slate-600/85 dark:border-slate-400/70 bg-white dark:bg-slate-800 text-slate-900 dark:text-white placeholder:text-slate-400 dark:placeholder:text-slate-500 text-sm focus:outline-none focus:ring-2 focus:ring-orange-500 dark:focus:ring-violet-500 disabled:bg-slate-50 dark:disabled:bg-slate-900 transition"
          />
          <button
            type="button"
            disabled={busy && !inCall}
            onClick={openVoiceMode}
            className="animate-mic-glow px-3.5 py-2.5 rounded-xl text-sm font-medium flex items-center gap-1.5 border-[1.5px] transition-all duration-200 active:scale-[0.95] disabled:opacity-50 bg-orange-50 border-slate-600/85 text-[#c2410c] hover:bg-orange-100 dark:bg-violet-500/15 dark:border-slate-400/70 dark:text-violet-300 dark:hover:bg-violet-500/25"
            title="Voice mode"
            aria-label="Start voice mode"
          >
            <Mic className="w-4 h-4" />
            <span className="hidden sm:inline">Voice</span>
          </button>
          <button
            type="submit"
            disabled={inputLocked || !input.trim()}
            className="px-4 py-2.5 rounded-xl bg-[#c2410c] hover:bg-[#9a3412] dark:bg-gradient-to-r dark:from-violet-600 dark:to-indigo-600 dark:hover:from-violet-500 dark:hover:to-indigo-500 text-white text-sm font-medium flex items-center gap-1.5 transition-all duration-200 active:scale-[0.95] disabled:opacity-50"
          >
            <Send className="w-4 h-4" />
          </button>
        </form>
      </div>
    </div>
  );
}
