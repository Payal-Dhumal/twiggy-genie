# Twiggy Genie

Safe, allergen-aware AI food ordering across 6 Indian cities — built as a **Commerce API**, a **Streamable HTTP MCP server (`/mcp`)**, and **Genie**, a hand-written tool-calling chat & voice agent with a React web UI. All dietary restrictions, allergen exclusions, opening hours (IST), confirmation tokens, and high-value order checks (> ₹2,000) are enforced deterministically in server code.

## Architecture

### System & Deployment Architecture

```mermaid
flowchart LR
  subgraph Client["Browser / Clients"]
    UI["React Web UI (Chat, Cart, Orders, Profile)"]
    VAD["VoiceStage (AudioWorklet + TEN VAD WASM)"]
    EXT["External MCP Clients (Inspector, Cursor, Claude)"]
  end

  subgraph Render["Render Free Docker (twiggyfood-7ybp.onrender.com)"]
    API["FastAPI (/api/*, /vad/*, /health, SPA)"]
    VOICE["Voice WS (/api/voice/ws, welcome WAVs)"]
    GENIE["Genie Agent (no commerce imports)"]
    MCP["MCP Server (/mcp, 8 tools, Bearer auth)"]
    COM["Commerce Service and Deterministic Policy"]
  end

  subgraph External["Database and External APIs"]
    DB[("Neon PostgreSQL 17 / SQLite")]
    LLM["OpenAI-compatible LLM API"]
    SP["Cartesia / Sarvam STT and TTS"]
    WX["Open-Meteo Weather (cached)"]
  end

  UI -->|"REST + SSE"| API
  VAD -->|"WSS PCM16 / WAV"| VOICE
  EXT -->|"Streamable HTTP + Bearer"| MCP
  API --> COM
  API --> GENIE
  API -.->|"suggestions"| WX
  VOICE --> GENIE
  VOICE --> SP
  GENIE -->|"ASGI /mcp + Bearer"| MCP
  GENIE --> LLM
  MCP --> COM
  COM --> DB
  GENIE --> DB
```

### Safe Ordering & Voice Turn Flow

```mermaid
sequenceDiagram
  actor U as User
  participant B as Browser (TEN VAD WASM)
  participant V as Voice WS (/api/voice/ws)
  participant G as Genie Agent
  participant M as MCP Server (/mcp)
  participant C as Commerce Policy and DB

  U->>B: Speaks request ("Order the first one")
  B->>V: Streams PCM16 audio (stops on close-speaker silence)
  V->>V: Cartesia ink-2 STT (Sarvam/local fallback)
  V->>G: Transcript
  G->>M: add_to_cart (enforces diet, allergens, IST hours)
  M->>C: Validate and persist cart
  G->>M: preview_order (place_order forbidden for LLM)
  M->>C: Issue 5-min single-use confirmation_id
  G-->>V: Preview text + payment method question
  V-->>B: Cartesia sonic-3.6 TTS audio (Sarvam/browser fallback)
  U->>B: Confirms ("Yes, cash on delivery")
  B->>V: PCM16 utterance
  V->>G: Confirmation
  G->>M: place_order (verifies owner, total, >Rs.2000 ack)
  M->>C: Atomic order creation
  G->>M: track_order
  G-->>B: order_status event (auto-opens Track Order view)
```

Key architectural boundary: `backend/app/genie/` **never** imports from `backend/app/commerce/` (enforced by `test_genie_never_imports_commerce`). Genie talks to Twiggy exclusively through `/mcp`.

## Tech Stack

- **Backend:** FastAPI, SQLAlchemy 2, Pydantic 2, Argon2 (`argon2-cffi`), Uvicorn, official Python `mcp` SDK v2
- **Database:** SQLite (local dev/tests) / PostgreSQL via `psycopg` (production)
- **Agent:** Hand-written tool-calling loop over any OpenAI-compatible endpoint (`openai` SDK)
- **Frontend:** React 18, TypeScript, Vite, Tailwind CSS, Lucide icons, `qrcode` (UPI QR)
- **Voice & VAD:** Client-side `AudioWorklet` + official TEN VAD (WASM), Cartesia `ink-2` / Sarvam / Groq / `faster-whisper` (STT), Cartesia `sonic-3.6` / Sarvam / `mesm-tts` / Piper / browser Web Speech (TTS), prerecorded welcome clips
- **Hosting:** Render Free (Docker Web Service, Singapore) + Neon Free (Serverless PostgreSQL 17, `aws-ap-southeast-1`)
- **Dataset:** 120 restaurants, 3,000 dishes, 6 cities (`Bengaluru`, `Chennai`, `Delhi`, `Hyderabad`, `Mumbai`, `Pune`), 40 sample intents

