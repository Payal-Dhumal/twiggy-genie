import { useEffect, useState } from "react";

const FOOD_WORDS = [
  "Cooking",
  "Simmering",
  "Sautéing",
  "Stirring",
  "Seasoning",
  "Plating",
  "Whisking",
  "Marinating",
  "Tasting",
  "Garnishing",
  "Chopping",
  "Checking the pantry",
];

function pickNext(currentIdx: number): number {
  if (FOOD_WORDS.length <= 1) return 0;
  let next = currentIdx;
  while (next === currentIdx) {
    next = Math.floor(Math.random() * FOOD_WORDS.length);
  }
  return next;
}

export function useCookingWord(active: boolean, intervalMs = 1400): string {
  const [idx, setIdx] = useState(() => Math.floor(Math.random() * FOOD_WORDS.length));

  useEffect(() => {
    if (!active) return;
    setIdx(Math.floor(Math.random() * FOOD_WORDS.length));
    const timer = setInterval(() => {
      setIdx((prev) => pickNext(prev));
    }, intervalMs);
    return () => clearInterval(timer);
  }, [active, intervalMs]);

  return FOOD_WORDS[idx];
}

export function CookingIndicator({
  variant = "light",
}: {
  variant?: "light" | "onOrange";
}) {
  const word = useCookingWord(true);
  const dotCls =
    variant === "onOrange"
      ? "bg-white"
      : "bg-twiggy-500";
  const textCls =
    variant === "onOrange"
      ? "text-white font-semibold"
      : "text-twiggy-700 font-medium";

  return (
    <span className="inline-flex items-center gap-2 text-xs">
      <span className="inline-flex items-center gap-1" aria-hidden="true">
        <span className={`w-1.5 h-1.5 rounded-full animate-bounce ${dotCls}`} style={{ animationDelay: "0ms" }} />
        <span className={`w-1.5 h-1.5 rounded-full animate-bounce ${dotCls}`} style={{ animationDelay: "150ms" }} />
        <span className={`w-1.5 h-1.5 rounded-full animate-bounce ${dotCls}`} style={{ animationDelay: "300ms" }} />
      </span>
      <span className={textCls}>{word}…</span>
    </span>
  );
}
