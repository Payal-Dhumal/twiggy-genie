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
    const timer = setInterval(() => {
      setIdx((prev) => pickNext(prev));
    }, intervalMs);
    return () => clearInterval(timer);
  }, [active, intervalMs]);

  return FOOD_WORDS[idx];
}

export function CookingIndicator({ intervalMs = 10000 }: { intervalMs?: number } = {}) {
  const word = useCookingWord(true, intervalMs);
  const [display, setDisplay] = useState<{ current: string; previous: string | null; key: number }>({
    current: word,
    previous: null,
    key: 0,
  });

  useEffect(() => {
    if (word === display.current) return;
    setDisplay((prev) => ({
      current: word,
      previous: prev.current,
      key: prev.key + 1,
    }));
  }, [word, display.current]);

  useEffect(() => {
    if (!display.previous) return;
    const clearTimer = setTimeout(() => {
      setDisplay((prev) => ({ ...prev, previous: null }));
    }, 400);
    return () => clearTimeout(clearTimer);
  }, [display.previous, display.key]);

  return (
    <span className="relative inline-grid items-center overflow-hidden py-1 -my-1 align-middle">
      {display.previous && (
        <span
          key={`out-${display.key - 1}`}
          aria-hidden
          className="col-start-1 row-start-1 whitespace-nowrap cooking-word-exit"
        >
          <span className="cooking-shine text-sm font-medium tracking-wide">{display.previous}…</span>
        </span>
      )}
      <span
        key={`in-${display.key}`}
        className={`col-start-1 row-start-1 whitespace-nowrap ${
          display.key > 0 ? "cooking-word-enter" : ""
        }`}
      >
        <span className="cooking-shine text-sm font-medium tracking-wide">{display.current}…</span>
      </span>
    </span>
  );
}
