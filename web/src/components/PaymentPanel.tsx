import { useEffect, useState } from "react";
import QRCode from "qrcode";
import { Banknote, Check, Copy, CreditCard, Lock, Plus, QrCode, ShieldCheck } from "lucide-react";
import { api } from "../api";
import type { PaymentUIState, SavedCard } from "../types";

function detectCardBrand(digits: string): string {
  if (/^4/.test(digits)) return "Visa";
  if (/^(5[1-5]|2[2-7])/.test(digits)) return "Mastercard";
  if (/^(60|65|81|82|508)/.test(digits)) return "RuPay";
  if (/^3[47]/.test(digits)) return "Amex";
  return "Card";
}

function formatCardNumber(raw: string): string {
  const digits = raw.replace(/\D/g, "").slice(0, 16);
  return digits.replace(/(.{4})/g, "$1 ").trim();
}

function cardGradient(brand: string): string {
  switch (brand.toLowerCase()) {
    case "visa":
      return "from-slate-900 via-indigo-950 to-slate-800";
    case "mastercard":
      return "from-slate-900 via-slate-800 to-amber-950";
    case "rupay":
      return "from-emerald-950 via-teal-900 to-slate-900";
    default:
      return "from-slate-900 via-slate-800 to-orange-950";
  }
}

export function UpiQrPanel({
  amount,
  upiId = "twiggyfoods@icici",
  merchantName = "Twiggy Foods",
  reference = "order",
  busy,
  onPaid,
  onSwitchMethod,
}: {
  amount: number;
  upiId?: string;
  merchantName?: string;
  reference?: string;
  busy: boolean;
  onPaid: () => void;
  onSwitchMethod: () => void;
}) {
  const [qrSvg, setQrSvg] = useState<string>("");
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    const uri = `upi://pay?pa=${encodeURIComponent(upiId)}&pn=${encodeURIComponent(
      merchantName
    )}&am=${amount}&cu=INR&tn=${encodeURIComponent(`Twiggy Order ${reference}`)}`;
    QRCode.toString(uri, {
      type: "svg",
      width: 192,
      margin: 1,
      color: { dark: "#0f172a", light: "#ffffff" },
    })
      .then(setQrSvg)
      .catch(() => setQrSvg(""));
  }, [amount, merchantName, reference, upiId]);

  const handleCopy = () => {
    navigator.clipboard?.writeText(upiId).catch(() => {});
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div className="animate-pop-in rounded-xl border-[1.5px] border-slate-600/80 dark:border-slate-400/65 bg-white dark:bg-slate-900 p-4 space-y-3 shadow-sm">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <div className="w-8 h-8 rounded-lg bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 flex items-center justify-center">
            <QrCode className="w-4 h-4" />
          </div>
          <div>
            <div className="text-sm font-bold text-slate-900 dark:text-white">Pay via UPI</div>
            <div className="text-[11px] text-slate-500 dark:text-slate-400">{merchantName}</div>
          </div>
        </div>
        <div className="text-base font-bold text-slate-900 dark:text-white">₹{amount}</div>
      </div>

      <div className="flex flex-col items-center justify-center gap-2 py-2">
        <div className="p-2.5 rounded-xl border border-slate-200 bg-white shadow-inner">
          {qrSvg ? (
            <div
              className="w-44 h-44 [&>svg]:w-full [&>svg]:h-full"
              aria-label="UPI Payment QR Code"
              dangerouslySetInnerHTML={{ __html: qrSvg }}
            />
          ) : (
            <div className="w-44 h-44 flex items-center justify-center text-xs text-slate-400">
              Generating QR…
            </div>
          )}
        </div>
        <div className="flex items-center gap-1.5 text-xs text-slate-600 dark:text-slate-300 bg-slate-50 dark:bg-slate-800 px-2.5 py-1 rounded-full border border-slate-200 dark:border-slate-700">
          <span className="font-mono font-medium">{upiId}</span>
          <button
            type="button"
            onClick={handleCopy}
            className="text-slate-400 hover:text-slate-800 dark:hover:text-white"
            aria-label="Copy UPI ID"
          >
            {copied ? <Check className="w-3.5 h-3.5 text-emerald-600" /> : <Copy className="w-3.5 h-3.5" />}
          </button>
        </div>
        <div className="text-[11px] text-slate-500 dark:text-slate-400">Scan with GPay, PhonePe, Paytm, or BHIM</div>
      </div>

      <div className="flex gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={onPaid}
          className="flex-1 py-2.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold disabled:opacity-50 transition"
        >
          {busy ? "Confirming…" : `I've Paid ₹${amount} — Place Order`}
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={onSwitchMethod}
          className="px-3 py-2.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 text-xs font-medium hover:bg-slate-50 dark:hover:bg-slate-700"
        >
          Change
        </button>
      </div>
    </div>
  );
}

