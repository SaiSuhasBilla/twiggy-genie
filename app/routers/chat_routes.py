"""Genie's HTTP endpoints: streaming chat, live order tracking, saved preferences.

Streaming uses Server-Sent Events (SSE): one long HTTP response made of messages like
    event: text
    data: {"type": "text", "delta": "Here are"}
The browser reads them with fetch() and updates the page as they arrive.
"""
import asyncio
import json
import time

import anyio
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import auth, cart, config, orders
from app.agent import llm as llm_module
from app.agent.genie import Genie, UserContext
from app.agent.session import SessionError, extract_preference, store
from app.auth import get_current_user
from app.db import SessionLocal, get_db
from app.errors import ServiceError
from app.models import Preference, User

router = APIRouter(prefix="/api", tags=["genie"])
_background: set[asyncio.Task] = set()      # keeps running turns alive even if the browser tab closes


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = Field(None, description="Omit to start a new chat; reuse the id from the first reply to continue it")


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}   # no proxy buffering: words must arrive live


def _preferences(db: Session, user: User) -> list[Preference]:
    return list(db.scalars(select(Preference).where(Preference.user_id == user.id).order_by(Preference.id)))


@router.get("/chat/status")
def chat_status():
    """Is a language model configured? (The web page shows a hint when it is not.)"""
    llm = llm_module.get_llm()
    return {"llm_configured": llm is not None, "providers": [p.name for p in llm.providers] if llm else []}


@router.post("/chat")
async def chat(body: ChatIn, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    llm = llm_module.get_llm()
    if llm is None:
        raise ServiceError("LLM_NOT_CONFIGURED", "No AI model key is set on the server. Add GEMINI_API_KEY or GROQ_API_KEY.", 503)
    try:
        session = store.get_or_create(body.session_id, user.id)
    except SessionError as e:
        raise ServiceError("SESSION_NOT_FOUND", str(e), 404)

    # "Remember that I prefer less oil": saved by CODE from the user's own words (the model cannot write memory).
    saved = None
    note = extract_preference(body.message)
    existing = _preferences(db, user)
    if note and len(existing) < config.MAX_SAVED_PREFERENCES and note.lower() not in {p.text.lower() for p in existing}:
        saved = Preference(user_id=user.id, text=note)
        db.add(saved)
        db.commit()
        existing.append(saved)

    current = cart.view_cart(db, user)
    cart_line = ("; ".join(f"{i.quantity} x {i.name}" for i in current.items) + f" from {current.restaurant_name} (Rs {current.total})"
                 if current.items else "")
    ctx = UserContext(
        profile={"diet": user.diet, "allergens": list(user.allergens or []), "city": user.city,
                 "budget": user.budget, "address": cart.delivery_address(user)},
        preferences=[p.text for p in existing],
        cart=cart_line,
    )
    token = auth.bearer_token(request.headers.get("authorization"))
    genie = Genie(llm)
    queue: asyncio.Queue = asyncio.Queue()

    async def produce():
        try:
            async for event in genie.run_turn(session, ctx, token, body.message):
                queue.put_nowait(event)
        except Exception as e:
            queue.put_nowait({"type": "error", "message": f"Something went wrong: {type(e).__name__}"})
        finally:
            queue.put_nowait(None)

    task = asyncio.create_task(produce())
    _background.add(task)
    task.add_done_callback(_background.discard)

    async def stream():
        yield sse("session", {"type": "session", "session_id": session.id})
        if saved is not None:
            yield sse("preference", {"type": "preference", "id": saved.id, "text": saved.text})
        while True:
            event = await queue.get()
            if event is None:
                break
            yield sse(event["type"], event)

    return StreamingResponse(stream(), media_type="text/event-stream", headers=SSE_HEADERS)


# ---------------------------------------------------------------- live order tracking
@router.get("/orders/{order_id}/stream")
async def order_stream(order_id: str, user: User = Depends(get_current_user)):
    """Pushes the order's status whenever it changes, until it is delivered or cancelled."""
    user_id = user.id

    def snapshot() -> dict:
        with SessionLocal() as db:
            return orders.track_order(db, db.get(User, user_id), order_id).model_dump(mode="json")

    first = await anyio.to_thread.run_sync(snapshot)     # 404 right away if it is not this user's order

    async def stream():
        data, last, deadline = first, None, time.time() + 900
        while True:
            key = (data["status"], data["eta_remaining_minutes"])
            if key != last:
                yield sse("order", data)
                last = key
            if data["status"] in ("DELIVERED", "CANCELLED") or time.time() > deadline:
                break
            await anyio.sleep(1)
            try:
                data = await anyio.to_thread.run_sync(snapshot)
            except ServiceError:
                break

    return StreamingResponse(stream(), media_type="text/event-stream", headers=SSE_HEADERS)


# ---------------------------------------------------------------- saved preferences
@router.get("/me/preferences")
def list_preferences(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return [{"id": p.id, "text": p.text} for p in _preferences(db, user)]


@router.delete("/me/preferences/{pref_id}")
def delete_preference(pref_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    db.execute(delete(Preference).where(Preference.id == pref_id, Preference.user_id == user.id))
    db.commit()
    return [{"id": p.id, "text": p.text} for p in _preferences(db, user)]
