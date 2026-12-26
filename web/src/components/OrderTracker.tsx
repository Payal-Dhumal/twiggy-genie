import { CheckCircle2, Clock, XCircle } from "lucide-react";
import type { Order } from "../types";

export function OrderTracker({
  order,
  onCancel,
}: {
  order: Order;
  onCancel?: (orderId: string) => void;
}) {
  const isCancelled = order.status === "CANCELLED";

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-3">
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="text-sm font-semibold text-slate-900">{order.restaurant_name}</div>
          <div className="text-xs text-slate-500">
            Order #{order.order_id.slice(0, 8)} • ₹{order.total} • ETA {order.eta_minutes} min
          </div>
        </div>
        <span
          className={`px-2 py-0.5 rounded-full text-xs font-medium ${
            isCancelled
              ? "bg-red-50 text-red-700"
              : order.status === "DELIVERED"
              ? "bg-emerald-50 text-emerald-700"
              : "bg-orange-50 text-twiggy-700"
          }`}
        >
          {order.status}
        </span>
      </div>

      <div className="space-y-1.5">
        {(order.timeline ?? []).map((t) => (
          <div key={t.stage} className="flex items-center gap-2 text-xs">
            {t.stage === "CANCELLED" ? (
              <XCircle className="w-3.5 h-3.5 text-red-500 shrink-0" />
            ) : t.reached ? (
              <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500 shrink-0" />
            ) : (
              <Clock className="w-3.5 h-3.5 text-slate-300 shrink-0" />
            )}
            <span className={t.reached ? "text-slate-800 font-medium" : "text-slate-400"}>{t.stage}</span>
            <span className={`ml-auto ${t.reached ? "text-slate-600" : "text-slate-400"}`}>
              {t.reached ? "" : "est. "}
              {new Date(t.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
            </span>
          </div>
        ))}
      </div>

      <div className="text-xs text-slate-500 border-t border-slate-100 pt-2">
        {(order.items ?? []).map((i) => `${i.quantity}× ${i.name}`).join(", ")}
      </div>

      {order.can_cancel && onCancel && (
        <button
          type="button"
          onClick={() => onCancel(order.order_id)}
          className="w-full py-1.5 rounded-lg border border-red-200 text-red-600 hover:bg-red-50 text-xs font-medium"
        >
          Cancel order
        </button>
      )}
    </div>
  );
}