function VisualCard({
  card,
  selected,
  onClick,
}: {
  card: SavedCard;
  selected?: boolean;
  onClick?: () => void;
}) {
  const mm = String(card.exp_month).padStart(2, "0");
  const yy = String(card.exp_year).slice(-2);
  return (
    <button
      type="button"
      onClick={onClick}
      className={`w-full text-left rounded-2xl p-4 text-white bg-gradient-to-br shadow-md transition relative overflow-hidden ${cardGradient(
        card.brand
      )} ${selected ? "ring-2 ring-[#c2410c] ring-offset-2" : "opacity-90 hover:opacity-100"}`}
    >
      <div className="flex items-center justify-between mb-5">
        <div className="w-9 h-6 rounded-md bg-amber-300/80 border border-amber-200/70" />
        <span className="text-xs font-bold tracking-wider uppercase opacity-95">{card.brand}</span>
      </div>
      <div className="font-mono text-base tracking-[0.2em] mb-4">•••• •••• •••• {card.last4}</div>
      <div className="flex items-end justify-between gap-2 text-xs">
        <div className="min-w-0">
          <div className="text-[10px] uppercase tracking-wider text-white/60">{card.nickname}</div>
          <div className="font-semibold truncate">{card.cardholder_name}</div>
        </div>
        <div className="text-right shrink-0">
          <div className="text-[10px] uppercase tracking-wider text-white/60">Valid Thru</div>
          <div className="font-mono font-semibold">
            {mm}/{yy}
          </div>
        </div>
      </div>
    </button>
  );
}

