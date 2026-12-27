import type { Cart, FoodCardItem, Order, PaymentUIState, PreviewOrder, Profile, SavedCard, TokenInfo, ToolTraceItem, UserMemory } from "./types";

export class ApiError extends Error {
  code?: string;
  status: number;
  constructor(message: string, status: number, code?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

async function jsonFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    ...init,
  });
  if (!res.ok) {
    if (res.status === 401 && !path.startsWith("/api/auth/")) {
      window.dispatchEvent(new CustomEvent("twiggy:unauthorized"));
    }
    let msg = `Request failed (${res.status})`;
    let code: string | undefined;
    try {
      const data = await res.json();
      if (typeof data.detail === "string") msg = data.detail;
      else if (data.detail?.message) {
        msg = data.detail.message;
        code = data.detail.code;
      }
    } catch {
      // ignore
    }
    throw new ApiError(msg, res.status, code);
  }
  return res.json() as Promise<T>;
}

export const api = {
  me: () => jsonFetch<Profile>("/api/auth/me"),
  signup: (body: {
    email: string;
    password: string;
    city: string;
    diet: string;
    allergens: string[];
    address: string;
    default_budget: number | null;
  }) => jsonFetch<Profile>("/api/auth/signup", { method: "POST", body: JSON.stringify(body) }),
  login: (body: { email: string; password: string }) =>
    jsonFetch<Profile>("/api/auth/login", { method: "POST", body: JSON.stringify(body) }),
  logout: () => jsonFetch<{ ok: boolean }>("/api/auth/logout", { method: "POST" }),
  updateProfile: (body: Partial<Profile>) =>
    jsonFetch<Profile>("/api/profile", { method: "PUT", body: JSON.stringify(body) }),
  listTokens: () => jsonFetch<TokenInfo[]>("/api/tokens"),
  createToken: (label: string) =>
    jsonFetch<TokenInfo & { token: string }>("/api/tokens", {
      method: "POST",
      body: JSON.stringify({ label }),
    }),
  revokeToken: (id: string) => jsonFetch<{ ok: boolean }>(`/api/tokens/${id}`, { method: "DELETE" }),
  getCart: () => jsonFetch<Cart>("/api/cart"),
  setCartItem: (dish_id: string, quantity: number, replace_cart = false) =>
    jsonFetch<Cart>("/api/cart/items", {
      method: "POST",
      body: JSON.stringify({ dish_id, quantity, mode: "set", replace_cart }),
    }),
  addCartItem: (dish_id: string, quantity = 1, replace_cart = false) =>
    jsonFetch<Cart>("/api/cart/items", {
      method: "POST",
      body: JSON.stringify({ dish_id, quantity, mode: "add", replace_cart }),
    }),
  clearCart: () => jsonFetch<Cart>("/api/cart", { method: "DELETE" }),
  previewCheckout: () =>
    jsonFetch<PreviewOrder>("/api/checkout/preview", { method: "POST" }),
  placeCheckout: (confirmation_id: string, acknowledged_total?: number) =>
    jsonFetch<Order>("/api/checkout/place", {
      method: "POST",
      body: JSON.stringify(
        acknowledged_total !== undefined
          ? { confirmation_id, acknowledged_total }
          : { confirmation_id }
      ),
    }),
  getSuggestions: (city: string) =>
    jsonFetch<{ city: string; meal_period: string; weather: unknown; chips: string[]; context_line: string }>(
      `/api/suggestions?city=${encodeURIComponent(city)}`
    ),
  getUsualOrder: () =>
    jsonFetch<{
      found: boolean;
      restaurant_id?: string;
      restaurant_name?: string;
      order_count?: number;
      is_open?: boolean;
      open_hours?: string;
      items: Array<{ dish_id: string; name: string; price: number; veg_type: string; order_count: number }>;
      blocked: Array<{ dish_id: string; name: string; reason: string }>;
    }>("/api/orders/usual"),
  listOrders: () => jsonFetch<Order[]>("/api/orders"),
  cancelOrder: (orderId: string) =>
    jsonFetch<{ order_id: string; status: string }>(`/api/orders/${orderId}/cancel`, { method: "POST" }),
  listCards: () => jsonFetch<SavedCard[]>("/api/payments/cards"),
  saveCard: (body: {
    nickname: string;
    cardholder_name: string;
    brand: string;
    last4: string;
    exp_month: number;
    exp_year: number;
  }) => jsonFetch<SavedCard>("/api/payments/cards", { method: "POST", body: JSON.stringify(body) }),
  deleteCard: (cardId: string) =>
    jsonFetch<{ ok: boolean }>(`/api/payments/cards/${cardId}`, { method: "DELETE" }),
  getMemory: () => jsonFetch<UserMemory>("/api/memory"),
  updateMemory: (body: Partial<UserMemory>) =>
    jsonFetch<UserMemory>("/api/memory", { method: "PUT", body: JSON.stringify(body) }),
  speak: async (text: string, signal?: AbortSignal): Promise<{ blob: Blob | null; engine: string | null }> => {
    const res = await fetch("/api/voice/speak", {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
      signal,
    });
    if (res.status === 204) {
      return { blob: null, engine: "browser" };
    }
    if (!res.ok) {
      let msg = `Speech request failed (${res.status})`;
      try {
        const data = await res.json();
        if (typeof data.detail === "string") msg = data.detail;
      } catch {
        // ignore
      }
      throw new ApiError(msg, res.status);
    }
    const blob = await res.blob();
    return { blob, engine: res.headers.get("X-TTS-Engine") };
  },
};

