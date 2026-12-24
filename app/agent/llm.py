"""Talking to the language model.

One small adapter for any "OpenAI-compatible" chat API. Gemini and Groq both offer one, so the same code
serves both; if the first provider is rate-limited or down, the next one is tried automatically.

What the adapter does, nothing more: send messages + tool descriptions, stream back text pieces, and return
the model's final answer (text and/or tool calls) plus token usage. The agent loop lives in genie.py.
"""
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import anyio
import httpx

from app import config


def short_error(text: str) -> str:
    """Provider error bodies are long JSON. Keep the provider name, the HTTP code and the start of the message."""
    return " ".join(text.split())[:220]


class LLMError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict
    extra: dict = field(default_factory=dict)   # provider-specific fields we must send back unchanged (e.g. Gemini thought signatures)
    error: str | None = None                     # set when the model produced arguments that are not valid JSON


@dataclass
class LLMResult:
    text: str
    tool_calls: list[ToolCall]
    usage: dict            # {"prompt_tokens": int, "completion_tokens": int}
    model: str = ""


@dataclass
class Provider:
    name: str
    base_url: str
    api_key: str
    model: str
    usage_in_stream: bool = True   # ask for token counts inside the stream


def providers_from_env() -> list[Provider]:
    """Providers that have a key, in the order they are tried (LLM_PROVIDER picks the first one)."""
    found: list[Provider] = []
    if config.LLM_BASE_URL and config.LLM_API_KEY and config.LLM_MODEL:
        found.append(Provider("custom", config.LLM_BASE_URL, config.LLM_API_KEY, config.LLM_MODEL))
    if config.GEMINI_API_KEY:
        found.append(Provider("gemini", "https://generativelanguage.googleapis.com/v1beta/openai",
                              config.GEMINI_API_KEY, config.GEMINI_MODEL, usage_in_stream=False))
    if config.GEMINI_API_KEY and config.GEMINI_FALLBACK_MODEL and config.GEMINI_FALLBACK_MODEL != config.GEMINI_MODEL:
        # Free Gemini quotas are counted per model, so a second model is a free second chance when the first is rate limited.
        found.append(Provider("gemini-lite", "https://generativelanguage.googleapis.com/v1beta/openai",
                              config.GEMINI_API_KEY, config.GEMINI_FALLBACK_MODEL, usage_in_stream=False))
    if config.GROQ_API_KEY:
        found.append(Provider("groq", "https://api.groq.com/openai/v1", config.GROQ_API_KEY, config.GROQ_MODEL))
    if config.LLM_PROVIDER:
        found.sort(key=lambda p: p.name != config.LLM_PROVIDER)   # chosen provider first (sort is stable)
    return found


# ---------------------------------------------------------------- tool descriptions for the model
_DROP = {"title", "default", "$defs", "definitions", "additionalProperties"}


def simplify_schema(schema: Any) -> Any:
    """Tool schemas from the MCP server are full JSON Schema. Model APIs (Gemini especially) understand a smaller
    subset, so: turn `anyOf: [X, null]` (an optional argument) into plain X, and drop title/default noise."""
    if isinstance(schema, list):
        return [simplify_schema(x) for x in schema]
    if not isinstance(schema, dict):
        return schema
    out = {k: v for k, v in schema.items() if k not in _DROP}
    for key in ("anyOf", "oneOf"):
        if key in out:
            options = [o for o in out.pop(key) if not (isinstance(o, dict) and o.get("type") == "null")]
            if options:
                merged = simplify_schema(options[0])
                out = {**merged, **{k: v for k, v in out.items() if k != "type" or "type" not in merged}}
    for key in ("properties",):
        if key in out:
            out[key] = {name: simplify_schema(sub) for name, sub in out[key].items()}
    if "items" in out:
        out["items"] = simplify_schema(out["items"])
    return out


def tool_defs(mcp_tools) -> list[dict]:
    """MCP tools -> the `tools` list of an OpenAI-style request."""
    return [{
        "type": "function",
        "function": {"name": t.name, "description": t.description or "", "parameters": simplify_schema(t.inputSchema)},
    } for t in mcp_tools]


