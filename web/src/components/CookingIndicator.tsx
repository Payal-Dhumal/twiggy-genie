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

export function useCookingWord(active: boolean, intervalMs = 10000): string {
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

export function CookingIndicator() {
  const word = useCookingWord(true, 10000);
  return <span className="cooking-shine text-sm font-medium tracking-wide">{word}…</span>;
}
