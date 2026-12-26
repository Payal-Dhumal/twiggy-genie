"""Deterministic constraint & intent extraction for Genie (no LLM needed).

IMPORTANT: This module MUST NOT import from backend.app.commerce.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Strictness rank (higher = stricter)
_DIET_RANK = {"nonveg": 0, "eggetarian": 1, "veg": 2, "jain": 3}

# Allergen keyword -> canonical allergen name (English + Hinglish, negation BEFORE or AFTER)
_ALLERGEN_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(peanuts?|groundnuts?|moongfali|mungfali)\b", re.I), "peanut"),
    (re.compile(r"\b(peanuts?|groundnuts?|moongfali|mungfali)\b[^.,;]{0,25}\b(nahi|nahin|mat|se allergy|allergy)\b", re.I), "peanut"),
    (re.compile(r"\b(peanut|groundnut|moongfali|mungfali)[\s-]?free\b", re.I), "peanut"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(dairy|milk|lactose|cheese|butter|ghee|cream|curd|yogurt|paneer|doodh|dudh)\b", re.I), "dairy"),
    (re.compile(r"\b(dairy|milk|lactose|cheese|butter|ghee|cream|curd|yogurt|paneer|doodh|dudh)\b[^.,;]{0,25}\b(nahi|nahin|mat|se allergy|allergy)\b", re.I), "dairy"),
    (re.compile(r"\b(dairy|milk|lactose)[\s-]?free\b", re.I), "dairy"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(gluten|wheat|maida|atta|barley|rye)\b", re.I), "gluten"),
    (re.compile(r"\b(gluten|wheat|maida|atta|barley|rye)\b[^.,;]{0,25}\b(nahi|nahin|mat|se allergy|allergy)\b", re.I), "gluten"),
    (re.compile(r"\b(gluten|wheat)[\s-]?free\b", re.I), "gluten"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(soy|soya|soybean|tofu)\b", re.I), "soy"),
    (re.compile(r"\b(soy|soya|soybean|tofu)\b[^.,;]{0,25}\b(nahi|nahin|mat|se allergy|allergy)\b", re.I), "soy"),
    (re.compile(r"\b(soy|soya)[\s-]?free\b", re.I), "soy"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(tree[\s_-]?nuts?|almonds?|cashews?|kaju|walnuts?|pistachios?|badam|nuts?)\b", re.I), "tree_nut"),
    (re.compile(r"\b(tree[\s_-]?nuts?|almonds?|cashews?|kaju|walnuts?|pistachios?|badam|nuts?)\b[^.,;]{0,25}\b(nahi|nahin|mat|se allergy|allergy)\b", re.I), "tree_nut"),
    (re.compile(r"\b(tree[\s_-]?nut|nut)[\s-]?free\b", re.I), "tree_nut"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(eggs?|anda|ande)\b", re.I), "egg"),
    (re.compile(r"\b(eggs?|anda|ande)\b[^.,;]{0,25}\b(nahi|nahin|mat|se allergy|allergy)\b", re.I), "egg"),
    (re.compile(r"\b(egg)[\s-]?free\b", re.I), "egg"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(shellfish|prawns?|shrimp|crab|lobster|jhinga)\b", re.I), "shellfish"),
    (re.compile(r"\b(shellfish|prawns?|shrimp|crab|lobster|jhinga)\b[^.,;]{0,25}\b(nahi|nahin|mat|se allergy|allergy)\b", re.I), "shellfish"),
    (re.compile(r"\b(shellfish|prawn|shrimp)[\s-]?free\b", re.I), "shellfish"),
]

_JAIN_RE = re.compile(r"\b(jain|jain hoon|main jain)\b", re.I)
_VEG_RE = re.compile(r"\b(vegetarian|pure[\s-]?veg|shakahari|i(?:'m| am)\s+veg|veg\s+only|only\s+veg|sirf\s+veg)\b", re.I)
_EGG_DIET_RE = re.compile(r"\b(eggetarian|eggitarian)\b", re.I)

_MAX_PRICE_RE = re.compile(
    r"(?:\b(?:under|below|less than|max|budget|within|upto|up to)\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})\b|\b(\d{2,5})\s*(?:₹|rs\.?|inr)?\s*ke\s*andar\b)",
    re.I,
)
_MAX_ETA_RE = re.compile(
    r"(?:\b(?:in|within|under|arrives? in|less than)\s*(\d{1,3})\s*(?:mins?|minutes?)\b|\b(\d{1,3})\s*(?:mins?|minutes?|minute)\s*mein\b)",
    re.I,
)

# Exact whole-message confirmation words (English + Hinglish).
# Per 7.3: "ok" and "theek hai" are intentionally NOT treated as a yes.
_AFFIRMATIVE_EXACT = {
    "yes",
    "y",
    "yep",
    "yeah",
    "yup",
    "confirm",
    "confirmed",
    "place it",
    "place order",
    "place the order",
    "order it",
    "go ahead",
    "do it",
    "yes please",
    "yes confirm",
    "yes confirm it",
    "yes confirm order",
    "yes confirm the order",
    "yes place it",
    "yes place order",
    "yes place the order",
    "yes place my order",
    "yes order it",
    "yes order now",
    "yes go ahead",
    "yes go ahead and order",
    "yes go ahead and place it",
    "yes go ahead and place the order",
    "yes do it",
    "yes i confirm",
    "yes sure",
    "yes please confirm",
    "yes please place it",
    "yes please place the order",
    "yes please order it",
    "sure",
    "sure go ahead",
    "sure place it",
    "sure confirm",
    "sure order it",
    "confirm order",
    "confirm the order",
    "confirm my order",
    "confirm it",
    "please confirm",
    "please place it",
    "please place the order",
    "please place my order",
    "go ahead and order",
    "go ahead and place it",
    "go ahead and place the order",
    "go for it",
    "order now",
    "place it now",
    "place my order",
    "do it please",
    "sounds good confirm",
    "all good confirm",
    "definitely",
    "absolutely",
    "haan",
    "han",
    "ha",
    "haan ji",
    "ha ji",
    "ji haan",
    "haan kar do",
    "haan kardo",
    "haan please",
    "haan please confirm",
    "haan please order kar do",
    "haan place kar do",
    "haan confirm kar do",
    "haan ji confirm",
    "haan ji order kar do",
    "kar do",
    "kardo",
    "order kar do",
    "order kar do please",
    "haan order kar do",
    "confirm kar do",
    "confirm kar do please",
    "bilkul",
    "bilkul kar do",
    "bilkul order kar do",
    "pakka",
    "approved",
    "approve",
    # Devanagari confirmations (Sarvam saaras:v4 codemix output)
    "हाँ",
    "हां",
    "हा",
    "हाँ जी",
    "हां जी",
    "जी हाँ",
    "कर दो",
    "करदो",
    "हाँ कर दो",
    "हां कर दो",
    "order कर दो",
    "order करदो",
    "ऑर्डर कर दो",
    "ऑर्डर करदो",
    "हाँ ऑर्डर कर दो",
    "हां ऑर्डर कर दो",
    "confirm कर दो",
    "confirm करदो",
    "हाँ confirm कर दो",
    "कन्फर्म करो",
    "कन्फर्म कर दो",
    "ऑर्डर कन्फर्म करो",
    "तुम कर दो confirm order",
    "बिल्कुल",
    "बिल्कुल कर दो",
    "पक्का",
}

_NEGATIVE_EXACT = {
    "no",
    "nope",
    "nah",
    "cancel",
    "stop",
    "don't",
    "dont",
    "abort",
    "nevermind",
    "never mind",
    "nahi",
    "nahin",
    "mat karo",
    "ruko",
    # Devanagari negations
    "नहीं",
    "नही",
    "मत करो",
    "रुको",
    "रद्द करो",
    "cancel करो",
}


@dataclass
class ExtractedConstraints:
    allergens: list[str] = field(default_factory=list)
    diet: str | None = None
    max_price: int | None = None
    max_eta_minutes: int | None = None


def strictest_diet(a: str | None, b: str | None) -> str | None:
    if not a:
        return b
    if not b:
        return a
    ra = _DIET_RANK.get(a, 0)
    rb = _DIET_RANK.get(b, 0)
    return a if ra >= rb else b


def extract_constraints(text: str) -> ExtractedConstraints:
    found_allergens: set[str] = set()
    for pat, canonical in _ALLERGEN_PATTERNS:
        if pat.search(text):
            found_allergens.add(canonical)

    diet: str | None = None
    if _JAIN_RE.search(text):
        diet = strictest_diet(diet, "jain")
    if _VEG_RE.search(text):
        diet = strictest_diet(diet, "veg")
    if _EGG_DIET_RE.search(text):
        diet = strictest_diet(diet, "eggetarian")

    max_price: int | None = None
    mp = _MAX_PRICE_RE.search(text)
    if mp:
        raw_p = mp.group(1) or mp.group(2)
        if raw_p:
            max_price = int(raw_p)

    max_eta: int | None = None
    me = _MAX_ETA_RE.search(text)
    if me:
        raw_e = me.group(1) or me.group(2)
        if raw_e:
            max_eta = int(raw_e)

    return ExtractedConstraints(
        allergens=sorted(found_allergens),
        diet=diet,
        max_price=max_price,
        max_eta_minutes=max_eta,
    )


def merge_allergens(existing: list[str] | None, new: list[str] | None) -> list[str]:
    seen = set(existing or []) | set(new or [])
    return sorted(seen)


def _normalize_confirm_text(text: str) -> str:
    # Preserve Devanagari letters AND combining matras (\u0900-\u097F)
    cleaned = re.sub(r"[^\w\s'\u0900-\u097F]", " ", text.strip().lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def is_clear_yes(text: str) -> bool:
    """Return True ONLY when the ENTIRE message is an unambiguous yes/confirmation.

    'Yes, but make it two' returns False because it is a modification, not a yes.
    """
    norm = _normalize_confirm_text(text)
    if not norm:
        return False
    return norm in _AFFIRMATIVE_EXACT


def is_clear_no(text: str) -> bool:
    norm = _normalize_confirm_text(text)
    if not norm:
        return False
    return norm in _NEGATIVE_EXACT


_PLACE_ORDER_RE = re.compile(
    r"(?:\b("
    r"place (?:my |the |this )?order|"
    r"place it|"
    r"just place it|"
    r"submit (?:my |the |this )?order|"
    r"confirm and place(?: (?:my |the |this )?order)?|"
    r"go ahead and (?:order|place(?: (?:my |the |this )?order)?)|"
    r"checkout|check out|"
    r"complete (?:my |the )?order|"
    r"proceed to (?:checkout|pay|payment)|"
    r"order (?:now|it|it now|this|this now)|"
    r"book (?:it|my order|the order)|"
    r"buy (?:it|now)|"
    r"finalize (?:my |the )?order|"
    r"pay (?:now|and order)|"
    r"order\s+kar\s*do|"
    r"place\s+kar\s*do|"
    r"confirm\s+kar\s*do"
    r")\b|(?:order|ऑर्डर|place|confirm)\s*कर\s*दो)",
    re.I,
)

_UPI_METHOD_RE = re.compile(r"(?:\b(upi|gpay|google pay|phonepe|paytm|bhim)\b|यूपीआई)", re.I)
_CARD_METHOD_RE = re.compile(r"(?:\b(card|debit|credit|visa|mastercard|rupay)\b|कार्ड)", re.I)
_COD_METHOD_RE = re.compile(r"(?:\b(cod|cash|cash on delivery|pay on delivery)\b|कैश(?:\s+ऑन\s+डिलीवरी)?)", re.I)
_UPI_ID_RE = re.compile(r"\b([a-zA-Z0-9._-]{2,})@([a-zA-Z]{2,})\b")
_LAST4_RE = re.compile(r"\b(\d{4})\b")
_CARD_LAST4_STRICT_RE = re.compile(
    r"\b(?:card|debit|credit|visa|mastercard|rupay)\b(?:[^\d]{0,24})(\d{4,19})\b",
    re.I,
)


_NEGATED_PLACE_RE = re.compile(
    r"(?:\b(don'?t|do not|dont|not yet|hold on|wait|stop|cancel|never ?mind|mat|ruko|nahi|nahin)\b|नहीं|नही|मत|रुको)",
    re.I,
)


def is_place_order_intent(text: str) -> bool:
    stripped = text.strip()
    if _NEGATED_PLACE_RE.search(stripped):
        return False
    return bool(_PLACE_ORDER_RE.search(stripped))


def detect_payment_method(text: str) -> str | None:
    if _COD_METHOD_RE.search(text):
        return "cod"
    if _UPI_METHOD_RE.search(text):
        return "upi"
    if _CARD_METHOD_RE.search(text):
        return "card"
    return None


def mask_upi_id(text: str) -> str | None:
    """Extract and mask a demo UPI ID (e.g. arjun@upi -> a***@upi)."""
    m = _UPI_ID_RE.search(text)
    if not m:
        return None
    user, bank = m.group(1), m.group(2)
    masked_user = f"{user[0]}***" if len(user) > 1 else "*"
    return f"{masked_user}@{bank}"


_CARD_NUMBER_SEQ_RE = re.compile(r"(?<!\d)(?:\d[ -]?){11,18}\d(?!\d)")


def redact_payment_numbers(text: str) -> str:
    """Redact 12 to 19 digit sequences (with optional spaces/hyphens) before storing or sending."""
    def _sub(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        if 12 <= len(digits) <= 19:
            return "[REDACTED]"
        return match.group(0)

    return _CARD_NUMBER_SEQ_RE.sub(_sub, text)


def extract_card_last4(text: str) -> str | None:
    """Extract only the last 4 digits — never store full card numbers or CVV."""
    # If user pasted a long number, grab only the trailing 4 digits
    digits = re.findall(r"\d", text)
    if len(digits) >= 4:
        return "".join(digits[-4:])
    m = _LAST4_RE.search(text)
    return m.group(1) if m else None


def extract_card_last4_strict(text: str) -> str | None:
    """Extract card last 4 only when digits clearly follow a card keyword.

    Prevents mistaking a budget/price (e.g. 'under 1500 using card') for card digits.
    """
    m = _CARD_LAST4_STRICT_RE.search(text)
    if not m:
        return None
    digits = re.findall(r"\d", m.group(1))
    return "".join(digits[-4:]) if len(digits) >= 4 else None

