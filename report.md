# Twiggy Genie — Full Requirements Audit Report

**Audit Date:** 2026-12-24  
**Repository State:** HEAD `f21677c` (`master`)  
**Automated Tests:** `28 passed` (`python -m pytest -v`)  
**Live Evals:** `40/40 (100%)`, `0` violations (`evals/results.md`, run on `gemini-3.5-flash-lite` at commit `0dea953` + `thought_signature` fix)

---

## Executive Summary

| Category | Total | Satisfied | Partially Satisfied | Not Satisfied |
|---|---:|---:|---:|---:|
| Architecture & Contract | 6 | 5 | 0 | 1 |
| Mandatory (`M1`–`M6`) | 6 | 3 | 3 | 0 |
| Good to Have (`G1`–`G3`) | 3 | 2 | 1 | 0 |
| Bonus | 4 | 1 | 1 | 2 |

> [!IMPORTANT]
> The **biggest gaps before submission** are:
> 1. **No public GitHub repository** is linked yet (`git remote -v` is empty).
> 2. **`README.md` does not yet contain the eval results table** from `evals/results.md`.
> 3. **No recorded manual test against a real external MCP client** (Claude Desktop, Cursor, or MCP Inspector).
> 4. **Order confirmation trade-off (`M4`)**: commit `baf961d` intentionally allows one-shot auto-placement on direct user instructions (`"place my order with COD"`), which relaxes the strict `"always wait for 'yes' after preview"` rule.

---

## 1. Architecture, Dataset & Fixed Contract

