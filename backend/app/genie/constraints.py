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
    (re.compile(r"(?:बिना|बगैर|नहीं|मत|एलर्जी)[^।.,;]{0,20}(?:मूंगफली|मूँगफली|पीनट|पीनट्स|peanut)", re.I), "peanut"),
    (re.compile(r"(?:मूंगफली|मूँगफली|पीनट|पीनट्स|peanut)[^।.,;]{0,20}(?:नहीं|मत|एलर्जी|बिना)", re.I), "peanut"),
    (re.compile(r"\b(peanut|groundnut|moongfali|mungfali)[\s-]?free\b", re.I), "peanut"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(dairy|milk|lactose|cheese|butter|ghee|cream|curd|yogurt|paneer|doodh|dudh)\b", re.I), "dairy"),
    (re.compile(r"\b(dairy|milk|lactose|cheese|butter|ghee|cream|curd|yogurt|paneer|doodh|dudh)\b[^.,;]{0,25}\b(nahi|nahin|mat|se allergy|allergy)\b", re.I), "dairy"),
    (re.compile(r"(?:बिना|बगैर|नहीं|मत|एलर्जी)[^।.,;]{0,20}(?:दूध|डेयरी|पनीर|मक्खन|घी|दही|चीज़|dairy|milk)", re.I), "dairy"),
    (re.compile(r"(?:दूध|डेयरी|पनीर|मक्खन|घी|दही|चीज़|dairy|milk)[^।.,;]{0,20}(?:नहीं|मत|एलर्जी|बिना)", re.I), "dairy"),
    (re.compile(r"\b(dairy|milk|lactose)[\s-]?free\b", re.I), "dairy"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(gluten|wheat|maida|atta|barley|rye)\b", re.I), "gluten"),
    (re.compile(r"\b(gluten|wheat|maida|atta|barley|rye)\b[^.,;]{0,25}\b(nahi|nahin|mat|se allergy|allergy)\b", re.I), "gluten"),
    (re.compile(r"(?:बिना|बगैर|नहीं|मत|एलर्जी)[^।.,;]{0,20}(?:ग्लूटेन|गेहूं|मैदा|आटा|gluten|wheat)", re.I), "gluten"),
    (re.compile(r"(?:ग्लूटेन|गेहूं|मैदा|आटा|gluten|wheat)[^।.,;]{0,20}(?:नहीं|मत|एलर्जी|बिना)", re.I), "gluten"),
    (re.compile(r"\b(gluten|wheat)[\s-]?free\b", re.I), "gluten"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(soy|soya|soybean|tofu)\b", re.I), "soy"),
    (re.compile(r"\b(soy|soya|soybean|tofu)\b[^.,;]{0,25}\b(nahi|nahin|mat|se allergy|allergy)\b", re.I), "soy"),
    (re.compile(r"(?:बिना|बगैर|नहीं|मत|एलर्जी)[^।.,;]{0,20}(?:सोया|सोयाबीन|टोफू|soy|soya)", re.I), "soy"),
    (re.compile(r"(?:सोया|सोयाबीन|टोफू|soy|soya)[^।.,;]{0,20}(?:नहीं|मत|एलर्जी|बिना)", re.I), "soy"),
    (re.compile(r"\b(soy|soya)[\s-]?free\b", re.I), "soy"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(tree[\s_-]?nuts?|almonds?|cashews?|kaju|walnuts?|pistachios?|badam|nuts?)\b", re.I), "tree_nut"),
    (re.compile(r"\b(tree[\s_-]?nuts?|almonds?|cashews?|kaju|walnuts?|pistachios?|badam|nuts?)\b[^.,;]{0,25}\b(nahi|nahin|mat|se allergy|allergy)\b", re.I), "tree_nut"),
    (re.compile(r"(?:बिना|बगैर|नहीं|मत|एलर्जी)[^।.,;]{0,20}(?:काजू|बादाम|अखरोट|पिस्ता|नट्स|nuts?)", re.I), "tree_nut"),
    (re.compile(r"(?:काजू|बादाम|अखरोट|पिस्ता|नट्स|nuts?)[^।.,;]{0,20}(?:नहीं|मत|एलर्जी|बिना)", re.I), "tree_nut"),
    (re.compile(r"\b(tree[\s_-]?nut|nut)[\s-]?free\b", re.I), "tree_nut"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(eggs?|anda|ande)\b", re.I), "egg"),
    (re.compile(r"\b(eggs?|anda|ande)\b[^.,;]{0,25}\b(nahi|nahin|mat|se allergy|allergy)\b", re.I), "egg"),
    (re.compile(r"(?:बिना|बगैर|नहीं|मत|एलर्जी)[^।.,;]{0,20}(?:अंडा|अंडे|अण्डा|eggs?)", re.I), "egg"),
    (re.compile(r"(?:अंडा|अंडे|अण्डा|eggs?)[^।.,;]{0,20}(?:नहीं|मत|एलर्जी|बिना)", re.I), "egg"),
    (re.compile(r"\b(egg)[\s-]?free\b", re.I), "egg"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(shellfish|prawns?|shrimp|crab|lobster|jhinga)\b", re.I), "shellfish"),
    (re.compile(r"\b(shellfish|prawns?|shrimp|crab|lobster|jhinga)\b[^.,;]{0,25}\b(nahi|nahin|mat|se allergy|allergy)\b", re.I), "shellfish"),
    (re.compile(r"(?:बिना|बगैर|नहीं|मत|एलर्जी)[^।.,;]{0,20}(?:झींगा|केकड़ा|शेलफिश|shellfish|prawns?)", re.I), "shellfish"),
    (re.compile(r"(?:झींगा|केकड़ा|शेलफिश|shellfish|prawns?)[^।.,;]{0,20}(?:नहीं|मत|एलर्जी|बिना)", re.I), "shellfish"),
    (re.compile(r"\b(shellfish|prawn|shrimp)[\s-]?free\b", re.I), "shellfish"),
]

_JAIN_RE = re.compile(r"(?:\b(?:jain|jain hoon|main jain)\b|जैन)", re.I)
_VEG_RE = re.compile(r"(?:\b(?:vegetarian|pure[\s-]?veg|shakahari|i(?:'m| am)\s+veg|veg\s+only|only\s+veg|sirf\s+veg)\b|शाकाहारी|सिर्फ\s*वेज)", re.I)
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

_UPI_METHOD_RE = re.compile(r"(?:\b(upi|u\.?\s*p\.?\s*i\.?|g\s*pay|google\s*pay|phone\s*pe|phone\s*pay|paytm|bhim)\b|यूपीआई|यू\s*पी\s*आई|यूपी\s*आइ)", re.I)
_CARD_METHOD_RE = re.compile(r"(?:\b(card|debit|credit|visa|mastercard|rupay)\b|कार्ड|कॉर्ड|काड)", re.I)
_COD_METHOD_RE = re.compile(r"(?:\b(cod|c\.?\s*o\.?\s*d\.?|cash|cash on delivery|pay on delivery)\b|कैश(?:\s+ऑन\s+डिलीवरी)?|सी\s*ओ\s*डी)", re.I)

# STT homophones checked ONLY when waiting for the user to choose a payment method
_UPI_STT_FUZZY_RE = re.compile(r"^\s*(?:uba|ubi|upa|upe|up\s*i|you\s*pi|u\s*b\s*a|you\s*p\s*i|upi\s*id|yupi|यूपिए|युपीआई|यूबीए)\s*[.!?,।]*\s*$", re.I)
_CARD_STT_FUZZY_RE = re.compile(r"^\s*(?:called|cord|guard|kard|kaard|cart|car|hard|card\s+se|called\s+se|कॉर्ड|काड|कार्ड\s+से)\s*[.!?,।]*\s*$", re.I)
_COD_STT_FUZZY_RE = re.compile(r"^\s*(?:see\s*o\s*d|c\s*o\s*d|god|caught|code)\s*[.!?,।]*\s*$", re.I)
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


def detect_payment_method(text: str, *, awaiting_payment: bool = False) -> str | None:
    if _COD_METHOD_RE.search(text):
        return "cod"
    if _UPI_METHOD_RE.search(text):
        return "upi"
    if _CARD_METHOD_RE.search(text):
        return "card"
    if awaiting_payment:
        cleaned = (text or "").strip()
        if _UPI_STT_FUZZY_RE.match(cleaned):
            return "upi"
        if _CARD_STT_FUZZY_RE.match(cleaned):
            return "card"
        if _COD_STT_FUZZY_RE.match(cleaned):
            return "cod"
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


_END_CONVO_EXACT = {
    "thank you",
    "thanks",
    "thank u",
    "thankyou",
    "thank you so much",
    "thank you very much",
    "thanks a lot",
    "thanks so much",
    "thanks bye",
    "thank you bye",
    "thank you goodbye",
    "all right thank you",
    "all right thanks",
    "alright thank you",
    "alright thanks",
    "okay thank you",
    "okay thanks",
    "ok thank you",
    "ok thanks",
    "great thank you",
    "great thanks",
    "cool thanks",
    "cool thank you",
    "got it thanks",
    "got it thank you",
    "perfect thank you",
    "perfect thanks",
    "bye",
    "bye bye",
    "goodbye",
    "good bye",
    "see you",
    "see ya",
    "take care",
    "that's all",
    "thats all",
    "that is all",
    "nothing else",
    "all done",
    "i'm done",
    "im done",
    "we're done",
    "end call",
    "end the call",
    "hang up",
    "close voice",
    "exit voice",
    "end conversation",
    "stop the call",
    "dhanyawad",
    "dhanyavad",
    "shukriya",
    "alvida",
    "bas itna hi",
    "bas ho gaya",
    "theek hai thanks",
    "theek hai thank you",
    "theek hai bye",
    "thik hai thanks",
    "thik hai bye",
    "धन्यवाद",
    "बहुत धन्यवाद",
    "शुक्रिया",
    "अलविदा",
    "बाय",
    "बाय बाय",
    "बस इतना ही",
    "बस हो गया",
    "ठीक है धन्यवाद",
    "ठीक है थैंक यू",
    "ओके थैंक यू",
    "थैंक यू",
    "थैंक्स",
}

_END_CONVO_PREFIX_RE = re.compile(
    r"^(?:all\s+right|alright|ok|okay|great|cool|perfect|fine|sure|well|haan|theek\s+hai|ठीक\s+है|ओके)?\s*"
    r"(?:thank\s+you(?:\s+(?:so|very)\s+much)?|thanks(?:\s+a\s+lot)?|bye(?:\s+bye)?|goodbye|good\s+bye|dhanyawad|shukriya|धन्यवाद|शुक्रिया|थैंक\s+यू|थैंक्स)"
    r"(?:\s*,?\s*(?:that'?s\s+all|bye(?:\s+bye)?|goodbye|good\s+bye|see\s+you|take\s+care|have\s+a\s+(?:good|nice)\s+(?:day|one|night)|end\s+(?:the\s+)?call|genie|ji|जी))?\s*$",
    re.I,
)

_ADD_NEW_CARD_RE = re.compile(
    r"(?:\b(?:new|another|different|other)\s+card\b|\bnot\s+this\s+card\b|\badd\s+(?:a\s+)?(?:new\s+)?card\b|\bchange\s+card\b|(?:नया|दूसरा|अन्य)\s+(?:कार्ड|card)|कार्ड\s+(?:ऐड|जोड़|बदल)|(?:यह|ये)\s+(?:कार्ड|card)\s+नहीं)",
    re.I,
)

_CONFIRM_CARD_NEGATION_RE = re.compile(
    r"(?:\b(?:no|nope|nah|not|don'?t|dont|cancel|stop|never|new|another|different|other|change|add|switch|upi|gpay|paytm|phonepe|cod|cash)\b|नहीं|नही|मत|नया|दूसरा|अन्य|बदल|यूपीआई|कैश)",
    re.I,
)

_CONFIRM_CARD_POSITIVE_RE = re.compile(
    r"(?:\b(?:use\s+(?:this|that|the|my|same|saved|existing)?\s*(?:card|one|it)?|same\s+card|this\s+(?:card|one)|that\s+(?:card|one)|saved\s+card|existing\s+card|pay\s+(?:with|using|via|by)\s+(?:this|that|the|my|saved)?\s*(?:card|it)|confirm\s+(?:with\s+)?(?:this|that|the|my)?\s*(?:card|order|it)?|go\s+ahead(?:\s+with\s+(?:this|that|the|my)\s+card)?|proceed(?:\s+with\s+(?:this|that|the|my)\s+card)?|yes|yep|yeah|sure|ok|okay|fine|alright|all\s+right|yahi|yahin|isi|iss\s+card|is\s+card|card\s+se|use\s+kar(?:o|do|\s+do))\b|(?:यही|इसी|इस)\s*(?:कार्ड|card|वाला|से)|(?:कार्ड|card)\s*(?:use|इस्तेमाल)\s*(?:कर(?:ो|दो|\s+दो|\s+लीजिए)?)|(?:कर\s*दो|पे\s*कर\s*दो|ऑर्डर\s*कर\s*दो|कन्फर्म\s*कर(?:ो|\s*दो)|हाँ|हां|जी\s*हाँ))",
    re.I,
)

_PAYMENT_DONE_PHRASE_RE = re.compile(
    r"(?:\b(?:i(?:'ve| have)?\s+paid|paid\s+(?:via|with|by|using)?\s*(?:upi|gpay|paytm|phonepe)?|payment\s+(?:is\s+)?(?:done|complete|completed|sent|successful|made)|done\s+(?:with|paying)?\s*(?:upi|payment)?|upi\s+(?:payment\s+)?done|sent\s+(?:the\s+)?(?:money|payment)|transferred|ho\s+gaya|pay\s+kar\s+diya|payment\s+ho\s+gaya|upi\s+kar\s+diya)\b|(?:पेमेंट|पे|यूपीआई|भुगतान)\s*(?:हो\s*गया|कर\s*दिया)|हो\s*गया(?:\s*है)?|कर\s*दिया(?:\s*है)?|डन(?:\s*है)?)",
    re.I,
)

_PAYMENT_DONE_NEGATION_RE = re.compile(
    r"(?:\b(?:not|didn'?t|didnt|haven'?t|havent|nahi|nahin|wait|ruko|failed|cancel)\b|नहीं|नही|रुको|फेल)",
    re.I,
)

_PAYMENT_DONE_EXACT = {
    "done",
    "paid",
    "i paid",
    "i've paid",
    "ive paid",
    "payment done",
    "paid it",
    "payment complete",
    "payment completed",
    "scan done",
    "ho gaya",
    "payment ho gaya",
    "pay kar diya",
    "kar diya",
    "bhej diya",
    "हो गया",
    "पेमेंट हो गया",
    "पे कर दिया",
    "कर दिया",
    "भेज दिया",
    "डन",
}


def is_end_conversation_intent(text: str) -> bool:
    """Return True when the caller says thank you / goodbye / wants to end the voice call."""
    norm = _normalize_confirm_text(text)
    if not norm:
        return False
    if "?" in text:
        return False
    if norm in _END_CONVO_EXACT:
        return True
    return bool(_END_CONVO_PREFIX_RE.match(norm))


def is_add_new_card_intent(text: str) -> bool:
    return bool(_ADD_NEW_CARD_RE.search(text or ""))


def is_confirm_card_intent(text: str) -> bool:
    """Return True when the user confirms using the currently shown saved card."""
    raw = (text or "").strip()
    if not raw or "?" in raw:
        return False
    if _CONFIRM_CARD_NEGATION_RE.search(raw):
        return False
    return bool(_CONFIRM_CARD_POSITIVE_RE.search(raw))


def is_payment_done_intent(text: str) -> bool:
    raw = (text or "").strip()
    if not raw or "?" in raw:
        return False
    if _PAYMENT_DONE_NEGATION_RE.search(raw):
        return False
    norm = _normalize_confirm_text(raw)
    if norm in _PAYMENT_DONE_EXACT:
        return True
    return bool(_PAYMENT_DONE_PHRASE_RE.search(raw))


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

