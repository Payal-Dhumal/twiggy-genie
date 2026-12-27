# Twiggy Genie: Revamp Plan

Based on the requirements audit (HEAD `f21677c`), the UI overview and the known bug list. **The code itself has not been reviewed.** Items marked **VERIFY** are risks to check before changing anything.

## 0. Rules for the coding agent

1. Work top to bottom: P0, P1, bugs, UI, features.
2. For each item: reproduce it with a failing test, fix it, run `python -m pytest`, commit.
3. For VERIFY items, report what you found first. If the code is already correct, add the test and move on.
4. Never weaken a guardrail to make a test or eval pass.
5. Do not change the 8 MCP tool names, or make any new tool argument required.
6. Report evidence (test output, timings), not just "fixed".

## 1. Verdict

| Area | Verdict | Action |
|---|---|---|
| Architecture, dataset, eval token | Good | Small checks |
| M1 auth, M2 commerce | Good | Check the light-dinner rule (3.3) |
| M3 MCP | Unproven over a real network | 2.2 |
| M4 agent | **Fails a mandatory rule** | 2.1 |
| M5 guardrails | Strong design | Close possible side paths (3.1, 3.2) |
| M6 evals | Stale and incomplete | 2.4 |
| G1 streaming | Partial: final text is not streamed | 2.5 |
| G2 memory | Good | Make "your usual" deterministic (3.6) |
| G3 tracking | Partial: polling | Bug 4 |
| Voice | Works, fragile | Bug 5, 3.7 |

## 2. P0: fix before submission

### 2.1 Remove one-shot auto-placement (`baf961d`)

M4 requires a cart preview and a "yes" before ordering. `"place my order with COD"` placing in one turn breaks that. It is not an acceptable trade-off.

- Remove the auto-place code path (check later commits before using `git revert`).
- New behaviour: add items if asked, call `preview_order`, show the card with COD preselected: "Reply yes or tap Confirm."
- "Place it" counts as yes only when a preview from an **earlier** turn is pending.

**Done when:** "place my order with COD" creates 0 orders and 1 preview; "yes" then creates 1 order. "Don't place it yet" and "can you place it with COD?" never order. The eval scorer counts any order created in the same turn as its preview as a violation.

### 2.2 Prove MCP over real HTTP, then deploy

`httpx.ASGITransport` tests skip real network behaviour and server startup.

- Add a test that starts uvicorn on a free port and connects with the real MCP client.
- Add `scripts/smoke_remote.py --base-url`: eval token, list tools, search, add, preview, place, track, cancel.
- **VERIFY** the public hostname is in `allowed_hosts` (otherwise every request gets 421) and that the MCP session manager runs in the app lifespan.
- Deploy with **Postgres**. Container disks on many hosts are wiped on redeploy, which loses SQLite data.
- Voice models are heavy. Add `VOICE_ENABLED`, load lazily, and measure memory on the chosen host. Make sure the Docker build can fetch `models/`.
- Connect MCP Inspector or Cursor to the live URL. Save a screenshot in `docs/`.

### 2.3 Publish the repo safely

- Run a secret scan over the **whole history** (for example `gitleaks`). Rotate any key that was ever committed.
- Check `git ls-files` for `.env`, `*.db` and `models/`.
- Confirm the repo and its history meet the "created after the brief unlocks" rule.

### 2.4 Redo the evals

- Re-run on the final commit, after all changes. The current 40/40 predates `baf961d` and memory.
- **Check that the scorer can fail:** run a deliberately broken agent (adds peanuts, orders without yes). It must score violations.
- Report cost at paid list price, and say the run used the free tier. For `gemini-3.5-flash-lite` this is about $0.30 input and $2.50 output per 1M tokens. Confirm at https://ai.google.dev/gemini-api/docs/pricing.
- Report latency with and without rate-limit waiting.
- If fixes were made after reading held-out failures, say so in the README.
- Put the summary table in `README.md`.

### 2.5 Stream the final reply

- Send model text as `token` events as it arrives. For voice, feed TTS one sentence at a time.
- Streamed tool calls must be reassembled **with `extra_content` / `thought_signature`**, or Gemini returns 400 again.

**Done when:** text appears progressively and a multi-turn streamed tool conversation passes.

## 3. P1: correctness risks

### 3.1 VERIFY: chat constraints apply to button clicks

Say "no peanuts" in chat, then add a peanut dish through the REST cart endpoint and try checkout. Both must be blocked. If not, persist session constraints on the cart so the commerce policy reads them on every path (chat, card button, checkout, MCP). Clear them on a new chat.

