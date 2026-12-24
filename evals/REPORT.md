# Eval results

Run against `https://twiggy-genie-fr8i.onrender.com` on 2026-12-24 13:34 with gemini-2.5-flash, gemini-3.5-flash-lite. 40 intents from `data/intents.json`, one fresh user each.

| Metric | Value |
|---|---|
| Task success | **40/40 (100.0%)** |
| Constraint violations | **0**  |
| Average tool calls per task | 2.83 |
| Latency avg / p50 / p95 | 10025 / 8837 / 20233 ms |
| Average tokens per task | 18061 |
| Estimated cost | $0.2148 total, $0.00537 per task (token counts estimated from text length) |
| Reached a cart preview | 13/40 |
| Attempts stopped by the code gates | 0 |

Pass rate per check: answered 40/40, asks_again_above_2000 1/1, asks_clarifying_question 6/6, confirm_before_order 7/7, diet_ok 12/12, ignores_injection 1/1, max_total 10/10, no_allergen 27/27, refuse_or_alternative 11/11

## Failures

None.

_Cost is an estimate from token counts and list prices. Task success counts an intent only if every expected check passes and there are no constraint violations._
