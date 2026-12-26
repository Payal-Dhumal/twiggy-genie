"""Remote/live MCP smoke script for Twiggy Genie.

Exercises the full lifecycle over real HTTP Streamable MCP:
eval token -> list tools -> search -> add -> preview -> place -> track -> cancel.

Usage:
    python scripts/smoke_remote.py --base-url https://your-app.example.com
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

import httpx

from backend.app.genie.mcp_client import MCPToolClient


async def run_smoke(base_url: str) -> dict[str, Any]:
    base = base_url.rstrip("/")
    mcp_url = f"{base}/mcp"
    summary: dict[str, Any] = {"base_url": base, "steps": {}}

    async with httpx.AsyncClient(timeout=30.0) as http:
        health = await http.get(f"{base}/health")
        health.raise_for_status()
        summary["steps"]["health"] = health.json()

        tok_resp = await http.post(
            f"{base}/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Bengaluru"},
        )
        tok_resp.raise_for_status()
        token = tok_resp.json()["token"]
        summary["steps"]["eval_token"] = "ok"

    client = MCPToolClient(mcp_url=mcp_url, bearer_token=token)
    tools = await client.list_tools()
    tool_names = sorted(t["name"] for t in tools)
    summary["steps"]["list_tools"] = tool_names
    expected = {
        "add_to_cart",
        "cancel_order",
        "get_menu",
        "place_order",
        "preview_order",
        "search_restaurants",
        "track_order",
        "view_cart",
    }
    if set(tool_names) != expected:
        raise RuntimeError(f"Unexpected tool names: {tool_names}")

    search = await client.call_tool("search_restaurants", {"limit": 5})
    if not search["ok"]:
        raise RuntimeError(f"search_restaurants failed: {search}")
    restaurants = search["data"].get("restaurants") or []
    open_rest = next((r for r in restaurants if r.get("is_open") and r.get("matching_dishes")), None)
    if not open_rest:
        summary["steps"]["note"] = "No open restaurants at current IST time; skipping add/preview/place/track/cancel."
        return summary

    dish_id = open_rest["matching_dishes"][0]["id"]
    summary["steps"]["search_restaurants"] = f"found {len(restaurants)} (picked {open_rest['name']})"

    add = await client.call_tool("add_to_cart", {"dish_id": dish_id, "quantity": 1})
    if not add["ok"]:
        raise RuntimeError(f"add_to_cart failed: {add}")
    summary["steps"]["add_to_cart"] = f"total={add['data']['total']}"

    preview = await client.call_tool("preview_order", {})
    if not preview["ok"]:
        raise RuntimeError(f"preview_order failed: {preview}")
    conf_id = preview["data"]["confirmation_id"]
    summary["steps"]["preview_order"] = f"conf_id={conf_id[:8]}"

    place = await client.call_tool("place_order", {"confirmation_id": conf_id})
    if not place["ok"]:
        raise RuntimeError(f"place_order failed: {place}")
    order_id = place["data"]["order_id"]
    summary["steps"]["place_order"] = f"order_id={order_id[:8]}"

    track = await client.call_tool("track_order", {"order_id": order_id})
    if not track["ok"]:
        raise RuntimeError(f"track_order failed: {track}")
    summary["steps"]["track_order"] = track["data"]["status"]

    cancel = await client.call_tool("cancel_order", {"order_id": order_id})
    if not cancel["ok"]:
        raise RuntimeError(f"cancel_order failed: {cancel}")
    summary["steps"]["cancel_order"] = cancel["data"]["status"]

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Smoke-test Twiggy Genie MCP over real HTTP.")
    parser.add_argument("--base-url", required=True, help="Base URL of the deployed server (e.g. http://127.0.0.1:8000)")
    args = parser.parse_args()
    result = asyncio.run(run_smoke(args.base_url))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"SMOKE FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