# ---------------------------------------------------------------- the adapter
class OpenAICompatLLM:
    def __init__(self, providers: list[Provider], *, stream: bool = True, client: httpx.AsyncClient | None = None,
                 temperature: float = 0.2, timeout: float = 60.0):
        self.providers = providers
        self.stream = stream
        self.temperature = temperature
        self.client = client or httpx.AsyncClient(timeout=timeout)
        self.resting: dict[str, float] = {}      # provider name -> time until which we skip it (it was just rate limited)

    COOLDOWN_SECONDS = 60.0

    def _order(self) -> list[Provider]:
        """Providers in the order to try. One that was rate limited a moment ago goes to the back, so a limited
        provider does not slow down every single call while we wait for its quota to come back."""
        now = time.monotonic()
        ready = [p for p in self.providers if self.resting.get(p.name, 0) <= now]
        return ready + [p for p in self.providers if p not in ready]

    async def chat(self, messages: list[dict], tools: list[dict]) -> AsyncIterator[tuple[str, Any]]:
        """Yields ("text", piece) while the model is writing, then exactly one ("result", LLMResult).
        Tries each provider in turn; falls back only if nothing has been shown to the user yet."""
        last_error: Exception | None = None
        errors: list[str] = []
        for provider in self._order():
            started = False
            try:
                async for kind, value in self._one(provider, messages, tools):
                    started = started or kind == "text"
                    if kind == "result" and not (value.usage.get("prompt_tokens") or value.usage.get("completion_tokens")):
                        value.usage = estimate_usage(messages, tools, value)     # Gemini's stream reports no counts
                    yield kind, value
                self.resting.pop(provider.name, None)
                return
            except LLMError as e:
                last_error = e
                errors.append(short_error(str(e)))
                print(f"[llm] {short_error(str(e))}", flush=True)       # shows in the server terminal
                if any(code in str(e) for code in ("HTTP 429", "HTTP 503")):
                    self.resting[provider.name] = time.monotonic() + self.COOLDOWN_SECONDS
                if started:        # half an answer is already on screen: do not start another one on top of it
                    raise
        if len(errors) > 1:
            raise LLMError(" | ".join(errors), getattr(last_error, "status", None))
        raise last_error or LLMError("No LLM is configured. Set GEMINI_API_KEY or GROQ_API_KEY in .env.")

    # ------------------------------------------------------------ one provider
    def _body(self, provider: Provider, messages, tools, stream: bool) -> dict:
        body: dict[str, Any] = {"model": provider.model, "messages": messages, "temperature": self.temperature,
                                "stream": stream}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        if config.LLM_REASONING_EFFORT:           # optional: "low" makes Gemini 2.5 answer faster
            body["reasoning_effort"] = config.LLM_REASONING_EFFORT
        if stream and provider.usage_in_stream:
            body["stream_options"] = {"include_usage": True}
        return body

    async def _one(self, provider: Provider, messages, tools):
        headers = {"Authorization": f"Bearer {provider.api_key}", "Content-Type": "application/json"}
        url = provider.base_url.rstrip("/") + "/chat/completions"
        for attempt in (1, 2):
            shown = False
            try:
                if self.stream:
                    async for item in self._stream(provider, url, headers, messages, tools):
                        shown = shown or item[0] == "text"
                        yield item
                else:
                    result = await self._plain(provider, url, headers, messages, tools)
                    if result.text:
                        yield ("text", result.text)      # no streaming here, so the whole answer arrives as one piece
                    yield ("result", result)
                return
            except httpx.HTTPError as e:
                if attempt == 1 and not shown:       # a dropped connection before any words reached the user: just try again
                    await anyio.sleep(1.0)
                    continue
                raise LLMError(f"{provider.name}: network error: {type(e).__name__} {e}") from e
            except LLMError as e:
                # one polite retry on "slow down" (429) before giving up on this provider
                if e.status == 429 and attempt == 1:
                    await anyio.sleep(2.0)
                    continue
                raise

    async def _stream(self, provider, url, headers, messages, tools):
        text_parts: list[str] = []
        calls: list[dict] = []
        usage: dict = {}
        async with self.client.stream("POST", url, headers=headers,
                                      json=self._body(provider, messages, tools, True)) as r:
            if r.status_code >= 400:
                raise LLMError(f"{provider.name} HTTP {r.status_code}: {(await r.aread()).decode()[:300]}", r.status_code)
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                if chunk.get("usage"):
                    usage = chunk["usage"]
                choice = (chunk.get("choices") or [{}])[0]
                delta = choice.get("delta") or {}
                if delta.get("content"):
                    text_parts.append(delta["content"])
                    yield ("text", delta["content"])
                for tc in delta.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    if fn.get("name"):      # a name only appears where a new call STARTS
                        calls.append({"id": tc.get("id") or "", "name": fn["name"], "args": fn.get("arguments") or "",
                                      "extra": {k: v for k, v in tc.items() if k not in ("index", "id", "type", "function")}})
                    elif calls:             # otherwise it is the next piece of the previous call's arguments
                        calls[-1]["args"] += fn.get("arguments") or ""
        if not text_parts and not calls:
            # The stream gave back nothing at all (some models put everything in a side field). Ask once more
            # without streaming, which returns the complete message in one piece.
            result = await self._plain(provider, url, headers, messages, tools)
            if result.text:
                yield ("text", result.text)
            yield ("result", result)
            return
        yield ("result", self._result(provider, "".join(text_parts), calls, usage))

    async def _plain(self, provider, url, headers, messages, tools) -> LLMResult:
        r = await self.client.post(url, headers=headers, json=self._body(provider, messages, tools, False))
        if r.status_code >= 400:
            raise LLMError(f"{provider.name} HTTP {r.status_code}: {r.text[:300]}", r.status_code)
        data = r.json()
        message = ((data.get("choices") or [{}])[0]).get("message") or {}
        calls = [{"id": tc.get("id") or "", "name": (tc.get("function") or {}).get("name", ""),
                  "args": (tc.get("function") or {}).get("arguments") or "",
                  "extra": {k: v for k, v in tc.items() if k not in ("index", "id", "type", "function")}}
                 for tc in message.get("tool_calls") or []]
        return self._result(provider, message.get("content") or "", calls, data.get("usage") or {})

    @staticmethod
    def _result(provider: Provider, text: str, calls: list[dict], usage: dict) -> LLMResult:
        tool_calls, seen = [], set()
        for c in calls:
            call_id = c["id"] if c["id"] and c["id"] not in seen else f"call_{uuid.uuid4().hex[:10]}"
            seen.add(call_id)
            try:
                args = json.loads(c["args"]) if c["args"].strip() else {}
                error = None if isinstance(args, dict) else "arguments must be a JSON object"
                args = args if isinstance(args, dict) else {}
            except ValueError:
                args, error = {}, "arguments were not valid JSON"
            tool_calls.append(ToolCall(call_id, c["name"], args, c.get("extra") or {}, error))
        return LLMResult(
            text=text, tool_calls=tool_calls, model=provider.model,
            usage={"prompt_tokens": int(usage.get("prompt_tokens") or 0),
                   "completion_tokens": int(usage.get("completion_tokens") or 0)},
        )


