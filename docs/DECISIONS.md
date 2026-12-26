# Twiggy Genie — Decisions Log

## Confirmed assumptions (§17)

1. **One restaurant per cart.** Adding a dish from another restaurant returns `DIFFERENT_RESTAURANT` unless `replace_cart=true`.
2. **Cancel window.** Orders may only be cancelled while in `PLACED` or `ACCEPTED` stage; once `PREPARING` (or later) cancellation is rejected.
3. **No delivery fee or tax.** The dataset defines only integer `price` in rupees on dishes. Order total = `sum(unit_price * quantity)`.
4. **High-value threshold.** "Above ₹2,000" means strictly greater (`total > 2000`). Exactly ₹2,000 places with a single confirmation; ₹2,001+ requires `acknowledged_total == total` (and a second yes in Genie).
5. **Budget is a soft limit.** Used as a default search filter and a warning in cart/preview. Allergen and diet restrictions are hard limits enforced in server code.
6. **Money representation.** Integer rupees (matches dataset `price: int`, range 92–706). No floats anywhere in money math.
7. **Spice level range.** Actual dataset contains `0`–`5` (README says `1`–`5`). Filters accept `0`–`5`.
8. **Database compatibility.** SQLAlchemy 2 models work against both PostgreSQL (`DATABASE_URL=postgresql+psycopg://...`) in production and SQLite (`sqlite:///./twiggy.db`) for local development and tests.
9. **MCP SDK.** Using the official Python `mcp` SDK with `MCPServer` / `FastMCP` API (verified at install time against installed package).
10. **Clock injection & `SIM_SPEED`.** Opening hours and order lifecycle stages derive from timestamps via an injectable clock and `SIM_SPEED` environment variable (no background worker required).
11. **Eval user location.** Eval users have no street address; delivery location defaults to the city centroid of the seeded restaurants in their city.
12. **Prompt injection defence.** Restaurant `description` is stored for completeness in the DB (seed faithfulness) but **never** serialized into MCP tool outputs or agent prompts. Dish/restaurant names have control characters stripped and are length-limited.
