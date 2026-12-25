/**
 * Frontend speech text normalizer & chunked browser speechSynthesis helper.
 * Mirrors backend/app/voice/tts.py:clean_text_for_speech so fallback audio sounds natural
 * and avoids Chrome's silent hang on long (>200 char) utterances.
 */
export function cleanTextForSpeech(text: string): string {
  if (!text) return "";
  return text
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/__([^_]+)__/g, "$1")
    .replace(/\*([^*\n]+)\*/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/^\s*#{1,6}\s+/gm, "")
    .replace(/^\s*(?:\d+\.|[-*•])\s+/gm, "")
    .replace(/\(\s*(?:dish|restaurant|id)?\s*[RD]\d{3,4}\s*\)/gi, "")
    .replace(/\b[RD]\d{3,4}\b/g, "")
    .replace(/₹\s*(\d)/g, "rupees $1")
    .replace(/₹/g, " rupees ")
    // Fluent Hinglish/Indian-English phonetic smoothing
    .replace(/\bCOD\b/g, "cash on delivery")
    .replace(/\bETA\b/g, "delivery time")
    .replace(/\bmins?\b/gi, "minutes")
    .replace(/\bnonveg\b/gi, "non-veg")
    .replace(/\b(haan|bilkul|zaroor|accha|achha|sunno|dekho|chaliye)\s+(?!,)/gi, "$1, ")
    .replace(/_/g, " ")
    .replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\uFE0F]/gu, " ")
    .replace(/[*_`#]+/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

const FEMALE_INDIAN_VOICE_HINTS = [
  "neerja",
  "swara",
  "heera",
  "aditi",
  "kavya",
  "lekha",
  "priya",
  "veena",
  "ananya",
  "kajal",
  "google हिन्दी",
  "hindi female",
  "indian female",
];

const FEMALE_GLOBAL_VOICE_HINTS = [
  "aria",
  "jenny",
  "zira",
  "samantha",
  "victoria",
  "karen",
  "moira",
  "tessa",
  "female",
  "google uk english female",
  "google us english",
];

/**
 * Pick the most natural female voice available in the browser,
 * prioritizing Indian English / Hindi voices for fluent Hinglish prosody.
 */
export function pickFemaleVoice(locale = "en-IN"): SpeechSynthesisVoice | null {
  if (!("speechSynthesis" in window)) return null;
  const voices = window.speechSynthesis.getVoices() || [];
  if (!voices.length) return null;

  const targetLang = locale.toLowerCase();
  const langPrefix = targetLang.split("-")[0];

  const scoreVoice = (v: SpeechSynthesisVoice): number => {
    const name = (v.name || "").toLowerCase();
    const lang = (v.lang || "").toLowerCase();
    let score = 0;

    if (lang === targetLang) score += 40;
    else if (lang === "en-in" || lang === "hi-in") score += 32;
    else if (lang.startsWith(langPrefix)) score += 18;
    else if (lang.startsWith("en")) score += 10;

    if (FEMALE_INDIAN_VOICE_HINTS.some((h) => name.includes(h))) score += 60;
    else if (FEMALE_GLOBAL_VOICE_HINTS.some((h) => name.includes(h))) score += 35;

    // Slightly penalize clearly male voices so we always prefer female
    if (/\b(male|prabhat|madhur|ravi|hemant|david|mark|alex|daniel|george|rishi)\b/.test(name)) {
      score -= 50;
    }
    return score;
  };

  let best: SpeechSynthesisVoice | null = null;
  let bestScore = -999;
  for (const v of voices) {
    const s = scoreVoice(v);
    if (s > bestScore) {
      bestScore = s;
      best = v;
    }
  }
  return best;
}

export function splitSpeechChunks(text: string, maxChars = 175): string[] {
  const cleaned = cleanTextForSpeech(text);
  if (!cleaned) return [];
  if (cleaned.length <= maxChars) return [cleaned];

  const sentences = cleaned.split(/(?<=[.!?])\s+/);
  const chunks: string[] = [];
  let current = "";
  for (const s of sentences) {
    const trimmed = s.trim();
    if (!trimmed) continue;
    const candidate = current ? `${current} ${trimmed}` : trimmed;
    if (candidate.length <= maxChars) {
      current = candidate;
    } else {
      if (current) chunks.push(current);
      if (trimmed.length <= maxChars) {
        current = trimmed;
      } else {
        const words = trimmed.split(" ");
        current = "";
        for (const w of words) {
          const wc = current ? `${current} ${w}` : w;
          if (wc.length <= maxChars) {
            current = wc;
          } else {
            if (current) chunks.push(current);
            current = w;
          }
        }
      }
    }
  }
  if (current) chunks.push(current);
  return chunks;
}

export function speakBrowserChunked(
  text: string,
  {
    rate = 0.96,
    pitch = 1.06,
    locale = "en-IN",
    onDone,
    cancelledRef,
  }: {
    rate?: number;
    pitch?: number;
    locale?: string;
    onDone: () => void;
    cancelledRef?: { current: boolean };
  }
): () => void {
  if (!("speechSynthesis" in window)) {
    onDone();
    return () => {};
  }
  const chunks = splitSpeechChunks(text);
  if (!chunks.length) {
    onDone();
    return () => {};
  }

  let finished = false;
  let watchdog: ReturnType<typeof setTimeout> | null = null;
  let idx = 0;

  const done = () => {
    if (finished) return;
    finished = true;
    if (watchdog) clearTimeout(watchdog);
    onDone();
  };

  const armWatchdog = (chunkText: string) => {
    if (watchdog) clearTimeout(watchdog);
    // Safety watchdog so Chrome's speechSynthesis bug can never freeze turn_locked forever
    const ms = Math.max(8000, chunkText.length * 110 + 4000);
    watchdog = setTimeout(done, ms);
  };

  let startTimer: ReturnType<typeof setTimeout> | null = null;

  const speakNext = () => {
    if (finished || cancelledRef?.current) {
      done();
      return;
    }
    if (idx >= chunks.length) {
      done();
      return;
    }
    const chunk = chunks[idx++];
    const utter = new SpeechSynthesisUtterance(chunk);
    const chosenVoice = pickFemaleVoice(locale);
    if (chosenVoice) {
      utter.voice = chosenVoice;
      utter.lang = chosenVoice.lang || locale;
    } else {
      utter.lang = locale;
    }
    utter.rate = rate;
    utter.pitch = pitch;
    utter.onend = () => {
      if (finished || cancelledRef?.current) {
        done();
        return;
      }
      speakNext();
    };
    utter.onerror = done;
    armWatchdog(chunk);
    window.speechSynthesis.speak(utter);
  };

  // Chrome bug: calling speak() synchronously after cancel() often drops the new utterance.
  window.speechSynthesis.cancel();
  if (typeof window.speechSynthesis.resume === "function") {
    window.speechSynthesis.resume();
  }
  startTimer = setTimeout(speakNext, 50);

  return () => {
    if (startTimer) clearTimeout(startTimer);
    if (watchdog) clearTimeout(watchdog);
    finished = true;
    window.speechSynthesis.cancel();
  };
}