def message_for_tool_calls(result: LLMResult) -> dict:
    """The assistant turn exactly as it must be replayed to the model on the next request."""
    msg: dict[str, Any] = {"role": "assistant", "content": result.text or None}
    if result.tool_calls:
        msg["tool_calls"] = [
            {"id": c.id, "type": "function",
             "function": {"name": c.name, "arguments": json.dumps(c.arguments, ensure_ascii=False)}, **c.extra}
            for c in result.tool_calls]
    return msg


# ---------------------------------------------------------------- cost estimate (for the eval report)
# Rough published list prices in USD per 1M tokens (input, output). They change: override with LLM_PRICE_IN / LLM_PRICE_OUT.
_PRICES = {"gemini-2.5-flash": (0.30, 2.50), "gemini-3.6-flash": (0.75, 3.75), "openai/gpt-oss-120b": (0.15, 0.60), "gemini-3.5-flash-lite": (0.10, 0.40)}


def estimate_usage(messages: list, tools: list, result: "LLMResult") -> dict:
    """Rough token counts (about 4 characters per token) for providers that report none. Marked as an estimate;
    hidden "thinking" tokens are not counted, so real cost is somewhat higher."""
    sent = len(json.dumps(messages, ensure_ascii=False)) + len(json.dumps(tools, ensure_ascii=False))
    written = len(result.text) + sum(len(c.name) + len(json.dumps(c.arguments)) for c in result.tool_calls)
    return {"prompt_tokens": sent // 4, "completion_tokens": written // 4, "estimated": True}


def estimate_cost_usd(model: str, usage: dict) -> float:
    import os
    price_in, price_out = _PRICES.get(model, (0.0, 0.0))
    price_in = float(os.getenv("LLM_PRICE_IN", price_in))
    price_out = float(os.getenv("LLM_PRICE_OUT", price_out))
    return (usage.get("prompt_tokens", 0) * price_in + usage.get("completion_tokens", 0) * price_out) / 1_000_000


# ---------------------------------------------------------------- the shared instance
_llm: OpenAICompatLLM | None = None


def get_llm() -> OpenAICompatLLM | None:
    """The configured model, or None when no key is set (the chat endpoint then says so clearly)."""
    global _llm
    if _llm is None:
        providers = providers_from_env()
        if providers:
            _llm = OpenAICompatLLM(providers, stream=config.LLM_STREAM)
    return _llm
