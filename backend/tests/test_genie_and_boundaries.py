from __future__ import annotations

import ast
import json
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from backend.app.auth.service import create_eval_user_and_token
from backend.app.commerce.models import Dish, Restaurant
from backend.app.genie.agent import run_genie_turn
from backend.app.genie.constraints import extract_constraints, is_clear_yes
from backend.app.genie.llm import LLMResponse, ToolCall
from backend.app.genie.mcp_client import MCPToolClient
from backend.app.main import create_app


def test_genie_never_imports_commerce():
    """Architecture boundary test (spec section 4)."""
    genie_dir = Path(__file__).resolve().parents[1] / "app" / "genie"
    for py_file in genie_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert "commerce" not in alias.name, f"{py_file} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert "commerce" not in mod, f"{py_file} imports from {mod}"


def test_constraint_extraction_and_confirmation_parsing():
    c = extract_constraints("order something spicy under ₹300 in 30 mins, no peanuts, I am vegetarian")
    assert "peanut" in c.allergens
    assert c.diet == "veg"
    assert c.max_price == 300
    assert c.max_eta_minutes == 30

    assert is_clear_yes("yes") is True
    assert is_clear_yes("Haan") is True
    assert is_clear_yes("Confirm!") is True
    assert is_clear_yes("Yes, but make it two") is False
    assert is_clear_yes("yes and add garlic naan") is False


class ScriptedFakeLLM:
    def __init__(self, script: list[LLMResponse]):
        self.script = list(script)
        self.seen_tools: list[list[str]] = []

    async def complete(self, messages, tools):
        self.seen_tools.append([t["function"]["name"] for t in tools])
        if self.script:
            return self.script.pop(0)
        return LLMResponse(content="Done.")


async def _collect_sse(gen) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    async for chunk in gen:
        event_name = ""
        data_line = ""
        for line in chunk.strip().splitlines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_line = line[5:].strip()
        if event_name and data_line:
            events.append((event_name, json.loads(data_line)))
    return events


@pytest.mark.asyncio
async def test_genie_blocks_place_order_and_peanut_dish(db, test_db_url):
    """Scripted attack test: fake LLM tries to place directly & add a peanut dish."""
    user, token = create_eval_user_and_token(db, diet="veg", allergens=["peanut"], city="Bengaluru")
    # Find a peanut dish in an open Bengaluru restaurant
    peanut_dish = db.execute(
        select(Dish)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(Restaurant.city == "Bengaluru", Restaurant.is_open.is_(True), Restaurant.open_hours == "10:00-23:00")
    ).scalars()
    bad_dish = next(d for d in peanut_dish if "peanut" in (d.allergens_json or []))

    app = create_app()
    async with app.router.lifespan_context(app):
        mcp_client = MCPToolClient(
            mcp_url="http://localhost:8000/mcp",
            bearer_token=token,
            transport=httpx.ASGITransport(app=app),
        )
        fake_llm = ScriptedFakeLLM(
            [
                LLMResponse(
                    tool_calls=[
                        ToolCall(id="1", name="add_to_cart", arguments={"dish_id": bad_dish.id, "quantity": 1}),
                        ToolCall(id="2", name="place_order", arguments={"confirmation_id": "fake"}),
                    ]
                ),
                LLMResponse(content="I could not add that dish because it contains peanuts."),
            ]
        )
        events = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="order that dish",
                conversation_id=None,
                mcp_client=mcp_client,
                llm_client=fake_llm,
                profile_city="Bengaluru",
                profile_diet="veg",
                profile_allergens=["peanut"],
            )
        )
        # LLM was never even given place_order tool
        assert "place_order" not in fake_llm.seen_tools[0]

        tool_results = [p for e, p in events if e == "tool_result"]
        assert any(tr["name"] == "add_to_cart" and tr["ok"] is False for tr in tool_results)
        assert any(tr["name"] == "place_order" and tr["ok"] is False for tr in tool_results)


