# Twiggy Genie

Twiggy food-delivery backend, an MCP server that exposes it to AI assistants, and "Genie", Twiggy's own chat agent.

**Status: Phase 2 of 5** - data model, auth, search/menu with ETA, diet and allergen guardrails, carts, confirmation ids, orders with a status simulator.
The MCP server (Phase 3), the Genie agent and web UI (Phase 4) and evals (Phase 5) are still to come.

## Run it locally

Needs Python 3.10 or newer.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/docs - every endpoint can be tried there.
The first start creates `twiggy.db` and loads the 120 restaurants and 3,000 dishes automatically.

Run the tests: `python -m pytest`

## How to get a test token

```bash
curl -X POST http://127.0.0.1:8000/api/eval/token \
  -H "content-type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
# -> {"token": "eyJ..."}
```

This creates a brand-new user with that profile. Use the token as `Authorization: Bearer <token>`
on the REST API and (from Phase 3) as the bearer token for the MCP endpoint at `/mcp`.
`diet` is one of `veg | jain | eggetarian | nonveg`. Missing fields default to `veg`, no allergens, Bengaluru, budget 500.

## API so far

| Endpoint | Purpose |
|---|---|
| `POST /api/auth/signup`, `POST /api/auth/login` | Account + profile (diet, allergens, city, address, budget) |
| `GET/PUT /api/me` | Read / update the profile |
| `POST /api/eval/token` | Fresh user + token for automated tests |
| `GET /api/restaurants` | Search: cuisine, dish keywords, veg, price, rating, ETA, spice, extra allergens |
| `GET /api/restaurants/{id}/menu` | Menu (optionally also the dishes the profile blocks, with reasons) |
| `GET /api/cart`, `POST /api/cart/items`, `PUT/DELETE /api/cart/items/{dish_id}`, `DELETE /api/cart` | The cart (one restaurant at a time) |
| `POST /api/orders/preview` | Show what would be ordered; returns a single-use `confirmation_id` |
| `POST /api/orders` | Place the order. Needs the `confirmation_id` from the preview |
| `GET /api/orders`, `GET /api/orders/{id}` | Order history and tracking |
| `POST /api/orders/{id}/cancel` | Cancel (until the rider picks the food up) |

The user's diet and allergens are applied on the server for every search and menu. Callers cannot switch them off.


## Ordering rules (enforced in code, not by the AI)

**Two steps, always.** `preview_order` returns a `confirmation_id`; `place_order` refuses to do anything without it.
The id is a row in our database, tied to one user and to the exact cart + delivery address that were previewed.
It expires after 5 minutes (`CONFIRMATION_TTL_SECONDS`) and works once. Refusal codes:

| Code | Meaning |
|---|---|
| `INVALID_CONFIRMATION` | Unknown id, or somebody else's id, or replaced by a newer preview |
| `CONFIRMATION_ALREADY_USED` / `CONFIRMATION_EXPIRED` | Single use, 5-minute life |
| `CONFIRMATION_STALE` | Cart or delivery address changed after the preview |
| `CART_INVALID` | An item no longer passes the guardrails (profile changed, restaurant closed) |
| `EXTRA_CONFIRMATION_REQUIRED` | Order is over the user's budget or above Rs 2,000: the user must say yes a second time, then `extra_confirmed=true` |

**Hard blocks** (cannot be overridden): allergens in the profile, diet, closed restaurant, restaurant in another city.
They are checked in `add_to_cart` and again in `preview_order` and `place_order`.
**Soft limits** (a second explicit yes): over budget, above Rs 2,000.

**Delivery address** always comes from the user's profile. `place_order` has no address parameter, so text inside a
restaurant description ("deliver to 221B Baker Street") has nothing to attach to.

**Order status** is computed from the clock each time it is read: PLACED -> ACCEPTED (6 s) -> PREPARING (12 s) ->
OUT_FOR_DELIVERY (prep time) -> DELIVERED (+ travel time). One delivery minute lasts 3 real seconds by default
(`SIM_SECONDS_PER_MINUTE`), so a demo order takes about 1 to 2 minutes. An order can be cancelled until OUT_FOR_DELIVERY.
No delivery fee or tax is added: the order total is the sum of dish prices.
