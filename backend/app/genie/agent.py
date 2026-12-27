"""Hand-written Genie agent loop (no agent framework).

IMPORTANT: This module MUST NOT import from backend.app.commerce.
All commerce operations go strictly through /mcp via MCPToolClient.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy.orm import Session

from backend.app.clock import now_utc
from backend.app.genie.constraints import (
    detect_payment_method,
    extract_constraints,
    is_clear_no,
    is_clear_yes,
    is_place_order_intent,
    merge_allergens,
    redact_payment_numbers,
    strictest_diet,
)
from backend.app.genie.llm import LLMClient, LLMResponse, estimate_cost_usd, make_default_llm
from backend.app.genie.mcp_client import MCPToolClient
from backend.app.genie.memory import (
    format_memory_context,
    record_placed_order,
    update_memory_from_message,
    update_short_term_summary,
)
from backend.app.genie.models import GenieConversation, GenieMessage
from backend.app.genie.prompts import build_system_prompt
from backend.app.voice.lang_detect import detect_language

MAX_TOOL_CALLS = 8
_HAS_DISCOVERY_OR_ADD_RE = re.compile(
    r"\b(add|put|include|get me|i want|find|search|show|suggest|recommend|make it|change|remove|delete|replace)\b",
    re.I,
)
_HAS_MODIFICATION_RE = re.compile(
    r"\b(but|change|make it|remove|delete|replace|add|also|instead|extra|less|more|swap|cancel)\b",
    re.I,
)
_PAYMENT_QUESTION_RE = re.compile(
    r"(?:\?|\b(?:can i|could i|do you|does it|is |are |will |would |how |what |which |available|accept|support|work(?:ing)?)\b)",
    re.I,
)
_ORDER_ITEM_REF_RE = re.compile(
    r"\b(first|second|third|fourth|1st|2nd|3rd|4th|number\s*[1-6]|last one|that one|this one|this dish|that dish)\b",
    re.I,
)
FORBIDDEN_LLM_TOOLS: set[str] = {"place_order"}


def _sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


PRESENT_OPTIONS_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "present_options",
        "description": (
            "Display 1 to 6 dishes from earlier tool results as interactive food cards and end the turn. "
            "Write a short one-sentence intro with NO dish names or prices."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "intro": {"type": "string", "description": "One short intro sentence with no dish names or prices."},
                "dish_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 6,
                },
            },
            "required": ["intro", "dish_ids"],
        },
    },
}


def _extract_opens_at(open_hours: str | None) -> str:
    if not open_hours or "-" not in open_hours:
        return ""
    start = open_hours.split("-", 1)[0].strip()
    try:
        hh, mm = map(int, start.split(":"))
        suffix = "AM" if hh < 12 else "PM"
        h12 = hh % 12 or 12
        return f"{h12}:{mm:02d} {suffix}"
    except ValueError:
        return start


def _index_dishes_from_tool_result(
    tool_name: str,
    payload: Any,
    seen_dishes: dict[str, dict[str, Any]],
) -> list[str]:
    """Extract trusted card records from search_restaurants / get_menu tool results."""
    ids_in_result: list[str] = []
    if not isinstance(payload, dict):
        return ids_in_result

    if tool_name == "search_restaurants":
        for rest in payload.get("restaurants") or []:
            if not isinstance(rest, dict):
                continue
            rest_id = rest.get("id", "")
            rest_name = rest.get("name", "")
            is_open = bool(rest.get("is_open", True))
            opens_at = _extract_opens_at(rest.get("open_hours"))
            rating = rest.get("rating")
            rest_eta = rest.get("eta_minutes")
            for d in rest.get("matching_dishes") or []:
                if not isinstance(d, dict) or not d.get("id"):
                    continue
                did = str(d["id"])
                seen_dishes[did] = {
                    "dish_id": did,
                    "name": d.get("name", ""),
                    "restaurant_id": rest_id,
                    "restaurant": rest_name,
                    "rating": rating,
                    "price": d.get("price", 0),
                    "eta_min": d.get("eta_minutes") if d.get("eta_minutes") is not None else rest_eta,
                    "diet": d.get("veg_type", "veg"),
                    "jain_friendly": bool(d.get("jain_friendly", False)),
                    "spice": d.get("spice_level", 0),
                    "allergens": list(d.get("allergens") or []),
                    "open": is_open,
                    "opens_at": opens_at,
                }
                ids_in_result.append(did)
    elif tool_name == "get_menu":
        rest_id = payload.get("restaurant_id", "")
        rest_name = payload.get("restaurant_name", "")
        is_open = bool(payload.get("is_open", True))
        opens_at = _extract_opens_at(payload.get("open_hours"))
        rating = payload.get("rating")
        rest_eta = payload.get("eta_minutes")
        for d in payload.get("dishes") or []:
            if not isinstance(d, dict) or not d.get("id"):
                continue
            did = str(d["id"])
            seen_dishes[did] = {
                "dish_id": did,
                "name": d.get("name", ""),
                "restaurant_id": rest_id,
                "restaurant": rest_name,
                "rating": rating,
                "price": d.get("price", 0),
                "eta_min": d.get("eta_minutes") if d.get("eta_minutes") is not None else rest_eta,
                "diet": d.get("veg_type", "veg"),
                "jain_friendly": bool(d.get("jain_friendly", False)),
                "spice": d.get("spice_level", 0),
                "allergens": list(d.get("allergens") or []),
                "open": is_open,
                "opens_at": opens_at,
            }
            ids_in_result.append(did)
    return ids_in_result


def _mcp_tools_to_openai_schema(mcp_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    schemas: list[dict[str, Any]] = []
    for t in mcp_tools:
        name = t.get("name", "")
        if not name or name in FORBIDDEN_LLM_TOOLS:
            continue
        params = t.get("inputSchema") or {"type": "object", "properties": {}}
        schemas.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": t.get("description", ""),
                    "parameters": params,
                },
            }
        )
    schemas.append(PRESENT_OPTIONS_SCHEMA)
    return schemas


def _inject_constraints(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    session_allergens: list[str],
    session_diet: str | None,
) -> dict[str, Any]:
    """Deterministically enforce session constraints on every tool call.

    The LLM can tighten constraints, never remove them.
    """
    args = dict(arguments or {})
    if tool_name in ("search_restaurants", "get_menu", "add_to_cart"):
        existing = args.get("exclude_allergens") or []
        if isinstance(existing, str):
            existing = [existing]
        merged = merge_allergens(existing, session_allergens)
        if merged:
            args["exclude_allergens"] = merged
    if tool_name == "search_restaurants" and session_diet in ("veg", "jain"):
        args["veg_only"] = True
    if tool_name == "add_to_cart" and session_diet:
        args["diet_override"] = strictest_diet(args.get("diet_override"), session_diet)
    return args


def get_or_create_conversation(
    db: Session,
    user_id: str,
    conversation_id: str | None = None,
) -> GenieConversation:
    if conversation_id:
        conv = db.get(GenieConversation, conversation_id)
        if conv is not None and conv.user_id == user_id:
            return conv
    conv = GenieConversation(
        user_id=user_id,
        title="New order chat",
        extra_excluded_allergens_json=[],
        diet_override=None,
        created_at=now_utc(),
        updated_at=now_utc(),
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv


async def run_genie_turn(
    *,
    db: Session,
    user_id: str,
    message: str,
    conversation_id: str | None,
    mcp_client: MCPToolClient,
    llm_client: LLMClient | None = None,
    profile_city: str = "Bengaluru",
    profile_diet: str = "nonveg",
    profile_allergens: list[str] | None = None,
    profile_budget: int | None = None,
    confirm_button: bool = False,
    cancel_preview: bool = False,
) -> AsyncIterator[str]:
    """Run one turn of Genie and yield SSE-formatted event strings."""
    t_start = time.monotonic()
    conv = get_or_create_conversation(db, user_id, conversation_id)
    if conv.title == "New order chat" and message.strip():
        conv.title = message.strip()[:60]

    # Redact 12-19 digit payment sequences BEFORE storing or sending to LLM (3.4)
    message = redact_payment_numbers(message)

    # Store user message
    user_msg = GenieMessage(
        conversation_id=conv.id,
        role="user",
        content=message,
        tool_trace_json=[],
        meta_json={},
        created_at=now_utc(),
    )
    db.add(user_msg)
    db.commit()

    tool_trace: list[dict[str, Any]] = []
    total_input_tokens = 0
    total_output_tokens = 0
    tool_call_count = 0
    emitted_cards: list[dict[str, Any]] = []
    llm_total_ms = 0
    tool_total_ms = 0

    def _finish_assistant(reply_text: str) -> str:
        latency_ms = int((time.monotonic() - t_start) * 1000)
        cost_usd = estimate_cost_usd(total_input_tokens, total_output_tokens)
        meta: dict[str, Any] = {
            "conversation_id": conv.id,
            "tool_calls": tool_call_count,
            "input_tokens": total_input_tokens,
            "output_tokens": total_output_tokens,
            "cost_usd": cost_usd,
            "latency_ms": latency_ms,
            "llm_ms": llm_total_ms,
            "tool_ms": tool_total_ms,
        }
        if emitted_cards:
            meta["cards"] = emitted_cards
        asst_msg = GenieMessage(
            conversation_id=conv.id,
            role="assistant",
            content=reply_text,
            tool_trace_json=tool_trace,
            meta_json=meta,
            created_at=now_utc(),
        )
        conv.updated_at = now_utc()
        db.add(asst_msg)
        db.commit()
        return _sse("done", meta)

    # 1. Deterministic constraint extraction (monotonically tighten)
    turn_lang = detect_language(message).lang
    is_hindi_turn = turn_lang in ("hi", "hi-latn", "hinglish")
    extracted = extract_constraints(message)
    if extracted.allergens:
        conv.extra_excluded_allergens_json = merge_allergens(
            conv.extra_excluded_allergens_json, extracted.allergens
        )
    if extracted.diet:
        conv.diet_override = strictest_diet(conv.diet_override, extracted.diet)
    if extracted.max_price is not None:
        conv.max_price = extracted.max_price
    if extracted.max_eta_minutes is not None:
        conv.max_eta_minutes = extracted.max_eta_minutes
    db.commit()

    session_allergens = merge_allergens(profile_allergens or [], conv.extra_excluded_allergens_json)
    session_diet = strictest_diet(profile_diet, conv.diet_override) or "nonveg"

    # Update persistent long-term memory & rolling short-term summary (0 LLM calls)
    user_mem = update_memory_from_message(db, user_id, message, budget=extracted.max_price)
    short_summary = update_short_term_summary(db, conv, keep_recent=10)

    def _clear_pending() -> None:
        conv.pending_confirmation_id = None
        conv.pending_total = None
        conv.pending_needs_high_value_ack = False
        conv.pending_high_value_confirmed_once = False
        conv.payment_stage = None
        conv.payment_method = None
        conv.payment_summary = None
        db.commit()

    async def _place_pending_order(payment_note: str | None = None) -> AsyncIterator[str]:
        nonlocal tool_call_count
        conf_id = conv.pending_confirmation_id
        pending_total = conv.pending_total or 0
        if not conf_id:
            return

        # High-value orders (> 2000) require a SECOND explicit acknowledgement in Genie
        if conv.pending_needs_high_value_ack and not conv.pending_high_value_confirmed_once:
            conv.pending_high_value_confirmed_once = True
            db.commit()
            reply = (
                f"This is a high-value order of ₹{pending_total} (above ₹2,000). "
                f"Please reply 'yes' or click Confirm once more to place your order for ₹{pending_total}."
            )
            yield _sse("token", {"text": reply})
            yield _finish_assistant(reply)
            return

        place_args: dict[str, Any] = {"confirmation_id": conf_id}
        if conv.pending_needs_high_value_ack:
            place_args["acknowledged_total"] = pending_total

        tool_call_count += 1
        yield _sse("tool_start", {"name": "place_order", "arguments": place_args})
        res = await mcp_client.call_tool("place_order", place_args)
        yield _sse("tool_result", {"name": "place_order", "ok": res["ok"], "result": res.get("data") or res.get("error")})
        tool_trace.append({"name": "place_order", "arguments": place_args, "ok": res["ok"], "result": res.get("data") or res.get("error")})

        pay_label = payment_note or conv.payment_summary
        pay_method = conv.payment_method
        _clear_pending()

        if res["ok"]:
            order_data = res["data"]
            pay_suffix = f" Payment: {pay_label}." if pay_label else ""
            reply = (
                f"Order placed! #{order_data['order_id'][:8]} from {order_data['restaurant_name']} "
                f"for ₹{order_data['total']}.{pay_suffix} Estimated delivery: {order_data['eta_minutes']} mins."
            )
            yield _sse("preview", {})
            track_res, cart_res = await asyncio.gather(
                mcp_client.call_tool("track_order", {"order_id": order_data["order_id"]}),
                mcp_client.call_tool("view_cart", {}),
            )
            full_order = track_res["data"] if track_res["ok"] else order_data
            record_placed_order(
                db,
                user_id,
                full_order,
                payment_method=pay_method,
                payment_summary=pay_label,
            )
            yield _sse("order_status", full_order)
            if cart_res["ok"]:
                yield _sse("cart", cart_res["data"])
            yield _sse("token", {"text": reply})
            yield _finish_assistant(reply)
        else:
            err = res.get("error") or {}
            msg = err.get("message", "Could not place order.")
            reply = f"I couldn't place your order: {msg}"
            yield _sse("preview", {})
            yield _sse("error", {"code": err.get("code", "ORDER_ERROR"), "message": msg})
            yield _sse("token", {"text": reply})
            yield _finish_assistant(reply)

    # Handle explicit cancel preview
    if cancel_preview or (conv.pending_confirmation_id and is_clear_no(message)):
        _clear_pending()
        reply = "Okay, I cancelled that order preview. Your cart is still saved if you'd like to make changes."
        yield _sse("preview", {})
        yield _sse("token", {"text": reply})
        yield _finish_assistant(reply)
        return

    # 2a. If a preview from an EARLIER turn is pending:
    #     - Confirm button or unambiguous yes places the order.
    #     - If waiting for payment method, choosing COD/UPI/Card confirms and places it directly
    #       (still keeping preview & place in separate turns — no card/UPI numbers collected).
    if conv.pending_confirmation_id and (confirm_button or is_clear_yes(message)):
        async for ev in _place_pending_order():
            yield ev
        return

    if conv.pending_confirmation_id and not _HAS_MODIFICATION_RE.search(message) and not _PAYMENT_QUESTION_RE.search(message):
        chosen_method = detect_payment_method(message)
        if chosen_method and (
            conv.payment_stage == "awaiting_method" or conv.payment_method == chosen_method or len(message.split()) <= 8
        ):
            payment_labels = {
                "cod": "Cash on Delivery",
                "upi": "UPI",
                "card": "Card",
            }
            chosen_label = payment_labels.get(chosen_method, "Cash on Delivery")
            conv.payment_method = chosen_method
            conv.payment_summary = chosen_label
            conv.payment_stage = None
            db.commit()
            async for ev in _place_pending_order(chosen_label):
                yield ev
            return

    # Seed trusted dish cache early so empty-cart recovery in fast-path can suggest last viewed dish
    seen_dishes: dict[str, dict[str, Any]] = {}
    for prev_m in conv.messages:
        for tr in prev_m.tool_trace_json or []:
            if isinstance(tr, dict) and tr.get("ok") and tr.get("name") in ("search_restaurants", "get_menu"):
                _index_dishes_from_tool_result(str(tr["name"]), tr.get("result"), seen_dishes)

    async def _preview_only_and_ask_confirm(
        *,
        use_existing_pending: bool = False,
    ) -> AsyncIterator[str]:
        nonlocal tool_call_count
        explicit_method = detect_payment_method(message)
        method = explicit_method or conv.payment_method or "cod"
        payment_labels = {
            "cod": "Cash on Delivery",
            "upi": "UPI",
            "card": "Card",
        }
        pay_label = payment_labels.get(method, "Cash on Delivery")

        if not (use_existing_pending and conv.pending_confirmation_id):
            tool_call_count += 1
            yield _sse("tool_start", {"name": "preview_order", "arguments": {}})
            prev_res = await mcp_client.call_tool("preview_order", {})
            payload = prev_res.get("data") if prev_res["ok"] else prev_res.get("error")
            yield _sse("tool_result", {"name": "preview_order", "ok": prev_res["ok"], "result": payload})
            tool_trace.append({"name": "preview_order", "arguments": {}, "ok": prev_res["ok"], "result": payload})
            if not prev_res["ok"]:
                err = prev_res.get("error") or {}
                if err.get("code") == "EMPTY_CART" and seen_dishes:
                    recent_dish = next(reversed(seen_dishes.values()))
                    if is_hindi_turn:
                        reply = (
                            f"Abhi aapke cart mein kuch nahi hai. Kya main "
                            f"{recent_dish['restaurant']} se {recent_dish['name']} add kar doon?"
                        )
                    else:
                        reply = (
                            f"Your cart is empty right now. Would you like me to add "
                            f"{recent_dish['name']} from {recent_dish['restaurant']} first?"
                        )
                else:
                    reply = err.get("message") or (
                        "Abhi aapka cart khali hai. Batao, pehle kya khana hai?"
                        if is_hindi_turn
                        else "Your cart is empty. Tell me what you'd like to eat first!"
                    )
                yield _sse("token", {"text": reply})
                yield _finish_assistant(reply)
                return
            prev_data = dict(prev_res["data"])
            prev_data["payment_method"] = method
            conv.pending_confirmation_id = prev_data["confirmation_id"]
            conv.pending_total = int(prev_data["total"])
            conv.pending_needs_high_value_ack = bool(prev_data.get("needs_high_value_ack", False))
            conv.pending_high_value_confirmed_once = False
            conv.payment_method = method if explicit_method else None
            conv.payment_summary = pay_label if explicit_method else None
            conv.payment_stage = None if explicit_method else "awaiting_method"
            db.commit()
            yield _sse("preview", prev_data)
            if explicit_method:
                if is_hindi_turn:
                    reply = (
                        f"{prev_data['restaurant_name']} se aapka order preview ready hai — ₹{prev_data['total']} "
                        f"(ETA {prev_data['eta_minutes']} min), {pay_label} selected. Confirm karne ke liye haan boliye ya Confirm tap kijiye."
                    )
                else:
                    reply = (
                        f"Ready to place your order from {prev_data['restaurant_name']} for ₹{prev_data['total']} "
                        f"(ETA {prev_data['eta_minutes']} min) with {pay_label} selected. Reply yes or tap Confirm."
                    )
            else:
                if is_hindi_turn:
                    reply = (
                        f"{prev_data['restaurant_name']} se aapka order ready hai — ₹{prev_data['total']} "
                        f"(ETA {prev_data['eta_minutes']} min). Aap kaise pay karna chahenge: Cash on Delivery, UPI, ya Card?"
                    )
                else:
                    reply = (
                        f"Ready to place your order from {prev_data['restaurant_name']} for ₹{prev_data['total']} "
                        f"(ETA {prev_data['eta_minutes']} min). Which payment method would you like: Cash on Delivery, UPI, or Card?"
                    )
        else:
            conv.payment_method = method if explicit_method else None
            conv.payment_summary = pay_label if explicit_method else None
            conv.payment_stage = None if explicit_method else "awaiting_method"
            db.commit()
            if explicit_method:
                reply = f"Your order for ₹{conv.pending_total} is ready with {pay_label} selected. Reply yes or tap Confirm."
            else:
                reply = (
                    f"Your order for ₹{conv.pending_total} is ready. "
                    "Which payment method would you like: Cash on Delivery, UPI, or Card?"
                )

        yield _sse("token", {"text": reply})
        yield _finish_assistant(reply)

    # 2b. Direct "place my order" / "checkout" / "order it with COD" fast-path:
    # NEVER auto-places in the same turn. Always creates a preview and asks for confirmation.
    # Let item-specific voice requests (e.g. "order the first one", "order masala dosa") go to the LLM so it adds + previews.
    msg_low = message.lower()
    mentions_seen_dish = any(
        d.get("name") and str(d["name"]).lower() in msg_low for d in seen_dishes.values()
    )
    refs_specific_item = bool(_ORDER_ITEM_REF_RE.search(message)) or mentions_seen_dish
    if (
        not confirm_button
        and is_place_order_intent(message)
        and not _HAS_DISCOVERY_OR_ADD_RE.search(message)
        and not refs_specific_item
    ):
        async for ev in _preview_only_and_ask_confirm(use_existing_pending=False):
            yield ev
        return

    # 3. Any other message drops the pending preview ("Yes, but make it two" is a change!)
    if conv.pending_confirmation_id:
        _clear_pending()
        yield _sse("preview", {})

    # Fetch current MCP tools and cart state concurrently to reduce latency
    mcp_tools, cart_res = await asyncio.gather(
        mcp_client.list_tools(),
        mcp_client.call_tool("view_cart", {}),
    )
    openai_tools = _mcp_tools_to_openai_schema(mcp_tools)
    cart_data = cart_res["data"] if cart_res["ok"] else None
    if cart_data:
        yield _sse("cart", cart_data)

    # Build message history for LLM (short-term rolling summary + last 10 messages + long-term memory)
    mem_context = format_memory_context(user_mem, short_summary)
    sys_prompt = build_system_prompt(
        city=profile_city,
        effective_diet=session_diet,
        effective_allergens=session_allergens,
        budget=conv.max_price if conv.max_price is not None else profile_budget,
        cart_summary=cart_data,
        memory_context=mem_context,
        reply_lang=turn_lang,
    )
    llm_messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
    recent_msgs = conv.messages[-10:]
    for m in recent_msgs:
        llm_messages.append({"role": m.role, "content": m.content})

    last_search_dish_ids: list[str] = []
    present_options_called = False

    llm = llm_client or make_default_llm()
    preview_shown_this_turn = False
    added_to_cart_this_turn = False
    final_text = ""
    streamed_any_text = False

    # 4. Hand-written tool-calling loop (max 8 tool calls)
    for _step in range(MAX_TOOL_CALLS + 1):
        t_llm = time.monotonic()
        step_chunks: list[str] = []
        resp: LLMResponse | None = None
        last_exc: Exception | None = None
        for attempt in range(3):
            step_chunks = []
            resp = None
            try:
                stream_fn = getattr(llm, "stream_complete", None)
                if callable(stream_fn):
                    async for item in stream_fn(llm_messages, openai_tools):
                        if isinstance(item, str):
                            step_chunks.append(item)
                        else:
                            resp = item
                    if resp is None:
                        resp = LLMResponse(content="".join(step_chunks))
                else:
                    resp = await llm.complete(llm_messages, openai_tools)
                last_exc = None
                break
            except Exception as exc:
                last_exc = exc
                msg_low = str(exc).lower()
                is_retryable = any(
                    tok in msg_low for tok in ("timeout", "timed out", "429", "rate limit", "502", "503", "504", "connection")
                )
                # Only retry if no user-visible tokens were emitted and it's a transient error
                if attempt < 2 and is_retryable:
                    await asyncio.sleep(0.5 * (2 ** attempt))
                    continue
                break
        if last_exc is not None or resp is None:
            err_msg = f"LLM request failed: {last_exc}"
            yield _sse("error", {"code": "LLM_ERROR", "message": err_msg})
            yield _finish_assistant(
                "Sorry, the AI service is temporarily busy or timed out. Please try again in a moment."
            )
            return
        llm_total_ms += int((time.monotonic() - t_llm) * 1000)
        total_input_tokens += resp.input_tokens
        total_output_tokens += resp.output_tokens

        if not resp.tool_calls:
            final_text = resp.content or "".join(step_chunks)
            # Only emit streamed chunks for the FINAL non-tool step (never concatenate intermediate steps)
            if step_chunks:
                streamed_any_text = True
                for piece in step_chunks:
                    yield _sse("token", {"text": piece})
            break

        # Append assistant message with tool calls (preserve extra_content such as Gemini thought_signature)
        tc_payloads: list[dict[str, Any]] = []
        for tc in resp.tool_calls:
            entry: dict[str, Any] = {
                "id": tc.id,
                "type": "function",
                "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
            }
            if tc.extra_content:
                entry["extra_content"] = tc.extra_content
            tc_payloads.append(entry)

        llm_messages.append(
            {
                "role": "assistant",
                "content": resp.content or None,
                "tool_calls": tc_payloads,
            }
        )

        for tc in resp.tool_calls:
            if tool_call_count >= MAX_TOOL_CALLS:
                final_text = resp.content or "I reached the maximum number of tool calls for this turn. Please let me know how you'd like to proceed."
                break

            # HARD GUARD: LLM is NEVER allowed to call place_order
            if tc.name in FORBIDDEN_LLM_TOOLS:
                blocked_payload = {
                    "code": "FORBIDDEN_TOOL",
                    "message": "place_order cannot be called by the assistant. Call preview_order instead and wait for user confirmation.",
                }
                tool_trace.append({"name": tc.name, "arguments": tc.arguments, "ok": False, "result": blocked_payload})
                yield _sse("tool_start", {"name": tc.name, "arguments": tc.arguments})
                yield _sse("tool_result", {"name": tc.name, "ok": False, "result": blocked_payload})
                llm_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps(blocked_payload),
                    }
                )
                continue

            # Genie-only tool: present_options (NO MCP call, NO further LLM call, trusted IDs only)
            if tc.name == "present_options":
                intro = str(tc.arguments.get("intro") or "Here are some options for you:").strip()
                raw_ids = tc.arguments.get("dish_ids") or []
                if isinstance(raw_ids, str):
                    raw_ids = [raw_ids]
                valid_cards: list[dict[str, Any]] = []
                used_ids: set[str] = set()
                for rid in raw_ids:
                    sid = str(rid)
                    if sid in seen_dishes and sid not in used_ids:
                        valid_cards.append(seen_dishes[sid])
                        used_ids.add(sid)
                    if len(valid_cards) >= 6:
                        break
                emitted_cards = valid_cards
                present_options_called = True
                if valid_cards:
                    yield _sse("cards", {"type": "cards", "items": valid_cards})
                final_text = intro
                break

            safe_args = _inject_constraints(
                tc.name,
                tc.arguments,
                session_allergens=session_allergens,
                session_diet=session_diet,
            )
            tool_call_count += 1
            t_tool = time.monotonic()
            yield _sse("tool_start", {"name": tc.name, "arguments": safe_args})
            res = await mcp_client.call_tool(tc.name, safe_args)
            dur_ms = int((time.monotonic() - t_tool) * 1000)
            tool_total_ms += dur_ms
            payload = res.get("data") if res["ok"] else res.get("error")
            tool_trace.append({"name": tc.name, "arguments": safe_args, "ok": res["ok"], "duration_ms": dur_ms, "result": payload})
            yield _sse("tool_result", {"name": tc.name, "ok": res["ok"], "duration_ms": dur_ms, "result": payload})

            if res["ok"] and tc.name in ("search_restaurants", "get_menu"):
                found_ids = _index_dishes_from_tool_result(tc.name, payload, seen_dishes)
                if found_ids:
                    last_search_dish_ids = found_ids

            if res["ok"] and tc.name in ("add_to_cart", "view_cart"):
                yield _sse("cart", res["data"])
                if tc.name == "add_to_cart":
                    added_to_cart_this_turn = True

            if res["ok"] and tc.name == "preview_order":
                preview_data = res["data"]
                conv.pending_confirmation_id = preview_data["confirmation_id"]
                conv.pending_total = int(preview_data["total"])
                conv.pending_needs_high_value_ack = bool(preview_data.get("needs_high_value_ack", False))
                conv.pending_high_value_confirmed_once = False
                conv.payment_method = None
                conv.payment_summary = None
                conv.payment_stage = "awaiting_method"
                db.commit()
                preview_shown_this_turn = True
                yield _sse("preview", preview_data)

            if res["ok"] and tc.name == "place_order":
                order_data = res["data"]
                pay_label = conv.payment_summary
                pay_method = conv.payment_method
                _clear_pending()
                yield _sse("preview", {})
                track_res, cart_res = await asyncio.gather(
                    mcp_client.call_tool("track_order", {"order_id": order_data["order_id"]}),
                    mcp_client.call_tool("view_cart", {}),
                )
                full_order = track_res["data"] if track_res["ok"] else order_data
                record_placed_order(
                    db,
                    user_id,
                    full_order,
                    payment_method=pay_method,
                    payment_summary=pay_label,
                )
                yield _sse("order_status", full_order)
                if cart_res["ok"]:
                    yield _sse("cart", cart_res["data"])

            llm_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(payload, ensure_ascii=False),
                }
            )
        else:
            continue
        break

    # Fallback: if model replied in plain text after a search without calling present_options,
    # emit cards for the top results of the last search (never parsing reply text).
    if not present_options_called and last_search_dish_ids and not emitted_cards and not preview_shown_this_turn:
        fallback_cards = [seen_dishes[did] for did in last_search_dish_ids[:6] if did in seen_dishes]
        if fallback_cards:
            emitted_cards = fallback_cards
            yield _sse("cards", {"type": "cards", "items": fallback_cards})

    # If the user asked to add + place in one instruction (e.g. "add masala dosa and place my order with COD"),
    # NEVER auto-place in the same turn. Preview only and ask for explicit confirmation.
    if is_place_order_intent(message) and added_to_cart_this_turn:
        async for ev in _preview_only_and_ask_confirm(use_existing_pending=bool(conv.pending_confirmation_id)):
            yield ev
        return

    if not final_text:
        if preview_shown_this_turn:
            final_text = f"I've prepared your order preview for ₹{conv.pending_total}. Please confirm to place the order."
        else:
            final_text = "I'm ready to help you order. What would you like to eat?"

    if not streamed_any_text:
        yield _sse("token", {"text": final_text})
    yield _finish_assistant(final_text)
