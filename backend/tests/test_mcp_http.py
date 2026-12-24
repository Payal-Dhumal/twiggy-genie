"""Real HTTP network test for MCP server using uvicorn on a free port."""

from __future__ import annotations

import socket
import threading
import time

import httpx
import pytest
import uvicorn

from backend.app.config import reload_settings
from backend.app.genie.mcp_client import MCPToolClient
from backend.app.main import create_app


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.asyncio
async def test_mcp_over_real_http_uvicorn(db, test_db_url, monkeypatch):
    """Starts uvicorn on a free port and connects via real HTTP MCPToolClient."""
    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    monkeypatch.setenv("PUBLIC_BASE_URL", base_url)
    monkeypatch.setenv("ALLOWED_HOSTS", "127.0.0.1,localhost")
    monkeypatch.setenv("VOICE_ENABLED", "false")
    reload_settings()

    app = create_app()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    try:
        # Wait for /health
        deadline = time.monotonic() + 10.0
        ready = False
        async with httpx.AsyncClient(timeout=2.0) as http:
            while time.monotonic() < deadline:
                try:
                    r = await http.get(f"{base_url}/health")
                    if r.status_code == 200:
                        ready = True
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.1)
        assert ready, "uvicorn server did not become ready in time"

        # Obtain eval token over real HTTP
        async with httpx.AsyncClient(timeout=10.0) as http:
            tok_resp = await http.post(
                f"{base_url}/api/eval/token",
                json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"},
            )
            assert tok_resp.status_code == 200, tok_resp.text
            token = tok_resp.json()["token"]

        client = MCPToolClient(mcp_url=f"{base_url}/mcp", bearer_token=token)
        tools = await client.list_tools()
        names = {t["name"] for t in tools}
        assert names == {
            "search_restaurants",
            "get_menu",
            "add_to_cart",
            "view_cart",
            "preview_order",
            "place_order",
            "track_order",
            "cancel_order",
        }

        search = await client.call_tool("search_restaurants", {"limit": 3})
        assert search["ok"] is True
        assert "restaurants" in search["data"]
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
        reload_settings()


@pytest.mark.asyncio
async def test_production_refuses_fixed_clock(monkeypatch):
    """Regression guard: refuse to start in production if FIXED_CLOCK_ISO is set."""
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("FIXED_CLOCK_ISO", "2026-12-22T14:00:00+05:30")
    reload_settings()
    try:
        app = create_app()
        with pytest.raises(RuntimeError, match="FIXED_CLOCK_ISO"):
            async with app.router.lifespan_context(app):
                pass
    finally:
        monkeypatch.delenv("ENV", raising=False)
        monkeypatch.delenv("FIXED_CLOCK_ISO", raising=False)
        reload_settings()