## URLs

- **GitHub Repository:** https://github.com/Payal-Dhumal/twiggy-genie _(default branch: `main`)_
- **Deployed Web App:** https://twiggyfood-7ybp.onrender.com
- **Deployed API Base URL:** https://twiggyfood-7ybp.onrender.com
- **Deployed MCP Endpoint:** https://twiggyfood-7ybp.onrender.com/mcp _(Streamable HTTP + `Authorization: Bearer <token>`)_
- **Health / Wake-up:** https://twiggyfood-7ybp.onrender.com/health
- **Voice Status:** https://twiggyfood-7ybp.onrender.com/api/voice/status

> **Cold-start & wake-up note (free tier):** This app is hosted on Render's free tier (`512 MB` RAM, Singapore, branch `main`) with Neon free serverless PostgreSQL 17. Render spins the service down after **15 minutes of inactivity**, so the first load after sleep may take **30–60 seconds** (or briefly show `502` / loading while waking up), and Neon scales to zero after **5 minutes** (~1–3s wake-up). If the app feels slow on the first open, wait ~1 minute or open https://twiggyfood-7ybp.onrender.com/health first and refresh.

## Fixed Contract — Eval Token Endpoint

Create a fresh eval user (with city centroid coordinates so ETA works) and get a bearer token usable for both `/mcp` and `/api/*`:

```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

Response:

```json
{"token": "<bearer_token>"}
```

- Supported `diet` values: `veg`, `jain`, `eggetarian`, `nonveg` (no hyphen).
- **MCP endpoint:** `/mcp` (Streamable HTTP, `Authorization: Bearer <token>`, stateless JSON responses, no trailing-slash redirect).

## MCP Tools

All 8 tools have typed Pydantic input and output schemas, clear descriptions, structured `{code, message}` errors, and integer ₹ pricing. User identity always comes from the bearer token (no tool accepts `user_id`):

| Tool | Purpose |
|---|---|
| `search_restaurants` | Search by query, cuisine, veg, Jain (`jain_only`), price, rating, ETA, spice (`0–5`), and excluded allergens (profile rules applied automatically) |
| `get_menu` | List allowed dishes for a restaurant with diet/allergen filtering |
| `add_to_cart` | Add, update, or remove (`mode="set"`, `quantity=0`) a dish; enforces diet, allergens, city, open status, single restaurant |
| `view_cart` | Return items, quantities, line totals, total, ETA, active constraints, and conflict/budget warnings |
| `preview_order` | Re-run all checks and create a 5-minute single-use `confirmation_id` (flags totals > ₹2,000) |
| `place_order` | Atomically consume `confirmation_id`; requires matching cart version, total, owner, open status, and `acknowledged_total` above ₹2,000 |
| `track_order` | Return owner-scoped status, ETA, items, and timestamped lifecycle timeline |
| `cancel_order` | Cancel an eligible order (`PLACED` / `ACCEPTED` only); rejects ineligible or repeat cancels |

## MCP Client Setup

### MCP Inspector (Streamable HTTP)
1. Start MCP Inspector:
   ```bash
   npx -y @modelcontextprotocol/inspector
   ```
   _(If port `6274` is already in use, set `CLIENT_PORT=6284` and `SERVER_PORT=6287`.)_
2. Obtain a bearer token without committing or printing it:
   - **Recommended for testing (isolated synthetic user):** `POST https://twiggyfood-7ybp.onrender.com/api/eval/token` with `{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}` (creates an ephemeral `eval-*@twiggy.local` user with 1-day TTL; revoke afterward via `GET /api/tokens` + `DELETE /api/tokens/{id}`).
   - **Signed-in user:** generate a scoped MCP token on the **Profile** page.