### 3.2 VERIFY: a confirmation cannot be used twice

SQLite ignores `SELECT ... FOR UPDATE`. Consume the ID with one conditional update inside the order transaction:

```python
res = db.execute(update(Confirmation)
    .where(Confirmation.id == cid, Confirmation.user_id == uid,
           Confirmation.used_at.is_(None), Confirmation.expires_at > now)
    .values(used_at=now))
if res.rowcount != 1:
    raise CommerceError("CONFIRMATION_INVALID")
```

**Done when:** two concurrent `place_order` calls create exactly one order. Also test: allergen added to profile, restaurant closed, or price changed between preview and place.

### 3.3 The light-meal rule can override the user

Search excludes desserts and caps spice at 2 for light dinner or lunch. Move this out of commerce search into a soft ranking preference in Genie. Explicit requests win.

**Done when:** "a spicy light dinner" returns spicy dishes. The rule is not tied to any sample intent.

### 3.4 Keep payment details out of chat

Card or UPI details typed in chat can reach the LLM provider and the message table.

- Use a COD / UPI / Card selector on the preview card. Collect no numbers (this is a demo).
- Redact 12 to 19 digit sequences before storing or sending any message.
- **VERIFY** `place_order` still works with only `confirmation_id`. Payment method must be optional, default COD.

### 3.5 VERIFY: eval token rate limit behind a proxy

If the key is `request.client.host`, all callers may share one bucket after deployment. Use the client IP from your host's trusted forwarding header.

### 3.6 "Your usual"

Compute it from the `orders` table, not from an LLM summary: the most repeated items per restaurant (at least 2 orders). Re-add through normal policy checks, check the restaurant is open, then preview. If a dish is now blocked, say which and why.

### 3.7 Voice confirmation

A misheard word must not place an order. Accept "yes", "confirm" or "haan" only when it is the whole utterance and a preview is on screen. Show the transcript. Require a tap above ₹2,000.

## 4. Open bugs

### Bug 1: slow replies (p50 ~12s, p95 ~28s)

**Measure before fixing.** Log per turn: rate-limit and retry wait, each LLM call (time to first token, total, prompt tokens), each MCP call (connect and execute), memory update, database time.

Flash-Lite already defaults to minimal thinking, so lowering it is unlikely to help. Check nothing raises it. Then, in order of what the logs show:

1. **429 retries.** Free-tier request limits are low. Count retries. Use a paid key for the demo if this dominates.
2. **Extra LLM calls in the request path** (memory or summary): move to a background task.
3. **New MCP or HTTP client per call:** reuse one per turn or app.
4. **Large prompts:** return at most 5 results with needed fields only; send recent messages plus the summary.
5. **Final narration call:** remove it with `present_options` (Bug 2).
6. **Show progress:** emit `tool_start` immediately and stream text (2.5).

Targets (not guarantees): first visible feedback under 1s, p50 under 5s, p95 under 12s.

### Bug 2: food cards depend on parsing the reply text

Stop parsing text. Add a **Genie-only** tool (not on MCP, no side effects):

```
present_options(intro: str, dish_ids: list[str])   # 1 to 6 ids
```

- The handler keeps only IDs that appeared in tool results in this conversation, and fills card data from those results, never from the model.
- It emits `{"type": "cards", "items": [{dish_id, name, restaurant_id, restaurant, price, eta_min, diet, spice, allergens, open, opens_at}]}` and ends the turn with no further LLM call.
- `intro` is one sentence, with no dish names or prices.
- Store cards with the message so reload shows them.
- Fallback: if the model replies in plain text after a search, send cards for the top results of the last search.
- Delete `extractFoodCards()` and `stripDuplicateListText()`.

**Done when:** tests cover a paraphrased dish name, an invented ID, closed restaurants and page reload.

### Bug 3: one-turn ordering

Fixed by 2.1.

### Bug 4: polling instead of push

Add `GET /api/orders/stream` (SSE, cookie auth):

- Loop: read active and previously seen orders with a short database session, emit `order_status` on change, close the session, sleep until the next stage (cap 5s).
- Send a heartbeat comment every 15s. Set `Cache-Control: no-cache` and `X-Accel-Buffering: no`.
- Emit the final `DELIVERED` or `CANCELLED` state, then `idle`. The client must call `close()` on `idle`, or `EventSource` reconnects forever.
- On the client, update the tracker and add a short chat line ("Your order is out for delivery"). Open the stream on load and after placing. Remove `setInterval`.

