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
    <div className="animate-fade-in-up rounded-xl border-[1.5px] border-slate-600/80 dark:border-slate-400/65 bg-white dark:bg-slate-900/90 p-4 space-y-3 shadow-sm hover:shadow-md dark:hover:border-violet-400 transition-all duration-200">
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="text-sm font-semibold text-slate-900 dark:text-white">{order.restaurant_name}</div>
          <div className="text-xs text-slate-500 dark:text-slate-400">
            Ref {order.order_id.slice(0, 8)} • ₹{order.total} • ETA {order.eta_minutes} min
          </div>
        </div>
        <span
          className={`px-2 py-0.5 rounded-full text-xs font-medium ${
            isCancelled
              ? "bg-red-50 text-red-700 dark:bg-red-950/60 dark:text-red-300"
              : order.status === "DELIVERED"
              ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300"
              : "bg-orange-50 text-twiggy-700 dark:bg-violet-500/20 dark:text-violet-300"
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
              <Clock className="w-3.5 h-3.5 text-slate-300 dark:text-slate-600 shrink-0" />
            )}
            <span className={t.reached ? "text-slate-800 dark:text-slate-100 font-medium" : "text-slate-400 dark:text-slate-500"}>{t.stage}</span>
            <span className={`ml-auto ${t.reached ? "text-slate-600 dark:text-slate-300" : "text-slate-400 dark:text-slate-500"}`}>
              {t.reached ? "" : "est. "}
              {new Date(t.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
            </span>
          </div>
        ))}
      </div>

      <div className="text-xs text-slate-500 dark:text-slate-400 border-t border-slate-100 dark:border-slate-800 pt-2">
        {(order.items ?? []).map((i) => `${i.quantity}× ${i.name}`).join(", ")}
      </div>

      {order.can_cancel && onCancel && (
        <button
          type="button"
          onClick={() => onCancel(order.order_id)}
          className="w-full py-1.5 rounded-lg border border-red-200 dark:border-red-900 text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950/40 text-xs font-medium transition"
        >
          Cancel order
        </button>
      )}
    </div>
  );
}