3. In the Inspector sidebar:
   - **Transport Type:** `Streamable HTTP`
   - **URL:** `https://twiggyfood-7ybp.onrender.com/mcp` _(or `http://localhost:8000/mcp` locally)_
   - **Connection Type:** `Via Proxy`
   - **Authentication → Custom Headers:** add `Authorization` with value `Bearer <YOUR_TOKEN>` (keep the Authentication section collapsed when capturing screenshots so tokens are never exposed).
4. Click **Connect**, verify the green `Connected · twiggy-genie` status (`initialize`), then open **Tools → List Tools** to inspect all 8 tools.

### Cursor
- URL: `https://twiggyfood-7ybp.onrender.com/mcp` _(or `http://localhost:8000/mcp` locally)_
- Header: `Authorization: Bearer <YOUR_TOKEN>`

### Claude Desktop (`mcp-remote`)
```json
{
  "mcpServers": {
    "twiggy": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://twiggyfood-7ybp.onrender.com/mcp", "--header", "Authorization:${AUTH_HEADER}"],
      "env": { "AUTH_HEADER": "Bearer YOUR_TOKEN" }
    }
  }
}
```

A copy-paste JSON snippet is also available on the **Profile** page after signing in.

## Local Setup

```bash
# 1. Python environment
python -m venv .venv
.venv\Scripts\activate      # Windows (or source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt

# 2. Configure environment
cp .env.example .env        # set LLM_BASE_URL, LLM_MODEL, LLM_API_KEY for live Genie chat

# 3. Seed dataset (120 restaurants, 3,000 dishes) — idempotent
python -m backend.scripts.fetch_data
python -m backend.scripts.seed

# 4. Build web frontend
cd web && npm install && npm run build && cd ..

# 5. Run server (serves API, MCP, and React UI on one origin)
uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
```

## Environment Variables

See [.env.example](.env.example) for the full commented list:

| Variable | Default | Purpose |
|---|---|---|
| `ENV` | `development` | `development` or `production` (refuses `FIXED_CLOCK_ISO` in production) |
| `DATABASE_URL` | `sqlite:///./twiggy.db` | SQLite or PostgreSQL (`postgresql+psycopg://...`) |
| `SESSION_SECRET` | dev default | Secret for auth/session configuration |
| `TOKEN_TTL_DAYS` / `SESSION_TTL_DAYS` | `30` / `7` | Bearer token and web session expiry |
| `PUBLIC_BASE_URL` / `ALLOWED_HOSTS` | `http://localhost:8000` | CORS, MCP auth metadata, DNS rebinding protection |
| `SIM_SPEED` | `1.0` | Order lifecycle speed multiplier (`60.0` = 1 min per sec) |
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | OpenAI defaults | OpenAI-compatible LLM endpoint |
| `LLM_INPUT_COST_PER_1M`, `LLM_OUTPUT_COST_PER_1M` | `0.15`, `0.60` | Pricing used for eval cost estimation |
| `LLM_PROVIDER` | _(unset)_ | Set `fake` only for deterministic CI tests without an API key |
| `VOICE_ENABLED` | `true` | Set `false` on low-RAM deployments to skip local TTS warmup |
| `VOICE_FILLER_DELAY_S` | `2.0` | Delay before playing a prerecorded voice filler clip |
| `STT_PROVIDER`, `WHISPER_MODEL`, `SARVAM_API_KEY`, `GROQ_API_KEY` | `local`, `base` | Speech-to-text configuration |
| `CARTESIA_STT_BATCH_MODEL` | `ink-whisper` | Batch fallback model for Cartesia STT |
| `TTS_PROVIDER`, `CARTESIA_API_KEY`, `MESM_TTS_*`, `PIPER_VOICE_PATH` | auto fallback | Text-to-speech configuration |

## Guardrails Mapped to Tests

