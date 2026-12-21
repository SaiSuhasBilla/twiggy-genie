# Twiggy Genie

Twiggy food-delivery backend, an MCP server that exposes it to AI assistants, and "Genie", Twiggy's own chat agent.

**Status: Phase 1 of 5** - data model, auth, search/menu with ETA, diet and allergen guardrails.
Carts and orders (Phase 2), the MCP server (Phase 3), the Genie agent and web UI (Phase 4) and evals (Phase 5) are still to come.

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

## What exists so far

| Endpoint | Purpose |
|---|---|
| `POST /api/auth/signup`, `POST /api/auth/login` | Account + profile (diet, allergens, city, address, budget) |
| `GET/PUT /api/me` | Read / update the profile |
| `POST /api/eval/token` | Fresh user + token for automated tests |
| `GET /api/restaurants` | Search: cuisine, dish keywords, veg, price, rating, ETA, spice, extra allergens |
| `GET /api/restaurants/{id}/menu` | Menu (optionally also the dishes the profile blocks, with reasons) |

The user's diet and allergens are applied on the server for every search and menu. Callers cannot switch them off.
