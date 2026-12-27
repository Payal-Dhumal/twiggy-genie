"""Regression tests covering checklist gaps fixed in final audit."""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.app.auth.service import create_eval_user_and_token
from backend.app.commerce import policy, service
from backend.app.commerce.models import Dish, Restaurant
from backend.app.commerce.schemas import SearchRestaurantsInput
from backend.app.genie.agent import MAX_TOOL_CALLS, run_genie_turn
from backend.app.genie.llm import LLMResponse, ToolCall
from backend.app.genie.mcp_client import MCPToolClient
from backend.app.main import create_app
from backend.scripts.seed import seed_database


def test_validate_city_accepts_six_cities_and_aliases_and_rejects_unknown():
    assert policy.validate_city("bengaluru") == "Bengaluru"
    assert policy.validate_city("Bangalore") == "Bengaluru"
    assert policy.validate_city("MUMBAI") == "Mumbai"
    assert policy.validate_city("New Delhi") == "Delhi"
    assert policy.validate_city("hyderabad") == "Hyderabad"
    assert policy.validate_city("chennai") == "Chennai"
    assert policy.validate_city("pune") == "Pune"

    with pytest.raises(ValueError, match="Unsupported city"):
        policy.validate_city("Atlantis")
    with pytest.raises(ValueError, match="required"):
        policy.validate_city("   ")


def test_eval_token_and_profile_reject_invalid_city_and_diet(test_db_url):
    app = create_app()
    client = TestClient(app)

    bad_city = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Atlantis"},
    )
    assert bad_city.status_code == 400
    assert "Unsupported city" in bad_city.text

    bad_diet = client.post(
        "/api/eval/token",
        json={"diet": "carnivore", "allergens": [], "city": "Bengaluru"},
    )
    assert bad_diet.status_code == 400

    ok = client.post(
        "/api/eval/token",
        json={"diet": "eggetarian", "allergens": [], "city": "mumbai"},
    )
    assert ok.status_code == 200
    token = ok.json()["token"]
    assert token

    bad_prof = client.put(
        "/api/profile",
        headers={"Authorization": f"Bearer {token}"},
        json={"city": "Mars"},
    )
    assert bad_prof.status_code == 400


def test_search_jain_only_filter(db):
    user, _ = create_eval_user_and_token(db, diet="nonveg", allergens=[], city="Bengaluru")
    res = service.search_restaurants(db, user, SearchRestaurantsInput(jain_only=True, limit=10))
    assert res.effective_diet == "jain"
    dishes = [d for r in res.restaurants for d in r.matching_dishes]
    assert dishes
    assert all(d.veg_type == "veg" and d.jain_friendly is True and "egg" not in d.allergens for d in dishes)


def test_seed_database_is_idempotent(db):
    seed_database(db)
    seed_database(db)
    assert db.scalar(select(func.count(Restaurant.id))) == 120
    assert db.scalar(select(func.count(Dish.id))) == 3000


@pytest.mark.asyncio
async def test_forced_final_step_disables_tools_and_streams_live(db, test_db_url):
    class _LoopThenStreamLLM:
        def __init__(self):
            self.calls = 0
            self.tools_per_call: list[int] = []

        async def stream_complete(self, messages, tools):
            self.calls += 1
            self.tools_per_call.append(len(tools))
            if self.calls <= MAX_TOOL_CALLS:
                yield LLMResponse(
                    tool_calls=[
                        ToolCall(id=f"c{self.calls}", name="view_cart", arguments={})
                    ]
                )
            else:
                yield "Live "
                yield "stream!"
                yield LLMResponse(content="Live stream!")

    user, token = create_eval_user_and_token(db, diet="veg", allergens=[], city="Bengaluru")
    app = create_app()
    async with app.router.lifespan_context(app):
        mcp_client = MCPToolClient(
            mcp_url="http://localhost:8000/mcp",
            bearer_token=token,
            transport=httpx.ASGITransport(app=app),
        )
        llm = _LoopThenStreamLLM()
        events = []
        async for chunk in run_genie_turn(
            db=db,
            user_id=user.id,
            message="check my cart",
            conversation_id=None,
            mcp_client=mcp_client,
            llm_client=llm,
            profile_city="Bengaluru",
            profile_diet="veg",
        ):
            name = ""
            data = ""
            for line in chunk.strip().splitlines():
                if line.startswith("event:"):
                    name = line[6:].strip()
                elif line.startswith("data:"):
                    data = line[5:].strip()
            if name and data:
                events.append((name, json.loads(data)))

        assert llm.calls == MAX_TOOL_CALLS + 1
        assert llm.tools_per_call[-1] == 0
        token_chunks = [p["text"] for e, p in events if e == "token"]
        assert token_chunks == ["Live ", "stream!"]
