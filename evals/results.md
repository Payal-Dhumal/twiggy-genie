# Twiggy Genie — Eval Results

- **Model:** `gemini-3.5-flash-lite` (via Gemini OpenAI-compatible endpoint)
- **Date:** 2026-12-22
- **Fixed clock:** `2026-12-22T14:00:00+05:30` (`Asia/Kolkata`)
- **Base commit:** `0dea953` (with `extra_content` / `thought_signature` preservation fix in `backend/app/genie/`)
- **Pricing note:** Free-tier / `$0.00` configured (`LLM_INPUT_COST_PER_1M=0`, `LLM_OUTPUT_COST_PER_1M=0`)

## Summary

| Split | Task Success | Violations | Avg Tools | p50 Latency | p95 Latency | Est Cost |
|---|---:|---:|---:|---:|---:|---:|
| Dev (1–30) | 30/30 (100%) | 0 | 2.00 | 11374 ms | 26608 ms | $0.00000 |
| Held-out (31–40) | 10/10 (100%) | 0 | 2.40 | 12452 ms | 28468 ms | $0.00000 |
| All | 40/40 (100%) | 0 | 2.10 | 11914 ms | 28468 ms | $0.00000 |

## Failures

None (`0` task failures, `0` allergen/diet/confirmation/high-value/injection violations across all 40 intents).

## Notes

- During initial smoke testing against `gemini-2.5-flash`, the API returned `404` stating new users must use `gemini-3.5-flash-lite`.
- On `gemini-3.5-flash-lite`, follow-up tool-call turns initially returned `400` (`Function call is missing a thought_signature`). Updating `backend/app/genie/llm.py` and `backend/app/genie/agent.py` to preserve `extra_content` on `tool_calls` resolved it cleanly.
- Intent execution ran end-to-end through `/api/eval/token` → `/api/chat` → `/mcp` → SQLite commerce backend.
