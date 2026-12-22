# Twiggy Genie — Eval Results

Run live evals with a configured OpenAI-compatible LLM in `.env`:

```bash
python -m evals.run --base-url http://localhost:8000
```

- **Dev split:** intents `1–30`
- **Held-out split:** intents `31–40` (do not tune prompts on these)
- **Constraint violations target:** `0`

_No live LLM API key was configured during initial build, so automated verification ran against the scripted fake LLM and deterministic commerce/MCP invariants in `pytest`._
