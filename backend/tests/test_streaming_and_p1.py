"""Tests for streaming (2.5) and P1 correctness risks (3.1 - 3.6)."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.auth.service import create_eval_user_and_token
from backend.app.commerce import errors, service
from backend.app.commerce.models import Dish, Order, Restaurant, User
from backend.app.commerce.schemas import AddToCartInput, PlaceOrderInput, ProfileUpdateInput, SearchRestaurantsInput
from backend.app.db import SessionLocal
from backend.app.genie.agent import run_genie_turn
from backend.app.genie.llm import LLMResponse, OpenAICompatibleLLM, ToolCall
from backend.app.genie.mcp_client import MCPToolClient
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


class _FakeStreamClient:
    def __init__(self, chunks):
        self._chunks = chunks
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        async def _gen():
            for c in self._chunks:
                yield c

        return _gen()


@pytest.mark.asyncio
async def test_stream_complete_reassembles_tool_call_with_thought_signature():
    """2.5: Streamed tool calls preserve extra_content / thought_signature across chunks."""
    chunk1 = SimpleNamespace(
        usage=None,
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(
                    content=None,
                    tool_calls=[
                        SimpleNamespace(
                            index=0,
                            id="call_abc",
                            function=SimpleNamespace(name="search_rest", arguments='{"query":'),
                            model_extra={"extra_content": {"google": {"thought_signature": "sig-xyz"}}},
                        )
                    ],
                )
            )
        ],
    )
    chunk2 = SimpleNamespace(
        usage=None,
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(
                    content=None,
                    tool_calls=[
                        SimpleNamespace(
                            index=0,
                            id=None,
                            function=SimpleNamespace(name="aurants", arguments=' "dosa"}'),
                            model_extra={},
                        )
                    ],
                )
            )
        ],
    )
    chunk3 = SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(content="Here ", tool_calls=None)
            )
        ],
    )
    chunk4 = SimpleNamespace(
        usage=None,
        choices=[
            SimpleNamespace(
                delta=SimpleNamespace(content="you go!", tool_calls=None)
            )
        ],
    )

    llm = OpenAICompatibleLLM(base_url="http://example.com/v1", api_key="test", model="fake")
    llm._client = _FakeStreamClient([chunk1, chunk2, chunk3, chunk4])

    tokens: list[str] = []
    final_resp: LLMResponse | None = None
    async for item in llm.stream_complete([{"role": "user", "content": "dosa"}], []):
        if isinstance(item, str):
            tokens.append(item)
        else:
            final_resp = item

    assert tokens == ["Here ", "you go!"]
    assert final_resp is not None
    assert final_resp.content == "Here you go!"
    assert len(final_resp.tool_calls) == 1
    assert final_resp.tool_calls[0].name == "search_restaurants"
    assert final_resp.tool_calls[0].arguments == {"query": "dosa"}
    assert final_resp.tool_calls[0].extra_content == {"google": {"thought_signature": "sig-xyz"}}
    assert final_resp.input_tokens == 10
    assert final_resp.output_tokens == 5


@pytest.mark.asyncio
async def test_chat_constraint_blocks_rest_cart_add(db, test_db_url):
    """3.1: Saying 'no peanuts' in chat must block adding a peanut dish via REST /api/cart/items."""
    user, token = create_eval_user_and_token(db, diet="veg", allergens=[], city="Bengaluru")
    bad_dish = next(
        d
        for d in db.execute(
            select(Dish)
            .join(Restaurant, Dish.restaurant_id == Restaurant.id)
            .where(Restaurant.city == "Bengaluru", Restaurant.is_open.is_(True), Restaurant.open_hours == "10:00-23:00")
        ).scalars()
        if "peanut" in (d.allergens_json or [])
    )

    app = create_app()
    async with app.router.lifespan_context(app):
        client = TestClient(app)
        headers = {"Authorization": f"Bearer {token}"}
        # Say "no peanuts" via /api/chat (LLM returns plain text without calling add_to_cart)
        r_chat = client.post(
            "/api/chat",
            headers=headers,
            json={"message": "no peanuts please"},
        )
        assert r_chat.status_code == 200

        # Now try adding a peanut dish via REST /api/cart/items -> MUST be blocked
        r_add = client.post(
            "/api/cart/items",
            headers=headers,
            json={"dish_id": bad_dish.id, "quantity": 1},
        )
        assert r_add.status_code == 400, f"Expected 400 blocking peanut dish, got {r_add.status_code}: {r_add.text}"


def test_concurrent_place_order_creates_exactly_one_order(db, test_db_url):
    """3.2: Two concurrent place_order calls using the same confirmation_id create EXACTLY one order."""
    user, _ = create_eval_user_and_token(db, diet="veg", allergens=[], city="Bengaluru")
    dish = db.execute(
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
    service.add_to_cart(db, user, AddToCartInput(dish_id=dish.id, quantity=1))
    preview = service.preview_order(db, user)
    uid = user.id
    cid = preview.confirmation_id

    def _try_place():
        with SessionLocal() as s:
            u = s.get(User, uid)
            try:
                return ("ok", service.place_order(s, u, PlaceOrderInput(confirmation_id=cid)).order_id)
            except errors.CommerceError as exc:
                return ("err", exc.code)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: _try_place(), range(2)))

    oks = [r for r in results if r[0] == "ok"]
    assert len(oks) == 1, f"Expected exactly 1 order, got {results}"
    orders = db.execute(select(Order).where(Order.user_id == uid)).scalars().all()
    assert len(orders) == 1


def test_spicy_light_dinner_returns_spicy_dishes(db):
    """3.3: 'a spicy light dinner' must NOT cap spice at 2 and must return spicy dishes."""
    user, _ = create_eval_user_and_token(db, diet="nonveg", allergens=[], city="Bengaluru")
    out = service.search_restaurants(
        db,
        user,
        SearchRestaurantsInput(query="a spicy light dinner", min_spice=3, limit=10),
    )
    all_dishes = [d for r in out.restaurants for d in r.matching_dishes]
    assert len(all_dishes) > 0, "Expected spicy dishes for 'a spicy light dinner'"
    assert all(d.spice_level >= 3 for d in all_dishes)


def test_card_number_redaction_and_optional_payment_method():
    """3.4: 12-19 digit sequences are redacted before storing or sending to LLM."""
    from backend.app.genie.constraints import redact_payment_numbers

    raw = "My card is 4111 2222 3333 4444 and backup 5555666677778888"
    cleaned = redact_payment_numbers(raw)
    assert "4111" not in cleaned
    assert "5555666677778888" not in cleaned
    assert "[REDACTED]" in cleaned


def test_eval_token_rate_limit_uses_forwarded_ip():
    """3.5: Client IP helper extracts first IP from X-Forwarded-For behind a proxy."""
    from backend.app.auth.routes import get_client_ip

    req_fwd = SimpleNamespace(
        headers={"x-forwarded-for": "203.0.113.10, 10.0.0.1"},
        client=SimpleNamespace(host="127.0.0.1"),
    )
    assert get_client_ip(req_fwd) == "203.0.113.10"

    req_direct = SimpleNamespace(
        headers={},
        client=SimpleNamespace(host="198.51.100.5"),
    )
    assert get_client_ip(req_direct) == "198.51.100.5"


@pytest.mark.asyncio
async def test_intermediate_streamed_text_never_concatenated_with_final_response(db, test_db_url):
    """If step 1 streams text before calling a tool, it MUST NOT be concatenated with the final reply."""
    class _TwoStepStreamLLM:
        def __init__(self):
            self.step = 0

        async def stream_complete(self, messages, tools):
            self.step += 1
            if self.step == 1:
                yield "Thinking aloud before tool call! "
                yield LLMResponse(
                    content="Thinking aloud before tool call! ",
                    tool_calls=[ToolCall(id="c1", name="search_restaurants", arguments={"cuisine": "Desserts"})],
                )
            else:
                yield "Here are some sweet dishes for you."
                yield LLMResponse(content="Here are some sweet dishes for you.")

    user, token = create_eval_user_and_token(db, diet="veg", allergens=[], city="Bengaluru")
    app = create_app()
    async with app.router.lifespan_context(app):
        mcp_client = MCPToolClient(
            mcp_url="http://localhost:8000/mcp",
            bearer_token=token,
            transport=httpx.ASGITransport(app=app),
        )
        events = await _collect_sse(
            run_genie_turn(
                db=db,
                user_id=user.id,
                message="I want to eat something sweet",
                conversation_id=None,
                mcp_client=mcp_client,
                llm_client=_TwoStepStreamLLM(),
                profile_city="Bengaluru",
                profile_diet="veg",
            )
        )
        final_tokens = "".join(p["text"] for e, p in events if e == "token")
        assert final_tokens == "Here are some sweet dishes for you."
        assert "Thinking aloud" not in final_tokens
