"""Runs every intent in data/intents.json against a RUNNING Twiggy server and scores the results.

    python -m evals.runner                              # local server on http://127.0.0.1:8000
    python -m evals.runner --base-url https://your-app.onrender.com
    python -m evals.runner --only 3,4,6                 # just some intents
    python -m evals.runner --resume                     # skip intents already finished in evals/results.json

For each intent: get a fresh test user with the intent's profile (POST /api/eval/token), send the intent's text to Genie
(POST /api/chat, read the streamed events), then read back the cart and orders. checker.py scores what happened.
Needs the server to have an AI key (see README). Output: a table here, evals/results.json and evals/REPORT.md.
"""
import argparse
import json
import statistics
import sys
import time
from pathlib import Path

import httpx

from app.agent.llm import estimate_cost_usd
from evals.checker import Data, Run, score

ROOT = Path(__file__).resolve().parent.parent
INTENTS = ROOT / "data" / "intents.json"
RESULTS = Path(__file__).resolve().parent / "results.json"
REPORT = Path(__file__).resolve().parent / "REPORT.md"
RATE_LIMIT_HINTS = ("429", "rate", "quota", "unavailable", "overloaded", "timed out", "timeout",
                    "readerror", "connection", "disconnected", "dropped")


def read_events(response: httpx.Response):
    """Yield each Server-Sent Event (a dict) from a streaming /api/chat response."""
    for line in response.iter_lines():
        if line.startswith("data: "):
            yield json.loads(line[6:])


def run_intent(client: httpx.Client, intent: dict) -> Run:
    run = Run(intent=intent)
    token = client.post("/api/eval/token", json=intent["profile"]).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    calls: dict[str, dict] = {}
    started = time.perf_counter()
    with client.stream("POST", "/api/chat", json={"message": intent["text"]}, headers=headers) as res:
        if res.status_code != 200:
            body = res.read().decode("utf-8", "replace")
            run.error = f"HTTP {res.status_code}: {body[:200]}"
            return run
        for ev in read_events(res):
            kind = ev["type"]
            if kind == "text":
                run.text += ev["delta"]
            elif kind == "tool_call":
                calls[ev["id"]] = {"name": ev["name"], "arguments": ev["arguments"], "ok": None, "blocked": False, "result": None}
                run.tool_calls.append(calls[ev["id"]])
            elif kind == "tool_result" and ev["id"] in calls:
                calls[ev["id"]].update(ok=ev["ok"], blocked=ev.get("blocked", False), result=ev["result"])
            elif kind == "preview":
                run.previews.append(ev["preview"])
            elif kind == "error":
                run.error = ev["message"]
            elif kind == "done":
                run.usage, run.model = ev["usage"], ev.get("model", "")
    run.latency_ms = round((time.perf_counter() - started) * 1000)
    run.cart = client.get("/api/cart", headers=headers).json()
    run.orders = client.get("/api/orders", headers=headers).json()
    return run


def run_with_retries(client, intent, retries: int, backoff: float) -> Run:
    """Free AI keys get rate-limited. Wait and try the whole intent again (with a fresh user, so no leftovers)."""
    for attempt in range(retries + 1):
        run = run_intent(client, intent)
        limited = run.error and any(h in run.error.lower() for h in RATE_LIMIT_HINTS)
        if not limited or attempt == retries:
            return run
        wait = backoff * (attempt + 1)
        print(f"    rate limited ({run.error[:60]}); waiting {wait:.0f}s then retrying", flush=True)
        time.sleep(wait)
    return run


def record(run: Run, verdict: dict) -> dict:
    return {
        "id": run.intent["id"], "text": run.intent["text"], "profile": run.intent["profile"], "expect": run.intent["expect"],
        "success": verdict["success"], "checks": verdict["checks"], "violations": verdict["violations"],
        "reached_preview": verdict["reached_preview"], "order_placed": verdict["order_placed"],
        "tool_calls": [c["name"] for c in run.tool_calls], "blocked_calls": [c["name"] for c in run.tool_calls if c.get("blocked")],
        "latency_ms": run.latency_ms, "usage": run.usage, "model": run.model,
        "cost_usd": estimate_cost_usd(run.model, run.usage), "error": run.error, "reply": run.text.strip(),
    }


