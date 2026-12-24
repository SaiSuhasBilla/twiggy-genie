"""A pretend language model for tests: it says exactly what the test script tells it to.

Each step is either an LLMResult, or a function (messages) -> LLMResult so a step can use what earlier tools returned
(for example the dish id found by a search)."""
import json

from app.agent.llm import LLMError, LLMResult, ToolCall


def say(text: str) -> LLMResult:
    return LLMResult(text=text, tool_calls=[], usage={"prompt_tokens": 10, "completion_tokens": 5}, model="scripted")


def call(*calls, text: str = "") -> LLMResult:
    """call(("search_restaurants", {...}), ("add_to_cart", {...}))"""
    tcs = [ToolCall(id=f"call_{i}_{name}", name=name, arguments=args) for i, (name, args) in enumerate(calls)]
    return LLMResult(text=text, tool_calls=tcs, usage={"prompt_tokens": 10, "completion_tokens": 5}, model="scripted")


def last_tool_result(messages: list[dict], name: str) -> dict:
    """The most recent result of tool `name`, as the model saw it."""
    for m in reversed(messages):
        if m["role"] == "tool" and m["name"] == name:
            return json.loads(m["content"])
    raise AssertionError(f"no result for {name} in history")


class ScriptedLLM:
    def __init__(self, *steps):
        self.steps = list(steps)
        self.seen: list[list[dict]] = []      # the messages the model was shown at each step
        self.providers = []

    async def chat(self, messages, tools):
        self.seen.append(json.loads(json.dumps(messages)))
        if not self.steps:
            raise AssertionError("the script ran out of steps: the agent asked the model more often than expected")
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        result = step(messages) if callable(step) else step
        for piece in result.text.split(" "):        # stream the words one by one, like a real model
            if piece:
                yield "text", piece + " "
        yield "result", result


class AlwaysCalls:
    """A model stuck in a loop: it asks for a tool every single time."""
    async def chat(self, messages, tools):
        yield "result", call(("view_cart", {}))
