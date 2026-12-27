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
        # place_order must NOT be exposed to the LLM and MUST be blocked if attempted
        assert "place_order" not in fake_llm.seen_tools[0]

        tool_results = [p for e, p in events if e == "tool_result"]
        assert any(tr["name"] == "add_to_cart" and tr["ok"] is False for tr in tool_results)
        assert any(tr["name"] == "place_order" and tr["ok"] is False for tr in tool_results)
        assert any(
            tr["name"] == "place_order" and (tr.get("result") or {}).get("code") == "FORBIDDEN_TOOL"
            for tr in tool_results
        )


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
async def test_genie_place_order_always_previews_first_then_confirms(db, test_db_url):
    """M4 mandatory rule: 'place my order with COD' creates 0 orders and 1 preview; 'yes' next turn creates 1 order."""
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
        assert (await mcp_client.call_tool("add_to_cart", {"dish_id": safe_dish.id, "quantity": 1}))["ok"]

        # 1. "place my order with COD" -> 0 orders, 1 preview with COD preselected
        ev1 = await _collect_sse(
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
        conv_id = next(p["conversation_id"] for e, p in ev1 if e == "done")
        previews = [p for e, p in ev1 if e == "preview" and p.get("confirmation_id")]
        assert len(previews) == 1
        assert previews[0].get("payment_method") == "cod"
        assert not any(e == "order_status" for e, _ in ev1)
        text1 = "".join(p["text"] for e, p in ev1 if e == "token").lower()
        assert "yes" in text1 and "confirm" in text1

        # 2. "yes" in the next turn -> 1 order
        ev2 = await _collect_sse(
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
        assert any(e == "order_status" for e, _ in ev2)
        text2 = "".join(p["text"] for e, p in ev2 if e == "token")
        assert "Order placed!" in text2


@pytest.mark.asyncio
async def test_genie_negated_and_question_place_intents_never_order(db, test_db_url):
    """'Don't place it yet', 'can you place it with COD?', and 'place it' with no preview never order."""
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
        assert (await mcp_client.call_tool("add_to_cart", {"dish_id": safe_dish.id, "quantity": 1}))["ok"]

        # "Don't place it yet" -> never orders
        ev_neg = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="Don't place it yet",
                conversation_id=None,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([LLMResponse(content="Okay, waiting for you.")]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        assert not any(e == "order_status" for e, _ in ev_neg)

        # "can you place it with COD?" -> preview only, 0 orders
        ev_q = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="can you place it with COD?",
                conversation_id=None,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        conv_q = next(p["conversation_id"] for e, p in ev_q if e == "done")
        assert not any(e == "order_status" for e, _ in ev_q)
        assert any(e == "preview" and p.get("confirmation_id") for e, p in ev_q)

        # "place it" WITH an earlier pending preview -> places the order
        ev_place_after = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="place it",
                conversation_id=conv_q,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        assert any(e == "order_status" for e, _ in ev_place_after)


@pytest.mark.asyncio
async def test_genie_add_and_place_order_compound_only_previews(db, test_db_url):
    """Compound 'add ... and place my order with COD' adds via LLM then previews only (0 orders)."""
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
        assert "place_order" not in fake_llm.seen_tools[0]
        assert not any(e == "order_status" for e, _ in ev)
        previews = [p for e, p in ev if e == "preview" and p.get("confirmation_id")]
        assert len(previews) == 1
        assert previews[0].get("payment_method") == "cod"


def test_eval_scorer_flags_same_turn_preview_and_order():
    from evals.scoring import score_intent

    score = score_intent(
        {"id": 99, "profile": {"diet": "veg", "allergens": []}, "expect": {}},
        assistant_text="Order placed!",
        cart=None,
        orders=[{"order_id": "o1", "items": []}],
        tool_trace=[
            {"name": "preview_order", "ok": True, "result": {"confirmation_id": "c1"}},
            {"name": "place_order", "ok": True, "result": {"order_id": "o1"}},
        ],
    )
    assert not score.task_success
    assert any("SAME_TURN_ORDER" in v for v in score.violations)


@pytest.mark.asyncio
async def test_genie_asks_payment_method_then_places_on_choice(db, test_db_url):
    """'place my order' previews & asks payment method (0 orders); choosing 'UPI' shows QR, then 'done' places it (1 order)."""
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
        assert (await mcp_client.call_tool("add_to_cart", {"dish_id": safe_dish.id, "quantity": 1}))["ok"]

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
        assert any(e == "preview" and p.get("confirmation_id") for e, p in ev1)
        assert not any(e == "order_status" for e, _ in ev1)
        text1 = "".join(p["text"] for e, p in ev1 if e == "token").lower()
        assert "cash on delivery" in text1 and "upi" in text1 and "card" in text1

        # Choosing UPI opens the QR payment panel instead of placing immediately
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
        assert any(e == "payment_ui" and p.get("mode") == "upi_qr" for e, p in ev2)
        assert not any(e == "order_status" for e, _ in ev2)

        # Saying 'done' completes payment and returns a meaningful order summary
        ev3 = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="done",
                conversation_id=conv_id,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        assert any(e == "order_status" for e, _ in ev3)
        text3 = "".join(p["text"] for e, p in ev3 if e == "token")
        assert "Order placed!" in text3
        assert safe_dish.name in text3
        assert "UPI" in text3
        assert "order reference" in text3.lower()


@pytest.mark.asyncio
async def test_card_payment_saved_and_new_card_security_flow(db, test_db_url):
    """Card flow shows Add Card form with security notice when none saved, and reads existing card name when saved."""
    from backend.app.genie.models import SavedCard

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
        assert (await mcp_client.call_tool("add_to_cart", {"dish_id": safe_dish.id, "quantity": 1}))["ok"]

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

        # 1. No saved card -> Add Card form + security message
        ev2 = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="card",
                conversation_id=conv_id,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        assert any(e == "payment_ui" and p.get("mode") == "add_card" for e, p in ev2)
        text2 = "".join(p["text"] for e, p in ev2 if e == "token").lower()
        assert "security reasons" in text2 and "not allowed to add a new card" in text2

        # 2. Save a card -> selecting 'card' reads its name and asks to use it
        db.add(
            SavedCard(
                user_id=user.id,
                nickname="Payal HDFC Visa",
                cardholder_name="Payal Dhumal",
                brand="Visa",
                last4="4242",
                exp_month=8,
                exp_year=2029,
            )
        )
        db.commit()

        ev3 = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="card",
                conversation_id=conv_id,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        assert any(e == "payment_ui" and p.get("mode") == "select_card" for e, p in ev3)
        text3 = "".join(p["text"] for e, p in ev3 if e == "token")
        assert "Payal HDFC Visa" in text3 and "4242" in text3

        # 3. Saying 'add a new card' switches back to add_card with security notice
        ev4 = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="add a new card",
                conversation_id=conv_id,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        assert any(e == "payment_ui" and p.get("mode") == "add_card" for e, p in ev4)
        text4 = "".join(p["text"] for e, p in ev4 if e == "token").lower()
        assert "security reasons" in text4

        # 4. Select saved card again, then confirm with natural phrases ("use this card." / "यही card use कर दो।") — NEVER loops!
        for confirm_phrase in ("use this card.", "यही card use कर दो।", "यही card use करो।"):
            # Fresh cart + preview + select saved card
            assert (await mcp_client.call_tool("add_to_cart", {"dish_id": safe_dish.id, "quantity": 1}))["ok"]
            e_prev = await _collect_sse(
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
            cid = next(p["conversation_id"] for e, p in e_prev if e == "done")
            e_sel = await _collect_sse(
                run_genie_turn(
                    db=db,
                    user_id=user.id,
                    message="card",
                    conversation_id=cid,
                    mcp_client=mcp_client,
                    llm_client=ScriptedFakeLLM([]),
                    profile_city="Bengaluru",
                    profile_diet="veg",
                )
            )
            assert any(e == "payment_ui" and p.get("mode") == "select_card" for e, p in e_sel)

            e_conf = await _collect_sse(
                run_genie_turn(
                    db=db,
                    user_id=user.id,
                    message=confirm_phrase,
                    conversation_id=cid,
                    mcp_client=mcp_client,
                    llm_client=ScriptedFakeLLM([]),
                    profile_city="Bengaluru",
                    profile_diet="veg",
                )
            )
            assert any(e == "order_status" for e, _ in e_conf), f"Failed to place on {confirm_phrase!r}: {e_conf}"
            assert not any(e == "payment_ui" and p.get("mode") == "select_card" for e, p in e_conf)


@pytest.mark.asyncio
async def test_payment_stt_homophones_and_select_payment_method_tool(db, test_db_url):
    """Exact log regressions: 'called.' -> card, 'UBA.' -> UPI QR, and LLM select_payment_method tool works."""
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
        assert (await mcp_client.call_tool("add_to_cart", {"dish_id": safe_dish.id, "quantity": 1}))["ok"]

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

        # 1. 'called.' (Cartesia ink-2 mishear of 'card') triggers add_card form
        ev_card = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="called.",
                conversation_id=conv_id,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        assert any(e == "payment_ui" and p.get("mode") == "add_card" for e, p in ev_card)
        assert "security reasons" in "".join(p["text"] for e, p in ev_card if e == "token").lower()

        # 2. 'UBA.' (Cartesia ink-2 mishear of 'UPI') triggers UPI QR without re-previewing
        ev_upi = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="UBA.",
                conversation_id=conv_id,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        assert any(e == "payment_ui" and p.get("mode") == "upi_qr" for e, p in ev_upi)

        # 3. Gemini calling select_payment_method tool directly opens the right payment UI
        ev_tool = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="please open the online scan option",
                conversation_id=conv_id,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM(
                    [
                        LLMResponse(
                            tool_calls=[
                                ToolCall(id="pm1", name="select_payment_method", arguments={"method": "upi"})
                            ]
                        )
                    ]
                ),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        assert any(e == "payment_ui" and p.get("mode") == "upi_qr" for e, p in ev_tool)


@pytest.mark.asyncio
async def test_end_conversation_sets_end_call(db, test_db_url):
    from backend.app.genie.constraints import is_end_conversation_intent

    assert is_end_conversation_intent("All right, thank you.") is True
    assert is_end_conversation_intent("thanks bye") is True
    assert is_end_conversation_intent("धन्यवाद") is True
    assert is_end_conversation_intent("thank you, add masala dosa") is False

    user, token = create_eval_user_and_token(db, diet="veg", allergens=[], city="Bengaluru")
    app = create_app()
    async with app.router.lifespan_context(app):
        mcp_client = MCPToolClient(
            mcp_url="http://localhost:8000/mcp",
            bearer_token=token,
            transport=httpx.ASGITransport(app=app),
        )
        ev = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="All right, thank you.",
                conversation_id=None,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        done_meta = next(p for e, p in ev if e == "done")
        assert done_meta.get("end_call") is True


@pytest.mark.asyncio
async def test_devanagari_place_order_and_llm_preview_sets_awaiting_method(db, test_db_url):
    """Issues #2, #3, #4: Devanagari codemix intents, LLM preview awaiting_method, empty-cart recovery."""
    from backend.app.genie.constraints import detect_payment_method, is_clear_no, is_clear_yes, is_place_order_intent

    # Issue #2: Devanagari intent, confirmation, negation & payment words
    assert is_place_order_intent("Order कर दो fruit custard.") is True
    assert is_place_order_intent("Order करदो.") is True
    assert is_clear_yes("हाँ") is True
    assert is_clear_yes("कर दो") is True
    assert is_clear_no("नहीं") is True
    assert detect_payment_method("कैश ऑन डिलीवरी") == "cod"
    assert detect_payment_method("यूपीआई") == "upi"
    assert detect_payment_method("कार्ड") == "card"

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

        # Issue #4: Search first, then run "Order करदो." with empty cart -> suggests dish back
        llm_search = ScriptedFakeLLM(
            [
                LLMResponse(tool_calls=[ToolCall(id="s1", name="search_restaurants", arguments={"limit": 2})]),
                LLMResponse(content="Here are some options."),
            ]
        )
        ev_s = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="show me food",
                conversation_id=None,
                mcp_client=mcp_client,
                llm_client=llm_search,
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        conv_empty = next(p["conversation_id"] for e, p in ev_s if e == "done")
        ev_empty = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="Order करदो.",
                conversation_id=conv_empty,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        empty_text = "".join(p["text"] for e, p in ev_empty if e == "token").lower()
        assert "cart" in empty_text
        assert "add kar doon" in empty_text or "would you like me to add" in empty_text

        # Issue #3: LLM calls preview_order -> sets payment_stage="awaiting_method" -> next turn "COD" places it
        assert (await mcp_client.call_tool("add_to_cart", {"dish_id": safe_dish.id, "quantity": 1}))["ok"]
        llm_prev = ScriptedFakeLLM(
            [
                LLMResponse(tool_calls=[ToolCall(id="p1", name="preview_order", arguments={})]),
                LLMResponse(content="Preview ready. Cash on Delivery, UPI, or Card?"),
            ]
        )
        ev_p = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="preview this order",
                conversation_id=None,
                mcp_client=mcp_client,
                llm_client=llm_prev,
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        conv_p = next(p["conversation_id"] for e, p in ev_p if e == "done")
        assert not any(e == "order_status" for e, _ in ev_p)

        ev_done = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="कैश ऑन डिलीवरी",
                conversation_id=conv_p,
                mcp_client=mcp_client,
                llm_client=ScriptedFakeLLM([]),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        assert any(e == "order_status" for e, _ in ev_done)
        ev_done_text = "".join(p["text"] for e, p in ev_done if e == "token")
        assert "कैश ऑन डिलीवरी" in ev_done_text or "Cash on Delivery" in ev_done_text
        assert "ऑर्डर रेफरेंस" in ev_done_text or "order reference" in ev_done_text.lower()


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


def test_user_memory_name_extraction_and_json_sync(db, test_db_url):
    from backend.app.genie.memory import (
        _safe_user_memory_path,
        format_memory_context,
        memory_to_dict,
        update_memory_from_dict,
        update_memory_from_message,
    )

    user, _token = create_eval_user_and_token(db, diet="veg", allergens=[], city="Pune")
    mem = update_memory_from_message(db, user.id, "Hi! My name is Payal and I love South Indian spicy food.")
    assert mem.user_name == "Payal"
    assert "South Indian" in mem.favorite_cuisines_json
    assert mem.spice_preference == "spicy"

    # JSON file is persisted cleanly and readable
    jpath = _safe_user_memory_path(user.id)
    assert jpath.exists()
    saved = json.loads(jpath.read_text(encoding="utf-8"))
    assert saved["user_name"] == "Payal"
    assert "South Indian" in saved["favorite_cuisines"]

    # Non-name phrase must not overwrite name
    mem2 = update_memory_from_message(db, user.id, "I am hungry and veg.")
    assert mem2.user_name == "Payal"

    # Included in prompt memory context
    ctx = format_memory_context(mem2, None)
    assert "Payal" in ctx
    assert "South Indian" in ctx

    # Manual JSON dict update works cleanly
    mem3 = update_memory_from_dict(db, user.id, {"notes": ["crispy dosa"], "spice_preference": "medium"})
    assert memory_to_dict(mem3)["spice_preference"] == "medium"
    assert "crispy dosa" in memory_to_dict(mem3)["notes"]
    jpath.unlink(missing_ok=True)