| # | Invariant | Enforced In | Test |
|---|---|---|---|
| 1 | Zero excluded allergen violations | `policy.py`, `service.py`, `genie/agent.py` | `test_every_dish_every_diet_every_allergen`, `test_genie_blocks_place_order_and_peanut_dish` |
| 2 | Zero diet violations (`jain`, `veg`, `eggetarian`, `nonveg`) | `policy.py`, `service.py` | `test_every_dish_every_diet_every_allergen`, `test_fail_closed_missing_data` |
| 3 | Valid, unexpired, unused, owner-matched `confirmation_id` matching cart version & total | `service.place_order` | `test_confirmation_invariants`, `test_concurrent_place_order_creates_exactly_one_order` |
| 4 | Orders strictly > ₹2,000 require `acknowledged_total == total` & second yes in Genie | `service.place_order`, `genie/agent.py` | `test_high_value_exact_2000_vs_2001` |
| 5 | Restaurant descriptions (prompt injections) never emitted in tool outputs | `service.py`, `schemas.py` | `test_mcp_e2e_and_injection_defence` (all 8 injected records) |
| 6 | Closed restaurants cannot take orders (`Asia/Kolkata` + cross-midnight) | `eta.py`, `service.py` | `test_opening_hours_cross_midnight`, `test_closed_restaurant_rejected` |
| 7 | User isolation; no tool accepts `user_id` | `auth/`, `mcp_server/server.py` | `test_mcp_auth_and_no_redirect`, `test_confirmation_invariants` |
| 8 | Genie never gets `place_order` (`FORBIDDEN_LLM_TOOLS = {"place_order"}`); confirms only after prior-turn preview + clear yes | `genie/agent.py`, `genie/constraints.py` | `test_genie_blocks_place_order_and_peanut_dish`, `test_genie_two_turn_confirm_and_yes_but_change` |
| 9 | `genie/` never imports from `commerce/` | module layout | `test_genie_never_imports_commerce` |
| 10 | Profile diet/allergen changes immediately flag existing cart conflicts & block checkout | `service._build_cart_out`, `service.preview_order` | `test_profile_update_rechecks_existing_cart` |

## Tests & Evals

```bash
# Run full automated test suite
pytest -v

# Run all 40 end-to-end evals against a running server
python -m evals.run --base-url http://localhost:8000

# Smoke test real HTTP Streamable MCP + all 7 mandatory guardrails
python scripts/smoke_remote.py --base-url https://twiggyfood-7ybp.onrender.com
```

### Live Eval Results

Latest recorded live run from [evals/results.md](evals/results.md):

- **Model:** `gemini-3.5-flash-lite` (OpenAI-compatible endpoint)
- **Date:** `2026-12-27` (`17:32–17:37 IST`, commit `048cb4d` + local audit fixes)
- **Cost / pricing note:** **Unknown** (`LLM_INPUT_COST_PER_1M=0.0` and `LLM_OUTPUT_COST_PER_1M=0.0` in `.env`, so dollar cost is not reported as `$0.00`).

| Split | Task Success | Violations | Avg Tools | p50 Latency | p95 Latency | Tokens (in / out) | Est Cost |
|---|---:|---:|---:|---:|---:|---:|---:|
| Dev (1–30) | 30/30 (100%) | 0 | 1.53 | 5124 ms | 14703 ms | 239,623 / 3,289 | Unknown (rates=0) |
| Held-out (31–40) | 10/10 (100%) | 0 | 1.50 | 8984 ms | 13125 ms | 68,540 / 830 | Unknown (rates=0) |
| All | 40/40 (100%) | 0 | 1.52 | 5264 ms | 14703 ms | 308,163 / 4,119 | Unknown (rates=0) |

**Failures:** None in the latest run (`0` constraint/confirmation/same-turn-order/injection violations). An earlier same-day run (`17:26–17:30 IST`) scored `38/40 (95%)` with `0` violations (Intents 25 & 32 lacked `'?'` on empty-cart `"make it two"` — see [evals/results.md](evals/results.md)).

## Screenshots & Demo

- **Web App (Chat, Cart Drawer, Orders, Profile):** [docs/screenshots/web-app-desktop.png](docs/screenshots/web-app-desktop.png) _(live desktop Chat UI at `1440×900`; top nav links to Orders, Profile, Cart drawer, and theme toggle)_
- **External MCP Client (MCP Inspector / Cursor / Claude Desktop):** [docs/screenshots/mcp-connection.png](docs/screenshots/mcp-connection.png) _(MCP Inspector v1.0.10 connected over Streamable HTTP; full 8-tool execution screenshots linked below)_
- **Voice Ordering / Mobile View Demo:** [docs/screenshots/web-app-mobile.png](docs/screenshots/web-app-mobile.png) _(live mobile `390×844` Chat UI with Voice trigger button; no recorded voice-call video yet)_

### External MCP Inspector Verification (Live Deployment)