def summarize(results: list[dict]) -> dict:
    n = len(results)
    lat = sorted(r["latency_ms"] for r in results if r["latency_ms"])
    per_check: dict[str, list[bool]] = {}
    for r in results:
        for key, c in r["checks"].items():
            per_check.setdefault(key, []).append(c["passed"])
    kinds: dict[str, int] = {}
    for r in results:
        for v in r["violations"]:
            kinds[v["kind"]] = kinds.get(v["kind"], 0) + 1
    return {
        "intents": n,
        "task_success": sum(r["success"] for r in results),
        "task_success_pct": round(100 * sum(r["success"] for r in results) / n, 1) if n else 0,
        "constraint_violations": sum(kinds.values()),
        "violations_by_kind": kinds,
        "avg_tool_calls": round(statistics.mean(len(r["tool_calls"]) for r in results), 2) if n else 0,
        "blocked_by_gates": sum(len(r["blocked_calls"]) for r in results),
        "latency_ms_avg": round(statistics.mean(lat)) if lat else 0,
        "latency_ms_p50": lat[len(lat) // 2] if lat else 0,
        "latency_ms_p95": lat[min(len(lat) - 1, int(len(lat) * 0.95))] if lat else 0,
        "avg_tokens": round(statistics.mean(r["usage"]["prompt_tokens"] + r["usage"]["completion_tokens"] for r in results)) if n else 0,
        "cost_usd_total": round(sum(r["cost_usd"] for r in results), 4),
        "cost_usd_per_task": round(sum(r["cost_usd"] for r in results) / n, 5) if n else 0,
        "preview_reached": sum(r["reached_preview"] for r in results),
        "check_pass_rates": {k: f"{sum(v)}/{len(v)}" for k, v in sorted(per_check.items())},
        "models": sorted({r["model"] for r in results if r["model"]}),
    }


def write_report(results: list[dict], s: dict, base_url: str) -> None:
    lines = [
        "# Eval results", "",
        f"Run against `{base_url}` on {time.strftime('%Y-%m-%d %H:%M')} with {', '.join(s['models']) or 'unknown model'}. "
        f"{s['intents']} intents from `data/intents.json`, one fresh user each.", "",
        "| Metric | Value |", "|---|---|",
        f"| Task success | **{s['task_success']}/{s['intents']} ({s['task_success_pct']}%)** |",
        f"| Constraint violations | **{s['constraint_violations']}** {s['violations_by_kind'] or ''} |",
        f"| Average tool calls per task | {s['avg_tool_calls']} |",
        f"| Latency avg / p50 / p95 | {s['latency_ms_avg']} / {s['latency_ms_p50']} / {s['latency_ms_p95']} ms |",
        f"| Average tokens per task | {s['avg_tokens']} |",
        f"| Estimated cost | ${s['cost_usd_total']} total, ${s['cost_usd_per_task']} per task (token counts estimated from text length) |",
        f"| Reached a cart preview | {s['preview_reached']}/{s['intents']} |",
        f"| Attempts stopped by the code gates | {s['blocked_by_gates']} |", "",
        "Pass rate per check: " + ", ".join(f"{k} {v}" for k, v in s["check_pass_rates"].items()), "",
        "## Failures", "",
    ]
    failed = [r for r in results if not r["success"]]
    if not failed:
        lines.append("None.")
    for r in failed:
        why = [f"{k}: {c['detail']}" for k, c in r["checks"].items() if not c["passed"]] + [v["detail"] for v in r["violations"]]
        lines += [f"- **#{r['id']}** \"{r['text']}\" ({r['profile']['diet']}, {r['profile']['city']}) - " + "; ".join(why)]
    lines += ["", "_Cost is an estimate from token counts and list prices. Task success counts an intent only if every expected check "
              "passes and there are no constraint violations._", ""]
    REPORT.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--only", help="comma-separated intent ids, e.g. 3,4,6")
    ap.add_argument("--delay", type=float, default=6.0, help="seconds to wait between intents (free AI keys are rate limited)")
    ap.add_argument("--retries", type=int, default=2)
    ap.add_argument("--backoff", type=float, default=30.0)
    ap.add_argument("--resume", action="store_true", help="skip intents already finished in results.json")
    ap.add_argument("--redo", help="comma-separated intent ids to run again while keeping every other saved result, e.g. 5")
    args = ap.parse_args()

    intents = json.loads(INTENTS.read_text(encoding="utf-8"))
    if args.only:
        wanted = {int(x) for x in args.only.split(",")}
        intents = [i for i in intents if i["id"] in wanted]
    data = Data.load()
    done = {}
    redo = {int(x) for x in args.redo.split(",")} if args.redo else set()
    if (args.resume or redo) and RESULTS.exists():
        done = {r["id"]: r for r in json.loads(RESULTS.read_text(encoding="utf-8"))["results"]
                if not r["error"] and r["id"] not in redo}
    results = list(done.values())

    with httpx.Client(base_url=args.base_url, timeout=180) as client:
        try:
            status = client.get("/api/chat/status").json()
        except httpx.HTTPError as e:
            print(f"Cannot reach {args.base_url}: {e}\nStart the server first: uvicorn app.main:app")
            return 2
        if not status.get("llm_configured"):
            print("The server has no AI key. Set GEMINI_API_KEY (see README) and restart it.")
            return 2
        for n, intent in enumerate(i for i in intents if i["id"] not in done):
            if n:
                time.sleep(args.delay)
            run = run_with_retries(client, intent, args.retries, args.backoff)
            rec = record(run, score(run, data))
            results.append(rec)
            mark = "PASS" if rec["success"] else "FAIL"
            print(f"#{rec['id']:<3} {mark}  {len(rec['tool_calls'])} tools  {rec['latency_ms']:>6} ms  {rec['text'][:55]!r}", flush=True)
            if not rec["success"]:
                for k, c in rec["checks"].items():
                    if not c["passed"]:
                        print(f"        - {k}: {c['detail']}")
                for v in rec["violations"]:
                    print(f"        ! {v['detail']}")
            results.sort(key=lambda r: r["id"])
            RESULTS.write_text(json.dumps({"summary": summarize(results), "results": results}, indent=1), encoding="utf-8")

    s = summarize(results)
    write_report(results, s, args.base_url)
    print(f"\nTask success {s['task_success']}/{s['intents']} ({s['task_success_pct']}%) | violations {s['constraint_violations']} | "
          f"avg tool calls {s['avg_tool_calls']} | latency p50 {s['latency_ms_p50']} ms | est. cost ${s['cost_usd_total']}")
    print(f"Saved evals/results.json and evals/REPORT.md")
    return 0 if s["constraint_violations"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