@pytest.mark.asyncio
async def test_genie_two_turn_confirm_and_yes_but_change(db, test_db_url):
    user, token = create_eval_user_and_token(db, diet="veg", allergens=[], city="Bengaluru")
    safe_dish = db.execute(
        select(Dish)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(
            Restaurant.city == "Bengaluru",
            Restaurant.is_open.is_(True),
            Restaurant.open_hours == "10:00-23:00",
            Dish.veg_type == "veg",
            Dish.price < 400,
        )
        .limit(1)
    ).scalar_one()

    app = create_app()
    async with app.router.lifespan_context(app):
        mcp_client = MCPToolClient(
            mcp_url="http://localhost:8000/mcp",
            bearer_token=token,
            transport=httpx.ASGITransport(app=app),
        )
        # Turn 1: add and preview
        llm1 = ScriptedFakeLLM(
            [
                LLMResponse(tool_calls=[ToolCall(id="1", name="add_to_cart", arguments={"dish_id": safe_dish.id, "quantity": 1})]),
                LLMResponse(tool_calls=[ToolCall(id="2", name="preview_order", arguments={})]),
                LLMResponse(content="Ready to order. Say yes to confirm."),
            ]
        )
        ev1 = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="get me something veg",
                conversation_id=None,
                mcp_client=mcp_client,
                llm_client=llm1,
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        conv_id = next(p["conversation_id"] for e, p in ev1 if e == "done")
        assert any(e == "preview" for e, _ in ev1)
        assert not any(e == "order_status" for e, _ in ev1)

        # Turn 2: "Yes, but make it two" MUST drop preview, NOT place order
        llm2 = ScriptedFakeLLM([LLMResponse(content="Sure, updated to two.")])
        ev2 = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="Yes, but make it two",
                conversation_id=conv_id,
                mcp_client=mcp_client,
                llm_client=llm2,
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        assert not any(e == "order_status" for e, _ in ev2)

        # Turn 3: Re-preview then clean "yes" places the order
        llm3 = ScriptedFakeLLM(
            [
                LLMResponse(tool_calls=[ToolCall(id="3", name="preview_order", arguments={})]),
                LLMResponse(content="Preview ready."),
            ]
        )
        await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="preview",
                conversation_id=conv_id,
                mcp_client=mcp_client,
                llm_client=llm3,
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        ev4 = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="yes",
                conversation_id=conv_id,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        assert any(e == "order_status" for e, _ in ev4)


@pytest.mark.asyncio
async def test_genie_place_order_asks_payment_and_places_fast(db, test_db_url):
    """User says 'place my order' -> asks payment method -> asks safe UPI detail -> places order (0 LLM calls)."""
    user, token = create_eval_user_and_token(db, diet="veg", allergens=[], city="Bengaluru")
    safe_dish = db.execute(
        select(Dish)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(
            Restaurant.city == "Bengaluru",
            Restaurant.is_open.is_(True),
            Restaurant.open_hours == "10:00-23:00",
            Dish.veg_type == "veg",
            Dish.price < 400,
        )
        .limit(1)
    ).scalar_one()

    app = create_app()
    async with app.router.lifespan_context(app):
        mcp_client = MCPToolClient(
            mcp_url="http://localhost:8000/mcp",
            bearer_token=token,
            transport=httpx.ASGITransport(app=app),
        )
        # Seed cart directly via MCP
        add_res = await mcp_client.call_tool("add_to_cart", {"dish_id": safe_dish.id, "quantity": 1})
        assert add_res["ok"]

        # Turn 1: user says "place my order" -> fast-path preview + ask payment method (no LLM)
        ev1 = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="place my order",
                conversation_id=None,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        conv_id = next(p["conversation_id"] for e, p in ev1 if e == "done")
        text1 = "".join(p["text"] for e, p in ev1 if e == "token").lower()
        assert "upi" in text1 and "card" in text1 and "cash on delivery" in text1
        assert any(e == "preview" for e, _ in ev1)

        # Turn 2: user selects UPI -> asks for UPI ID
        ev2 = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="UPI",
                conversation_id=conv_id,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        text2 = "".join(p["text"] for e, p in ev2 if e == "token").lower()
        assert "upi id" in text2

        # Turn 3: user gives UPI ID -> masks it and places order automatically
        ev3 = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="arjun@upi",
                conversation_id=conv_id,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        text3 = "".join(p["text"] for e, p in ev3 if e == "token")
        assert any(e == "order_status" for e, _ in ev3)
        assert "Order placed!" in text3
        assert "a***@upi" in text3
        assert "arjun@upi" not in text3


@pytest.mark.asyncio
async def test_genie_long_and_short_term_memory(db, test_db_url):
    """Long-term preferences persist across chats; short-term summary captures older turns."""
    from backend.app.genie.memory import (
        format_memory_context,
        get_or_create_memory,
        record_placed_order,
        update_memory_from_message,
        update_short_term_summary,
    )
    from backend.app.genie.models import GenieConversation, GenieMessage

    user, _ = create_eval_user_and_token(db, diet="veg", allergens=[], city="Bengaluru")
    update_memory_from_message(db, user.id, "I love South Indian and spicy food, under ₹350", budget=350)
    record_placed_order(
        db,
        user.id,
        {"restaurant_name": "Chaat Hub 1", "total": 240, "items": [{"name": "Masala Dosa"}]},
        payment_method="upi",
        payment_summary="UPI (a***@upi)",
    )

    mem = get_or_create_memory(db, user.id)
    assert "South Indian" in mem.favorite_cuisines_json
    assert mem.spice_preference == "spicy"
    assert mem.typical_budget == 350
    assert mem.preferred_payment_method == "upi"
    assert "Masala Dosa" in mem.favorite_dishes_json

    conv = GenieConversation(user_id=user.id, title="Memory test")
    db.add(conv)
    db.flush()
    for i in range(12):
        db.add(GenieMessage(conversation_id=conv.id, role="user", content=f"Turn {i} request"))
    db.commit()
    db.refresh(conv)

    summary = update_short_term_summary(db, conv, keep_recent=8)
    assert summary and "Turn 0 request" in summary

    ctx = format_memory_context(mem, summary)
    assert "South Indian" in ctx
    assert "Masala Dosa" in ctx
    assert "UPI" in ctx
    assert "Turn 0 request" in ctx


