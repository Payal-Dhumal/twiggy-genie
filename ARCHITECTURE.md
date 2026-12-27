# Architecture

Twiggy Genie (`twiggy.genie`) is built as one self-contained web app that brings together a React frontend, a FastAPI backend, a Streamable HTTP MCP server (`/mcp`), and a real-time chat and voice ordering agent called **Genie**.

The main idea behind the design is simple: **let the LLM handle conversation and intent, and let plain server code handle every rule that matters.** Diet limits, allergen exclusions, IST opening hours, single-use confirmation tokens, and high-value order checks (> ₹2,000) are all enforced deterministically on the backend so a mistake or prompt injection can never bypass them.

## High-Level Picture

```mermaid
flowchart LR
  subgraph Client["Browser and Clients"]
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

## How the Pieces Fit Together

### 1. Frontend (`web/`)
The frontend is a React 18 + TypeScript + Vite + Tailwind app compiled into static files and served directly by FastAPI on the same origin. Keeping everything on one origin avoids CORS headaches and makes session cookies and WebSockets straightforward.

- **Chat & Cart:** Conversations stream token-by-token over SSE. The Live Cart sits in a top-right slide-over drawer synced across every tab, and `ChatView` stays mounted when switching between Chat, Orders, and Profile so conversation history and active voice calls aren't lost.
- **Voice Mode (`VoiceStage` + `VoiceCallBar`):** Uses an off-main-thread `AudioWorklet` for audio capture, band-limits speech (`100 Hz` high-pass + `7.5 kHz` anti-alias low-pass), and runs the official **TEN VAD WebAssembly** model (~289 KB) right in the browser with a near-field proximity gate so it focuses on the closest speaker and detects natural breaks with zero server RAM overhead. Muting actually disables the mic track so real silence flows into TEN VAD.
- **Checkout & Tracking:** Supports a UPI QR payment panel (`qrcode`), confirmation cards, and real-time order status updates over `GET /api/orders/stream` (SSE). After placing an order by chat, button, or voice, the app takes the user straight to the live tracking view.

### 2. Strict Agent Boundary (`backend/app/genie/`)
Genie is a hand-written tool-calling loop over any OpenAI-compatible LLM endpoint — no heavy agent framework. By design, `backend/app/genie/` **never imports from `backend/app/commerce/`** (verified automatically by `test_genie_never_imports_commerce`).

Instead, Genie talks to Twiggy exclusively through `/mcp` using an in-process ASGI transport and the authenticated user's bearer token. That means Genie uses the exact same contract, validation, and guardrails as an external client like Cursor, Claude Desktop, or MCP Inspector.

- The LLM is never allowed to call `place_order` directly (`FORBIDDEN_LLM_TOOLS = {"place_order"}`).
- When a user wants to order, Genie previews the cart (`preview_order`), asks how they'd like to pay, and waits for an explicit confirmation in the **next** turn. Ambiguous replies like `"ok"`, `"theek hai"`, modifications like `"yes, but make it two"`, and payment questions like `"Can I pay by card?"` are all rejected as confirmations.
- Short-term rolling summaries and long-term user memory live in their own tables (`genie_conversations`, `genie_messages`, `genie_user_memory`) and only personalize recommendations — they can never loosen profile diet or allergen rules.

### 3. MCP Server (`backend/app/mcp_server/`)
Built with the official Python MCP SDK v2 (`MCPServer`) and mounted at `/mcp` (stateless JSON Streamable HTTP, no trailing-slash redirect). It exposes 8 typed tools:

`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`

No tool accepts a `user_id` — identity always comes from the SHA-256-hashed bearer token checked on every request. DNS-rebinding protection checks `ALLOWED_HOSTS` / `PUBLIC_BASE_URL`.

### 4. Commerce Service & Policy Engine (`backend/app/commerce/`)
Every business and safety rule lives here:

- **Policy filtering:** Evaluates every dish against the strictest active diet (`jain` > `veg` > `eggetarian` > `nonveg`) and excluded allergens, failing closed if metadata is missing.
- **Opening hours & ETA:** Checked in `Asia/Kolkata` (including cross-midnight late-night spots like `18:00–02:00`). `open_only=true` lets searches return only currently open restaurants.
- **Injection defence:** Raw restaurant descriptions (8 of which contain prompt-injection strings in the dataset) are stored for fidelity but never returned in MCP tool outputs.
- **Order invariants:** `place_order` atomically consumes a 5-minute, single-use, owner-matched `confirmation_id` tied to the exact cart version and total. Orders strictly above ₹2,000 require `acknowledged_total == total`.

### 5. Real-Time Voice Pipeline (`backend/app/voice/`)
The `/api/voice/ws` WebSocket endpoint reuses the same Genie agent and MCP tools as text chat, with a single-turn lock so overlapping audio can't corrupt state:

- New sessions play one of three prerecorded welcome clips (`backend/app/voice/welcome/*.wav`) instantly with zero synthesis latency.
- Incoming 16 kHz PCM16 audio is transcribed by **Cartesia `ink-2`** (with Sarvam / local Faster-Whisper fallbacks when configured).
- Replies are synthesized via **Cartesia `sonic-3.6`**, falling back cleanly to **Sarvam** and then browser `speechSynthesis`, with an LRU cache and in-flight deduplication.
- Ephemeral voice session tokens are revoked in the database when the WebSocket disconnects.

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

### 6. Storage, Auth & Deployment
- **Database:** SQLAlchemy 2 with portable column types — SQLite (WAL mode) for local dev/tests, and **Neon PostgreSQL 17** (`aws-ap-southeast-1`, SSL via `psycopg` v3) in production. `seed.py` uses `db.merge(...)` so seeding the 120 restaurants and 3,000 dishes is safe to run on every boot.
- **Auth:** Passwords hashed with Argon2 (`argon2-cffi`); web sessions use `HttpOnly`, `Secure` (in production), `SameSite=Lax` cookies; API/MCP tokens are stored as SHA-256 hashes.
- **Docker & Hosting:** A multi-stage [Dockerfile](Dockerfile) builds `web/dist` with Node 22 and runs FastAPI + Uvicorn in `python:3.12-slim` on **Render** (`https://twiggyfood-7ybp.onrender.com`, branch `main`). Heavy local-only voice packages (`faster-whisper`, `piper-tts`) live in [requirements-voice.txt](requirements-voice.txt) so the production image stays slim enough for Render's 512 MB free tier.
- **Weather suggestions:** `/api/suggestions` adds IST time-of-day chips plus cached Open-Meteo weather (with a 10-minute backoff cache on rate limits/failures so suggestions never slow down).

## Key Design Tradeoffs
- **Free-tier cold starts:** Render sleeps after 15 minutes idle (~30–60s wake-up) and Neon scales to zero after 5 minutes (~1–3s). Keeping voice VAD in browser WASM and using hosted STT/TTS keeps runtime RAM low enough to stay at $0/month.
- **External MCP client trust:** Because external MCP clients run their own LLM, the server can't cryptographically prove a human approved `place_order`. Two-step `confirmation_id` tokens, `acknowledged_total` above ₹2,000, and destructive-tool annotations narrow the risk significantly.
- **Simple geocoding:** Free-text street addresses are saved as text, while ETA distance uses the city centroid unless explicit `lat`/`lng` coordinates are provided.
