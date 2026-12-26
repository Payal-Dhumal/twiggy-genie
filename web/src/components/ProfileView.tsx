import { useEffect, useState } from "react";
import { Check, Copy, Key, Trash2 } from "lucide-react";
import { api } from "../api";
import type { Profile, TokenInfo } from "../types";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const DIETS = ["veg", "jain", "eggetarian", "nonveg"];
const ALLERGENS = ["peanut", "dairy", "gluten", "soy", "tree_nut", "egg", "shellfish"];

export function ProfileView({
  profile,
  onUpdated,
}: {
  profile: Profile;
  onUpdated: (p: Profile) => void;
}) {
  const [address, setAddress] = useState(profile.address);
  const [city, setCity] = useState(profile.city);
  const [diet, setDiet] = useState(profile.diet);
  const [allergens, setAllergens] = useState<string[]>(profile.allergens);
  const [budget, setBudget] = useState(profile.default_budget ? String(profile.default_budget) : "");
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [tokens, setTokens] = useState<TokenInfo[]>([]);
  const [newLabel, setNewLabel] = useState("Cursor / MCP");
  const [createdToken, setCreatedToken] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [copiedConfig, setCopiedConfig] = useState(false);

  const mcpUrl = `${window.location.origin}/mcp`;
  const mcpConfigSnippet = JSON.stringify(
    {
      mcpServers: {
        twiggy: {
          url: mcpUrl,
          headers: {
            Authorization: `Bearer ${createdToken || "<YOUR_TOKEN>"}`,
          },
        },
      },
    },
    null,
    2
  );

  const copyConfig = async () => {
    await navigator.clipboard.writeText(mcpConfigSnippet);
    setCopiedConfig(true);
    setTimeout(() => setCopiedConfig(false), 1800);
  };

  useEffect(() => {
    api.listTokens().then(setTokens).catch(() => {});
  }, []);

  const toggleAllergen = (a: string) =>
    setAllergens((prev) => (prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]));

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSaved(false);
    try {
      const updated = await api.updateProfile({
        address,
        city,
        diet,
        allergens,
        default_budget: budget ? Number(budget) : null,
      });
      onUpdated(updated);
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save profile");
    }
  };

  const generateToken = async () => {
    setError(null);
    try {
      const res = await api.createToken(newLabel || "MCP client");
      setCreatedToken(res.token);
      setTokens((prev) => [res, ...prev]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create token");
    }
  };

  const revoke = async (id: string) => {
    try {
      await api.revokeToken(id);
      setTokens((prev) =>
        prev.map((t) => (t.id === id ? { ...t, revoked_at: new Date().toISOString() } : t))
      );
    } catch {
      // ignore
    }
  };

  const copyToken = async () => {
    if (!createdToken) return;
    await navigator.clipboard.writeText(createdToken);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  return (
    <div className="h-full overflow-y-auto">
    <div className="max-w-3xl mx-auto p-4 sm:p-6 space-y-6">
      <div className="bg-white rounded-2xl border border-slate-200 p-6">
        <h2 className="text-lg font-semibold mb-4">Profile & Safety Preferences</h2>
        {error && <div className="mb-3 p-2.5 rounded-lg bg-red-50 text-red-700 text-sm">{error}</div>}
        {saved && <div className="mb-3 p-2.5 rounded-lg bg-emerald-50 text-emerald-700 text-sm">Profile saved.</div>}
        <form onSubmit={save} className="space-y-4">
          <div className="grid sm:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">City</label>
              <select
                value={city}
                onChange={(e) => setCity(e.target.value)}
                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm bg-white"
              >
                {CITIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Diet</label>
              <select
                value={diet}
                onChange={(e) => setDiet(e.target.value)}
                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm bg-white"
              >
                {DIETS.map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="grid sm:grid-cols-3 gap-4">
            <div className="sm:col-span-2">
              <label className="block text-xs font-medium text-slate-700 mb-1">Delivery address</label>
              <input
                type="text"
                value={address}
                onChange={(e) => setAddress(e.target.value)}
                placeholder="Street, area, landmark"
                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Default budget (₹)</label>
              <input
                type="number"
                min={0}
                value={budget}
                onChange={(e) => setBudget(e.target.value)}
                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
              />
            </div>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-700 mb-2">Excluded allergens</label>
            <div className="flex flex-wrap gap-2">
              {ALLERGENS.map((a) => (
                <button
                  type="button"
                  key={a}
                  onClick={() => toggleAllergen(a)}
                  className={`px-3 py-1 rounded-full text-xs font-medium border transition ${
                    allergens.includes(a)
                      ? "bg-red-50 border-red-300 text-red-700"
                      : "bg-white border-slate-200 text-slate-600"
                  }`}
                >
                  {a}
                </button>
              ))}
            </div>
          </div>

          <button
            type="submit"
            className="px-5 py-2 rounded-lg bg-twiggy-500 hover:bg-twiggy-600 text-white text-sm font-medium"
          >
            Save profile
          </button>
        </form>
      </div>

      <div className="bg-white rounded-2xl border border-slate-200 p-6">
        <div className="flex items-center gap-2 mb-3">
          <Key className="w-4 h-4 text-twiggy-600" />
          <h2 className="text-lg font-semibold">MCP Bearer Tokens</h2>
        </div>
        <p className="text-xs text-slate-500 mb-4">
          Connect Cursor, Claude Desktop, or MCP Inspector to <code className="bg-slate-100 px-1 rounded">/mcp</code>{" "}
          using a personal bearer token. Tokens are stored hashed and shown only once.
        </p>

        <div className="flex gap-2 mb-4">
          <input
            type="text"
            value={newLabel}
            onChange={(e) => setNewLabel(e.target.value)}
            placeholder="Token label"
            className="flex-1 px-3 py-2 border border-slate-300 rounded-lg text-sm"
          />
          <button
            type="button"
            onClick={generateToken}
            className="px-4 py-2 rounded-lg bg-slate-900 hover:bg-slate-800 text-white text-sm font-medium"
          >
            Generate token
          </button>
        </div>

        {createdToken && (
          <div className="mb-4 p-3 rounded-lg bg-amber-50 border border-amber-200">
            <div className="text-xs font-medium text-amber-800 mb-1">
              Copy this token now — it will not be shown again:
            </div>
            <div className="flex items-center gap-2">
              <code className="flex-1 text-xs bg-white p-2 rounded border border-amber-200 break-all">
                {createdToken}
              </code>
              <button
                type="button"
                onClick={copyToken}
                className="p-2 rounded-lg bg-white border border-amber-200 text-amber-700 hover:bg-amber-100"
              >
                {copied ? <Check className="w-4 h-4" /> : <Copy className="w-4 h-4" />}
              </button>
            </div>
          </div>
        )}

        <div className="space-y-2">
          {tokens.length === 0 && <p className="text-sm text-slate-400">No MCP tokens yet.</p>}
          {tokens.map((t) => (
            <div
              key={t.id}
              className="flex items-center justify-between p-3 rounded-lg border border-slate-200 text-sm"
            >
              <div>
                <div className="font-medium text-slate-800">{t.label}</div>
                <div className="text-xs text-slate-500">
                  Created {new Date(t.created_at).toLocaleString()}
                  {t.revoked_at && <span className="ml-2 text-red-600 font-medium">Revoked</span>}
                </div>
              </div>
              {!t.revoked_at && (
                <button
                  type="button"
                  onClick={() => revoke(t.id)}
                  className="p-1.5 text-slate-400 hover:text-red-600"
                  title="Revoke token"
                >
                  <Trash2 className="w-4 h-4" />
                </button>
              )}
            </div>
          ))}
        </div>

        <div className="mt-5 pt-4 border-t border-slate-200 space-y-2">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
              MCP Client Config Snippet
            </h3>
            <button
              type="button"
              onClick={copyConfig}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 bg-white text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              {copiedConfig ? <Check className="w-3.5 h-3.5 text-emerald-600" /> : <Copy className="w-3.5 h-3.5" />}
              {copiedConfig ? "Copied" : "Copy JSON"}
            </button>
          </div>
          <pre className="p-3 rounded-lg bg-slate-900 text-slate-100 text-[11px] overflow-x-auto leading-relaxed">
            {mcpConfigSnippet}
          </pre>
        </div>
      </div>
    </div>
    </div>
  );
}
