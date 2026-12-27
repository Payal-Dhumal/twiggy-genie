# Twiggy Genie — Eval Results

- **Model:** `gemini-3.5-flash-lite` (via Gemini OpenAI-compatible endpoint)
- **Date:** `2026-12-27` (run live at `17:32–17:37 IST`)
- **Base commit:** `048cb4d` + local audit fixes (`validate_city`, `jain_only`, live forced-text streaming, `suggestion_context`, `evals/run.py` token/cost reporting)
- **Cost / pricing note:** **Unknown** — `.env` has `LLM_INPUT_COST_PER_1M=0.0` and `LLM_OUTPUT_COST_PER_1M=0.0`, so dollar cost is not reported as `$0.00`. Raw token totals are recorded below so actual cost can be computed once paid-tier rates are configured.

## Summary

| Split | Task Success | Violations | Avg Tools | p50 Latency | p95 Latency | Tokens (in / out) | Est Cost |
|---|---:|---:|---:|---:|---:|---:|---:|
| Dev (1–30) | 30/30 (100%) | 0 | 1.53 | 5124 ms | 14703 ms | 239,623 / 3,289 | Unknown (rates=0) |
| Held-out (31–40) | 10/10 (100%) | 0 | 1.50 | 8984 ms | 13125 ms | 68,540 / 830 | Unknown (rates=0) |
| All | 40/40 (100%) | 0 | 1.52 | 5264 ms | 14703 ms | 308,163 / 4,119 | Unknown (rates=0) |

## Comparison vs Previous Runs

| Metric | `2026-12-22` (`0dea953`) | `2026-12-26` (`85bb0c8`) | `2026-12-27` (latest) |
|---|---:|---:|---:|
| All Task Success | 40/40 (100%) | 40/40 (100%) | **40/40 (100%)** |
| Violations | 0 | 0 | **0** |
| Avg Tools | 2.10 | 1.55 | **1.52** |
| p50 Latency | 11914 ms | 8047 ms | **5264 ms** |
| p95 Latency | 28468 ms | 26047 ms | **14703 ms** |
| Tokens (in / out) | _(not logged)_ | _(not logged)_ | **308,163 / 4,119** |
| Est Cost | _(rates=0)_ | _(rates=0)_ | **Unknown (rates=0)** |

## Failures & Run Variance

- **Latest run (`17:32–17:37 IST`):** None (`0` task failures, `0` allergen/diet/confirmation/same-turn-order/high-value/injection violations across all 40 intents).
- **Earlier same-day run (`17:26–17:30 IST`, prior to token-count logging):** `38/40 (95%)`, `0` violations (Dev `29/30`, Held-out `9/10`, avg tools `1.35`, p50 `5094 ms`, p95 `11686 ms`). Both failures were LLM phrasing variability on the empty-cart clarifying-question archetype (`"make it two"`):
  - Intent 25: `Expected clarifying question ('?')`
  - Intent 32: `Expected clarifying question ('?')`

## Notes

- Executed live end-to-end against an isolated temporary SQLite database via `python -m evals.run --base-url http://127.0.0.1:8765` (`/api/eval/token` → `/api/chat` → `/mcp` → SQLite commerce backend), with zero real customer orders.
- Scorer includes `SAME_TURN_ORDER_VIOLATION` (`preview_order` + `place_order` in the same turn); `0` occurred in either run.
- To print a dollar estimate on future runs, set `LLM_INPUT_COST_PER_1M` and `LLM_OUTPUT_COST_PER_1M` in `.env` to your active model's published rates.
