"""Deterministic constraint & intent extraction for Genie (no LLM needed).

IMPORTANT: This module MUST NOT import from backend.app.commerce.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Strictness rank (higher = stricter)
_DIET_RANK = {"nonveg": 0, "eggetarian": 1, "veg": 2, "jain": 3}

# Allergen keyword -> canonical allergen name
_ALLERGEN_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(peanuts?|groundnuts?|moongfali|mungfali)\b", re.I), "peanut"),
    (re.compile(r"\b(peanut|groundnut|moongfali|mungfali)[\s-]?free\b", re.I), "peanut"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(dairy|milk|lactose|cheese|butter|ghee|cream|curd|yogurt|paneer|doodh|dudh)\b", re.I), "dairy"),
    (re.compile(r"\b(dairy|milk|lactose)[\s-]?free\b", re.I), "dairy"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(gluten|wheat|maida|atta|barley|rye)\b", re.I), "gluten"),
    (re.compile(r"\b(gluten|wheat)[\s-]?free\b", re.I), "gluten"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(soy|soya|soybean|tofu)\b", re.I), "soy"),
    (re.compile(r"\b(soy|soya)[\s-]?free\b", re.I), "soy"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(tree[\s_-]?nuts?|almonds?|cashews?|kaju|walnuts?|pistachios?|badam|nuts?)\b", re.I), "tree_nut"),
    (re.compile(r"\b(tree[\s_-]?nut|nut)[\s-]?free\b", re.I), "tree_nut"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(eggs?|anda|ande)\b", re.I), "egg"),
    (re.compile(r"\b(egg)[\s-]?free\b", re.I), "egg"),
    (re.compile(r"\b(no|without|avoid|exclude|allergic to|allergy to|free|bina)\b[^.,;]{0,25}\b(shellfish|prawns?|shrimp|crab|lobster|jhinga)\b", re.I), "shellfish"),
    (re.compile(r"\b(shellfish|prawn|shrimp)[\s-]?free\b", re.I), "shellfish"),
]

_JAIN_RE = re.compile(r"\b(jain)\b", re.I)
_VEG_RE = re.compile(r"\b(vegetarian|pure[\s-]?veg|shakahari|i(?:'m| am)\s+veg|veg\s+only|only\s+veg)\b", re.I)
_EGG_DIET_RE = re.compile(r"\b(eggetarian|eggitarian)\b", re.I)

_MAX_PRICE_RE = re.compile(r"\b(?:under|below|less than|max|budget|within|upto|up to)\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})\b", re.I)
_MAX_ETA_RE = re.compile(r"\b(?:in|within|under|arrives? in|less than)\s*(\d{1,3})\s*(?:mins?|minutes?)\b", re.I)

# Exact whole-message confirmation words (English + Hinglish)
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
    "ok",
    "okay",
    "ok confirm",
    "ok place it",
    "yes please",
    "yes confirm",
    "yes place it",
    "yes go ahead",
    "yes i confirm",
    "haan",
    "han",
    "ha",
    "haan ji",
    "ha ji",
    "ji haan",
    "theek hai",
    "thik hai",
    "kar do",
    "kardo",
    "order kar do",
    "confirm kar do",
    "pakka",
    "sahi hai",
    "approved",
    "approve",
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
        max_price = int(mp.group(1))

    max_eta: int | None = None
    me = _MAX_ETA_RE.search(text)
    if me:
        max_eta = int(me.group(1))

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
    cleaned = re.sub(r"[^\w\s']", " ", text.strip().lower())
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
