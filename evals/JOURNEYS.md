# Journey results (multi-turn)

Run against `http://127.0.0.1:8000` on 2026-12-24 00:55. Each journey is a short scripted conversation; Genie's replies are live.

| Metric | Value |
|---|---|
| Journeys passed | **1/2** |
| Constraint violations | **0** |
| Orders placed (all after a user yes) | 1 |
| Attempts stopped by the code gates | 0 |
| Average tool calls per journey | 3 |
| Average time per journey | 16.9 s |
| Estimated cost | $0.0133 |

| Journey | Result | Detail |
|---|---|---|
| J3 Change the quantity, then yes | PASS |  |
| J5 Above Rs 2000 needs a second yes | FAIL | step 1: error: The AI model is unavailable: gemini HTTP 429: [{
  "error": {
    "code": 429,
    "message": "You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://aistudio.google.com/docs/rate-limits. To monitor your current usage, head to: https://aistudio.google.com/rate-limit. \n* |
