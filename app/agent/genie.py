"""Genie's brain: one user message in, a stream of events out.

How a turn works
    1. connect to our own MCP server with the user's token (Genie is a normal MCP client, like any other assistant)
    2. loop (at most MAX_AGENT_STEPS times):
         ask the model what to do  ->  it answers with text, or with tool calls
         for each tool call: let the gates check it, run it on the MCP server, give the result back to the model
       until the model answers with plain text
    3. report usage and timing

Everything that must be true is enforced OUTSIDE the model: the MCP server refuses unsafe dishes and orders without a
valid confirmation id, and gates.py refuses place_order unless the human really said yes. The model only chooses.

Events (dicts) yielded, in the order they happen:
    text         {"delta": "..."}                         a piece of the reply, as it is written
    tool_call    {"id", "name", "arguments"}              the model asked for a tool
    tool_result  {"id", "name", "ok", "blocked", "result"}   what came back ("blocked" = a gate stopped the call)
    preview      {"preview": {...}}                       a successful preview_order (the UI draws the order card)
    order        {"order": {...}}                         place_order / track_order / cancel_order result
    cart_changed {}                                       the cart or orders changed: the UI should refresh them
    error        {"message": "..."}
    done         {"usage", "steps", "tool_calls", "latency_ms", "model"}
"""
import json
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import AsyncIterator

import anyio
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app import config
from app.agent import gates
from app.agent.llm import LLMError, message_for_tool_calls, tool_defs
from app.agent.prompt import build_system_prompt
from app.agent.session import ChatSession

TOOL_TIMEOUT_S = 30
MAX_RESULT_CHARS = 16000


@dataclass
class UserContext:
    """What the agent may know about the user: a plain snapshot, no database objects."""
    profile: dict
    preferences: list[str] = field(default_factory=list)
    cart: str = ""          # one-line summary of the cart when the message arrived


PROFILE_FIELDS = ("diet", "allergens", "city", "budget")


def profile_change_note(old: dict | None, new: dict) -> str:
    """Words for what changed in the profile since the last message ("" when nothing, or on the first message)."""
    if old is None:
        return ""
    changes = []
    for key in PROFILE_FIELDS:
        if old.get(key) != new.get(key):
            changes.append(f"{key} was {old.get(key) or 'none'}, now {new.get(key) or 'none'}")
    if not changes:
        return ""
    return "The user just changed their profile: " + "; ".join(changes) + ". Use the new profile."


def root_cause(exc: BaseException) -> BaseException:
    """The MCP client runs inside an anyio task group, which wraps errors in an ExceptionGroup.
    Dig down to the first real error so the user sees a useful message."""
    while getattr(exc, "exceptions", None):
        exc = exc.exceptions[0]
    return exc


