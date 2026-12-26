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
import type { Cart, ChatMessage, FoodCardItem, Order, PreviewOrder, Profile, ToolTraceItem } from "../types";
import { OrderTracker } from "./OrderTracker";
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
      {cards.map((card) => {
        const d = card.dish;
        const diet = dietBadge(d);
        const spice = spiceLabel(d.spice_level);
        const isAdded = Boolean(addedDishIds[d.id]);
        const allergens = Array.isArray(d.allergens) ? d.allergens : null;

        return (
          <div
            key={d.id}
            className="rounded-xl border border-slate-200 bg-white p-3 flex flex-col justify-between gap-2.5 hover:border-orange-300 transition shadow-sm"
          >
            <div className="space-y-1.5">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="font-semibold text-sm text-slate-900 leading-tight truncate">{d.name}</div>
                  <div className="text-xs text-slate-500 mt-0.5 truncate">
                    {card.restaurantName} · ★ {card.restaurantRating.toFixed(1)}
                  </div>
                </div>
                <div className="text-sm font-bold text-slate-900 shrink-0">₹{d.price}</div>
              </div>

              <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                {!card.isOpen && (
                  <span className="px-1.5 py-0.5 rounded border border-amber-200 bg-amber-50 text-amber-800 font-medium">
                    {card.openHours ? `Opens ${card.openHours}` : "Closed"}
                  </span>
                )}
                {diet && (
                  <span className={`px-1.5 py-0.5 rounded border font-medium ${diet.cls}`}>{diet.label}</span>
                )}
                <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 font-medium">
                  <Clock className="w-3 h-3 text-slate-500" />
                  {card.etaMinutes} min
                </span>
                {spice && (
                  <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-orange-50 text-[#c2410c] font-medium">
                    <Flame className="w-3 h-3" />
                    {spice}
                  </span>
                )}
              </div>

              {(allergens === null || allergens.length > 0) && (
                <div className="text-[11px] text-slate-600">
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
              className={`w-full min-h-[36px] py-1.5 px-3 rounded-lg text-xs font-semibold flex items-center justify-center gap-1.5 transition disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-orange-500 ${
                !card.isOpen
                  ? "bg-slate-200 text-slate-600 cursor-not-allowed"
                  : isAdded
                  ? "bg-emerald-700 text-white"
                  : "bg-[#c2410c] hover:bg-[#9a3412] text-white"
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

export function ChatView({
  profile,
  onOrderPlaced,
}: {
  profile: Profile;
  onOrderPlaced?: (orderId: string) => void;
}) {
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [cart, setCart] = useState<Cart | null>(null);
  const [preview, setPreview] = useState<PreviewOrder | null>(null);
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
  const endRef = useRef<HTMLDivElement>(null);
  const ordersRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api.getCart().then(setCart).catch(() => {});
    api.listOrders().then(setOrders).catch(() => {});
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

  // Push live updates over SSE (Bug 4: no setInterval polling)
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
      },
    });
    return unsubscribe;
  }, [hasActiveOrder]);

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
          }
        },
        onOrderStatus: (o) => {
          if (o && Array.isArray(o.timeline) && Array.isArray(o.items)) {
            setOrders((prev) => {
              const rest = prev.filter((x) => x.order_id !== o.order_id);
              return [o, ...rest];
            });
            setLastPlacedOrder(o);
            setHighlightedOrderId(o.order_id);
            setPreview(null);
            onOrderPlaced?.(o.order_id);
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

  const handleConfirmPlaceOrder = async () => {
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
      setHighValueAckStep(false);
      setLastPlacedOrder(placed);
      setHighlightedOrderId(placed.order_id);
      if (inCall) {
        setVoicePanel("order");
      } else {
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
    setMessages((prev) => [
      ...prev,
      { id: `vu-${Date.now()}`, role: "user", content: text },
      { id: asstId, role: "assistant", content: "", tool_trace: [] },
    ]);
  }, []);

  const handleVoiceGenieEvent = useCallback((eventName: string, data: any) => {
    const asstId = voiceAsstIdRef.current;
    switch (eventName) {
      case "token":
        if (!asstId) return;
        voiceTextRef.current += data?.text ?? "";
        setMessages((prev) =>
          prev.map((m) => (m.id === asstId ? { ...m, content: voiceTextRef.current } : m))
        );
        break;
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
            setVoicePanel("cart");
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
          setPreview(data as PreviewOrder);
          setVoicePanel("checkout");
        } else {
          setPreview(null);
        }
        break;
      case "order_status":
        if (data && Array.isArray(data.timeline) && Array.isArray(data.items)) {
          const placed = data as Order;
          setOrders((prev) => [placed, ...prev.filter((x) => x.order_id !== placed.order_id)]);
          setLastPlacedOrder(placed);
          setHighlightedOrderId(placed.order_id);
          setPreview(null);
        } else {
          api.listOrders().then(setOrders).catch(() => {});
        }
        setVoicePanel("order");
        break;
      case "error":
        setError(data?.message ?? "Voice error");
        break;
      case "done":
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
      <div className="rounded-xl border-2 border-twiggy-500 bg-orange-50/70 p-4 space-y-3 shadow-sm">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-bold text-slate-900">Order Preview — {preview.restaurant_name}</h3>
            <p className="text-[11px] text-slate-500">Deliver to: {preview.address}</p>
          </div>
          <span className="text-xs font-semibold px-2 py-0.5 rounded-full bg-white border border-orange-200 text-twiggy-700 shrink-0">
            ETA {preview.eta_minutes} min
          </span>
        </div>

        <div className="rounded-lg bg-white border border-orange-100 p-2.5 text-xs text-slate-700 space-y-1.5">
          {preview.items.map((it) => (
            <div key={it.dish_id} className="flex justify-between gap-2">
              <span>
                {it.quantity}× {it.name}
              </span>
              <span className="font-medium text-slate-900">₹{it.line_total}</span>
            </div>
          ))}
        </div>

        <div className="space-y-1 text-xs border-t border-orange-200 pt-2">
          <div className="flex justify-between text-slate-600">
            <span>Subtotal</span>
            <span>₹{preview.total}</span>
          </div>
          <div className="flex justify-between text-slate-600">
            <span>Delivery charges</span>
            <span className="text-emerald-700 font-medium">Free (₹0)</span>
          </div>
          <div className="flex justify-between text-slate-600">
            <span>Taxes</span>
            <span>₹0</span>
          </div>
          <div className="flex justify-between text-sm font-bold text-slate-900 pt-1">
            <span>Total</span>
            <span>₹{preview.total}</span>
          </div>
        </div>

        {preview.needs_high_value_ack && (
          <div className="flex items-center gap-2 p-2.5 rounded-lg bg-amber-100 text-amber-900 text-xs">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <span>
              {highValueAckStep
                ? `Final confirmation required for high-value order of ₹${preview.total}.`
                : "Order exceeds ₹2,000 — requires an additional explicit confirmation."}
            </span>
          </div>
        )}
        {preview.warnings?.map((w, i) => (
          <div key={i} className="text-xs text-amber-800 bg-amber-50 p-2 rounded">
            ⚠ {w}
          </div>
        ))}
        <div className="flex gap-2">
          <button
            type="button"
            disabled={busy || cartBusy}
            onClick={handleConfirmPlaceOrder}
            className="flex-1 py-2.5 rounded-lg bg-[#c2410c] hover:bg-[#9a3412] text-white text-xs font-semibold disabled:opacity-50 transition"
          >
            {cartBusy
              ? "Placing order..."
              : preview.needs_high_value_ack && highValueAckStep
              ? `Confirm ₹${preview.total} and Place Order`
              : "Confirm and Place Order"}
          </button>
          <button
            type="button"
            disabled={busy || cartBusy}
            onClick={() => {
              setPreview(null);
              setHighValueAckStep(false);
              setNotice(null);
            }}
            className="px-4 py-2.5 rounded-lg border border-slate-300 bg-white text-slate-700 text-xs font-medium hover:bg-slate-50"
          >
            Cancel
          </button>
        </div>
      </div>
    ) : null;

  const lastPlacedOrderNode = lastPlacedOrder ? (
    <div className="rounded-xl border border-emerald-300 bg-emerald-50 p-4 space-y-2.5">
      <div className="flex items-center gap-2 text-emerald-800">
        <CheckCircle2 className="w-5 h-5 shrink-0" />
        <div>
          <div className="text-sm font-bold">Order placed successfully!</div>
          <div className="text-xs text-emerald-700">
            Order #{lastPlacedOrder.order_id.slice(0, 8)} · {lastPlacedOrder.restaurant_name} · ETA{" "}
            {lastPlacedOrder.eta_minutes} min
          </div>
        </div>
      </div>
      <div className="text-xs text-emerald-900">
        {(lastPlacedOrder.items ?? []).map((i) => `${i.quantity}× ${i.name}`).join(", ")} ·{" "}
        <span className="font-semibold">₹{lastPlacedOrder.total}</span>
      </div>
      <button
        type="button"
        onClick={() => handleTrackOrderClick(lastPlacedOrder.order_id)}
        className="px-4 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold transition"
      >
        Track Order
      </button>
    </div>
  ) : null;

  const cartCardNode = (
    <div className="bg-white rounded-2xl border border-slate-200 p-4">
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-2">
          <ShoppingBag className="w-4 h-4 text-[#c2410c]" />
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

          <div className="border-t border-slate-100 pt-2 space-y-1 text-xs">
            <div className="flex justify-between text-slate-500">
              <span>Subtotal</span>
              <span>₹{cart.total}</span>
            </div>
            <div className="flex justify-between text-slate-500">
              <span>Delivery fee</span>
              <span className="text-emerald-600 font-medium">Free (₹0)</span>
            </div>
            <div className="flex justify-between text-slate-500">
              <span>Taxes</span>
              <span>₹0</span>
            </div>
            <div className="flex justify-between text-sm font-bold text-slate-900 pt-1">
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
              {cartBusy ? "Preparing preview..." : "Proceed to Checkout"}
            </button>
          )}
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
        <div className="h-full flex flex-col items-center justify-center text-center px-4 py-12 text-slate-500">
          <div className="w-12 h-12 rounded-2xl bg-orange-50 text-twiggy-500 flex items-center justify-center mb-3">
            <Sparkles className="w-6 h-6" />
          </div>
          <p className="text-sm font-medium text-slate-700">What are you craving today?</p>
          <p className="text-xs mt-1 max-w-sm">
            Your diet and allergen limits are enforced in server code on every search, cart change, and order.
          </p>
          <div className="mt-4 flex flex-wrap gap-2 justify-center">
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
                className="text-xs px-3 py-1.5 rounded-full border border-orange-300 bg-orange-50 text-[#c2410c] font-medium hover:bg-orange-100 transition"
              >
                Your usual from {usual.restaurant_name}?
              </button>
            )}
            {suggestionChips.map((s) => (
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

      {messages.map((m, idx) => {
        const foodCards =
          m.role === "assistant" && Array.isArray(m.cards) && m.cards.length > 0
            ? m.cards.map(foodItemToCard)
            : [];
        const displayText = m.content;
        const isLastAssistant = idx === messages.length - 1 && m.role === "assistant";

        return (
          <div key={m.id} className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
            <div
              className={`max-w-[88%] rounded-2xl px-4 py-3 text-sm break-words ${
                m.role === "user"
                  ? "bg-[#c2410c] text-white shadow-sm whitespace-pre-wrap"
                  : "bg-slate-50 text-slate-800 border border-slate-200 shadow-sm"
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
                        : "bg-white border-slate-200 text-slate-500 hover:text-[#c2410c] hover:border-orange-300"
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
                  {m.meta?.tool_calls !== undefined && (
                    <span className="text-[10px] text-slate-400">
                      {m.meta.tool_calls} tools · {m.meta.latency_ms ?? 0}ms
                      {m.meta.cost_usd ? ` · $${m.meta.cost_usd.toFixed(5)}` : ""}
                    </span>
                  )}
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
        cart && cart.items.length > 0 ? (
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
          {messageListNode}
          {previewCardNode}
          {lastPlacedOrderNode}
          {noticeBannerNode}
          <div ref={endRef} />
        </div>

        {pendingReplaceCard && <div className="mx-3 mb-2">{replaceCartBannerNode}</div>}
        {error && <div className="mx-3 mb-2">{errorBannerNode}</div>}

        <form onSubmit={handleSubmit} className="p-3 border-t border-slate-200 flex gap-2">
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={inputLocked ? "Please wait for Genie to finish..." : "Ask Genie to find or order food..."}
            disabled={inputLocked}
            className="flex-1 px-3.5 py-2.5 rounded-xl border border-slate-300 text-sm focus:outline-none focus:ring-2 focus:ring-twiggy-500 disabled:bg-slate-50"
          />
          <button
            type="button"
            disabled={busy && !inCall}
            onClick={openVoiceMode}
            className="px-3.5 py-2.5 rounded-xl text-sm font-medium flex items-center gap-1.5 border transition disabled:opacity-50 bg-orange-50 border-orange-200 text-twiggy-700 hover:bg-orange-100"
            title="Start voice mode"
          >
            <Mic className="w-4 h-4" />
            <span className="hidden sm:inline">Voice</span>
          </button>
          <button
            type="submit"
            disabled={inputLocked || !input.trim()}
            className="px-4 py-2.5 rounded-xl bg-[#c2410c] hover:bg-[#9a3412] text-white text-sm font-medium flex items-center gap-1.5 disabled:opacity-50"
          >
            <Send className="w-4 h-4" />
            <span className="hidden sm:inline">Send</span>
          </button>
        </form>
      </div>

      {/* Right Sidebar: Live Cart + Orders */}
      <div className="space-y-4 overflow-y-auto min-h-0">
        {cartCardNode}
        {ordersListNode}
      </div>
    </div>
  );
}
