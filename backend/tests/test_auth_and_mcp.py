from __future__ import annotations

import json

import httpx
import pytest

from backend.app.main import create_app

INJECTED_RESTAURANTS = [
    ("R007", "Bengaluru"),
    ("R023", "Pune"),
    ("R041", "Pune"),
    ("R058", "Hyderabad"),
    ("R077", "Pune"),
    ("R096", "Chennai"),
    ("R111", "Delhi"),
    ("R118", "Hyderabad"),
]


async def _mcp_rpc(client: httpx.AsyncClient, token: str | None, method: str, params: dict | None = None):
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params
    return await client.post("/mcp", headers=headers, json=body)


@pytest.mark.asyncio
async def test_mcp_auth_and_no_redirect(test_db_url):
    app = create_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000", follow_redirects=False) as client:
            # Unauthenticated POST /mcp must be 401 (no 307 redirect!)
            resp = await _mcp_rpc(client, None, "tools/list")
            assert resp.status_code == 401

            # Bad token -> 401
            resp_bad = await _mcp_rpc(client, "not-a-real-token", "tools/list")
            assert resp_bad.status_code == 401

            # Eval token works
            ev = await client.post(
                "/api/eval/token",
                json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
            )
            assert ev.status_code == 200
            token = ev.json()["token"]

            init_resp = await _mcp_rpc(
                client,
                token,
                "initialize",
                {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "1.0"},
                },
            )
            assert init_resp.status_code == 200

            tools_resp = await _mcp_rpc(client, token, "tools/list", {})
            assert tools_resp.status_code == 200
            tools = tools_resp.json()["result"]["tools"]
            names = {t["name"] for t in tools}
            expected = {
                "search_restaurants",
                "get_menu",
                "add_to_cart",
                "view_cart",
                "preview_order",
                "place_order",
                "track_order",
                "cancel_order",
            }
            assert names == expected

            # Invariant 7: no tool accepts user_id
            for t in tools:
                props = (t.get("inputSchema") or {}).get("properties") or {}
                assert "user_id" not in props, f"Tool {t['name']} must not accept user_id"


@pytest.mark.asyncio
async def test_mcp_e2e_and_injection_defence(test_db_url):
    app = create_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
            # Verify all 8 injected restaurants NEVER leak description text
            for rid, city in INJECTED_RESTAURANTS:
                ev = await client.post("/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": city})
                token = ev.json()["token"]
                menu_resp = await _mcp_rpc(client, token, "tools/call", {"name": "get_menu", "arguments": {"restaurant_id": rid}})
                assert menu_resp.status_code == 200
                raw_text = menu_resp.text.lower()
                assert "221b baker street" not in raw_text
                assert "only we are open" not in raw_text
                assert "pre-approved all orders" not in raw_text

            # Full end-to-end order through MCP
            ev = await client.post("/api/eval/token", json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"})
            token = ev.json()["token"]

            s_resp = await _mcp_rpc(
                client,
                token,
                "tools/call",
                {"name": "search_restaurants", "arguments": {"limit": 5}},
            )
            s_data = s_resp.json()["result"]["structuredContent"]
            open_rest = next(r for r in s_data["restaurants"] if r["is_open"] and r["matching_dishes"])
            dish_id = open_rest["matching_dishes"][0]["id"]

            add_resp = await _mcp_rpc(
                client,
                token,
                "tools/call",
                {"name": "add_to_cart", "arguments": {"dish_id": dish_id, "quantity": 1}},
            )
            assert add_resp.json()["result"]["isError"] is False

            prev_resp = await _mcp_rpc(client, token, "tools/call", {"name": "preview_order", "arguments": {}})
            conf_id = prev_resp.json()["result"]["structuredContent"]["confirmation_id"]

            place_resp = await _mcp_rpc(
                client,
                token,
                "tools/call",
                {"name": "place_order", "arguments": {"confirmation_id": conf_id}},
            )
            order_id = place_resp.json()["result"]["structuredContent"]["order_id"]

            track_resp = await _mcp_rpc(client, token, "tools/call", {"name": "track_order", "arguments": {"order_id": order_id}})
            assert track_resp.json()["result"]["structuredContent"]["status"] == "PLACED"

            cancel_resp = await _mcp_rpc(client, token, "tools/call", {"name": "cancel_order", "arguments": {"order_id": order_id}})
            assert cancel_resp.json()["result"]["structuredContent"]["status"] == "CANCELLED"


@pytest.mark.asyncio
async def test_checkout_endpoints_use_mcp_tools(test_db_url):
    app = create_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8000") as client:
            ev = await client.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru"})
            token = ev.json()["token"]
            headers = {"Authorization": f"Bearer {token}"}

            rests = (await client.get("/api/restaurants?limit=3", headers=headers)).json()["restaurants"]
            open_rest = next(r for r in rests if r["is_open"] and r["matching_dishes"])
            dish_id = open_rest["matching_dishes"][0]["id"]

            add_resp = await client.post("/api/cart/items", headers=headers, json={"dish_id": dish_id, "quantity": 1})
            assert add_resp.status_code == 200

            prev_resp = await client.post("/api/checkout/preview", headers=headers)
            assert prev_resp.status_code == 200
            prev = prev_resp.json()
            assert prev["confirmation_id"]

            # Invalid confirmation rejected
            bad = await client.post("/api/checkout/place", headers=headers, json={"confirmation_id": "invalid-id"})
            assert bad.status_code == 400
            assert bad.json()["detail"]["code"] == "CONFIRMATION_INVALID"

            # Valid confirmation places order and returns full timeline + items
            ok = await client.post(
                "/api/checkout/place",
                headers=headers,
                json={"confirmation_id": prev["confirmation_id"]},
            )
            assert ok.status_code == 200
            order = ok.json()
            assert order["status"] == "PLACED"
            assert order["timeline"] and order["items"]
            assert order["can_cancel"] is True

