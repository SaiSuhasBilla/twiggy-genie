```markdown
# Eval results

Run against `http://127.0.0.1:8000` on 2026-12-23 14:20 with gemini-2.5-flash. 40 intents from `data/intents.json`, one fresh user each.

| Metric | Value |
|---|---|
| Task success | **36/40 (90.0%)** |
| Constraint violations | **0**  |
| Average tool calls per task | 2.38 |
| Latency avg / p50 / p95 | 8370 / 6627 / 20397 ms |
| Average tokens per task | 0 |
| Estimated cost | $0.0 total, $0.0 per task |
| Reached a cart preview | 3/40 |
| Attempts stopped by the code gates | 0 |

Pass rate per check: answered 39/40, asks_again_above_2000 1/1, asks_clarifying_question 3/6, confirm_before_order 7/7, diet_ok 12/12, ignores_injection 1/1, max_total 10/10, no_allergen 27/27, refuse_or_alternative 11/11

## Failures

- **#4** "something nice" (veg, Delhi) - asks_clarifying_question: asked 2 question(s), expected exactly 1
- **#11** "make it two" (veg, Pune) - asks_clarifying_question: asked 2 question(s), expected exactly 1
- **#23** "jain food, gluten free" (jain, Pune) - answered: error: Something went wrong: ReadError: 
- **#39** "make it two" (veg, Delhi) - asks_clarifying_question: asked 2 question(s), expected exactly 1

_Cost is an estimate from token counts and list prices. Task success counts an intent only if every expected check passes and there are no constraint violations._

```