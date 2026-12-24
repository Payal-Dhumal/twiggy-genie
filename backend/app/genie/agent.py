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
    extract_card_last4,
    extract_card_last4_strict,
    extract_constraints,
    is_clear_no,
    is_clear_yes,
    is_place_order_intent,
    mask_upi_id,
    merge_allergens,
    strictest_diet,
)
from backend.app.genie.llm import LLMClient, OpenAICompatibleLLM, estimate_cost_usd
from backend.app.genie.mcp_client import MCPToolClient
from backend.app.genie.memory import (
    format_memory_context,
    record_placed_order,
    update_memory_from_message,
    update_short_term_summary,
)
from backend.app.genie.models import GenieConversation, GenieMessage
from backend.app.genie.prompts import build_system_prompt

MAX_TOOL_CALLS = 8
_HAS_DISCOVERY_OR_ADD_RE = re.compile(
    r"\b(add|put|include|get me|i want|find|search|show|suggest|recommend|make it|change|remove|delete|replace)\b",
    re.I,
)


def _resolve_payment_instruction(text: str) -> tuple[str | None, str | None, str | None, str | None]:
    """Parse payment method and safe masked detail from a user instruction.

    Returns (method, next_stage, ready_summary, follow_up_prompt).
    """
    method = detect_payment_method(text)
    if method == "cod":
        return "cod", None, "Cash on Delivery", None
    if method == "upi":
        masked = mask_upi_id(text)
        if masked:
            return "upi", None, f"UPI ({masked})", None
        return (
            "upi",
            "awaiting_upi",
            None,
            "Got it — UPI selected. Please share your UPI ID (demo format like name@upi) so I can place your order.",
        )
    if method == "card":
        last4 = extract_card_last4_strict(text)
        if last4:
            return "card", None, f"Card •••• {last4}", None
        return (
            "card",
            "awaiting_card",
            None,
            "Got it — Card selected. Demo mode: please share your cardholder name and the last 4 digits only (never enter a real card number, CVV, or PIN).",
        )
    return None, "awaiting_method", None, None
FORBIDDEN_LLM_TOOLS = {"place_order"}