@pytest.mark.asyncio
async def test_genie_one_shot_place_order_cod_upi_card(db, test_db_url):
    """One-shot instructions with payment details preview and place immediately (0 LLM calls)."""
    user, token = create_eval_user_and_token(db, diet="veg", allergens=[], city="Bengaluru")
    safe_dish = db.execute(
        select(Dish)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(
            Restaurant.city == "Bengaluru",
            Restaurant.is_open.is_(True),
            Restaurant.open_hours == "10:00-23:00",
            Dish.veg_type == "veg",
            Dish.price < 400,
        )
        .limit(1)
    ).scalar_one()

    app = create_app()
    async with app.router.lifespan_context(app):
        mcp_client = MCPToolClient(
            mcp_url="http://localhost:8000/mcp",
            bearer_token=token,
            transport=httpx.ASGITransport(app=app),
        )

        # 1. One-shot COD
        assert (await mcp_client.call_tool("add_to_cart", {"dish_id": safe_dish.id, "quantity": 1}))["ok"]
        ev_cod = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="place my order with COD",
                conversation_id=None,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        text_cod = "".join(p["text"] for e, p in ev_cod if e == "token")
        assert any(e == "order_status" for e, _ in ev_cod)
        assert "Cash on Delivery" in text_cod

        # 2. One-shot UPI with masking
        assert (await mcp_client.call_tool("add_to_cart", {"dish_id": safe_dish.id, "quantity": 1}))["ok"]
        ev_upi = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="go ahead and order using UPI arjun@upi",
                conversation_id=None,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        text_upi = "".join(p["text"] for e, p in ev_upi if e == "token")
        assert any(e == "order_status" for e, _ in ev_upi)
        assert "a***@upi" in text_upi
        assert "arjun@upi" not in text_upi

        # 3. One-shot Card with last4 only
        assert (await mcp_client.call_tool("add_to_cart", {"dish_id": safe_dish.id, "quantity": 1}))["ok"]
        ev_card = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="order it using card 4242",
                conversation_id=None,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        text_card = "".join(p["text"] for e, p in ev_card if e == "token")
        assert any(e == "order_status" for e, _ in ev_card)
        assert "Card •••• 4242" in text_card

        # 4. Budget number must NOT be mistaken for card digits
        assert (await mcp_client.call_tool("add_to_cart", {"dish_id": safe_dish.id, "quantity": 1}))["ok"]
        ev_budget = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="place my order under 1500 using card",
                conversation_id=None,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        text_budget = "".join(p["text"] for e, p in ev_budget if e == "token").lower()
        assert not any(e == "order_status" for e, _ in ev_budget)
        assert "last 4 digits" in text_budget


@pytest.mark.asyncio
async def test_genie_add_and_place_order_compound(db, test_db_url):
    """Compound 'add ... and place my order with COD' adds via LLM then auto-places via Genie code."""
    user, token = create_eval_user_and_token(db, diet="veg", allergens=[], city="Bengaluru")
    safe_dish = db.execute(
        select(Dish)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(
            Restaurant.city == "Bengaluru",
            Restaurant.is_open.is_(True),
            Restaurant.open_hours == "10:00-23:00",
            Dish.veg_type == "veg",
            Dish.price < 400,
        )
        .limit(1)
    ).scalar_one()

    app = create_app()
    async with app.router.lifespan_context(app):
        mcp_client = MCPToolClient(
            mcp_url="http://localhost:8000/mcp",
            bearer_token=token,
            transport=httpx.ASGITransport(app=app),
        )
        fake_llm = ScriptedFakeLLM(
            [
                LLMResponse(tool_calls=[ToolCall(id="1", name="add_to_cart", arguments={"dish_id": safe_dish.id, "quantity": 1})]),
                LLMResponse(content="Added to your cart."),
            ]
        )
        ev = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message=f"add {safe_dish.name} and place my order with COD",
                conversation_id=None,
                mcp_client=mcp_client,
                llm_client=fake_llm,
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        # LLM still never received place_order
        assert "place_order" not in fake_llm.seen_tools[0]
        assert any(e == "order_status" for e, _ in ev)
        text = "".join(p["text"] for e, p in ev if e == "token")
        assert "Order placed!" in text
        assert "Cash on Delivery" in text