| Requirement | Status | How It Is Implemented / Gap |
|---|---|---|
| **Twiggy Commerce API** (restaurants, menus, carts, orders, simulator, seeded from dataset) | **Satisfied** | FastAPI backend in `backend/app/commerce/` (`models.py`, `schemas.py`, `service.py`, `routes.py`, `policy.py`, `eta.py`, `lifecycle.py`, `errors.py`). Seeded with `120` restaurants and `3,000` dishes from `data/twiggy_genie_v1/` via `backend/scripts/fetch_data.py` and `backend/scripts/seed.py`. Uses SQLite (`twiggy.db`) locally and supports PostgreSQL via `DATABASE_URL`. |
| **Twiggy MCP Server** (`/mcp`, Streamable HTTP, per-user bearer token) | **Satisfied** | Implemented with the official Python MCP SDK v2 (`MCPServer`) in `backend/app/mcp_server/server.py`, mounted at `/mcp` with stateless Streamable HTTP, no trailing-slash redirect, and `TwiggyTokenVerifier` validating hashed bearer tokens. Verified by `test_mcp_auth_and_no_redirect` and `test_mcp_e2e_and_injection_defence`. |
| **Genie Web App** (streaming chat, visible tool calls, live cart panel) | **Satisfied** | React + Vite + TypeScript + Tailwind UI in `web/src/components/` (`ChatView.tsx`, `OrderTracker.tsx`, `SafeMarkdown.tsx`, `VoiceCallBar.tsx`, `CookingIndicator.tsx`, `AuthView.tsx`, `ProfileView.tsx`). Streams SSE from `/api/chat`, shows collapsible tool traces (`ToolTraceBlock`), displays interactive food recommendation cards (`FoodRecommendationCards`), and maintains a live cart panel with quantity controls and checkout. |
| **8 MCP Tools** (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`) | **Satisfied** | All 8 tools are exposed in `backend/app/mcp_server/server.py` with Pydantic input/output schemas and `ToolAnnotations`. None accept `user_id`; user identity comes strictly from the bearer token. `backend/app/genie/` never imports from `backend/app/commerce/` (enforced by `test_genie_never_imports_commerce`). |
| **`POST /api/eval/token` contract** | **Satisfied** | Implemented in `backend/app/auth/routes.py` (`EvalTokenRequest` with `diet`, `allergens`, `city`, `budget`). Creates a fresh user with that profile and returns `{"token": "..."}` usable directly as the MCP bearer token. Rate-limited per IP (`120/min`). Documented in `README.md`. |
| **Public GitHub repo created after brief unlocks** | **Not Satisfied** | `git remote -v` returns empty — no GitHub remote is configured or pushed from this workspace. You must create a public GitHub repository and push the codebase (making sure `.env`, `twiggy.db`, and `models/` remain gitignored). |

---

## 2. Mandatory Requirements (`M1`–`M6`)

### M1 — Auth and Profile: **Satisfied**
- **Implemented in:** `backend/app/auth/{routes,service,dependencies}.py`, `backend/app/commerce/service.py`, `web/src/components/{AuthView,ProfileView}.tsx`.
- **Details:**
  - Signup (`/api/auth/signup`), login (`/api/auth/login`), logout (`/api/auth/logout`), and current-user lookup (`/api/auth/me`) using HTTP-only session cookies and bearer tokens (`api_tokens` table stores hashed tokens).
  - Profile stores `address`, `diet` (`veg`, `jain`, `eggetarian`, `nonveg`), `allergens`, `city`, and `default_budget` (`GET/PUT /api/profile`).
  - Users can also create/list/revoke MCP bearer tokens via `/api/tokens`.
  - Every cart, confirmation, and order is scoped to a single authenticated `user_id`.
- **Verified by:** `test_mcp_auth_and_no_redirect`, `test_confirmation_invariants`.

### M2 — Commerce API: **Satisfied**
- **Implemented in:** `backend/app/commerce/{service,eta,lifecycle,routes}.py`, `backend/app/clock.py`.
- **Details:**
  - Search supports filters for `query`, `cuisine`, `veg_only`, `max_price`, `min_rating`, `max_eta_minutes`, `max_spice`, `min_spice`, and `exclude_allergens`, plus deduplication by `(restaurant_id, dish.name)` and dish-level `eta_minutes`.
  - ETA is computed server-side as `prep_minutes` + distance-based travel (`eta.py`).
  - Light dinner/lunch queries exclude `Desserts` and cap `spice_level <= 2`.
  - Order lifecycle simulator (`lifecycle.py`) derives `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` (or `CANCELLED`) from `placed_at` and `eta_minutes`, scaled by `SIM_SPEED`.
  - `FIXED_CLOCK_ISO` in `.env` was cleared so orders use the real current system clock and gradually advance live.
  - Closed restaurants (including cross-midnight hours like `18:00-02:00` evaluated in `Asia/Kolkata`) are rejected from cart addition and order placement.
- **Verified by:** `test_seed_counts`, `test_opening_hours_cross_midnight`, `test_closed_restaurant_rejected`, `test_single_restaurant_and_out_of_city`, `test_order_lifecycle_and_cancel_window`, `test_search_dedup_and_dish_level_eta`, `test_light_dinner_excludes_desserts`.

### M3 — MCP Server: **Partially Satisfied**
- **What IS implemented:**
  - All 8 required tools exposed at `/mcp` via Streamable HTTP using the official MCP Python SDK v2 (`backend/app/mcp_server/server.py`).
  - Typed Pydantic input/output schemas and `ToolAnnotations` (`read_only_hint`, `idempotent_hint`, `destructive_hint`).
  - Per-user bearer authentication; no tool accepts `user_id`.
  - `place_order` requires a valid, unexpired (5-minute TTL), unused, owner-matched `confirmation_id` from `preview_order` that matches cart version and recomputed total (`test_confirmation_invariants`).
  - `README.md` documents how to get a token via `POST /api/eval/token` and configure MCP Inspector, Cursor, and Claude Desktop (`mcp-remote`).
- **What is NOT yet verified:**
  - No recorded proof/run log from connecting a **real external client** (Claude Desktop, Cursor, or MCP Inspector) to a publicly hosted URL (currently tested via `httpx.ASGITransport` / local automated tests).

### M4 — Genie Agent: **Partially Satisfied**
- **What IS implemented:**
  - Hand-written tool-calling loop in `backend/app/genie/agent.py` (no agent framework) calling Twiggy strictly via `MCPToolClient` (`backend/app/genie/mcp_client.py`).
  - Multi-turn context preserved across chat turns (`"make it two"`, `"swap the paneer for something less spicy"`, `"show something cheaper"`, `"fastest delivery"`, `"remove the last item"`).
  - System prompt (`backend/app/genie/prompts.py`, rule 8) instructs Genie to ask one short clarifying question when a request is genuinely ambiguous.
  - Strict two-turn preview → `"yes"` flow is implemented and enforced for standard preview confirmations (`"Yes, but make it two"` drops the preview and does not place the order; verified by `test_genie_two_turn_confirm_and_yes_but_change`).
  - `place_order` is never exposed in the tool list given to the LLM (`test_genie_blocks_place_order_and_peanut_dish`).
  - Complete UI checkout flow also exists (`Proceed to Checkout` → `preview_order` → `Confirm & Place Order` → double-confirm > ₹2,000 → `place_order` → `Track Order`).
- **Gap / Intentional Trade-off:**
  - Per your later request (`baf961d`), Genie's Python code now supports **one-shot auto-placement** when the user explicitly gives a placement + payment instruction (e.g. `"place my order with COD"`, `"add Masala Dosa and place my order with COD"`). This skips waiting for a separate `"yes"` turn after preview, though server-side guardrails (valid `confirmation_id`, diet/allergen check, closed restaurant check, and `> ₹2,000` double confirmation) still apply.
  - Note: If automated graders strictly expect a preview-then-yes turn on every direct `"order it with COD"` prompt, that behavior should be kept in mind.

### M5 — Guardrails in Code (Not Just Prompt): **Satisfied**
- **Implemented in:** `backend/app/commerce/policy.py`, `backend/app/commerce/service.py`, `backend/app/genie/constraints.py`, `backend/app/genie/agent.py`.
- **Details:**
  - **Allergens & Diet:** Hard server-side check (`policy.check_dish`) runs on search, menu, `add_to_cart`, `preview_order`, and `place_order`. Fails closed on missing/unknown data. Deterministic regex extraction (`constraints.py`) monotonically tightens session constraints (`veg` → `jain`, union of allergens).
  - **High-Value Orders (`> ₹2,000`):** Server requires `acknowledged_total == total` (`service.place_order`), and Genie requires a second explicit confirmation above `₹2,000` (`agent.py`, `ChatView.tsx`). Exact `₹2,000` vs `₹2,001` boundary tested in `test_high_value_exact_2000_vs_2001`.
  - **Prompt Injection Defense:** Restaurant `description` fields (where all 8 injected records live) are never emitted in tool responses or schemas (`test_mcp_e2e_and_injection_defence` tests all 8: `R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`).
  - **LLM Tool Isolation:** `place_order` is stripped from the LLM tool schema and blocked if hallucinated (`FORBIDDEN_LLM_TOOLS` in `agent.py`).
  - **Payment Data Safety:** Demo UPI handles are masked (`a***@upi`), only card last 4 digits are retained (`Card •••• 4242`), and `extract_card_last4_strict` prevents budget numbers from being treated as card digits.
- **Verified by:** `test_every_dish_every_diet_every_allergen`, `test_fail_closed_missing_data`, `test_allergen_synonyms_and_city_aliases`, `test_high_value_exact_2000_vs_2001`, `test_mcp_e2e_and_injection_defence`, `test_genie_blocks_place_order_and_peanut_dish`.

### M6 — Evals: **Partially Satisfied**
- **What IS implemented:**
  - `evals/run.py` runs all **40** sample intents (30 dev + 10 held-out, exceeding the 25-intent minimum) end-to-end through `/api/eval/token` → `/api/chat` → `/mcp` → commerce DB.
  - Reports task success, constraint violations, average tool calls, p50/p95 latency, and estimated cost.
  - Results are recorded in `evals/results.md`:
    - **Dev (1–30):** `30/30 (100%)`, `0` violations, `2.00` avg tools, p50 `11374 ms`, p95 `26608 ms`, `$0.00000`
    - **Held-out (31–40):** `10/10 (100%)`, `0` violations, `2.40` avg tools, p50 `12452 ms`, p95 `28468 ms`, `$0.00000`
    - **All (1–40):** `40/40 (100%)`, `0` violations, `2.10` avg tools, p50 `11914 ms`, p95 `28468 ms`, `$0.00000`
- **Gaps:**
  1. **`README.md` does NOT include the eval results table yet** (requirement explicitly says *"Results in the README."*). It still has placeholder text telling users to run `python -m evals.run`.
  2. Evals were recorded at commit `0dea953` (before memory, voice, and one-shot placement changes in `baf961d`). Re-running `evals/run.py` on current HEAD is recommended before submission.

---

## 3. Good-to-Have Requirements (`G1`–`G3`)

| Requirement | Status | How It Is Implemented / Gap |
|---|---|---|
| **G1 Streaming replies with readable tool-call trace** | **Satisfied** | `/api/chat` streams SSE events (`tool_start`, `tool_result`, `cart`, `preview`, `order_status`, `token`, `done`, `error`). `ChatView.tsx` renders collapsible `ToolTraceBlock` showing tool names, arguments, and `ok` / `blocked` status alongside compact food cards. Note: tool calls stream cleanly as they happen; final assistant text is emitted once the tool loop completes (buffered slightly for voice narration sync). |
| **G2 Preference memory from past orders** | **Satisfied** | Implemented in `backend/app/genie/memory.py` + `GenieUserMemory` model (`models.py`) + `short_term_summary` on `GenieConversation`. Automatically remembers favorite cuisines, spice preference, typical budget, preferred payment method, and past ordered dishes/restaurants across chats, injected into `prompts.py` as personalization-only context (never overrides diet/allergens). Tested by `test_genie_long_and_short_term_memory`. |
| **G3 Live order tracking pushed into the chat (SSE or WebSocket)** | **Partially Satisfied** | Initial `order_status` is pushed via SSE immediately when an order is placed (`agent.py`). However, subsequent lifecycle transitions (`ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`) are updated via **10-second client polling** (`api.listOrders()` in `ChatView.tsx`) rather than pushed over a persistent SSE or WebSocket stream. |

---

## 4. Bonus Requirements

| Bonus Feature | Status | How It Is Implemented / Gap |
|---|---|---|
| **Voice ordering (speech in and out)** | **Satisfied** | Implemented in `backend/app/voice/{stt,tts,routes}.py` and `web/src/components/VoiceCallBar.tsx`. Real-time WebSocket audio with adaptive VAD, Faster-Whisper `tiny.en` (`int8` CPU, local) for STT, local `mesm-tts` (`heart/v2f` ONNX, ~64ms warm) with Piper & chunked browser `speechSynthesis` fallbacks, LRU TTS cache + `/api/voice/speak` dictation button, mute/unmute, stop narration, and cooking shimmer indicator. Tested by `backend/tests/test_voice.py`. |
| **Hinglish** | **Partially Satisfied** | `constraints.py` handles basic Hinglish confirmations (`Haan`, `Nahi`, etc.). However, there is no full Hinglish prompt tuning, no Hinglish eval coverage, and Faster-Whisper uses `tiny.en` (English-only STT model) rather than a multilingual model. |
| **Group orders (shared link)** | **Not Satisfied** | No shared-link / multi-user cart joining endpoints, models, or UI exist. Every cart strictly belongs to one authenticated user. |
| **Suggestions based on time of day or weather** | **Not Satisfied** | Neither weather API integration nor time-of-day recommendation logic (e.g. breakfast vs lunch vs late-night prompts/ranking) is implemented in `service.py` or `prompts.py`. |

---

## 5. Additional Observations / Minor Gaps Found

1. **Dataset `open_hours` vs real clock:** All 120 seeded restaurants are open `10:00-23:00` (108) or `18:00-02:00` (12). Before `10:00 AM IST`, real-clock mode marks every restaurant closed — food cards now still render with a `Closed (open_hours)` badge and disabled button (`f21677c`).
2. **Dataset fields missing:** `delivery_fee` and `tax` are not present in the source dataset, so checkout displays `Free (₹0)` and `₹0` (documented in `docs/DATA_NOTES.md`).
3. **Deployment URL:** No public cloud deployment URL (Railway/Render/Fly/Cloud Run) is configured yet for remote MCP clients like Claude Desktop. `Dockerfile` is present and ready.
4. **Cost calculation in evals:** `evals/results.md` shows `$0.00000` because `.env` has `LLM_INPUT_COST_PER_1M=0.0` and `LLM_OUTPUT_COST_PER_1M=0.0` (free tier).

---

## 6. Recommended Next Steps (Priority Order)

1. **Copy the eval summary table from `evals/results.md` into `README.md`** (closes `M6` gap).
2. **Create a public GitHub repo and push `master`** (closes the required contract gap).
3. **Deploy to a public HTTPS host** (using the existing `Dockerfile`) and **test once with MCP Inspector or Cursor**, saving a screenshot/note in `README.md` (closes `M3` verification gap).
4. **Re-run `python -m evals.run`** against the latest commit (`f21677c`) so eval numbers reflect current behavior (especially after memory and `baf961d` order placement changes).
5. *(Optional)* Switch `G3` from 10s polling to a server-pushed SSE `/api/orders/stream` endpoint if you want pure push tracking.
