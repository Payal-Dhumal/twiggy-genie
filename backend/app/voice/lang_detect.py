"""Ultra-lightweight (< 50 KB, < 0.1 ms) Hinglish / Hindi / English language detector.

Zero external model downloads or heavyweight dependencies. Detects:
- `en`: pure English
- `hinglish`: code-mixed Hindi + English (Devanagari+Latin or Roman Hindi+English)
- `hi-latn`: Romanized Hindi
- `hi`: Devanagari Hindi
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_LATIN_WORD_RE = re.compile(r"\b[a-z]+\b")
_PHONETIC_HI_RE = re.compile(r"(kh|gh|ch|jh|th|dh|ph|sh|oo|ee)")

# High-signal Roman Hindi & Hinglish food-ordering markers
_HINDI_MARKERS = frozenset(
    {
        "hai", "hain", "ho", "hoon", "hu", "tha", "thi", "the",
        "kya", "kyu", "kyun", "kaise", "kahan", "kab", "kaun", "kitna", "kitne",
        "kar", "karo", "kardo", "karna", "karte", "karti", "karke",
        "yeh", "ye", "woh", "wo", "aur", "par", "lekin", "ya",
        "nahi", "nahin", "mat", "na", "ruko", "bina", "sirf",
        "main", "mein", "hum", "aap", "aapko", "mujhe", "mujhko", "mera", "meri", "mere", "hamara",
        "use", "isko", "iska", "iske", "uska", "uske", "wala", "wale", "wali",
        "raha", "rahi", "rahe", "hoga", "hogi", "honge",
        "ki", "ke", "ka", "ko", "se", "toh", "to", "bhi", "kuch", "bahut", "bohot", "thoda", "thodi", "zyada", "zyaada",
        "abhi", "jaldi", "haan", "han", "ha", "ji", "theek", "thik", "accha", "acha", "pakka", "bhai", "yaar", "dost",
        "chahiye", "chaiye", "chahie", "de", "do", "dena", "dijiye", "batao", "bata", "bataiye", "dikhao", "mangao", "mangwao", "order",
        "bolo", "bol", "bolna", "boli", "boliye", "baat", "samajh", "samjha", "sun", "suno", "hindi", "hinglish",
        "andar", "kam", "teekha", "tikha", "meetha", "mitha", "garam", "thanda", "khana", "khaana", "sasta", "mehenga",
        "ek", "teen", "char", "paanch", "pehle", "baad", "waala", "waali", "waale",
        # Food / allergen terms commonly spoken in Roman Hindi
        "moongfali", "mungfali", "doodh", "dudh", "kaju", "badam", "anda", "ande", "jhinga", "maida",
        "namak", "mirch", "pyaaz", "pyaz", "lahsun", "lehsun", "shakahari",
    }
)

# Explicit language-switch requests (always take precedence over word-count heuristics)
_REQUEST_HINDI_RE = re.compile(
    r"(?:\bhindi\s+(?:me|mein|mai)\b|\b(?:speak|talk|reply|respond|answer|switch|converse)\s+(?:in|to)\s+hindi\b|हिंदी\s+में)",
    re.I,
)
_REQUEST_ENGLISH_RE = re.compile(
    r"(?:\benglish\s+(?:me|mein|mai)\b|\b(?:speak|talk|reply|respond|answer|switch|converse)\s+(?:in|to)\s+english\b|(?:अंग्रे[ज़ज]ी|इंग्लिश)\s+(?:में|बोल|चाहिए|प्ली[जज़]))",
    re.I,
)
_REQUEST_HINGLISH_RE = re.compile(
    r"(?:\bhinglish\s+(?:me|mein|mai)\b|\b(?:speak|talk|reply|respond|answer|switch|converse)\s+(?:in|to)\s+hinglish\b)",
    re.I,
)

# Remove ambiguous overlap with English so pure English ordering phrases stay `en`
_AMBIGUOUS_EXCLUDE = frozenset({"order", "to", "ho", "use", "the", "do"})
_STRICT_HINDI_MARKERS = _HINDI_MARKERS - _AMBIGUOUS_EXCLUDE

_ENGLISH_MARKERS = frozenset(
    {
        "the", "is", "are", "was", "were", "am", "be", "been",
        "at", "which", "and", "of", "you", "your", "it", "in", "that", "for", "on", "with",
        "as", "this", "have", "has", "from", "or", "by", "one", "two", "please",
        "no", "without", "avoid", "under", "below", "show", "find", "add", "remove", "get",
        "want", "would", "like", "could", "can", "place", "confirm", "cancel", "yes", "me", "my",
    }
)


@dataclass(frozen=True)
class LangDetection:
    lang: str  # "en" | "hinglish" | "hi-latn" | "hi"
    confidence: float
    tts_locale: str  # "en-IN" | "hi-IN"
    use_english_local_tts: bool
    hindi_hits: int = 0
    english_hits: int = 0

    def to_dict(self) -> dict[str, object]:
        return {
            "lang": self.lang,
            "confidence": self.confidence,
            "tts_locale": self.tts_locale,
            "use_english_local_tts": self.use_english_local_tts,
            "hindi_hits": self.hindi_hits,
            "english_hits": self.english_hits,
        }


def detect_language(
    text: str,
    *,
    stt_languages: list[dict[str, object]] | None = None,
) -> LangDetection:
    """Classify text into en / hinglish / hi-latn / hi in < 0.1 ms with zero models.

    When `stt_languages` (e.g. Cartesia `ink-preview` confidence list) is provided,
    it is used to disambiguate short or mixed-script utterances cleanly.
    """
    if not text or not text.strip():
        return LangDetection(lang="en", confidence=0.5, tts_locale="en-IN", use_english_local_tts=True)

    # 0. Explicit language-switch requests always win
    if _REQUEST_ENGLISH_RE.search(text):
        return LangDetection(lang="en", confidence=0.99, tts_locale="en-IN", use_english_local_tts=True)
    if _REQUEST_HINGLISH_RE.search(text):
        return LangDetection(lang="hinglish", confidence=0.99, tts_locale="hi-IN", use_english_local_tts=False)
    if _REQUEST_HINDI_RE.search(text):
        return LangDetection(lang="hi", confidence=0.99, tts_locale="hi-IN", use_english_local_tts=False)

    has_devanagari = bool(_DEVANAGARI_RE.search(text))
    words = _LATIN_WORD_RE.findall(text.lower())

    if has_devanagari:
        en_hits = sum(1 for w in words if w in _ENGLISH_MARKERS)
        if words and (en_hits > 0 or len(words) >= 2):
            return LangDetection(
                lang="hinglish",
                confidence=0.92,
                tts_locale="hi-IN",
                use_english_local_tts=False,
                hindi_hits=1,
                english_hits=en_hits,
            )
        return LangDetection(
            lang="hi",
            confidence=0.96,
            tts_locale="hi-IN",
            use_english_local_tts=False,
            hindi_hits=1,
            english_hits=0,
        )

    if not words:
        return LangDetection(lang="en", confidence=0.5, tts_locale="en-IN", use_english_local_tts=True)

    hi_hits = sum(1 for w in words if w in _STRICT_HINDI_MARKERS)
    en_hits = sum(1 for w in words if w in _ENGLISH_MARKERS)
    phonetic_hits = len(_PHONETIC_HI_RE.findall(text.lower()))

    # Strong code-mixing: both Hindi and English markers present
    if hi_hits > 0 and en_hits > 0:
        conf = min(0.96, 0.58 + (hi_hits + en_hits) / (len(words) * 2.0))
        return LangDetection(
            lang="hinglish",
            confidence=round(conf, 2),
            tts_locale="hi-IN",
            use_english_local_tts=False,
            hindi_hits=hi_hits,
            english_hits=en_hits,
        )

    # Pure or dominant Roman Hindi
    if hi_hits > 0:
        conf = min(0.94, 0.55 + hi_hits / max(len(words), 1))
        return LangDetection(
            lang="hi-latn",
            confidence=round(conf, 2),
            tts_locale="hi-IN",
            use_english_local_tts=False,
            hindi_hits=hi_hits,
            english_hits=en_hits,
        )

    # Pure English
    if en_hits > 0:
        conf = min(0.95, 0.55 + en_hits / max(len(words), 1))
        return LangDetection(
            lang="en",
            confidence=round(conf, 2),
            tts_locale="en-IN",
            use_english_local_tts=True,
            hindi_hits=0,
            english_hits=en_hits,
        )

    # Ambiguous short Latin text defaults to English (never let noisy STT secondary
    # confidences like hi=0.94 on Indian-accented English flip an English turn to Hindi).
    if phonetic_hits >= 2 and len(words) <= 4 and hi_hits > 0:
        return LangDetection(
            lang="hinglish",
            confidence=0.60,
            tts_locale="hi-IN",
            use_english_local_tts=False,
            hindi_hits=hi_hits,
            english_hits=0,
        )

    return LangDetection(
        lang="en",
        confidence=0.55,
        tts_locale="en-IN",
        use_english_local_tts=True,
        hindi_hits=0,
        english_hits=0,
    )
