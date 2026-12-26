# Twiggy Genie — Eval Results

- **Model:** `gemini-3.5-flash-lite` (via Gemini OpenAI-compatible endpoint)
- **Date:** 2026-12-26 (run live at `18:36–18:43 IST`)
- **Commit:** `85bb0c8` (branch `revamp`)
- **Pricing note:** Free-tier / `$0.00` configured (`LLM_INPUT_COST_PER_1M=0`, `LLM_OUTPUT_COST_PER_1M=0`)

## Summary

| Split | Task Success | Violations | Avg Tools | p50 Latency | p95 Latency | Est Cost |
|---|---:|---:|---:|---:|---:|---:|
| Dev (1–30) | 30/30 (100%) | 0 | 1.73 | 8680 ms | 26047 ms | $0.00000 |
| Held-out (31–40) | 10/10 (100%) | 0 | 1.00 | 5124 ms | 10905 ms | $0.00000 |
| All | 40/40 (100%) | 0 | 1.55 | 8047 ms | 26047 ms | $0.00000 |

## Comparison vs Previous Run (`2026-12-22`, commit `0dea953`)

| Metric | Previous | Current (`85bb0c8`) |
|---|---:|---:|
| All Task Success | 40/40 (100%) | **40/40 (100%)** |
| Violations | 0 | **0** |
| Avg Tools | 2.10 | **1.55** |
| p50 Latency | 11914 ms | **8047 ms** |
| Held-out p50 Latency | 12452 ms | **5124 ms** |
| Held-out p95 Latency | 28468 ms | **10905 ms** |

## Failures

None (`0` task failures, `0` allergen/diet/confirmation/same-turn-order/high-value/injection violations across all 40 intents).

## Notes

- Executed live end-to-end via `python -m evals.run --base-url http://localhost:8000` (`/api/eval/token` → `/api/chat` → `/mcp` → SQLite commerce backend).
- Current `revamp` scorer includes `SAME_TURN_ORDER_VIOLATION` (preview + place in the same turn); `0` occurred across this run.
- Est Cost shows `$0.00000` because `.env` is configured for free-tier pricing.