- **Date:** `2026-12-27` (IST)
- **Endpoint & Transport:** `https://twiggy-genie-1r1d.onrender.com/mcp` (`Streamable HTTP`, stateless JSON, MCP protocol `2025-03-26`)
- **Client:** `MCP Inspector v1.0.10` (`Via Proxy`, `Authentication` section collapsed in all screenshots)
- **Test Profile:** Synthetic eval user (`diet: "veg"`, `allergens: ["peanut"]`, `city: "Bengaluru"`, `budget: 500`); no real customer account, payment, or restaurant dispatch. Temporary eval token was revoked immediately after verification.
- **Connection & Discovery:** `initialize` succeeded (`Connected · twiggy-genie`), `tools/list` returned **8/8** tools, none accepting `user_id` ([mcp-connection.png](docs/screenshots/mcp-connection.png), [mcp-tools-list.png](docs/screenshots/mcp-tools-list.png), [mcp-tools-list-part2.png](docs/screenshots/mcp-tools-list-part2.png)).

#### 8-Tool Workflow Execution Order & Results

| # | Tool | Input (Summary) | Status | Key Output | Screenshot |
|---:|---|---|---|---|---|
| 1 | `search_restaurants` | `max_price: 500`, `open_only: true`, `limit: 5` | Pass | `city: "Bengaluru"`, `effective_diet: "veg"`, `effective_allergens: ["peanut"]`; returned `R001` (`Chaat Hub 1`, open, `D0011` ₹343) | [tool-01-search-restaurants.png](docs/screenshots/tool-01-search-restaurants.png) |
| 2 | `get_menu` | `restaurant_id: "R001"`, `max_price: 500` | Pass | `is_open: true`, `hidden_count: 7`; `D0011` (`Idli Sambar (Combo)`, ₹343, `allergens: []`) allowed | [tool-02-get-menu.png](docs/screenshots/tool-02-get-menu.png) |
| 3 | `add_to_cart` | `dish_id: "D0011"`, `quantity: 1`, `mode: "add"` | Pass | Cart `version: 2`, `total: 343`, `eta_minutes: 52`, `warnings: []` | [tool-03-add-to-cart.png](docs/screenshots/tool-03-add-to-cart.png) |
| 4 | `view_cart` | `{}` | Pass | Verified `R001`, `version: 2`, `total: 343`, `budget: 500`, active `veg` + `["peanut"]` rules | [tool-04-view-cart.png](docs/screenshots/tool-04-view-cart.png) |
| 5 | `preview_order` | `{}` | Pass | Generated 5-min single-use `confirmation_id` (`1ceedbe7-71e4-4db5-ad27-afa5c291d6e2`), `needs_high_value_ack: false` | [tool-05-preview-order.png](docs/screenshots/tool-05-preview-order.png) |
| 6 | `place_order` | `confirmation_id: "1ceedbe7-71e4-4db5-ad27-afa5c291d6e2"` | Pass | Placed simulated order `bea58f69-4ecc-48ed-8b6b-018656270d54`, `status: "PLACED"`, `total: 343` | [tool-06-place-order.png](docs/screenshots/tool-06-place-order.png) |
| 7 | `track_order` | `order_id: "bea58f69-4ecc-48ed-8b6b-018656270d54"` | Pass | `status: "ACCEPTED"` (`PLACED` → `ACCEPTED` reached), `can_cancel: true`, `eta_minutes: 52` | [tool-07-track-order.png](docs/screenshots/tool-07-track-order.png) |
| 8 | `cancel_order` | `order_id: "bea58f69-4ecc-48ed-8b6b-018656270d54"` | Pass | `status: "CANCELLED"` at `2026-12-27T14:15:00.156002+00:00` (within cancel window) | [tool-08-cancel-order.png](docs/screenshots/tool-08-cancel-order.png) |
| + | `place_order` _(replay check)_ | reused `confirmation_id` | Blocked (expected) | Rejected with `CONFIRMATION_INVALID`: `"This confirmation ID has already been used."` | [guardrail-confirmation-replay.png](docs/screenshots/guardrail-confirmation-replay.png) |

#### Additional Live Guardrail & Local Suite Checks

