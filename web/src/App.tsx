import { useEffect, useState } from "react";
import { ClipboardList, LogOut, MessageSquare, User as UserIcon, Utensils } from "lucide-react";
import { api } from "./api";
import { AuthView } from "./components/AuthView";
import { ChatView } from "./components/ChatView";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { OrdersView } from "./components/OrdersView";
import { ProfileView } from "./components/ProfileView";
import type { Profile } from "./types";

export default function App() {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<"chat" | "orders" | "profile">("chat");
  const [highlightOrderId, setHighlightOrderId] = useState<string | null>(null);

  useEffect(() => {
    api
      .me()
      .then(setProfile)
      .catch(() => setProfile(null))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    const onUnauthorized = () => {
      setProfile(null);
      setTab("chat");
    };
    window.addEventListener("twiggy:unauthorized", onUnauthorized);
    return () => window.removeEventListener("twiggy:unauthorized", onUnauthorized);
  }, []);

  const logout = async () => {
    await api.logout().catch(() => {});
    setProfile(null);
  };

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center text-slate-500 text-sm">
        Loading Twiggy Genie...
      </div>
    );
  }

  if (!profile) {
    return <AuthView onAuth={(p) => setProfile(p)} />;
  }

  return (
    <div className="h-screen overflow-hidden flex flex-col bg-slate-50">
      <header className="h-14 bg-white border-b border-slate-200 px-4 flex items-center justify-between shrink-0">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-[#c2410c] text-white flex items-center justify-center">
            <Utensils className="w-4 h-4" />
          </div>
          <span className="font-bold text-slate-900">Twiggy Genie</span>
        </div>

        <nav className="flex items-center gap-1" aria-label="Main navigation">
          <button
            type="button"
            onClick={() => setTab("chat")}
            className={`min-h-[36px] px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 transition focus:outline-none focus:ring-2 focus:ring-orange-500 ${
              tab === "chat" ? "bg-orange-50 text-[#c2410c]" : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <MessageSquare className="w-3.5 h-3.5" />
            Chat
          </button>
          <button
            type="button"
            onClick={() => setTab("orders")}
            className={`min-h-[36px] px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 transition focus:outline-none focus:ring-2 focus:ring-orange-500 ${
              tab === "orders" ? "bg-orange-50 text-[#c2410c]" : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <ClipboardList className="w-3.5 h-3.5" />
            Orders
          </button>
          <button
            type="button"
            onClick={() => setTab("profile")}
            className={`min-h-[36px] px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 transition focus:outline-none focus:ring-2 focus:ring-orange-500 ${
              tab === "profile" ? "bg-orange-50 text-[#c2410c]" : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <UserIcon className="w-3.5 h-3.5" />
            Profile
          </button>
          <button
            type="button"
            onClick={logout}
            aria-label="Log out"
            className="ml-2 p-2 rounded-lg text-slate-500 hover:text-slate-800 hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-orange-500"
            title="Log out"
          >
            <LogOut className="w-4 h-4" />
          </button>
        </nav>
      </header>

      <main className="flex-1 min-h-0 overflow-hidden">
        <ErrorBoundary>
          {tab === "chat" ? (
            <ChatView
              profile={profile}
              onOrderPlaced={(orderId) => {
                setHighlightOrderId(orderId);
                setTab("orders");
              }}
            />
          ) : tab === "orders" ? (
            <OrdersView highlightOrderId={highlightOrderId} />
          ) : (
            <ProfileView profile={profile} onUpdated={(p) => setProfile(p)} />
          )}
        </ErrorBoundary>
      </main>
    </div>
  );
}