**Done when:** with a high `SIM_SPEED`, all stages arrive without any call to `listOrders`, including after a refresh.

### Bug 5: Hinglish and Indian dish names in voice

Add `STT_PROVIDER` with `tiny.en` as fallback. Options:

| Option | Notes |
|---|---|
| Sarvam Saaras, `translit` mode (recommended to try first) | Romanised output, so the existing Latin-script constraint rules can work. https://docs.sarvam.ai |
| Groq `whisper-large-v3-turbo` | Multilingual, hosted. https://console.groq.com/docs/speech-text |
| faster-whisper `small`, int8 | Local, needs more CPU and RAM |

- Pass restaurant and dish names as key terms or prompt where supported.
- Say in the README that hosted STT sends audio to a third party.
- Record 30 Hinglish clips. Compare providers on word errors and on whether allergen, diet and budget were captured. Put the table in the README.

### Bug 6: `database is locked`

- Use Postgres in production.
- For local SQLite, on connect: `journal_mode=WAL`, `busy_timeout=5000`.
- One session per request or unit of work. **Never hold a transaction open across an LLM, TTS or network call**, or an SSE sleep.

**Done when:** a load test with 20 concurrent chats, polls and memory writes has no lock errors.

### Bug 7: no frontend tests

- **Vitest + Testing Library:** `OrderTracker` with missing arrays, cards (closed, allergen unknown), 409 conflict banner, numbered lists.
- **Playwright** with `LLM_PROVIDER=fake` (scripted replies), temporary database and test-only fixed clock: signup to delivered order, restaurant conflict, "no peanuts" then card add, expired preview, live tracking.
- Add a React error boundary so one component cannot blank the page.
- Generate TypeScript types from the OpenAPI schema (`openapi-typescript`), including Pydantic models for SSE events.
- CI: pytest, Vitest, build, Playwright.

### Bug 8: submission wiring

Covered by 2.2 to 2.4.

## 5. Regression guards for fixed bugs

| Past bug | Permanent guard |
|---|---|
| TTS key, header, timeout, silent fallback | Mock provider failures; log which engine answered; fallback order test |
| Autoplay `NotAllowedError` | Catch `play()` rejection, show "Tap to play" |
| `speechSynthesis` cancel then speak race | One speech queue module; test with a mocked API |
| Double VAD drops short words | Short-utterance audio fixtures; VAD in one place only |
| Voice socket torn down on re-render | Callbacks in refs; effect depends only on session ID; test a parent re-render |
| `av` `metadata_errors` crash | Pin versions; transcribe a sample file in CI |
| Text hidden until TTS starts | Test: text and cards render when TTS never resolves |
| Blank screen on Place Order | Required list fields default to `[]`; error boundary |
| Silent restaurant conflict | Playwright flow |
| Cards vanish when all closed | Fixed clock at 03:00 IST test |
| Numbered lists restart at 1 | Use `react-markdown` with images and links disabled; snapshot test |
| Frozen clock | Refuse to start in production if `FIXED_CLOCK_ISO` is set |
| `thought_signature` dropped | Fake provider asserts it is returned |
| MCP `ToolError` prefix | Unit test every error code through the real client |
| Bare `pytest` import error | In `pyproject.toml`: `[tool.pytest.ini_options]` with `pythonpath = ["."]`, `testpaths = ["backend/tests"]` |

## 6. UI revamp

Written from the UI description, so compare against screenshots as you go.

### 6.1 Layout

```
Desktop
┌ Genie            Chat · Orders · Profile ──────────────┐
│ [Pune] [Veg] [No peanuts] [Budget ₹500]  │  Your cart  │
│                                          │  items − +  │
│  conversation (max width ~720px)         │  total      │
│  cards / preview / tracker inline        │  [Checkout] │
│                                          │  (sticky)   │
│ [ type or speak...              mic  ↑ ] │             │
└──────────────────────────────────────────┴─────────────┘
Mobile: full-width chat; bar "2 items · ₹540 · View cart" opens a bottom sheet.
```

The page should not scroll as a whole. Only the message list and cart scroll.

### 6.2 Changes