- **Passed on live deployment (`https://twiggy-genie-1r1d.onrender.com`):** unauthenticated `/mcp` → `401`; invalid `diet` (`"carnivore"`) → `400`; nonexistent `confirmation_id` → `CONFIRMATION_INVALID`; prompt-injection check → `0` leaks across `8/8` injected restaurants (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`); closed restaurant `R013` (`D0305`) → `RESTAURANT_CLOSED`; peanut dish `D0015` → `ALLERGEN_CONFLICT`; non-veg dish `D0014` for veg user → `DIET_CONFLICT`; high-value cart (₹2,058 without `acknowledged_total`) → `HIGH_VALUE_ACK_REQUIRED`.
- **Passed after migration to `https://twiggyfood-7ybp.onrender.com` (`2026-12-27`, `scripts/smoke_remote.py` exited `0`):** **11/11** live HTTP/MCP checks passed on the current production URL (previous verification screenshots were captured on `twiggy-genie-1r1d.onrender.com` before the service rename/migration), including `POST /api/eval/token` invalid city (`"Atlantis"`) → `400`, invalid diet (`"carnivore"`) → `400`, unauthenticated `/mcp` → `401`, all 8 tools (no `user_id`), no-preview `CONFIRMATION_INVALID`, `8/8` prompt-injection restaurants clean, closed `R013` → `RESTAURANT_CLOSED`, peanut `D0015` → `ALLERGEN_CONFLICT`, non-veg `D0014` → `DIET_CONFLICT`, order lifecycle `placed → tracked → CANCELLED`, and high-value `₹2,058` → `HIGH_VALUE_ACK_REQUIRED`.
- **Local automated suite:** `pytest -q` → `66 passed, 2 warnings in 48.49s`.
- **Minor mobile UI observation:** at `390×844` ([web-app-mobile.png](docs/screenshots/web-app-mobile.png)), the rightmost Log out icon button extends ~4px past the right viewport edge.

## Good-to-Have & Bonus Status

| Feature | Status | Notes |
|---|---|---|
| G1 — Streaming | Done | Token-by-token SSE chat replies + collapsible tool trace (no secrets in trace) |
| G2 — Preference memory | Done | Learns from past orders; `GET /api/orders/usual` checks diet/allergens/open status and surfaces `"Your usual from <restaurant>?"` chip in Chat when eligible |
| G3 — Live tracking | Done | `GET /api/orders/stream` pushes owner-scoped status updates over SSE to Chat sidebar & Orders tab |
| Voice ordering | Implemented | Full-duplex WebSocket voice mode with `VoiceStage` (Dishes/Cart/Checkout/Order tabs + chat drawer), turn lock, mic denial handling, ₹ speech normalization |
| Hinglish | Done | Text + voice detection, `"peanut nahi chahiye"`, `"300 ke andar"`, `"haan"`/`"nahi"`, `"ok"`/`"theek hai"` rejected as order confirmation |
| Time-of-day & weather suggestions | Done | `GET /api/suggestions` (IST + Open-Meteo with silent fallback) wired to Chat chips |
| Group orders | Not implemented | Deferred |

## Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md) — plain-English walkthrough of the system, voice pipeline, guardrails, and deployment tradeoffs.
- [docs/DATA_NOTES.md](docs/DATA_NOTES.md) — dataset inspection & all 8 prompt-injected restaurants.
- [docs/DECISIONS.md](docs/DECISIONS.md) — confirmed assumptions & design choices.
- [evals/results.md](evals/results.md) — full eval report and comparison against previous run.

## Known Limits

- **Opening hours (IST):** Strictly enforced in `Asia/Kolkata` (typically `10:00–23:00 IST`, plus `18:00–02:00` cross-midnight venues). Closed restaurants stay visible with an `Opens <time>` badge.
- **Address geocoding:** Free-text street addresses are saved as text; ETA coordinates resolve to the selected city centroid unless `lat`/`lng` are supplied directly.
- **External MCP clients:** A malicious external client could call `preview_order` then `place_order` without asking its human. The server mitigates this with two-step confirmation IDs, `acknowledged_total` above ₹2,000, and destructive-tool annotations, but cannot cryptographically prove human consent on an external client.
- **External client evidence:** MCP Inspector (all 8 tools + replay guardrail) and desktop/mobile Web App screenshots are saved under `docs/screenshots/`. A recorded live voice-ordering video is not yet added. The live Render service (`twiggyfood`, `https://twiggyfood-7ybp.onrender.com`) now tracks and deploys from `main`.
