"""Short-term & long-term memory helpers for Genie.

IMPORTANT: This module MUST NOT import from backend.app.commerce.
Memory only stores helpful ordering preferences & habits; it never loosens
server-enforced diet or allergen rules.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from backend.app.clock import now_utc
from backend.app.genie.models import GenieConversation, GenieUserMemory

_KNOWN_CUISINES = [
    "South Indian",
    "North Indian",
    "Chinese",
    "Biryani",
    "Desserts",
    "Healthy",
    "Street Food",
    "Seafood",
]

_PREF_NOTE_RE = re.compile(
    r"\b(?:i\s+(?:really\s+)?(?:like|love|prefer|always\s+want|usually\s+order)|my\s+favou?rite\s+is)\s+([^.,;!?]{3,60})",
    re.I,
)
_SPICY_RE = re.compile(r"\b(extra\s+spicy|very\s+spicy|love\s+spicy|spicy\s+food|like\s+it\s+spicy)\b", re.I)
_MILD_RE = re.compile(r"\b(not\s+spicy|less\s+spicy|mild\s+food|light\s+spice|no\s+spice)\b", re.I)
_MEDIUM_SPICE_RE = re.compile(r"\b(medium\s+spice|moderately\s+spicy)\b", re.I)


def get_or_create_memory(db: Session, user_id: str) -> GenieUserMemory:
    mem = db.get(GenieUserMemory, user_id)
    if mem is None:
        mem = GenieUserMemory(
            user_id=user_id,
            favorite_cuisines_json=[],
            favorite_dishes_json=[],
            spice_preference=None,
            preferred_payment_method=None,
            typical_budget=None,
            notes_json=[],
            recent_orders_json=[],
            updated_at=now_utc(),
        )
        db.add(mem)
        db.commit()
        db.refresh(mem)
    return mem


def _push_unique(existing: list[str] | None, item: str, max_items: int) -> list[str]:
    clean = item.strip()
    if not clean:
        return list(existing or [])
    items = [x for x in (existing or []) if x.lower() != clean.lower()]
    items.insert(0, clean)
    return items[:max_items]


def update_memory_from_message(
    db: Session,
    user_id: str,
    message: str,
    *,
    budget: int | None = None,
) -> GenieUserMemory:
    mem = get_or_create_memory(db, user_id)
    low = message.lower()
    changed = False

    # Favorite cuisines mentioned naturally
    for cuisine in _KNOWN_CUISINES:
        if cuisine.lower() in low:
            updated = _push_unique(mem.favorite_cuisines_json, cuisine, max_items=5)
            if updated != mem.favorite_cuisines_json:
                mem.favorite_cuisines_json = updated
                changed = True

    # Spice preference
    if _SPICY_RE.search(message):
        mem.spice_preference = "spicy"
        changed = True
    elif _MILD_RE.search(message):
        mem.spice_preference = "mild"
        changed = True
    elif _MEDIUM_SPICE_RE.search(message):
        mem.spice_preference = "medium"
        changed = True

    # Explicit preference notes (e.g. "I prefer less oily food", "I love crispy dosa")
    for m in _PREF_NOTE_RE.finditer(message):
        note = m.group(1).strip()[:60]
        if note and len(note) >= 3:
            mem.notes_json = _push_unique(mem.notes_json, note, max_items=8)
            changed = True

    if budget is not None and budget > 0:
        mem.typical_budget = int(budget)
        changed = True

    if changed:
        mem.updated_at = now_utc()
        db.commit()
    return mem


def record_placed_order(
    db: Session,
    user_id: str,
    order_data: dict[str, Any],
    *,
    payment_method: str | None = None,
    payment_summary: str | None = None,
) -> GenieUserMemory:
    mem = get_or_create_memory(db, user_id)

    item_names = [it.get("name", "") for it in (order_data.get("items") or []) if it.get("name")]
    for name in item_names:
        mem.favorite_dishes_json = _push_unique(mem.favorite_dishes_json, name, max_items=6)

    if payment_method:
        mem.preferred_payment_method = payment_method

    summary_entry = {
        "restaurant": order_data.get("restaurant_name", ""),
        "items": item_names[:4],
        "total": order_data.get("total"),
        "payment": payment_summary or payment_method or "",
    }
    recent = list(mem.recent_orders_json or [])
    recent.insert(0, summary_entry)
    mem.recent_orders_json = recent[:5]
    mem.updated_at = now_utc()
    db.commit()
    return mem


def update_short_term_summary(db: Session, conv: GenieConversation, keep_recent: int = 8) -> str | None:
    """Compact older messages in the current conversation into a concise rolling summary."""
    msgs = conv.messages
    if len(msgs) <= keep_recent:
        return conv.short_term_summary

    older = msgs[:-keep_recent]
    user_snippets: list[str] = []
    for m in older:
        if m.role == "user":
            snippet = re.sub(r"\s+", " ", m.content).strip()[:90]
            if snippet:
                user_snippets.append(snippet)

    if not user_snippets:
        return conv.short_term_summary

    # Keep the last 5 distinct earlier user requests in short-term memory
    dedup: list[str] = []
    for s in user_snippets[-5:]:
        if s not in dedup:
            dedup.append(s)
    summary = "Earlier in this chat, the user asked: " + " | ".join(dedup)
    if conv.short_term_summary != summary:
        conv.short_term_summary = summary
        db.commit()
    return summary


def format_memory_context(mem: GenieUserMemory | None, short_term_summary: str | None) -> str:
    parts: list[str] = []
    if mem is not None:
        if mem.favorite_cuisines_json:
            parts.append(f"- Favorite cuisines: {', '.join(mem.favorite_cuisines_json[:4])}")
        if mem.favorite_dishes_json:
            parts.append(f"- Previously ordered dishes: {', '.join(mem.favorite_dishes_json[:5])}")
        if mem.spice_preference:
            parts.append(f"- Spice preference: {mem.spice_preference}")
        if mem.preferred_payment_method:
            parts.append(f"- Preferred payment method: {mem.preferred_payment_method.upper()}")
        if mem.typical_budget:
            parts.append(f"- Typical budget: ₹{mem.typical_budget}")
        if mem.notes_json:
            parts.append(f"- Stated preferences: {'; '.join(mem.notes_json[:5])}")
        if mem.recent_orders_json:
            last = mem.recent_orders_json[0]
            items_txt = ", ".join(last.get("items") or [])
            parts.append(
                f"- Most recent order: {items_txt or 'order'} from {last.get('restaurant', 'restaurant')} (₹{last.get('total', '?')})"
            )
    if short_term_summary:
        parts.append(f"- Short-term chat context: {short_term_summary}")
    return "\n".join(parts)
