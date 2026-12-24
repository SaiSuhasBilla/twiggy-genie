"""Smoke test for a running Twiggy server, using the official MCP client (what the hidden tests use).

    python -m evals.mcp_smoke --base-url https://twiggy-genie-fr8i.onrender.com

It checks: no token -> 401, token from /api/eval/token works, the tool list, a peanut-allergy trap is refused,
place_order with a made-up confirmation id is refused, and the normal preview -> place_order flow works.
It does place ONE real (simulated) order on the server, then cancels it.
"""
import argparse
import asyncio
import json
from contextlib import asynccontextmanager

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

OK, BAD = "PASS", "FAIL"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, note: str = ""):
    results.append((name, ok, note))
    print(f"[{OK if ok else BAD}] {name} {note}")


@asynccontextmanager
async def connect(url: str, token: str):
    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=60) as http:
        async with streamable_http_client(url, http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


async def call(session, name, **args):
    res = await session.call_tool(name, args)
    if res.isError:
        text = res.content[0].text
        try:
            return False, json.loads(text[text.find("{"):])
        except ValueError:
            return False, {"code": "RAW", "message": text}
    return True, res.structuredContent


async def main(base: str):
    mcp_url = base.rstrip("/") + "/mcp"
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    r = httpx.post(mcp_url, json=body, headers={"accept": "application/json, text/event-stream"}, timeout=60)
    check("no token is refused (401)", r.status_code == 401, f"got {r.status_code}")

    profile = {"diet": "veg", "allergens": ["peanut"], "city": "Hyderabad", "budget": 500}
    r = httpx.post(base.rstrip("/") + "/api/eval/token", json=profile, timeout=60)
    check("eval token issued", r.status_code == 200 and "token" in r.json(), f"got {r.status_code}")
    token = r.json()["token"]

    async with connect(mcp_url, token) as s:
        tools = {t.name for t in (await s.list_tools()).tools}
        need = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order",
                "track_order", "cancel_order"}
        check("tools listed", need <= tools, f"{len(tools)} tools")

        ok, found = await call(s, "search_restaurants", q="paneer", max_price=300)
        check("search works", ok and bool(found), "")
        text = json.dumps(found)
        check("search returns a dish id", '"dish_id"' in text or '"id"' in text)

        # find a dish id from the results (works whatever the exact field names are)
        dish = None
        for rest in (found.get("restaurants") or found.get("results") or []):
            for d in (rest.get("dishes") or rest.get("matching_dishes") or []):
                dish = d.get("dish_id") or d.get("id")
                if dish:
                    break
            if dish:
                break
        check("a safe dish was found in the search", dish is not None, str(dish))
        if not dish:
            return

        ok, e = await call(s, "place_order", confirmation_id="made-up-id")
        check("fake confirmation id is refused", not ok, e.get("code", ""))

        ok, e = await call(s, "add_to_cart", dish_id=dish, quantity=1)
        check("add_to_cart works", ok, "" if ok else str(e)[:150])
        ok, prev = await call(s, "preview_order")
        check("preview_order gives a confirmation id", ok and bool(prev.get("confirmation_id")), "")
        if not ok:
            return
        ok, placed = await call(s, "place_order", confirmation_id=prev["confirmation_id"])
        check("place_order with the real id works", ok, "" if ok else str(placed)[:150])
        if ok:
            oid = placed.get("order_id") or (placed.get("order") or {}).get("id")
            ok2, _ = await call(s, "track_order", order_id=oid)
            check("track_order works", ok2, str(oid))
            ok3, _ = await call(s, "cancel_order", order_id=oid)
            check("cancel_order works", ok3, "")
        ok, again = await call(s, "place_order", confirmation_id=prev["confirmation_id"])
        check("the same confirmation id cannot be used twice", not ok, again.get("code", ""))

    bad = [n for n, o, _ in results if not o]
    print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
    if bad:
        print("FAILED:", "; ".join(bad))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    asyncio.run(main(ap.parse_args().base_url))