- **Contrast:** white text on `#f97316` is about 2.8:1, too low to read comfortably. Use `#c2410c` (about 5.2:1) for filled buttons and user bubbles. Keep `#f97316` for icons and accents.
- **Constraint chips** (top): show what is enforced, including session ones. This makes the guardrails visible in a demo. Removing a profile rule opens Profile.
- **Empty state:** short greeting and 3 suggestion chips ("Spicy under ₹300", "My usual", "Quick dinner").
- **Progress:** replace rotating cooking words with real steps ("Searching restaurants ✓ · Checking allergens · Adding to cart"), keeping the shimmer on the current one.
- **Tool trace:** friendly one-line labels with duration; raw JSON behind a toggle. Keep it visible, as tool visibility is required.
- **Food cards:** dish and price first, then restaurant · rating · ETA. Drop prep time. One column on phones. Show "Contains: …" and "Allergen info unavailable"; hide "No listed allergens". Replace `Closed (open_hours)` with "Opens 10:00 AM". After adding, show a − 1 + stepper.
- **Veg marks:** use the familiar Indian green-dot and non-veg symbols, with a text label.
- **Preview card:** inline in chat where the user says yes. Show address, items, total, ETA, payment selector, "✓ Checked: veg, no peanuts", expiry countdown, **Confirm** and **Change**.
- **Cart:** drop the ₹0 tax row, keep "Free delivery", format with `en-IN`.
- **Orders:** own tab. In chat, show only the active order as a compact horizontal stepper with a large ETA.
- **Voice:** large state indicator, live transcript, clear Stop button.
- **Sign up:** two steps (account, then food preferences); diet as segmented buttons, allergens as chips.
- **MCP tokens:** show once, copy button, ready-made Cursor, Inspector and Claude Desktop snippets.
- **Accessibility:** labelled icon buttons, visible focus, `aria-live` for replies, 44px touch targets, respect `prefers-reduced-motion`.

**Done when:** it works at 360px and 1440px widths and passes an automated accessibility check with no serious issues.

## 7. Features not yet built

### 7.1 Group orders

The host owns the order, so "every cart and order belongs to one user" still holds. Keep the personal cart and MCP tools unchanged.

**Tables**
- `group_orders`: id, host_user_id, restaurant_id, share_token_hash, status (`OPEN`, `LOCKED`, `ORDERED`, `EXPIRED`), version, expires_at
- `group_members`: id, group_id, user_id (nullable), name, guest_token_hash, diet, allergens
- `group_items`: id, group_id, member_id, dish_id, quantity
- `confirmations`: add `kind` and `group_id`

**Flow**
1. Host picks a restaurant and gets `/g/{token}`.
2. A friend enters name, diet and allergies, and receives a guest token limited to that group.
3. The friend sees a filtered menu and adds items. Everyone sees updates over SSE.
4. Host locks, previews (per-person breakdown), confirms, places.

**Rules**
- Each item is checked against the member who added it.
- Guests edit only their own items; only the host previews and places.
- Other members never see someone's allergies.
- Any change bumps the version and voids the preview.
- Above ₹2,000 needs the second yes. Closed restaurants are rejected. Max 10 members, link expires in 2 hours.

**Tests:** guest cannot place; allergen blocked per member; cross-group access denied; change after preview invalidates it; expired link.

### 7.2 Time and weather suggestions

- `suggestions/context.py`: meal time in IST (breakfast 7–11, lunch 12–15, snacks 16–18, dinner 19–22, late 23–2) plus weather per city.
- Weather from Open-Meteo (no API key; check its usage terms). 1s timeout, 30-minute cache, silently skip on failure.
- Soft ranking only: rain favours soups and hot snacks, heat favours cold drinks. **Never filters, never overrides a request, diet or allergy.**
- `GET /api/suggestions` feeds the empty-state chips; Genie gets one context line.
- Inject the clock and weather client so tests are deterministic.

### 7.3 Full Hinglish

- Constraint words with negation **before or after**: "peanut nahi", "bina doodh", "moongphali se allergy hai".
- Also: "sirf veg", "jain hoon", "300 ke andar", "30 minute mein", "kam teekha".
- Yes: "haan", "haan order kar do". No: "nahi", "ruko". Do not treat "ok" or "theek hai" as a yes.
- Prompt: reply in the user's style, in Latin script.
- Add 15 Hinglish intents in a separate file and report them separately.
- Test "haan, but make it two": no order.

## 8. Final checklist

- [ ] No order is ever placed without a preview and a later yes
- [ ] All tests pass, frontend included
- [ ] Constraint and double-spend checks (3.1, 3.2) proven by tests
- [ ] Public repo, no secrets in history
- [ ] Live HTTPS URL; smoke script passes against it
- [ ] Real MCP client screenshot
- [ ] Fresh eval results in the README
- [ ] README states that opening hours are enforced (IST), so demo during opening hours
- [ ] README states that external MCP clients cannot prove the human said yes

**If time is short:** do section 2, then 3.1, 3.2 and Bug 2. Features in section 7 come last.
