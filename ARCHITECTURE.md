# Twiggy + Genie: architecture

One FastAPI app serves four things: the **Commerce API** (`/api/...`), the **MCP server** (`/mcp`), the **Genie chat
endpoints** (`/api/chat`, ...) and the **web page** (`/`). One database (SQLite locally, Neon Postgres in production).

```
 Browser (static/ HTML+JS) ──/api/chat (SSE)──▶ Genie agent loop ──MCP over HTTP──▶ /mcp  ┐
 Claude Desktop / Inspector ───────────────────────────────────────MCP over HTTP──▶ /mcp  ├▶ services ▶ DB
 curl, /docs ──────────────────────────────────────────/api/cart, /api/orders...───────────┘  (cart.py, orders.py,
                                                                                               catalog.py, policy.py)
```

## The core idea: one set of rules, enforced in code

REST routes and MCP tools are thin wrappers over the **same service functions** (`catalog.py`, `cart.py`, `orders.py`).
All safety rules live in those services and in `policy.py`, so there is no way to reach the database that skips them.
Genie is simply another MCP client, so it gets exactly the guarantees an outside assistant gets.

## Layers of protection (a request has to pass every one)

| Layer | Where | What it stops |
|---|---|---|
| Server rules | `policy.py`, `cart.py`, `orders.py` | Allergen or diet violations, closed restaurants, wrong city, unknown dishes, bad quantities |
| Confirmation id | `orders.py` | Placing an order that was never previewed, a stale or reused preview, a preview for a different cart |
| Spending limit | `orders.py` | Orders over the budget or above Rs 2,000 without a second explicit yes (`extra_confirmed`) |
| Agent gates | `agent/gates.py` | The model placing an order in the same turn as the preview, without a real "yes", or with an invented id |
| Data cleaning | `safety.py`, `agent/gates.clean_result` | Instructions hidden in restaurant descriptions (removed server-side and again before the model sees them) |
| Model prompt | `agent/prompt.py` | Behaviour and tone only. Nothing important depends on the model obeying it |

**Hard blocks vs soft limits.** Allergen, diet, closed restaurant and wrong city can never be overridden by anyone.
Over budget or above Rs 2,000 are soft: allowed after a second, separate yes.

## Why the confirmation id lives in code

The model reads untrusted text (restaurant names, descriptions, user input), so anything the model "promises" can be
talked out of it. A confirmation id is a database row created only by `preview_order`. It is bound to
the user, to a hash of the exact cart (dishes, quantities, prices, delivery address) and to a 5-minute expiry, and it is
consumed by one atomic `UPDATE ... WHERE used = false`. Changing the cart deletes unused ids. So `place_order` simply
cannot succeed unless a real preview of this exact cart happened, however the model was persuaded.
`place_order` also has **no address parameter**: the delivery address always comes from the profile, which removes the
"deliver it to this other address" injection entirely.

## How Genie decides to ask or act

The decision is the model's, guided by a short policy in the system prompt (`prompt.py`): act when there is anything to
search on (a dish, cuisine, mood, budget, time) and fill gaps with profile defaults while stating the assumptions; ask
**one** question, with 2-3 concrete options, only when there is nothing to go on ("something nice") or the reference is
unclear ("make it two" with an empty cart). It never asks for what the profile already says. What is *not* left to the
model is whether an order is placed: that is decided by the gates above.

## Agent loop (`agent/genie.py`)

1. The user's message arrives at `POST /api/chat` with their bearer token. The chat session is kept on the server and is
   bound to that user (a browser cannot forge history or "the user said yes").
2. Genie connects to `/mcp` with the same token, lists the tools and calls the model (Gemini `gemini-3.6-flash`, then a lighter Gemini model, then Groq; a provider that is rate limited is skipped for 60 seconds).
3. Each tool call goes through `gates.check_call` first, then the MCP server. Results are cleaned and sent back.
4. Events (text, tool call, tool result, cart preview, order, cart changed) stream to the browser as Server-Sent Events.
5. The loop stops after 8 steps. If a turn fails half-way, the history is cut back so it never holds a dangling tool call.

Preferences ("remember that I like less oil") are saved by code from the user's own words, never by the model.

## Order lifecycle

PLACED, ACCEPTED, PREPARING, OUT_FOR_DELIVERY, DELIVERED. The status is **computed from the clock** when read (one
delivery minute = 3 real seconds), so there is no background worker to keep alive on a free host. Cancel works until
OUT_FOR_DELIVERY. `GET /api/orders/{id}/stream` pushes changes live.

## Data model

`User` (profile: diet, allergens, city, budget, address), `Restaurant`, `Dish` (seeded from `data/`), `CartItem`,
`Confirmation`, `Order` + `OrderItem` (price snapshot), `Preference`.

## Evals

`evals/runner.py` drives a running server over HTTP (so it works on the live link too): one fresh user per intent, the intent's
text sent to `/api/chat`, then the cart and orders read back. `evals/checker.py` judges the result with its own copy of the diet
and allergen rules, read from the raw data, so it does not share code with the guards it is testing. `evals/journeys.py` adds 11 multi-turn conversations that go through yes, order placed, cancel and the second yes above Rs 2,000. It reports task success,
constraint violations, tool calls, latency and cost. Tests in `tests/test_evals.py` feed it deliberately bad runs to prove it fails
when it should.

## Deployment

Render free web service (Singapore) plus Neon Postgres; `render.yaml` describes it. Tables are created and the dataset is
loaded on first start. A keep-alive ping on `/api/health` stops the free plan sleeping.

## Trade-offs

- **Rules in code, not in the prompt.** A small model that sometimes ignores instructions is safe, because the server and the
  gates refuse unsafe actions. The cost is that the model sometimes gets a refusal it has to explain.
- **Order status computed from the clock** instead of a background worker: nothing to keep alive on a free host, but status is
  approximate and one delivery minute is simulated as 3 seconds.
- **Genie is an MCP client of its own server** (over loopback HTTP). It proves the tools work for any client and shares every
  guarantee, at the price of one extra network hop per tool call.
- **Server-side chat sessions in memory:** simple and cannot be forged by the browser, but they do not survive a restart or
  several server copies. A database table would fix that.
- **Postgres on Neon, free web host:** no money, but cold starts and rate limits; a keep-alive ping and a model fallback chain cover them.
- **Vanilla JS front end:** no build step and easy to read, with less structure than a framework would give.

## Known limits

- Tests of agent behaviour use a scripted model; real-model quality is measured by the eval script (`evals/`). Its reply-text checks are keyword based.
- Chat sessions live in server memory: a restart ends open chats (orders and carts are safe in the database).
- Free-tier model APIs are rate limited; Genie retries once and falls back to the second provider.
