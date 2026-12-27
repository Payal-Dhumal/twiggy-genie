import { useEffect, useState } from "react";
import { ClipboardList, LogOut, MessageSquare, ShoppingBag, Trash2, Minus, Plus, User as UserIcon, X, Clock } from "lucide-react";
import { api } from "./api";
import { AuthView } from "./components/AuthView";
import { BrandLogo } from "./components/BrandLogo";
import { ChatView } from "./components/ChatView";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { OrdersView } from "./components/OrdersView";
import { ProfileView } from "./components/ProfileView";
import type { Cart, Profile } from "./types";

export default function App() {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<"chat" | "orders" | "profile">("chat");
  const [highlightOrderId, setHighlightOrderId] = useState<string | null>(null);
  const [cart, setCart] = useState<Cart | null>(null);
  const [cartOpen, setCartOpen] = useState(false);
  const [cartBusy, setCartBusy] = useState(false);
  const [checkoutTrigger, setCheckoutTrigger] = useState(0);
  const [cartMutatedSeq, setCartMutatedSeq] = useState(0);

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
      return;
    }
    api.getCart().then(setCart).catch(() => {});
  }, [profile]);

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
    return <AuthView onAuth={(p) => setProfile(p)} />;
  }

  return (
    <div className="h-dvh overflow-hidden flex flex-col bg-slate-50">
      <header className="h-14 bg-white border-b border-slate-200 px-4 flex items-center justify-between gap-3 shrink-0">
        <button
          type="button"
          onClick={() => setTab("chat")}
          className="focus:outline-none focus:ring-2 focus:ring-orange-500 rounded-md"
        >
          <BrandLogo />
        </button>

        <nav className="flex items-center gap-1" aria-label="Main navigation">
          <button
            type="button"
            onClick={() => setTab("chat")}
            className={`min-h-[36px] px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 transition focus:outline-none focus:ring-2 focus:ring-orange-500 ${
              tab === "chat" ? "bg-orange-50 text-[#c2410c]" : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <MessageSquare className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Chat</span>
          </button>
          <button
            type="button"
            onClick={() => setTab("orders")}
            className={`min-h-[36px] px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 transition focus:outline-none focus:ring-2 focus:ring-orange-500 ${
              tab === "orders" ? "bg-orange-50 text-[#c2410c]" : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <ClipboardList className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Orders</span>
          </button>
          <button
            type="button"
            onClick={() => setTab("profile")}
            className={`min-h-[36px] px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 transition focus:outline-none focus:ring-2 focus:ring-orange-500 ${
              tab === "profile" ? "bg-orange-50 text-[#c2410c]" : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <UserIcon className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Profile</span>
          </button>

          {/* Top-right Live Cart trigger */}
          <button
            type="button"
            onClick={() => setCartOpen(true)}
            aria-label="Open cart"
            className={`ml-2 min-h-[36px] px-3 py-1.5 rounded-full text-xs font-semibold flex items-center gap-1.5 border transition focus:outline-none focus:ring-2 focus:ring-orange-500 ${
              cartCount > 0
                ? "bg-[#c2410c] border-[#c2410c] text-white hover:bg-[#9a3412] shadow-sm"
                : "bg-white border-slate-200 text-slate-700 hover:bg-slate-100"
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
            className="ml-1 p-2 rounded-lg text-slate-500 hover:text-slate-800 hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-orange-500"
            title="Log out"
          >
            <LogOut className="w-4 h-4" />
          </button>
        </nav>
      </header>

      <main className="flex-1 min-h-0 overflow-hidden">
        <ErrorBoundary>
          {/* Keep ChatView mounted across tab switches so history, preview, and active voice calls persist */}
          <div className={tab === "chat" ? "h-full" : "hidden"}>
            <ChatView
              profile={profile}
              cart={cart}
              onCartChange={setCart}
              checkoutTrigger={checkoutTrigger}
              onCheckoutHandled={() => setCheckoutTrigger(0)}
              cartMutatedSeq={cartMutatedSeq}
              onOrderPlaced={(orderId) => {
                setHighlightOrderId(orderId);
                setTab("orders");
              }}
            />
          </div>
          {tab === "orders" && <OrdersView highlightOrderId={highlightOrderId} />}
          {tab === "profile" && <ProfileView profile={profile} onUpdated={(p) => setProfile(p)} />}
        </ErrorBoundary>
      </main>

      {/* Slide-over Live Cart Drawer */}
      {cartOpen && (
        <div className="fixed inset-0 z-40 flex justify-end">
          <div
            className="fixed inset-0 bg-slate-900/25 backdrop-blur-[1px]"
            onClick={() => setCartOpen(false)}
          />
          <aside
            role="dialog"
            aria-modal="true"
            aria-label="Cart"
            className="relative z-10 flex h-full w-full max-w-sm flex-col bg-white shadow-2xl border-l border-slate-200"
          >
            <div className="flex items-center justify-between px-4 py-3.5 border-b border-slate-200">
              <div className="flex items-center gap-2">
                <ShoppingBag className="w-4 h-4 text-[#c2410c]" />
                <h2 className="text-sm font-semibold text-slate-900">
                  Cart {cartCount > 0 ? `(${cartCount})` : ""}
                </h2>
              </div>
              <div className="flex items-center gap-1">
                {cart && cart.items.length > 0 && (
                  <button
                    type="button"
                    disabled={cartBusy}
                    onClick={clearCart}
                    className="p-1.5 rounded-lg text-slate-400 hover:text-red-600 hover:bg-red-50"
                    title="Clear cart"
                    aria-label="Clear cart"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setCartOpen(false)}
                  className="p-1.5 rounded-lg text-slate-500 hover:text-slate-900 hover:bg-slate-100"
                  aria-label="Close cart"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>

            <div className="flex-1 overflow-y-auto p-4">
              {!cart || cart.items.length === 0 ? (
                <div className="h-full flex flex-col items-center justify-center text-center text-slate-400 gap-2">
                  <ShoppingBag className="w-8 h-8 opacity-40" />
                  <p className="text-sm">Empty cart</p>
                </div>
              ) : (
                <div className="space-y-4">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-slate-800">{cart.restaurant_name}</span>
                    {cart.eta_minutes && (
                      <span className="inline-flex items-center gap-1 text-[11px] text-slate-500">
                        <Clock className="w-3 h-3" /> {cart.eta_minutes}m
                      </span>
                    )}
                  </div>

                  <div className="divide-y divide-slate-100">
                    {cart.items.map((it) => (
                      <div key={it.dish_id} className="py-2.5 flex items-center justify-between gap-2 text-xs">
                        <div className="min-w-0 flex-1">
                          <div className="font-medium text-slate-800 truncate">{it.name}</div>
                          <div className="text-[11px] text-slate-400">₹{it.unit_price}</div>
                        </div>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <button
                            type="button"
                            disabled={cartBusy}
                            onClick={() => updateCartQty(it.dish_id, it.quantity - 1)}
                            className="w-6 h-6 rounded-md border border-slate-200 flex items-center justify-center text-slate-600 hover:bg-slate-100 disabled:opacity-50"
                            aria-label="Decrease quantity"
                          >
                            <Minus className="w-3 h-3" />
                          </button>
                          <span className="w-4 text-center font-semibold">{it.quantity}</span>
                          <button
                            type="button"
                            disabled={cartBusy}
                            onClick={() => updateCartQty(it.dish_id, it.quantity + 1)}
                            className="w-6 h-6 rounded-md border border-slate-200 flex items-center justify-center text-slate-600 hover:bg-slate-100 disabled:opacity-50"
                            aria-label="Increase quantity"
                          >
                            <Plus className="w-3 h-3" />
                          </button>
                        </div>
                        <div className="w-12 text-right font-semibold text-slate-900">₹{it.line_total}</div>
                      </div>
                    ))}
                  </div>

                  {cart.warnings.map((w, i) => (
                    <div key={i} className="text-xs text-amber-700 bg-amber-50 p-2 rounded-lg">
                      {w}
                    </div>
                  ))}
                </div>
              )}
            </div>

            {cart && cart.items.length > 0 && (
              <div className="border-t border-slate-200 p-4 space-y-3 bg-slate-50/70">
                <div className="flex items-center justify-between text-sm font-bold text-slate-900">
                  <span>Total</span>
                  <span>₹{cart.total}</span>
                </div>
                <button
                  type="button"
                  disabled={cartBusy}
                  onClick={startCheckoutFromDrawer}
                  className="w-full py-2.5 rounded-xl bg-[#c2410c] hover:bg-[#9a3412] text-white text-sm font-semibold transition disabled:opacity-50"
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