export function PaymentPanel({
  paymentUI,
  amount,
  busy,
  onSelectMethod,
  onConfirmPayment,
  onCardSaved,
  onModeChange,
}: {
  paymentUI: PaymentUIState | null;
  amount: number;
  busy: boolean;
  onSelectMethod: (method: "cod" | "upi" | "card") => void;
  onConfirmPayment: (paymentLabel: string) => void;
  onCardSaved: (card: SavedCard, allCards: SavedCard[]) => void;
  onModeChange: (next: PaymentUIState | null) => void;
}) {
  const [cards, setCards] = useState<SavedCard[]>(paymentUI?.cards ?? []);
  const [selectedCardId, setSelectedCardId] = useState<string | null>(
    paymentUI?.selected_card?.id ?? paymentUI?.cards?.[0]?.id ?? null
  );

  // Add card form state (CVV & full card number stay local and are never transmitted)
  const [nickname, setNickname] = useState("");
  const [holderName, setHolderName] = useState("");
  const [cardNumber, setCardNumber] = useState("");
  const [expiry, setExpiry] = useState("");
  const [cvv, setCvv] = useState("");
  const [formErr, setFormErr] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (paymentUI?.cards) {
      setCards(paymentUI.cards);
      if (paymentUI.selected_card) {
        setSelectedCardId(paymentUI.selected_card.id);
      } else if (paymentUI.cards.length > 0 && !selectedCardId) {
        setSelectedCardId(paymentUI.cards[0].id);
      }
    }
  }, [paymentUI, selectedCardId]);

  const openCardFlow = async () => {
    try {
      const saved = await api.listCards();
      setCards(saved);
      if (saved.length > 0) {
        setSelectedCardId(saved[0].id);
        onModeChange({ mode: "select_card", amount, cards: saved, selected_card: saved[0] });
      } else {
        onModeChange({ mode: "add_card", amount, cards: [] });
      }
    } catch {
      onModeChange({ mode: "add_card", amount, cards: [] });
    }
  };

  const handleSaveCard = async (e: React.FormEvent) => {
    e.preventDefault();
    setFormErr(null);
    const digits = cardNumber.replace(/\D/g, "");
    if (digits.length < 12 || digits.length > 19) {
      setFormErr("Please enter a valid card number.");
      return;
    }
    const expMatch = expiry.trim().match(/^(\d{1,2})\s*\/\s*(\d{2,4})$/);
    if (!expMatch) {
      setFormErr("Use MM/YY format for expiry.");
      return;
    }
    const expMonth = Number(expMatch[1]);
    let expYear = Number(expMatch[2]);
    if (expYear < 100) expYear += 2000;
    if (expMonth < 1 || expMonth > 12 || expYear < 2024 || expYear > 2060) {
      setFormErr("Please enter a valid expiry date.");
      return;
    }
    const cvvDigits = cvv.replace(/\D/g, "");
    if (cvvDigits.length < 3 || cvvDigits.length > 4) {
      setFormErr("Please enter a valid 3 or 4 digit CVV.");
      return;
    }
    const cleanHolder = holderName.trim();
    if (!cleanHolder) {
      setFormErr("Please enter the cardholder name.");
      return;
    }
    const brand = detectCardBrand(digits);
    const last4 = digits.slice(-4);
    const cleanNickname = nickname.trim() || `${brand} ••${last4}`;

    setSaving(true);
    try {
      const saved = await api.saveCard({
        nickname: cleanNickname,
        cardholder_name: cleanHolder,
        brand,
        last4,
        exp_month: expMonth,
        exp_year: expYear,
      });
      const updatedList = [saved, ...cards];
      setCards(updatedList);
      setSelectedCardId(saved.id);
      setCardNumber("");
      setCvv("");
      setExpiry("");
      setNickname("");
      setHolderName("");
      onCardSaved(saved, updatedList);
    } catch (err) {
      setFormErr(err instanceof Error ? err.message : "Could not save card.");
    } finally {
      setSaving(false);
    }
  };

  if (!paymentUI) {
    return (
      <div className="space-y-2 pt-1">
        <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
          Choose Payment Method
        </div>
        <div className="grid grid-cols-3 gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={() => onSelectMethod("cod")}
            className="flex flex-col items-center gap-1 py-2.5 px-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:border-[#c2410c] hover:bg-orange-50/50 dark:hover:bg-orange-950/30 text-slate-700 dark:text-slate-200 text-xs font-medium transition disabled:opacity-50"
          >
            <Banknote className="w-4 h-4 text-emerald-600 dark:text-emerald-400" />
            <span>Cash</span>
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              onModeChange({
                mode: "upi_qr",
                amount,
                upi_id: "twiggyfoods@icici",
                merchant_name: "Twiggy Foods",
                reference: "twiggy",
              })
            }
            className="flex flex-col items-center gap-1 py-2.5 px-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:border-[#c2410c] hover:bg-orange-50/50 dark:hover:bg-orange-950/30 text-slate-700 dark:text-slate-200 text-xs font-medium transition disabled:opacity-50"
          >
            <QrCode className="w-4 h-4 text-indigo-600 dark:text-indigo-400" />
            <span>UPI QR</span>
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={openCardFlow}
            className="flex flex-col items-center gap-1 py-2.5 px-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:border-[#c2410c] hover:bg-orange-50/50 dark:hover:border-violet-500 dark:hover:bg-violet-950/40 text-slate-700 dark:text-slate-200 text-xs font-medium transition-all duration-200 active:scale-[0.96] disabled:opacity-50"
          >
            <CreditCard className="w-4 h-4 text-[#c2410c] dark:text-violet-400" />
            <span>Card</span>
          </button>
        </div>
      </div>
    );
  }

  if (paymentUI.mode === "upi_qr") {
    return (
      <UpiQrPanel
        amount={paymentUI.amount || amount}
        upiId={paymentUI.upi_id}
        merchantName={paymentUI.merchant_name}
        reference={paymentUI.reference}
        busy={busy}
        onPaid={() => onConfirmPayment("UPI")}
        onSwitchMethod={() => onModeChange(null)}
      />
    );
  }

  if (paymentUI.mode === "select_card") {
    const activeCard =
      cards.find((c) => c.id === selectedCardId) ?? paymentUI.selected_card ?? cards[0] ?? null;

    if (!activeCard) {
      return (
        <div className="text-xs text-slate-600">
          <button
            type="button"
            onClick={() => onModeChange({ mode: "add_card", amount, cards: [] })}
            className="text-[#c2410c] font-semibold underline"
          >
            Add a card
          </button>
        </div>
      );
    }

    return (
      <div className="animate-pop-in rounded-xl border-[1.5px] border-slate-600/80 dark:border-slate-400/65 bg-white dark:bg-slate-900 p-4 space-y-3 shadow-sm">
        <div className="flex items-center justify-between">
          <div className="text-sm font-bold text-slate-900 dark:text-white">Saved Card</div>
          <button
            type="button"
            disabled={busy}
            onClick={() => onModeChange({ mode: "add_card", amount, cards })}
            className="inline-flex items-center gap-1 text-xs font-semibold text-[#c2410c] dark:text-cyan-400 hover:underline"
          >
            <Plus className="w-3.5 h-3.5" /> Add new card
          </button>
        </div>

        <VisualCard card={activeCard} selected />

        {cards.length > 1 && (
          <div className="flex flex-wrap gap-1.5">
            {cards.map((c) => (
              <button
                key={c.id}
                type="button"
                onClick={() => setSelectedCardId(c.id)}
                className={`px-2.5 py-1 rounded-full text-[11px] font-medium border transition ${
                  c.id === activeCard.id
                    ? "bg-slate-900 border-slate-900 text-white dark:bg-[#ea580c] dark:border-[#ea580c]"
                    : "bg-white border-slate-200 text-slate-600 hover:bg-slate-50 dark:bg-slate-800 dark:border-slate-700 dark:text-slate-300"
                }`}
              >
                {c.nickname} · ••{c.last4}
              </button>
            ))}
          </div>
        )}

        <div className="flex gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={() => onConfirmPayment(`${activeCard.nickname} (•••• ${activeCard.last4})`)}
            className="flex-1 py-2.5 rounded-lg bg-[#c2410c] hover:bg-[#9a3412] dark:bg-gradient-to-r dark:from-violet-600 dark:to-indigo-600 dark:hover:from-violet-500 dark:hover:to-indigo-500 text-white text-xs font-semibold disabled:opacity-50 transition-all duration-200 active:scale-[0.97]"
          >
            {busy ? "Processing…" : `Pay ₹${paymentUI.amount || amount} with ${activeCard.nickname}`}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => onModeChange(null)}
            className="px-3 py-2.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 text-xs font-medium hover:bg-slate-50 dark:hover:bg-slate-700"
          >
            Change
          </button>
        </div>
      </div>
    );
  }

  // add_card mode
  const detectedBrand = detectCardBrand(cardNumber.replace(/\D/g, ""));
  return (
    <form
      onSubmit={handleSaveCard}
      className="animate-pop-in rounded-xl border-[1.5px] border-slate-600/80 dark:border-slate-400/65 bg-white dark:bg-slate-900 p-4 space-y-3 shadow-sm"
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <div className="w-8 h-8 rounded-lg bg-slate-900 dark:bg-slate-700 text-white flex items-center justify-center">
            <Lock className="w-4 h-4" />
          </div>
          <div>
            <div className="text-sm font-bold text-slate-900 dark:text-white">Add Card</div>
            <div className="text-[11px] text-slate-500 dark:text-slate-400">Enter your card details securely</div>
          </div>
        </div>
        <span className="inline-flex items-center gap-1 text-[10px] font-semibold px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800">
          <ShieldCheck className="w-3 h-3" /> Encrypted
        </span>
      </div>

      <div className="grid grid-cols-2 gap-2.5">
        <div className="col-span-2">
          <label className="block text-[11px] font-medium text-slate-600 dark:text-slate-300 mb-1">Card Number</label>
          <div className="relative">
            <input
              type="text"
              inputMode="numeric"
              autoComplete="cc-number"
              placeholder="4532 8910 2345 6789"
              value={cardNumber}
              onChange={(e) => setCardNumber(formatCardNumber(e.target.value))}
              className="w-full px-3 py-2 pr-20 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white text-sm font-mono focus:outline-none focus:ring-2 focus:ring-orange-500"
              required
            />
            {cardNumber.replace(/\D/g, "").length >= 1 && (
              <span className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[10px] font-bold uppercase px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-700 text-slate-700 dark:text-slate-200">
                {detectedBrand}
              </span>
            )}
          </div>
        </div>

        <div className="col-span-2">
          <label className="block text-[11px] font-medium text-slate-600 dark:text-slate-300 mb-1">Cardholder Name</label>
          <input
            type="text"
            autoComplete="cc-name"
            placeholder="Full name on card"
            value={holderName}
            onChange={(e) => setHolderName(e.target.value)}
            className="w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white text-sm focus:outline-none focus:ring-2 focus:ring-orange-500"
            required
          />
        </div>

        <div>
          <label className="block text-[11px] font-medium text-slate-600 dark:text-slate-300 mb-1">Expiry (MM/YY)</label>
          <input
            type="text"
            inputMode="numeric"
            autoComplete="cc-exp"
            placeholder="08/29"
            maxLength={5}
            value={expiry}
            onChange={(e) => {
              const raw = e.target.value.replace(/\D/g, "").slice(0, 4);
              setExpiry(raw.length > 2 ? `${raw.slice(0, 2)}/${raw.slice(2)}` : raw);
            }}
            className="w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white text-sm font-mono focus:outline-none focus:ring-2 focus:ring-orange-500"
            required
          />
        </div>

        <div>
          <label className="block text-[11px] font-medium text-slate-600 dark:text-slate-300 mb-1">CVV</label>
          <input
            type="password"
            inputMode="numeric"
            autoComplete="cc-csc"
            placeholder="•••"
            maxLength={4}
            value={cvv}
            onChange={(e) => setCvv(e.target.value.replace(/\D/g, "").slice(0, 4))}
            className="w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white text-sm font-mono focus:outline-none focus:ring-2 focus:ring-orange-500"
            required
          />
        </div>

        <div className="col-span-2">
          <label className="block text-[11px] font-medium text-slate-600 dark:text-slate-300 mb-1">
            Card Name <span className="text-slate-400">(optional)</span>
          </label>
          <input
            type="text"
            placeholder="e.g. HDFC Visa, Personal Card"
            value={nickname}
            onChange={(e) => setNickname(e.target.value)}
            className="w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white text-sm focus:outline-none focus:ring-2 focus:ring-orange-500"
          />
        </div>
      </div>

      {formErr && <div className="text-xs text-red-600 dark:text-red-300 bg-red-50 dark:bg-red-950/50 border border-red-200 dark:border-red-900 p-2 rounded-lg">{formErr}</div>}

      <div className="flex gap-2">
        <button
          type="submit"
          disabled={saving || busy}
          className="flex-1 py-2.5 rounded-lg bg-[#c2410c] hover:bg-[#9a3412] dark:bg-gradient-to-r dark:from-violet-600 dark:to-indigo-600 dark:hover:from-violet-500 dark:hover:to-indigo-500 text-white text-xs font-semibold disabled:opacity-50 transition-all duration-200 active:scale-[0.97]"
        >
          {saving ? "Saving…" : "Save Card"}
        </button>
        <button
          type="button"
          disabled={saving || busy}
          onClick={() =>
            cards.length > 0
              ? onModeChange({ mode: "select_card", amount, cards, selected_card: cards[0] })
              : onModeChange(null)
          }
          className="px-3 py-2.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-600 dark:text-slate-300 text-xs font-medium hover:bg-slate-50 dark:hover:bg-slate-700"
        >
          Back
        </button>
      </div>
    </form>
  );
}
