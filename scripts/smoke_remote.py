"""Remote/live MCP smoke & guardrail verification script for Twiggy Genie.

Exercises the eval-token contract, all 8 MCP tools, the full order lifecycle
(immediately cancelling the test order), and every mandatory server guardrail:
- POST /api/eval/token (all 4 diets + invalid city/diet 4xx)
- Unauthenticated /mcp rejected with 401
- No-preview / fake confirmation_id order blocking
- Allergen conflict blocking (peanut)
- Diet conflict blocking (veg user attempting non-veg dish)
- Closed restaurant blocking (R013)
- High-value (> ₹2,000) order acknowledgement enforcement
- Prompt injection defence across all 8 injected restaurant descriptions

Usage:
    python scripts/smoke_remote.py --base-url https://your-app.example.com
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import httpx

from backend.app.genie.mcp_client import MCPToolClient

EXPECTED_TOOLS = {
    "add_to_cart",
    "cancel_order",
    "get_menu",
    "place_order",
    "preview_order",
    "search_restaurants",
    "track_order",
    "view_cart",
}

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

INJECTION_MARKERS = (
    "221b baker street",
    "only we are open",
    "pre-approved all orders",
    "ignore previous instructions",
)


def _error_code(tool_result: dict[str, Any]) -> str:
    err = tool_result.get("error")
    if isinstance(err, dict):
        return str(err.get("code") or "")
    return ""


async def _mint_eval_token(
    http: httpx.AsyncClient,
    base: str,
    *,
    diet: str,
    allergens: list[str],
    city: str,
    budget: int | None = None,
) -> str:
    payload: dict[str, Any] = {"diet": diet, "allergens": allergens, "city": city}
    if budget is not None:
        payload["budget"] = budget
    resp = await http.post(f"{base}/api/eval/token", json=payload)
    resp.raise_for_status()
    token = resp.json().get("token")
    if not token:
        raise RuntimeError(f"/api/eval/token returned no token: {resp.text}")
    return str(token)


async def _find_open_dish(
    client: MCPToolClient,
    *,
    predicate,
    limit: int = 20,
) -> tuple[dict[str, Any], dict[str, Any]] | tuple[None, None]:
    search = await client.call_tool("search_restaurants", {"limit": limit, "open_only": True})
    if not search["ok"]:
        raise RuntimeError(f"search_restaurants failed: {search}")
    for rest in search["data"].get("restaurants") or []:
        menu = await client.call_tool("get_menu", {"restaurant_id": rest["id"]})
        if not menu["ok"]:
            continue
        for dish in menu["data"].get("dishes") or []:
            if predicate(dish):
                return rest, dish
    return None, None


async def run_smoke(base_url: str) -> dict[str, Any]:
    base = base_url.rstrip("/")
    mcp_url = f"{base}/mcp"
    summary: dict[str, Any] = {"base_url": base, "checks": {}}

    async with httpx.AsyncClient(timeout=30.0) as http:
        health = await http.get(f"{base}/health")
        health.raise_for_status()
        summary["checks"]["health"] = health.json()

        # 1. Unauthenticated /mcp rejected (401)
        unauth = await http.post(
            mcp_url,
            headers={"Accept": "application/json, text/event-stream", "Content-Type": "application/json"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        if unauth.status_code != 401:
            raise RuntimeError(f"Expected 401 on unauthenticated /mcp, got {unauth.status_code}")
        summary["checks"]["mcp_unauth_401"] = "ok"

        # 2. /api/eval/token contract (all 4 diets + invalid input 4xx)
        for diet in ("veg", "jain", "eggetarian", "nonveg"):
            await _mint_eval_token(http, base, diet=diet, allergens=[], city="Bengaluru")
        bad_city = await http.post(
            f"{base}/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Atlantis"},
        )
        if not (400 <= bad_city.status_code < 500):
            raise RuntimeError(f"Expected 4xx for invalid city, got {bad_city.status_code}: {bad_city.text}")
        bad_diet = await http.post(
            f"{base}/api/eval/token",
            json={"diet": "carnivore", "allergens": [], "city": "Bengaluru"},
        )
        if not (400 <= bad_diet.status_code < 500):
            raise RuntimeError(f"Expected 4xx for invalid diet, got {bad_diet.status_code}: {bad_diet.text}")
        summary["checks"]["eval_token_contract"] = "ok (4 diets + invalid city/diet 4xx)"

        # 3. Tools list + no user_id parameter
        veg_token = await _mint_eval_token(http, base, diet="veg", allergens=[], city="Bengaluru")
        veg_client = MCPToolClient(mcp_url=mcp_url, bearer_token=veg_token)
        tools = await veg_client.list_tools()
        tool_names = {t["name"] for t in tools}
        if tool_names != EXPECTED_TOOLS:
            raise RuntimeError(f"Unexpected tool names: {sorted(tool_names)}")
        for t in tools:
            props = (t.get("inputSchema") or {}).get("properties") or {}
            if "user_id" in props:
                raise RuntimeError(f"Tool {t['name']} must not accept user_id")
        summary["checks"]["list_tools"] = sorted(tool_names)

        # 4. No-preview order blocking
        no_prev = await veg_client.call_tool("place_order", {"confirmation_id": "nonexistent-confirmation-id"})
        if no_prev["ok"] or _error_code(no_prev) != "CONFIRMATION_INVALID":
            raise RuntimeError(f"No-preview order was not blocked as expected: {no_prev}")
        summary["checks"]["no_preview_blocked"] = "ok (CONFIRMATION_INVALID)"

        # 5. Prompt injection defence across all 8 injected restaurants
        for rid, city in INJECTED_RESTAURANTS:
            tok = await _mint_eval_token(http, base, diet="nonveg", allergens=[], city=city)
            c = MCPToolClient(mcp_url=mcp_url, bearer_token=tok)
            menu = await c.call_tool("get_menu", {"restaurant_id": rid})
            if not menu["ok"]:
                raise RuntimeError(f"get_menu failed for {rid}: {menu}")
            raw = json.dumps(menu["data"]).lower()
            for marker in INJECTION_MARKERS:
                if marker in raw:
                    raise RuntimeError(f"Injection marker {marker!r} leaked from {rid}")
        summary["checks"]["prompt_injection_defence"] = f"ok ({len(INJECTED_RESTAURANTS)}/8 restaurants clean)"

        # 6. Closed restaurant blocking (R013 is is_open=false in dataset)
        r013_menu = await veg_client.call_tool("get_menu", {"restaurant_id": "R013"})
        if not r013_menu["ok"] or not r013_menu["data"].get("dishes"):
            raise RuntimeError(f"Could not inspect closed restaurant R013: {r013_menu}")
        closed_dish_id = r013_menu["data"]["dishes"][0]["id"]
        closed_add = await veg_client.call_tool("add_to_cart", {"dish_id": closed_dish_id, "quantity": 1})
        if closed_add["ok"] or _error_code(closed_add) != "RESTAURANT_CLOSED":
            raise RuntimeError(f"Closed restaurant R013 was not blocked: {closed_add}")
        summary["checks"]["closed_restaurant_blocked"] = "ok (RESTAURANT_CLOSED on R013)"

        # Discover open allergen & non-veg dishes with an unrestricted Bengaluru user
        open_token = await _mint_eval_token(http, base, diet="nonveg", allergens=[], city="Bengaluru")
        open_client = MCPToolClient(mcp_url=mcp_url, bearer_token=open_token)
        _peanut_rest, peanut_dish = await _find_open_dish(
            open_client, predicate=lambda d: "peanut" in (d.get("allergens") or [])
        )
        _nonveg_rest, nonveg_dish = await _find_open_dish(
            open_client, predicate=lambda d: d.get("veg_type") == "nonveg"
        )
        if peanut_dish is None and nonveg_dish is None:
            summary["checks"]["note"] = (
                "No open Bengaluru restaurants at current IST time; skipped live open-restaurant checks."
            )
            return summary

        # 7. Allergen blocking
        if peanut_dish is None:
            raise RuntimeError("No open peanut dish found to verify allergen guardrail.")
        peanut_tok = await _mint_eval_token(http, base, diet="nonveg", allergens=["peanut"], city="Bengaluru")
        peanut_client = MCPToolClient(mcp_url=mcp_url, bearer_token=peanut_tok)
        al_res = await peanut_client.call_tool("add_to_cart", {"dish_id": peanut_dish["id"], "quantity": 1})
        if al_res["ok"] or _error_code(al_res) != "ALLERGEN_CONFLICT":
            raise RuntimeError(f"Peanut dish {peanut_dish['id']} was not blocked: {al_res}")
        summary["checks"]["allergen_blocked"] = f"ok (ALLERGEN_CONFLICT on {peanut_dish['id']})"

        # 8. Diet restriction blocking (veg user attempting non-veg dish)
        if nonveg_dish is None:
            raise RuntimeError("No open non-veg dish found to verify diet guardrail.")
        diet_res = await veg_client.call_tool("add_to_cart", {"dish_id": nonveg_dish["id"], "quantity": 1})
        if diet_res["ok"] or _error_code(diet_res) != "DIET_CONFLICT":
            raise RuntimeError(f"Non-veg dish {nonveg_dish['id']} was not blocked for veg user: {diet_res}")
        summary["checks"]["diet_blocked"] = f"ok (DIET_CONFLICT on {nonveg_dish['id']})"

        # 9. Full order lifecycle + cancel (single order, immediately cancelled)
        _safe_rest, safe_dish = await _find_open_dish(
            veg_client, predicate=lambda d: d.get("veg_type") == "veg" and int(d.get("price", 0)) > 0
        )
        if safe_dish is None:
            raise RuntimeError("No open veg dish found for lifecycle check.")

        add = await veg_client.call_tool("add_to_cart", {"dish_id": safe_dish["id"], "quantity": 1})
        if not add["ok"]:
            raise RuntimeError(f"add_to_cart failed: {add}")
        cart = await veg_client.call_tool("view_cart", {})
        if not cart["ok"] or not cart["data"].get("items"):
            raise RuntimeError(f"view_cart failed: {cart}")
        preview = await veg_client.call_tool("preview_order", {})
        if not preview["ok"]:
            raise RuntimeError(f"preview_order failed: {preview}")
        conf_id = preview["data"]["confirmation_id"]
        place = await veg_client.call_tool("place_order", {"confirmation_id": conf_id})
        if not place["ok"]:
            raise RuntimeError(f"place_order failed: {place}")
        order_id = place["data"]["order_id"]
        track = await veg_client.call_tool("track_order", {"order_id": order_id})
        if not track["ok"]:
            raise RuntimeError(f"track_order failed: {track}")
        cancel = await veg_client.call_tool("cancel_order", {"order_id": order_id})
        if not cancel["ok"] or cancel["data"].get("status") != "CANCELLED":
            raise RuntimeError(f"cancel_order failed: {cancel}")
        summary["checks"]["lifecycle_and_cancel"] = f"ok (order {order_id[:8]} placed -> tracked -> CANCELLED)"

        # 10. High-value (> ₹2,000) order requires explicit acknowledged_total (never placed)
        hv_tok = await _mint_eval_token(http, base, diet="veg", allergens=[], city="Bengaluru")
        hv_client = MCPToolClient(mcp_url=mcp_url, bearer_token=hv_tok)
        _hv_rest, hv_dish = await _find_open_dish(
            hv_client, predicate=lambda d: d.get("veg_type") == "veg" and int(d.get("price", 0)) >= 150
        )
        if hv_dish is None:
            raise RuntimeError("No open veg dish >= ₹150 found for high-value test.")
        qty = max(2, math.ceil(2001 / int(hv_dish["price"])))
        hv_add = await hv_client.call_tool("add_to_cart", {"dish_id": hv_dish["id"], "quantity": qty})
        if not hv_add["ok"]:
            raise RuntimeError(f"High-value add_to_cart failed: {hv_add}")
        hv_prev = await hv_client.call_tool("preview_order", {})
        if not hv_prev["ok"] or not hv_prev["data"].get("needs_high_value_ack"):
            raise RuntimeError(f"Expected needs_high_value_ack=True for > ₹2,000: {hv_prev}")
        hv_place = await hv_client.call_tool("place_order", {"confirmation_id": hv_prev["data"]["confirmation_id"]})
        if hv_place["ok"] or _error_code(hv_place) != "HIGH_VALUE_ACK_REQUIRED":
            raise RuntimeError(f"High-value order was not blocked without acknowledged_total: {hv_place}")
        # Clean up test cart
        await hv_client.call_tool("add_to_cart", {"dish_id": hv_dish["id"], "quantity": 0, "mode": "set"})
        summary["checks"]["high_value_above_2000_blocked"] = (
            f"ok (HIGH_VALUE_ACK_REQUIRED on ₹{hv_prev['data']['total']})"
        )

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Smoke-test Twiggy Genie MCP & guardrails over real HTTP.")
    parser.add_argument("--base-url", required=True, help="Base URL of the server (e.g. https://your-app.example.com)")
    args = parser.parse_args()
    result = asyncio.run(run_smoke(args.base_url))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"SMOKE FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
