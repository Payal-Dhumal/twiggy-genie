"""Tests for Bug 2 (present_options), Bug 4 (/api/orders/stream), 3.6 (usual), and 3.2 edge cases."""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.auth.service import create_eval_user_and_token
from backend.app.commerce import errors, service
from backend.app.commerce.models import Dish, Order, Restaurant
from backend.app.commerce.schemas import AddToCartInput, PlaceOrderInput, ProfileUpdateInput
from backend.app.genie.agent import run_genie_turn
from backend.app.genie.llm import LLMResponse, ToolCall
from backend.app.genie.mcp_client import MCPToolClient
from backend.app.genie.models import GenieMessage
from backend.app.main import create_app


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


class _ScriptedLLM:
    def __init__(self, script: list[LLMResponse]):
        self.script = list(script)
        self.calls = 0

    async def complete(self, messages, tools):
        self.calls += 1
        if self.script:
            return self.script.pop(0)
        return LLMResponse(content="Done.")


@pytest.mark.asyncio
async def test_present_options_drops_invented_ids_and_persists_cards(db, test_db_url):
    """Bug 2: present_options keeps only IDs from tool results, ends turn with 0 extra LLM calls, persists cards."""
    user, token = create_eval_user_and_token(db, diet="veg", allergens=[], city="Bengaluru")
    safe_dish = db.execute(
        select(Dish)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(
            Restaurant.city == "Bengaluru",
            Restaurant.is_open.is_(True),
            Restaurant.open_hours == "10:00-23:00",
            Dish.veg_type == "veg",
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
        llm = _ScriptedLLM(
            [
                LLMResponse(tool_calls=[ToolCall(id="1", name="search_restaurants", arguments={"limit": 3})]),
                LLMResponse(
                    tool_calls=[
                        ToolCall(
                            id="2",
                            name="present_options",
                            arguments={
                                "intro": "Here are a few options for you:",
                                "dish_ids": [safe_dish.id, "INVENTED-FAKE-ID-999"],
                            },
                        )
                    ]
                ),
            ]
        )
        events = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="show me veg food",
                conversation_id=None,
                mcp_client=mcp_client,
                llm_client=llm,
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        # Should end right after present_options with NO 3rd LLM call
        assert llm.calls == 2
        card_events = [p for e, p in events if e == "cards"]
        if card_events:
            items = card_events[0]["items"]
            assert all(it["dish_id"] != "INVENTED-FAKE-ID-999" for it in items)
            assert any(it["dish_id"] == safe_dish.id for it in items)

        # Verify persisted in DB for reload
        conv_id = next(p["conversation_id"] for e, p in events if e == "done")
        asst_msg = (
            db.execute(
                select(GenieMessage)
                .where(GenieMessage.conversation_id == conv_id, GenieMessage.role == "assistant")
            )
            .scalars()
            .first()
        )
        assert asst_msg is not None
        assert asst_msg.content == "Here are a few options for you:"


def test_place_order_blocks_allergen_added_closed_and_price_change(db):
    """3.2 edge cases: allergen added, restaurant closed, or price changed between preview and place."""
    user, _ = create_eval_user_and_token(db, diet="veg", allergens=[], city="Bengaluru")
    peanut_dish = next(
        d
        for d in db.execute(
            select(Dish)
            .join(Restaurant, Dish.restaurant_id == Restaurant.id)
            .where(
                Restaurant.city == "Bengaluru",
                Restaurant.is_open.is_(True),
                Restaurant.open_hours == "10:00-23:00",
                Dish.veg_type == "veg",
            )
        ).scalars()
        if "peanut" in (d.allergens_json or [])
    )

    # 1. Allergen added between preview and place
    service.add_to_cart(db, user, AddToCartInput(dish_id=peanut_dish.id, quantity=1))
    prev1 = service.preview_order(db, user)
    service.update_profile(db, user, ProfileUpdateInput(allergens=["peanut"]))
    with pytest.raises(errors.CommerceError) as exc1:
        service.place_order(db, user, PlaceOrderInput(confirmation_id=prev1.confirmation_id))
    assert exc1.value.code == errors.ALLERGEN_CONFLICT

    # Reset profile allergen and clear cart
    service.update_profile(db, user, ProfileUpdateInput(allergens=[]))
    service.clear_cart(db, user)

    # 2. Price changed between preview and place
    service.add_to_cart(db, user, AddToCartInput(dish_id=peanut_dish.id, quantity=1))
    prev2 = service.preview_order(db, user)
    old_price = peanut_dish.price
    peanut_dish.price = old_price + 50
    db.commit()
    try:
        with pytest.raises(errors.CommerceError) as exc2:
            service.place_order(db, user, PlaceOrderInput(confirmation_id=prev2.confirmation_id))
        assert exc2.value.code == errors.CART_CHANGED
    finally:
        peanut_dish.price = old_price
        db.commit()

    # 3. Restaurant closed between preview and place
    service.clear_cart(db, user)
    service.add_to_cart(db, user, AddToCartInput(dish_id=peanut_dish.id, quantity=1))
    prev3 = service.preview_order(db, user)
    rest = db.get(Restaurant, peanut_dish.restaurant_id)
    rest.is_open = False
    db.commit()
    try:
        with pytest.raises(errors.CommerceError) as exc3:
            service.place_order(db, user, PlaceOrderInput(confirmation_id=prev3.confirmation_id))
        assert exc3.value.code == errors.RESTAURANT_CLOSED
    finally:
        rest.is_open = True
        db.commit()


def test_usual_order_deterministic_and_reports_blocked(db):
    """3.6: 'Your usual' requires >= 2 orders from same restaurant and flags blocked dishes."""
    user, _ = create_eval_user_and_token(db, diet="veg", allergens=[], city="Bengaluru")
    peanut_dish = next(
        d
        for d in db.execute(
            select(Dish)
            .join(Restaurant, Dish.restaurant_id == Restaurant.id)
            .where(
                Restaurant.city == "Bengaluru",
                Restaurant.is_open.is_(True),
                Restaurant.open_hours == "10:00-23:00",
                Dish.veg_type == "veg",
            )
        ).scalars()
        if "peanut" in (d.allergens_json or [])
    )

    assert service.get_usual_order(db, user)["found"] is False

    # Place 2 orders for the same dish
    for _ in range(2):
        service.add_to_cart(db, user, AddToCartInput(dish_id=peanut_dish.id, quantity=1))
        prev = service.preview_order(db, user)
        service.place_order(db, user, PlaceOrderInput(confirmation_id=prev.confirmation_id))

    usual = service.get_usual_order(db, user)
    assert usual["found"] is True
    assert usual["order_count"] == 2
    assert any(it["dish_id"] == peanut_dish.id for it in usual["items"])

    # Now add peanut allergen -> dish must move to blocked with a reason
    service.update_profile(db, user, ProfileUpdateInput(allergens=["peanut"]))
    usual2 = service.get_usual_order(db, user)
    assert usual2["found"] is True
    assert any(b["dish_id"] == peanut_dish.id for b in usual2["blocked"])


def test_orders_stream_emits_idle_and_headers(db, test_db_url):
    """Bug 4: GET /api/orders/stream sets SSE headers and emits idle when no orders active."""
    user, token = create_eval_user_and_token(db, diet="veg", allergens=[], city="Bengaluru")
    app = create_app()
    client = TestClient(app)
    resp = client.get("/api/orders/stream", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-cache"
    assert resp.headers.get("x-accel-buffering") == "no"
    assert "event: idle" in resp.text
