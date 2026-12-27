import { useEffect, useState } from "react";
import { ClipboardList, RefreshCw } from "lucide-react";
import { api, subscribeOrdersStream } from "../api";
import type { Order } from "../types";
import { OrderTracker } from "./OrderTracker";

export function OrdersView({ highlightOrderId }: { highlightOrderId?: string | null } = {}) {
  const [orders, setOrders] = useState<Order[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [activeHighlight, setActiveHighlight] = useState<string | null>(highlightOrderId ?? null);

  useEffect(() => {
    if (!highlightOrderId) return;
    setActiveHighlight(highlightOrderId);
    const t = setTimeout(() => setActiveHighlight((cur) => (cur === highlightOrderId ? null : cur)), 4000);
    return () => clearTimeout(t);
  }, [highlightOrderId]);

  const load = () => {
    setError(null);
    api
      .listOrders()
      .then(setOrders)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load orders"))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    load();
  }, []);

  const hasActive = orders.some((o) => o.status !== "DELIVERED" && o.status !== "CANCELLED");
  useEffect(() => {
    if (!hasActive) return;
    return subscribeOrdersStream({
      onOrderStatus: (updated) => {
        setOrders((prev) => [updated, ...prev.filter((x) => x.order_id !== updated.order_id)]);
      },
    });
  }, [hasActive]);

  const handleCancel = async (orderId: string) => {
    setError(null);
    try {
      await api.cancelOrder(orderId);
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not cancel order");
    }
  };

  return (
    <div className="h-full overflow-y-auto">
      <div className="max-w-3xl mx-auto p-4 sm:p-6 space-y-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <ClipboardList className="w-5 h-5 text-[#c2410c] dark:text-violet-400" />
            <h2 className="text-lg font-semibold text-slate-900 dark:text-white">Your Orders</h2>
          </div>
          <button
            type="button"
            onClick={load}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-xs font-medium text-slate-600 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-700"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            Refresh
          </button>
        </div>

        {error && (
          <div className="p-3 rounded-lg bg-red-50 border border-red-200 text-red-700 dark:bg-red-950/50 dark:border-red-900 dark:text-red-300 text-xs">{error}</div>
        )}

        {loading ? (
          <p className="text-sm text-slate-500 dark:text-slate-400">Loading order history...</p>
        ) : orders.length === 0 ? (
          <div className="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200 dark:border-slate-800 p-8 text-center text-sm text-slate-400 dark:text-slate-500">
            No orders yet.
          </div>
        ) : (
          <div className="space-y-3">
            {orders.map((order) => (
              <div
                key={order.order_id}
                className={
                  activeHighlight === order.order_id
                    ? "rounded-2xl ring-2 ring-emerald-400 transition"
                    : ""
                }
              >
                <OrderTracker order={order} onCancel={handleCancel} />
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
