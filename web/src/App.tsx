import { useEffect, useState } from "react";
import { LogOut, MessageSquare, User as UserIcon, Utensils } from "lucide-react";
import { api } from "./api";
import { AuthView } from "./components/AuthView";
import { ChatView } from "./components/ChatView";
import { ProfileView } from "./components/ProfileView";
import type { Profile } from "./types";

export default function App() {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<"chat" | "profile">("chat");

  useEffect(() => {
    api
      .me()
      .then(setProfile)
      .catch(() => setProfile(null))
      .finally(() => setLoading(false));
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
    <div className="min-h-screen flex flex-col bg-slate-50">
      <header className="h-14 bg-white border-b border-slate-200 px-4 flex items-center justify-between shrink-0">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-twiggy-500 text-white flex items-center justify-center">
            <Utensils className="w-4 h-4" />
          </div>
          <span className="font-bold text-slate-900">Twiggy Genie</span>
        </div>

        <nav className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => setTab("chat")}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 transition ${
              tab === "chat" ? "bg-orange-50 text-twiggy-700" : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <MessageSquare className="w-3.5 h-3.5" />
            Chat
          </button>
          <button
            type="button"
            onClick={() => setTab("profile")}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 transition ${
              tab === "profile" ? "bg-orange-50 text-twiggy-700" : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <UserIcon className="w-3.5 h-3.5" />
            Profile
          </button>
          <button
            type="button"
            onClick={logout}
            className="ml-2 p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100"
            title="Log out"
          >
            <LogOut className="w-4 h-4" />
          </button>
        </nav>
      </header>

      <main className="flex-1 min-h-0">
        {tab === "chat" ? (
          <ChatView profile={profile} />
        ) : (
          <ProfileView profile={profile} onUpdated={(p) => setProfile(p)} />
        )}
      </main>
    </div>
  );
}