@asynccontextmanager
async def mcp_connection(url: str, token: str):
    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=30) as http:
        async with streamable_http_client(url, http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def parse_tool_result(res) -> tuple[bool, dict]:
    """MCP result -> (ok, data). Errors carry JSON like {"code": ..., "message": ...} in their text."""
    if res.isError:
        text = res.content[0].text if res.content else ""
        start = text.find("{")
        try:
            return False, json.loads(text[start:]) if start >= 0 else {"code": "TOOL_ERROR", "message": text}
        except ValueError:
            return False, {"code": "TOOL_ERROR", "message": text[:300]}
    if res.structuredContent is not None:
        return True, res.structuredContent
    return True, {"text": res.content[0].text if res.content else ""}


class Genie:
    def __init__(self, llm, mcp_url: str | None = None, max_steps: int | None = None):
        self.llm = llm
        self.mcp_url = mcp_url or config.mcp_internal_url()
        self.max_steps = max_steps or config.MAX_AGENT_STEPS

    async def run_turn(self, session: ChatSession, ctx: UserContext, token: str, text: str) -> AsyncIterator[dict]:
        if session.busy:
            yield {"type": "error", "message": "Genie is still answering your previous message."}
            return
        session.busy = True
        started = time.perf_counter()
        session.turn += 1
        turn = session.turn
        affirmative = gates.is_affirmative(text)
        gates.note_user_message(session.pending, turn, affirmative)
        content = text
        note = profile_change_note(session.last_profile, ctx.profile)
        if note:                                    # added by code from the database, never from the user's words
            content = f"[App note: {note}]\n{text}"
        session.last_profile = dict(ctx.profile)
        session.messages.append({"role": "user", "content": content})
        session.trim()
        checkpoint = len(session.messages)          # if this turn fails half-way we cut back to here
        system = {"role": "system", "content": build_system_prompt(ctx.profile, ctx.preferences, cart=ctx.cart)}
        usage = {"prompt_tokens": 0, "completion_tokens": 0}
        stats = {"steps": 0, "tool_calls": 0, "model": ""}
        finished = False
        try:
            async with mcp_connection(self.mcp_url, token) as mcp:
                tools = tool_defs((await mcp.list_tools()).tools)
                for _ in range(self.max_steps):
                    stats["steps"] += 1
                    result = None
                    async for kind, value in self.llm.chat([system, *session.messages], tools):
                        if kind == "text":
                            yield {"type": "text", "delta": value}
                        else:
                            result = value
                    usage["prompt_tokens"] += result.usage["prompt_tokens"]
                    usage["completion_tokens"] += result.usage["completion_tokens"]
                    stats["model"] = result.model
                    session.messages.append(message_for_tool_calls(result))

                    if not result.tool_calls:
                        if not result.text.strip():
                            fallback = "Sorry, I didn't catch that. Could you say it another way?"
                            session.messages[-1]["content"] = fallback
                            yield {"type": "text", "delta": fallback}
                        finished = True
                        break

                    if result.text.strip():
                        yield {"type": "text", "delta": "\n\n"}     # keep this step's words apart from the next step's
                    for call in result.tool_calls:
                        stats["tool_calls"] += 1
                        async for event in self._run_call(mcp, session, turn, affirmative, call):
                            yield event
                else:
                    note = "I'm sorry, I got stuck on that. Could you try asking in a simpler way?"
                    session.messages.append({"role": "assistant", "content": note})
                    yield {"type": "text", "delta": note}
                    finished = True
        except Exception as e:   # a broken model or tool connection must not kill the chat
            cause = root_cause(e)
            if isinstance(cause, httpx.TransportError):
                yield {"type": "error", "message": "The connection dropped for a moment. Please send that again."}
            elif isinstance(cause, LLMError):
                yield {"type": "error", "message": f"The AI model is unavailable: {cause}"}
            else:
                yield {"type": "error", "message": f"Something went wrong: {type(cause).__name__}: {str(cause)[:200]}"}
        finally:
            session.busy = False
            if not finished:
                del session.messages[checkpoint:]     # never leave a tool call without its result in the history
        yield {"type": "done", "usage": usage, "steps": stats["steps"], "tool_calls": stats["tool_calls"],
               "latency_ms": round((time.perf_counter() - started) * 1000), "model": stats["model"]}

    # ------------------------------------------------------------------ one tool call
    async def _run_call(self, mcp, session: ChatSession, turn: int, affirmative: bool, call) -> AsyncIterator[dict]:
        yield {"type": "tool_call", "id": call.id, "name": call.name, "arguments": call.arguments}
        blocked = False
        if call.error:
            ok, data = False, {"code": "BAD_ARGUMENTS", "message": f"Your tool call was invalid: {call.error}."}
        else:
            block = gates.check_call(session.pending, turn, affirmative, call.name, call.arguments)
            if block:
                blocked, ok, data = True, False, {"code": block.code, "message": block.message}
            else:
                ok, data = await self._call_tool(mcp, call.name, call.arguments)
                session.pending = gates.update_state(session.pending, turn, call.name, ok, data)

        clean = gates.shrink(gates.clean_result(data), MAX_RESULT_CHARS, _dumps)
        payload = clean if ok else {"error": clean}
        session.messages.append({"role": "tool", "tool_call_id": call.id, "name": call.name, "content": _dumps(payload)})
        yield {"type": "tool_result", "id": call.id, "name": call.name, "ok": ok, "blocked": blocked, "result": payload}

        if ok and call.name == "preview_order":
            yield {"type": "preview", "preview": clean}
        if ok and call.name in ("place_order", "track_order", "cancel_order"):
            yield {"type": "order", "order": clean}
        if ok and (call.name in gates.CART_TOOLS or call.name in ("place_order", "cancel_order")):
            yield {"type": "cart_changed"}

    @staticmethod
    async def _call_tool(mcp, name: str, arguments: dict) -> tuple[bool, dict]:
        try:
            with anyio.fail_after(TOOL_TIMEOUT_S):
                res = await mcp.call_tool(name, arguments)
        except TimeoutError:
            return False, {"code": "TIMEOUT", "message": "The tool took too long to answer."}
        except Exception as e:
            return False, {"code": "TOOL_FAILED", "message": str(e)[:200]}
        return parse_tool_result(res)
