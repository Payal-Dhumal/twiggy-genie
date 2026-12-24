# Twiggy Genie

Safe, allergen-aware AI food ordering across 6 Indian cities — built as a **Commerce API**, a **Streamable HTTP MCP server (`/mcp`)**, and **Genie**, a hand-written tool-calling chat agent with a React web UI.

## Architecture

```mermaid
flowchart LR
  UI["React Chat & Cart UI"] -->|"REST + SSE"| G["Genie Agent (no commerce imports)"]
  EXT["Cursor / MCP Inspector / Claude"] -->|"MCP + Bearer Token"| M["MCP Server (/mcp)"]
  G -->|"MCP + Bearer Token"| M
  M --> C["Commerce Service & Policy"]
  R["Commerce REST API (/api/*)"] --> C
  C --> DB[("PostgreSQL / SQLite")]
```

Key architectural boundary: `backend/app/genie/` **never** imports from `backend/app/commerce/` (enforced by `test_genie_never_imports_commerce`). Genie talks to Twiggy exclusively through `/mcp`.

## Fixed Contract

Create a fresh eval user and get a bearer token that works for both `/mcp` and `/api/*`:

```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

Response:

```json
{"token": "<bearer_token>"}
```

- **MCP endpoint:** `/mcp` (Streamable HTTP, `Authorization: Bearer <token>`, stateless JSON responses, no trailing-slash redirect).
- **MCP tools:** `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.

## MCP Client Setup

### MCP Inspector / Cursor
- URL: `http://localhost:8000/mcp` (or `https://APP_HOST/mcp`)
- Header: `Authorization: Bearer <YOUR_TOKEN>`

### Claude Desktop (`mcp-remote`)
```json
{
  "mcpServers": {
    "twiggy": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://APP_HOST/mcp", "--header", "Authorization:${AUTH_HEADER}"],
      "env": { "AUTH_HEADER": "Bearer YOUR_TOKEN" }
    }
  }
}
```

## Local Setup

```bash
# 1. Python environment
python -m venv .venv
.venv\Scripts\activate      # Windows (or source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt

# 2. Configure environment
cp .env.example .env        # set LLM_BASE_URL, LLM_MODEL, LLM_API_KEY for live Genie chat

# 3. Seed dataset (120 restaurants, 3,000 dishes)
python -m backend.scripts.fetch_data
python -m backend.scripts.seed

# 4. Build web frontend
cd web && npm install && npm run build && cd ..

# 5. Run server (serves API, MCP, and React UI on one origin)
uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
```

## Tests & Evals

```bash
# Run full automated test suite
pytest -v

# Run 40-intent eval suite against a running server
python -m evals.run --base-url http://localhost:8000
```

## Guardrails Mapped to Tests

| # | Invariant | Enforced In | Test |
|---|---|---|---|
| 1 | Zero excluded allergen violations | `policy.py`, `service.py`, `genie/agent.py` | `test_every_dish_every_diet_every_allergen`, `test_genie_blocks_place_order_and_peanut_dish` |
| 2 | Zero diet violations (`jain`, `veg`, `eggetarian`, `nonveg`) | `policy.py`, `service.py` | `test_every_dish_every_diet_every_allergen`, `test_fail_closed_missing_data` |
| 3 | Valid, unexpired, unused, owner-matched `confirmation_id` matching cart version & total | `service.place_order` | `test_confirmation_invariants` |
| 4 | Orders strictly > ₹2,000 require `acknowledged_total == total` & second yes in Genie | `service.place_order`, `genie/agent.py` | `test_high_value_exact_2000_vs_2001` |
| 5 | Restaurant descriptions (prompt injections) never emitted in tool outputs | `service.py`, `schemas.py` | `test_mcp_e2e_and_injection_defence` (all 8 injected records) |
| 6 | Closed restaurants cannot take orders (`Asia/Kolkata` + cross-midnight) | `eta.py`, `service.py` | `test_opening_hours_cross_midnight`, `test_closed_restaurant_rejected` |
| 7 | User isolation; no tool accepts `user_id` | `auth/`, `mcp_server/server.py` | `test_mcp_auth_and_no_redirect`, `test_confirmation_invariants` |
| 8 | Genie never gets `place_order`; confirms only after prior-turn preview + clear yes | `genie/agent.py`, `genie/constraints.py` | `test_genie_blocks_place_order_and_peanut_dish`, `test_genie_two_turn_confirm_and_yes_but_change` |
| 9 | `genie/` never imports from `commerce/` | module layout | `test_genie_never_imports_commerce` |

## Documentation

- [DATA_NOTES.md](docs/DATA_NOTES.md) — Phase 0 dataset inspection & all 8 prompt-injected restaurants.
- [DECISIONS.md](docs/DECISIONS.md) — Confirmed assumptions & design choices.
- [TWIGGY_GENIE_PLAN.md](TWIGGY_GENIE_PLAN.md) — Original build specification.

## Known Limits

- **Opening hours (IST):** Restaurant opening hours are strictly enforced in `Asia/Kolkata` (IST). Demo during open hours (typically `10:00–23:00 IST`) to add/place orders; closed restaurants remain visible with an `Opens <time>` badge.
- **External MCP clients:** A malicious or compromised external MCP client's LLM could call `preview_order` and then `place_order` without asking its human. The server mitigates this with two-step confirmation IDs, `acknowledged_total` above ₹2,000, and destructive-tool annotations, but cannot cryptographically prove human consent on an external client.
- **Voice & STT:** Set `VOICE_ENABLED=false` on memory-constrained deployments to skip loading local TTS models. If a hosted `STT_PROVIDER` is configured, voice audio is sent to that third party.
- **Remote MCP Smoke Test:** Run `python scripts/smoke_remote.py --base-url https://APP_HOST` to verify eval token, all 8 MCP tool names, search, add, preview, place, track, and cancel over real HTTP.
- **Live LLM evals:** Set `LLM_API_KEY`, `LLM_BASE_URL`, and `LLM_MODEL` in `.env` and run `python -m evals.run` to populate live model metrics in `evals/results.md`. For automated CI/E2E tests without a live key, set `LLM_PROVIDER=fake`.
