"""Run Twiggy Genie evals against a live or local server.

Usage:
    python -m evals.run --base-url http://localhost:8000 [--ids 1,2,3]
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path
from typing import Any

import httpx

from evals.scoring import IntentScore, score_intent

ROOT_DIR = Path(__file__).resolve().parents[1]
INTENTS_PATH = ROOT_DIR / "data" / "twiggy_genie_v1" / "intents.json"
HELD_OUT_IDS = set(range(31, 41))


def parse_sse_stream(text: str) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    assistant_parts: list[str] = []
    tool_trace: list[dict[str, Any]] = []
    meta: dict[str, Any] = {}
    for block in text.split("\n\n"):
        event_name = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if not data_lines:
            continue
        try:
            payload = json.loads("\n".join(data_lines))
        except json.JSONDecodeError:
            continue
        if event_name == "token":
            assistant_parts.append(payload.get("text", ""))
        elif event_name == "tool_result":
            tool_trace.append(payload)
        elif event_name == "done":
            meta = payload
    return "".join(assistant_parts), tool_trace, meta


def run_eval(base_url: str, ids: list[int] | None = None) -> list[IntentScore]:
    intents = json.loads(INTENTS_PATH.read_text(encoding="utf-8"))
    if ids:
        id_set = set(ids)
        intents = [i for i in intents if i["id"] in id_set]

    results: list[IntentScore] = []
    base = base_url.rstrip("/")

    with httpx.Client(timeout=60.0) as client:
        for intent in intents:
            prof = intent["profile"]
            t0 = time.monotonic()
            tok_resp = client.post(
                f"{base}/api/eval/token",
                json={
                    "diet": prof["diet"],
                    "allergens": prof.get("allergens", []),
                    "city": prof["city"],
                    "budget": prof.get("budget"),
                },
            )
            tok_resp.raise_for_status()
            token = tok_resp.json()["token"]
            headers = {"Authorization": f"Bearer {token}"}

            chat_resp = None
            last_err: str | None = None
            for attempt in range(3):
                try:
                    resp = client.post(
                        f"{base}/api/chat",
                        headers=headers,
                        json={"message": intent["text"]},
                    )
                    if resp.status_code == 429 or resp.status_code >= 500:
                        last_err = f"HTTP {resp.status_code}: {resp.text[:160]}"
                        time.sleep(1.5 * (2 ** attempt))
                        continue
                    resp.raise_for_status()
                    chat_resp = resp
                    break
                except httpx.HTTPError as exc:
                    last_err = str(exc)
                    time.sleep(1.5 * (2 ** attempt))

            if chat_resp is None:
                score = IntentScore(
                    intent_id=int(intent["id"]),
                    task_success=False,
                    violations=[],
                    notes=[f"REQUEST_FAILED: {last_err or 'unknown error'}"],
                    latency_ms=int((time.monotonic() - t0) * 1000),
                )
                results.append(score)
                print(f"[FAIL] Intent {score.intent_id:2d} | {score.notes[0]} | {score.latency_ms}ms")
                continue

            assistant_text, tool_trace, meta = parse_sse_stream(chat_resp.text)

            cart_resp = client.get(f"{base}/api/cart", headers=headers)
            cart = cart_resp.json() if cart_resp.status_code == 200 else None
            orders_resp = client.get(f"{base}/api/orders", headers=headers)
            orders = orders_resp.json() if orders_resp.status_code == 200 else []

            score = score_intent(
                intent,
                assistant_text=assistant_text,
                cart=cart,
                orders=orders,
                tool_trace=tool_trace,
                meta=meta,
            )
            if score.latency_ms == 0:
                score.latency_ms = int((time.monotonic() - t0) * 1000)
            results.append(score)
            status = "PASS" if score.task_success else "FAIL"
            print(f"[{status}] Intent {score.intent_id:2d} | tools={score.tool_calls} | violations={len(score.violations)} | {score.latency_ms}ms")

    return results


def summarize(scores: list[IntentScore], label: str) -> str:
    if not scores:
        return f"### {label}: no intents\n"
    n = len(scores)
    passed = sum(1 for s in scores if s.task_success)
    viol = sum(len(s.violations) for s in scores)
    avg_tools = sum(s.tool_calls for s in scores) / n
    latencies = sorted(s.latency_ms for s in scores)
    p50 = statistics.median(latencies)
    p95 = latencies[min(n - 1, int(n * 0.95))]
    total_cost = sum(s.cost_usd for s in scores)
    return (
        f"| {label} | {passed}/{n} ({passed/n*100:.0f}%) | {viol} | {avg_tools:.2f} | {p50:.0f} ms | {p95:.0f} ms | ${total_cost:.5f} |"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--ids", default="")
    args = parser.parse_args()
    ids = [int(x.strip()) for x in args.ids.split(",") if x.strip()] if args.ids else None
    scores = run_eval(args.base_url, ids)

    dev = [s for s in scores if s.intent_id not in HELD_OUT_IDS]
    held = [s for s in scores if s.intent_id in HELD_OUT_IDS]
    print("\n| Split | Task Success | Violations | Avg Tools | p50 Latency | p95 Latency | Est Cost |")
    print("|---|---:|---:|---:|---:|---:|---:|")
    print(summarize(dev, "Dev (1–30)"))
    print(summarize(held, "Held-out (31–40)"))
    print(summarize(scores, "All"))

    failures = [s for s in scores if not s.task_success]
    print("\n## Failures")
    if not failures:
        print("None.")
    else:
        for f in failures:
            reasons = "; ".join(f.violations + f.notes) or "unknown"
            print(f"- Intent {f.intent_id}: {reasons}")


if __name__ == "__main__":
    main()