def _sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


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

    def _finish_assistant(reply_text: str) -> str:
        latency_ms = int((time.monotonic() - t_start) * 1000)
        cost_usd = estimate_cost_usd(total_input_tokens, total_output_tokens)
        meta = {
            "conversation_id": conv.id,
            "tool_calls": tool_call_count,
            "input_tokens": total_input_tokens,
            "output_tokens": total_output_tokens,
            "cost_usd": cost_usd,
            "latency_ms": latency_ms,
        }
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

    # 2a. Conversational payment details step (fast-path: 0 LLM calls)
    if conv.pending_confirmation_id and conv.payment_stage == "awaiting_upi":
        masked = mask_upi_id(message)
        if not masked:
            reply = "Please enter a valid demo UPI ID (for example: name@upi), or say cancel."
            yield _sse("token", {"text": reply})
            yield _finish_assistant(reply)
            return
        conv.payment_summary = f"UPI ({masked})"
        db.commit()
        async for ev in _place_pending_order(conv.payment_summary):
            yield ev
        return

    if conv.pending_confirmation_id and conv.payment_stage == "awaiting_card":
        last4 = extract_card_last4(message)
        if not last4:
            reply = "Demo mode — please share your name and the last 4 digits of your card (never enter a real card number, CVV, or PIN)."
            yield _sse("token", {"text": reply})
            yield _finish_assistant(reply)
            return
        conv.payment_summary = f"Card •••• {last4}"
        db.commit()
        async for ev in _place_pending_order(conv.payment_summary):
            yield ev
        return

    if conv.pending_confirmation_id and conv.payment_stage == "awaiting_method":
        method = detect_payment_method(message)
        if method == "cod":
            conv.payment_method = "cod"
            conv.payment_summary = "Cash on Delivery"
            db.commit()
            async for ev in _place_pending_order("Cash on Delivery"):
                yield ev
            return
        if method == "upi":
            conv.payment_method = "upi"
            conv.payment_stage = "awaiting_upi"
            db.commit()
            reply = "Got it — UPI selected. Please share your UPI ID (demo format like name@upi) so I can place your order."
            yield _sse("token", {"text": reply})
            yield _finish_assistant(reply)
            return
        if method == "card":
            conv.payment_method = "card"
            conv.payment_stage = "awaiting_card"
            db.commit()
            reply = "Got it — Card selected. Demo mode: please share your cardholder name and the last 4 digits only (never enter a real card number, CVV, or PIN)."
            yield _sse("token", {"text": reply})
            yield _finish_assistant(reply)
            return

    async def _preview_and_auto_place_or_ask(
        *,
        use_existing_pending: bool = False,
        prefix_text: str | None = None,
    ) -> AsyncIterator[str]:
        nonlocal tool_call_count
        method, next_stage, ready_summary, follow_up = _resolve_payment_instruction(message)

        if not (use_existing_pending and conv.pending_confirmation_id):
            tool_call_count += 1
            yield _sse("tool_start", {"name": "preview_order", "arguments": {}})
            prev_res = await mcp_client.call_tool("preview_order", {})
            payload = prev_res.get("data") if prev_res["ok"] else prev_res.get("error")
            yield _sse("tool_result", {"name": "preview_order", "ok": prev_res["ok"], "result": payload})
            tool_trace.append({"name": "preview_order", "arguments": {}, "ok": prev_res["ok"], "result": payload})
            if not prev_res["ok"]:
                err = prev_res.get("error") or {}
                reply = err.get("message") or "Your cart is empty. Tell me what you'd like to eat first!"
                yield _sse("token", {"text": reply})
                yield _finish_assistant(reply)
                return
            prev_data = prev_res["data"]
            conv.pending_confirmation_id = prev_data["confirmation_id"]
            conv.pending_total = int(prev_data["total"])
            conv.pending_needs_high_value_ack = bool(prev_data.get("needs_high_value_ack", False))
            conv.pending_high_value_confirmed_once = False
            db.commit()
            yield _sse("preview", prev_data)
            summary_intro = (
                f"Ready to place your order from {prev_data['restaurant_name']} for ₹{prev_data['total']} "
                f"(ETA {prev_data['eta_minutes']} min). "
            )
        else:
            summary_intro = f"Your order for ₹{conv.pending_total} is ready to place. "

        if ready_summary:
            conv.payment_method = method
            conv.payment_summary = ready_summary
            conv.payment_stage = None
            db.commit()
            async for ev in _place_pending_order(ready_summary):
                yield ev
            return

        conv.payment_method = method
        conv.payment_stage = next_stage
        db.commit()
        lead = f"{prefix_text} " if prefix_text else ""
        if follow_up:
            reply = f"{lead}{summary_intro}{follow_up}"
        else:
            reply = (
                f"{lead}{summary_intro}"
                "Which payment method would you like: **UPI**, **Card**, or **Cash on Delivery**?"
            )
        yield _sse("token", {"text": reply})
        yield _finish_assistant(reply)

    # 2b. Direct "place my order" / "checkout" / "order it with COD" fast-path (0 LLM calls)
    if not confirm_button and is_place_order_intent(message) and not _HAS_DISCOVERY_OR_ADD_RE.search(message):
        async for ev in _preview_and_auto_place_or_ask(use_existing_pending=True):
            yield ev
        return

    # 2c. If a preview is pending and the WHOLE message is a clear yes (or Confirm button clicked)
    if conv.pending_confirmation_id and (confirm_button or is_clear_yes(message)):
        async for ev in _place_pending_order():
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
    )
    llm_messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
    recent_msgs = conv.messages[-10:]
    for m in recent_msgs:
        llm_messages.append({"role": m.role, "content": m.content})

    llm = llm_client or OpenAICompatibleLLM()
    preview_shown_this_turn = False
    added_to_cart_this_turn = False
    final_text = ""

    # 4. Hand-written tool-calling loop (max 8 tool calls)
    for _step in range(MAX_TOOL_CALLS + 1):
        try:
            resp = await llm.complete(llm_messages, openai_tools)
        except Exception as exc:
            err_msg = f"LLM request failed: {exc}"
            yield _sse("error", {"code": "LLM_ERROR", "message": err_msg})
            yield _finish_assistant("Sorry, I ran into an issue reaching the AI model. Please try again.")
            return
        total_input_tokens += resp.input_tokens
        total_output_tokens += resp.output_tokens

        if not resp.tool_calls:
            final_text = resp.content or ""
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

            safe_args = _inject_constraints(
                tc.name,
                tc.arguments,
                session_allergens=session_allergens,
                session_diet=session_diet,
            )
            tool_call_count += 1
            yield _sse("tool_start", {"name": tc.name, "arguments": safe_args})
            res = await mcp_client.call_tool(tc.name, safe_args)
            payload = res.get("data") if res["ok"] else res.get("error")
            tool_trace.append({"name": tc.name, "arguments": safe_args, "ok": res["ok"], "result": payload})
            yield _sse("tool_result", {"name": tc.name, "ok": res["ok"], "result": payload})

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
                db.commit()
                preview_shown_this_turn = True
                yield _sse("preview", preview_data)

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

    # If the user asked to add + place in one instruction (e.g. "add masala dosa and place my order with COD"),
    # let Genie's code preview & auto-place once add_to_cart succeeded (LLM never gets place_order).
    if is_place_order_intent(message) and added_to_cart_this_turn:
        async for ev in _preview_and_auto_place_or_ask(use_existing_pending=bool(conv.pending_confirmation_id)):
            yield ev
        return

    if not final_text:
        if preview_shown_this_turn:
            final_text = f"I've prepared your order preview for ₹{conv.pending_total}. Please confirm to place the order."
        else:
            final_text = "I'm ready to help you order. What would you like to eat?"

    yield _sse("token", {"text": final_text})
    yield _finish_assistant(final_text)