export interface StreamCallbacks {
  onToken: (text: string) => void;
  onToolStart: (item: ToolTraceItem) => void;
  onToolResult: (item: ToolTraceItem) => void;
  onCards?: (items: FoodCardItem[]) => void;
  onCart: (cart: Cart) => void;
  onPreview: (preview: unknown) => void;
  onPaymentUI?: (paymentUi: PaymentUIState | null) => void;
  onOrderStatus: (order: Order) => void;
  onError: (message: string) => void;
  onDone: (meta: Record<string, unknown>) => void;
}

export function subscribeOrdersStream(handlers: {
  onOrderStatus: (order: Order) => void;
  onIdle?: () => void;
  onError?: () => void;
}): () => void {
  const es = new EventSource("/api/orders/stream", { withCredentials: true });
  es.addEventListener("order_status", (ev) => {
    try {
      const data = JSON.parse((ev as MessageEvent).data) as Order;
      handlers.onOrderStatus(data);
    } catch {
      // ignore malformed event
    }
  });
  es.addEventListener("idle", () => {
    es.close();
    handlers.onIdle?.();
  });
  es.onerror = () => {
    handlers.onError?.();
  };
  return () => es.close();
}

export async function streamChat(
  body: {
    message: string;
    conversation_id?: string | null;
    confirm_button?: boolean;
    cancel_preview?: boolean;
  },
  callbacks: StreamCallbacks
): Promise<void> {
  const res = await fetch("/api/chat", {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify(body),
  });

  if (!res.ok || !res.body) {
    let msg = `Chat request failed (${res.status})`;
    try {
      const data = await res.json();
      if (typeof data.detail === "string") msg = data.detail;
      else if (data.detail?.message) msg = data.detail.message;
    } catch {
      // ignore
    }
    callbacks.onError(msg);
    return;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let sepIdx: number;
    while ((sepIdx = buffer.indexOf("\n\n")) !== -1) {
      const rawEvent = buffer.slice(0, sepIdx);
      buffer = buffer.slice(sepIdx + 2);
      let eventName = "message";
      const dataLines: string[] = [];
      for (const line of rawEvent.split("\n")) {
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
      }
      if (dataLines.length === 0) continue;
      let payload: any;
      try {
        payload = JSON.parse(dataLines.join("\n"));
      } catch {
        continue;
      }
      switch (eventName) {
        case "token":
          callbacks.onToken(payload.text ?? "");
          break;
        case "tool_start":
          callbacks.onToolStart(payload);
          break;
        case "tool_result":
          callbacks.onToolResult(payload);
          break;
        case "cards":
          callbacks.onCards?.(Array.isArray(payload.items) ? payload.items : []);
          break;
        case "cart":
          callbacks.onCart(payload);
          break;
        case "preview":
          callbacks.onPreview(payload);
          break;
        case "payment_ui":
          if (payload && typeof payload === "object" && payload.mode) {
            callbacks.onPaymentUI?.(payload as PaymentUIState);
          } else {
            callbacks.onPaymentUI?.(null);
          }
          break;
        case "order_status":
          callbacks.onOrderStatus(payload);
          break;
        case "error":
          callbacks.onError(payload.message ?? "Unknown error");
          break;
        case "done":
          callbacks.onDone(payload);
          break;
      }
    }
  }
}
