"""Short-term & long-term memory helpers for Genie.

IMPORTANT: This module MUST NOT import from backend.app.commerce.
Memory only stores helpful ordering preferences & habits; it never loosens
server-enforced diet or allergen rules.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from backend.app.clock import now_utc
from backend.app.config import ROOT_DIR
from backend.app.genie.models import GenieConversation, GenieUserMemory

logger = logging.getLogger(__name__)
USER_MEMORY_DIR = ROOT_DIR / "data" / "user_memory"

_NAME_PATTERNS = [
    re.compile(r"\b(?:my\s+name\s+is|call\s+me|you\s+can\s+call\s+me)\s+([A-Za-z\u0900-\u097F][A-Za-z\u0900-\u097F' -]{1,35}?)(?:[.,;!?]|$|\s+(?:and|please|here|i\b))", re.I),
    re.compile(r"\b(?:mera\s+naam|my\s+name)\s+([A-Za-z\u0900-\u097F][A-Za-z\u0900-\u097F'-]{1,25})(?:\s+hai)?(?:[.,;!?]|$)", re.I),
    re.compile(r"(?:मेरा\s+नाम)\s+([\u0900-\u097FA-Za-z]{2,25})(?:\s+है)?(?:[।.,;!?]|$)"),
]
_NON_NAME_WORDS = frozenset({
    "veg", "vegetarian", "nonveg", "jain", "eggetarian", "hungry", "allergic", "done",
    "ready", "back", "fine", "good", "here", "ordering", "looking", "searching", "interested",
    "paying", "card", "upi", "cod", "cash", "yes", "no", "sorry", "thanks", "thank",
    "a", "an", "the", "my", "from", "not", "just", "very", "so", "also", "going", "trying",
})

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


def _safe_user_memory_path(user_id: str) -> Path:
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", user_id)[:80] or "default"
    return USER_MEMORY_DIR / f"{safe_id}.json"


def memory_to_dict(mem: GenieUserMemory) -> dict[str, Any]:
    return {
        "user_name": mem.user_name,
        "favorite_cuisines": list(mem.favorite_cuisines_json or []),
        "favorite_dishes": list(mem.favorite_dishes_json or []),
        "spice_preference": mem.spice_preference,
        "preferred_payment_method": mem.preferred_payment_method,
        "typical_budget": mem.typical_budget,
        "notes": list(mem.notes_json or []),
        "recent_orders": list(mem.recent_orders_json or []),
        "updated_at": mem.updated_at.isoformat() if mem.updated_at else None,
    }


def _sync_memory_json(mem: GenieUserMemory) -> None:
    """Persist user memory snapshot as clean JSON under data/user_memory/<user_id>.json."""
    try:
        USER_MEMORY_DIR.mkdir(parents=True, exist_ok=True)
        path = _safe_user_memory_path(mem.user_id)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(memory_to_dict(mem), indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except Exception as exc:
        logger.warning("Could not sync user memory JSON for %s: %s", mem.user_id, exc)


def update_memory_from_dict(db: Session, user_id: str, data: dict[str, Any]) -> GenieUserMemory:
    mem = get_or_create_memory(db, user_id)
    if "user_name" in data:
        raw = str(data.get("user_name") or "").strip()
        mem.user_name = raw[:120] if raw else None
    if "favorite_cuisines" in data and isinstance(data["favorite_cuisines"], list):
        mem.favorite_cuisines_json = [str(x).strip()[:40] for x in data["favorite_cuisines"] if str(x).strip()][:8]
    if "favorite_dishes" in data and isinstance(data["favorite_dishes"], list):
        mem.favorite_dishes_json = [str(x).strip()[:80] for x in data["favorite_dishes"] if str(x).strip()][:12]
    if "spice_preference" in data:
        sp = str(data.get("spice_preference") or "").strip().lower()
        mem.spice_preference = sp if sp in ("mild", "medium", "spicy") else None
    if "preferred_payment_method" in data:
        pm = str(data.get("preferred_payment_method") or "").strip().lower()
        mem.preferred_payment_method = pm if pm in ("cod", "upi", "card") else None
    if "typical_budget" in data:
        raw_b = data.get("typical_budget")
        mem.typical_budget = int(raw_b) if isinstance(raw_b, (int, float)) and raw_b > 0 else None
    if "notes" in data and isinstance(data["notes"], list):
        mem.notes_json = [str(x).strip()[:100] for x in data["notes"] if str(x).strip()][:12]
    mem.updated_at = now_utc()
    db.commit()
    db.refresh(mem)
    _sync_memory_json(mem)
    return mem


def get_or_create_memory(db: Session, user_id: str) -> GenieUserMemory:
    mem = db.get(GenieUserMemory, user_id)
    if mem is None:
        mem = GenieUserMemory(
            user_id=user_id,
            user_name=None,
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

    # User's name (e.g., "My name is Payal", "Call me Aarav", "Mera naam Rahul hai")
    for npat in _NAME_PATTERNS:
        nm = npat.search(message)
        if nm:
            cand = nm.group(1).strip().strip(".,;!?")
            first_word = cand.split()[0].lower() if cand else ""
            if cand and first_word not in _NON_NAME_WORDS and 2 <= len(cand) <= 40:
                if mem.user_name != cand:
                    mem.user_name = cand
                    changed = True
                break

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
        _sync_memory_json(mem)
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
    _sync_memory_json(mem)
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
        if mem.user_name:
            parts.append(f"- User's name: {mem.user_name} (address them naturally by name when appropriate)")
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
