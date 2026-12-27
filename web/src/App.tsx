import { useEffect, useState } from "react";
import { ClipboardList, LogOut, MessageSquare, Moon, ShoppingBag, Sun, Trash2, Minus, Plus, User as UserIcon, X, Clock } from "lucide-react";
import { api } from "./api";
import { AuthView } from "./components/AuthView";
import { BrandLogo } from "./components/BrandLogo";
import { ChatView } from "./components/ChatView";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { OrdersView } from "./components/OrdersView";
import { ProfileView } from "./components/ProfileView";
import type { Cart, Order, Profile } from "./types";

export default function App() {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<"chat" | "orders" | "profile">("chat");
  const [highlightOrderId, setHighlightOrderId] = useState<string | null>(null);
  const [cart, setCart] = useState<Cart | null>(null);
  const [latestOrder, setLatestOrder] = useState<Order | null>(null);
  const [cartOpen, setCartOpen] = useState(false);
  const [cartBusy, setCartBusy] = useState(false);
  const [checkoutTrigger, setCheckoutTrigger] = useState(0);
  const [cartMutatedSeq, setCartMutatedSeq] = useState(0);
  const [theme, setTheme] = useState<"light" | "dark">(() => {
    try {
      return localStorage.getItem("twiggy:theme") === "dark" ? "dark" : "light";
    } catch {
      return "light";
    }
  });

  useEffect(() => {
    const root = document.documentElement;
    if (theme === "dark") {
      root.classList.add("dark");
    } else {
      root.classList.remove("dark");
    }
    try {
      localStorage.setItem("twiggy:theme", theme);
    } catch {
      // ignore
    }
  }, [theme]);

  const toggleTheme = (e?: React.MouseEvent<HTMLButtonElement>) => {
    const next: "light" | "dark" = theme === "dark" ? "light" : "dark";
    const root = document.documentElement;
    const apply = () => {
      root.classList.add("theme-transitioning");
      setTheme(next);
      if (next === "dark") root.classList.add("dark");
      else root.classList.remove("dark");
      window.setTimeout(() => root.classList.remove("theme-transitioning"), 460);
    };

    const docAny = document as Document & {
      startViewTransition?: (cb: () => void) => { ready: Promise<void> };
    };
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (!reduced && typeof docAny.startViewTransition === "function" && e) {
      const rect = e.currentTarget.getBoundingClientRect();
      const x = rect.left + rect.width / 2;
      const y = rect.top + rect.height / 2;
      const endRadius = Math.hypot(
        Math.max(x, window.innerWidth - x),
        Math.max(y, window.innerHeight - y)
      );
      const vt = docAny.startViewTransition(() => {
        if (next === "dark") root.classList.add("dark");
        else root.classList.remove("dark");
        setTheme(next);
      });
      vt.ready
        .then(() => {
          root.animate(
            {
              clipPath: [
                `circle(0px at ${x}px ${y}px)`,
                `circle(${endRadius}px at ${x}px ${y}px)`,
              ],
            },
            {
              duration: 520,
              easing: "cubic-bezier(0.22, 1, 0.36, 1)",
              pseudoElement: "::view-transition-new(root)",
            }
          );
        })
        .catch(() => {});
    } else {
      apply();
    }
  };

  // Close Cart drawer on Escape
  useEffect(() => {
    if (!cartOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setCartOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [cartOpen]);

  useEffect(() => {
    api
      .me()
      .then(setProfile)
      .catch(() => setProfile(null))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (!profile) {
      setCart(null);
      setLatestOrder(null);
      return;
    }
    api.getCart().then(setCart).catch(() => {});
    api.listOrders().then((list) => setLatestOrder(list[0] ?? null)).catch(() => {});
  }, [profile]);

  // Keep cart and latest order fresh whenever the Cart drawer is opened
  useEffect(() => {
    if (!cartOpen || !profile) return;
    api.getCart().then(setCart).catch(() => {});
    api.listOrders().then((list) => setLatestOrder(list[0] ?? null)).catch(() => {});
  }, [cartOpen, profile]);

  useEffect(() => {
    const onUnauthorized = () => {
      setProfile(null);
      setCart(null);
      setCartOpen(false);
      setTab("chat");
    };
    window.addEventListener("twiggy:unauthorized", onUnauthorized);
    return () => window.removeEventListener("twiggy:unauthorized", onUnauthorized);
  }, []);

  const logout = async () => {
    await api.logout().catch(() => {});
    setProfile(null);
    setCart(null);
    setCartOpen(false);
  };

  const cartCount = cart ? cart.items.reduce((sum, it) => sum + it.quantity, 0) : 0;

  const updateCartQty = async (dishId: string, nextQty: number) => {
    setCartBusy(true);
    try {
      const updated = await api.setCartItem(dishId, Math.max(0, nextQty));
      setCart(updated);
      setCartMutatedSeq((n) => n + 1);
    } catch {
      // ignore
    } finally {
      setCartBusy(false);
    }
  };

  const clearCart = async () => {
    setCartBusy(true);
    try {
      const updated = await api.clearCart();
      setCart(updated);
      setCartMutatedSeq((n) => n + 1);
    } catch {
      // ignore
    } finally {
      setCartBusy(false);
    }
  };

  const startCheckoutFromDrawer = () => {
    setCartOpen(false);
    setTab("chat");
    setCheckoutTrigger((n) => n + 1);
  };

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <BrandLogo size="lg" />
      </div>
    );
  }

  if (!profile) {
    return <AuthView onAuth={(p) => setProfile(p)} theme={theme} onToggleTheme={toggleTheme} />;
  }

  return (
    <div className="h-dvh overflow-hidden flex flex-col bg-slate-50 dark:bg-[#070b14]">
      <header className="h-14 bg-white dark:bg-slate-900 border-b-[1.5px] border-slate-600/75 dark:border-slate-400/60 px-4 flex items-center justify-between gap-3 shrink-0">
        <button
          type="button"
          onClick={() => setTab("chat")}
          className="focus:outline-none focus:ring-2 focus:ring-orange-500 dark:focus:ring-violet-500 rounded-md transition-transform active:scale-95"
        >
          <BrandLogo />
        </button>

        <nav className="flex items-center gap-1" aria-label="Main navigation">
          <button
            type="button"
            onClick={() => setTab("chat")}
            className={`min-h-[36px] px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 transition-all duration-200 active:scale-[0.97] focus:outline-none focus:ring-2 focus:ring-orange-500 dark:focus:ring-violet-500 ${
              tab === "chat"
                ? "bg-orange-50 text-[#c2410c] shadow-sm dark:bg-violet-500/15 dark:text-violet-300 dark:ring-1 dark:ring-violet-500/30"
                : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800/80"
            }`}
          >
            <MessageSquare className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Chat</span>
          </button>
          <button
            type="button"
            onClick={() => setTab("orders")}
            className={`min-h-[36px] px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 transition-all duration-200 active:scale-[0.97] focus:outline-none focus:ring-2 focus:ring-orange-500 dark:focus:ring-violet-500 ${
              tab === "orders"
                ? "bg-orange-50 text-[#c2410c] shadow-sm dark:bg-violet-500/15 dark:text-violet-300 dark:ring-1 dark:ring-violet-500/30"
                : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800/80"
            }`}
          >
            <ClipboardList className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Orders</span>
          </button>
          <button
            type="button"
            onClick={() => setTab("profile")}
            className={`min-h-[36px] px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 transition-all duration-200 active:scale-[0.97] focus:outline-none focus:ring-2 focus:ring-orange-500 dark:focus:ring-violet-500 ${
              tab === "profile"
                ? "bg-orange-50 text-[#c2410c] shadow-sm dark:bg-violet-500/15 dark:text-violet-300 dark:ring-1 dark:ring-violet-500/30"
                : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800/80"
            }`}
          >
            <UserIcon className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Profile</span>
          </button>

          {/* Dark / Light theme toggle */}
          <button
            type="button"
            onClick={toggleTheme}
            aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
            title={theme === "dark" ? "Light mode" : "Dark mode"}
            className="ml-1 p-2 rounded-lg text-slate-500 hover:text-slate-800 hover:bg-slate-100 dark:text-cyan-300 dark:hover:bg-slate-800/80 focus:outline-none focus:ring-2 focus:ring-orange-500 dark:focus:ring-violet-500 transition-all duration-300 active:scale-90"
          >
            <span className="block transition-transform duration-500" style={{ transform: theme === "dark" ? "rotate(180deg)" : "rotate(0deg)" }}>
              {theme === "dark" ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
            </span>
          </button>

          {/* Top-right Live Cart trigger */}
          <button
            type="button"
            onClick={() => setCartOpen(true)}
            aria-label="Open cart"
            className={`ml-1 min-h-[36px] px-3 py-1.5 rounded-full text-xs font-semibold flex items-center gap-1.5 border transition-all duration-200 active:scale-[0.96] focus:outline-none focus:ring-2 focus:ring-orange-500 dark:focus:ring-violet-500 ${
              cartCount > 0
                ? "bg-[#c2410c] border-[#c2410c] text-white hover:bg-[#9a3412] dark:bg-gradient-to-r dark:from-violet-600 dark:to-indigo-600 dark:border-violet-500/50 dark:hover:from-violet-500 dark:hover:to-indigo-500 shadow-sm dark:shadow-violet-900/40"
                : "bg-white border-[1.5px] border-slate-600/80 text-slate-700 hover:bg-slate-100 dark:bg-slate-800 dark:border-slate-400/65 dark:text-slate-200 dark:hover:bg-slate-700"
            }`}
          >
            <ShoppingBag className="w-3.5 h-3.5" />
            <span>{cartCount}</span>
            {cart && cartCount > 0 && (
              <span className="hidden sm:inline opacity-90">· ₹{cart.total}</span>
            )}
          </button>

          <button
            type="button"
            onClick={logout}
            aria-label="Log out"
            className="ml-1 p-2 rounded-lg text-slate-500 hover:text-slate-800 hover:bg-slate-100 dark:text-slate-400 dark:hover:text-white dark:hover:bg-slate-800/80 focus:outline-none focus:ring-2 focus:ring-orange-500 dark:focus:ring-violet-500 transition-all duration-200 active:scale-95"
            title="Log out"
          >
            <LogOut className="w-4 h-4" />
          </button>
        </nav>
      </header>

      <main className="flex-1 min-h-0 overflow-hidden">
        <ErrorBoundary>
          {/* Keep ChatView mounted across tab switches so history, preview, and active voice calls persist */}
          <div className={tab === "chat" ? "h-full animate-tab-enter" : "hidden"}>
            <ChatView
              profile={profile}
              cart={cart}
              theme={theme}
              onToggleTheme={toggleTheme}
              onCartChange={setCart}
              checkoutTrigger={checkoutTrigger}
              onCheckoutHandled={() => setCheckoutTrigger(0)}
              cartMutatedSeq={cartMutatedSeq}
              onOrderUpdated={(order) => setLatestOrder(order)}
              onOrderPlaced={(orderId) => {
                setHighlightOrderId(orderId);
                setTab("orders");
              }}
            />
          </div>
          {tab === "orders" && (
            <div key="orders" className="h-full animate-tab-enter">
              <OrdersView highlightOrderId={highlightOrderId} />
            </div>
          )}
          {tab === "profile" && (
            <div key="profile" className="h-full animate-tab-enter">
              <ProfileView profile={profile} onUpdated={(p) => setProfile(p)} />
            </div>
          )}
        </ErrorBoundary>
      </main>

      {/* Slide-over Live Cart Drawer */}
      {cartOpen && (
        <div className="fixed inset-0 z-40 flex justify-end">
          <div
            className="animate-backdrop-in fixed inset-0 bg-slate-900/35 dark:bg-black/65 backdrop-blur-[2px]"
            onClick={() => setCartOpen(false)}
          />
          <aside
            role="dialog"
            aria-modal="true"
            aria-label="Cart"
            className="animate-drawer-in relative z-10 flex h-full w-full max-w-sm flex-col bg-white dark:bg-slate-900 shadow-2xl border-l-[1.5px] border-slate-600/80 dark:border-slate-400/65"
          >
            <div className="flex items-center justify-between px-4 py-3.5 border-b border-slate-600/70 dark:border-slate-400/60">
              <div className="flex items-center gap-2">
                <ShoppingBag className="w-4 h-4 text-[#c2410c] dark:text-violet-400" />
                <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                  Cart {cartCount > 0 ? `(${cartCount})` : ""}
                </h2>
              </div>
              <div className="flex items-center gap-1">
                {cart && cart.items.length > 0 && (
                  <button
                    type="button"
                    disabled={cartBusy}
                    onClick={clearCart}
                    className="p-1.5 rounded-lg text-slate-400 hover:text-red-600 hover:bg-red-50 dark:hover:bg-red-950/50"
                    title="Clear cart"
                    aria-label="Clear cart"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setCartOpen(false)}
                  className="p-1.5 rounded-lg text-slate-500 hover:text-slate-900 hover:bg-slate-100 dark:text-slate-400 dark:hover:text-white dark:hover:bg-slate-800"
                  aria-label="Close cart"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>

            <div className="flex-1 overflow-y-auto p-4 space-y-5">
              {!cart || cart.items.length === 0 ? (
                <div className="flex flex-col items-center justify-center text-center text-slate-400 dark:text-slate-500 gap-2 py-8">
                  <ShoppingBag className="w-8 h-8 opacity-40" />
                  <p className="text-sm">Your cart is empty</p>
                </div>
              ) : (
                <div className="space-y-4">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-slate-800 dark:text-slate-200">{cart.restaurant_name}</span>
                    {cart.eta_minutes && (
                      <span className="inline-flex items-center gap-1 text-[11px] text-slate-500 dark:text-slate-400">
                        <Clock className="w-3 h-3" /> {cart.eta_minutes}m
                      </span>
                    )}
                  </div>

                  <div className="divide-y divide-slate-100 dark:divide-slate-800">
                    {cart.items.map((it) => (
                      <div key={it.dish_id} className="py-2.5 flex items-center justify-between gap-2 text-xs">
                        <div className="min-w-0 flex-1">
                          <div className="font-medium text-slate-800 dark:text-slate-100 truncate">{it.name}</div>
                          <div className="text-[11px] text-slate-400">₹{it.unit_price}</div>
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <button
                            type="button"
                            disabled={cartBusy}
                            onClick={() => updateCartQty(it.dish_id, it.quantity - 1)}
                            className="w-6 h-6 rounded-md border border-slate-200 dark:border-slate-700 flex items-center justify-center text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50"
                            aria-label="Decrease quantity"
                          >
                            <Minus className="w-3 h-3" />
                          </button>
                          <span className="w-4 text-center font-semibold dark:text-slate-100">{it.quantity}</span>
                          <button
                            type="button"
                            disabled={cartBusy}
                            onClick={() => updateCartQty(it.dish_id, it.quantity + 1)}
                            className="w-6 h-6 rounded-md border border-slate-200 dark:border-slate-700 flex items-center justify-center text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50"
                            aria-label="Increase quantity"
                          >
                            <Plus className="w-3 h-3" />
                          </button>
                        </div>
                        <div className="w-12 text-right font-semibold text-slate-900 dark:text-white">₹{it.line_total}</div>
                      </div>
                    ))}
                  </div>

                  {cart.warnings.map((w, i) => (
                    <div key={i} className="text-xs text-amber-700 bg-amber-50 dark:text-amber-200 dark:bg-amber-950/50 p-2 rounded-lg">
                      {w}
                    </div>
                  ))}
                </div>
              )}

              {latestOrder && (
                <div className="rounded-xl border-[1.5px] border-slate-600/80 bg-slate-50 dark:border-slate-400/65 dark:bg-slate-800/60 p-3.5 space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                      Latest Order
                    </span>
                    <span
                      className={`text-[10px] font-semibold px-2 py-0.5 rounded-full ${
                        latestOrder.status === "CANCELLED"
                          ? "bg-red-100 text-red-700 dark:bg-red-950/60 dark:text-red-300"
                          : latestOrder.status === "DELIVERED"
                          ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300"
                          : "bg-orange-100 text-[#c2410c] dark:bg-violet-500/20 dark:text-violet-300"
                      }`}
                    >
                      {latestOrder.status}
                    </span>
                  </div>
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="text-xs font-semibold text-slate-900 dark:text-white truncate">
                      {latestOrder.restaurant_name}
                    </span>
                    <span className="text-xs font-bold text-slate-900 dark:text-white shrink-0">₹{latestOrder.total}</span>
                  </div>
                  <div className="text-[11px] text-slate-600 dark:text-slate-300">
                    {(latestOrder.items ?? []).map((i) => `${i.quantity}× ${i.name}`).join(", ")}
                  </div>
                  <div className="flex items-center justify-between pt-1 text-[11px] text-slate-500 dark:text-slate-400">
                    <span>Ref {latestOrder.order_id.slice(0, 8)} · ETA {latestOrder.eta_minutes}m</span>
                    <button
                      type="button"
                      onClick={() => {
                        setCartOpen(false);
                        setHighlightOrderId(latestOrder.order_id);
                        setTab("orders");
                      }}
                      className="font-semibold text-[#c2410c] dark:text-cyan-400 hover:underline transition"
                    >
                      Track Order
                    </button>
                  </div>
                </div>
              )}
            </div>

            {cart && cart.items.length > 0 && (
              <div className="border-t border-slate-600/70 dark:border-slate-400/60 p-4 space-y-3 bg-slate-50/70 dark:bg-slate-950/50">
                <div className="flex items-center justify-between text-sm font-bold text-slate-900 dark:text-white">
                  <span>Total</span>
                  <span>₹{cart.total}</span>
                </div>
                <button
                  type="button"
                  disabled={cartBusy}
                  onClick={startCheckoutFromDrawer}
                  className="w-full py-2.5 rounded-xl bg-[#c2410c] hover:bg-[#9a3412] dark:bg-gradient-to-r dark:from-violet-600 dark:to-indigo-600 dark:hover:from-violet-500 dark:hover:to-indigo-500 text-white text-sm font-semibold transition-all duration-200 active:scale-[0.98] disabled:opacity-50"
                >
                  Checkout
                </button>
              </div>
            )}
          </aside>
        </div>
      )}
    </div>
  );
}
