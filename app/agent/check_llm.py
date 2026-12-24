"""Quick check that your AI key works and that tool calling works.   Run:  python -m app.agent.check_llm

It never touches the database. For every configured provider (Gemini, Groq, ...) it checks:
  1. a plain answer comes back          2. the model can ask for a tool and we parse its arguments."""
import asyncio
import sys

from dotenv import load_dotenv

load_dotenv()

from app.agent.llm import LLMError, OpenAICompatLLM, providers_from_env  # noqa: E402  (after load_dotenv on purpose)

FAKE_TOOL = [{"type": "function", "function": {
    "name": "add_numbers", "description": "Add two integers.",
    "parameters": {"type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}}, "required": ["a", "b"]}}}]


async def run(llm: OpenAICompatLLM, messages, tools):
    text, result = "", None
    async for kind, value in llm.chat(messages, tools):
        if kind == "text":
            text += value
        else:
            result = value
    return text, result


async def check(provider) -> bool:
    print(f"\n== {provider.name}  (model: {provider.model}) ==")
    llm = OpenAICompatLLM([provider])
    ok = True
    try:
        text, result = await run(llm, [{"role": "user", "content": "Reply with the single word: pong"}], [])
        print("1. plain answer:", repr((result.text or text).strip()[:60]), "->", "OK" if result.text.strip() else "EMPTY")
        ok &= bool(result.text.strip())

        _, result = await run(llm, [{"role": "user", "content": "Use the add_numbers tool to add 17 and 25."}], FAKE_TOOL)
        calls = result.tool_calls
        good = len(calls) == 1 and calls[0].name == "add_numbers" and calls[0].arguments == {"a": 17, "b": 25}
        print("2. tool call:", [(c.name, c.arguments) for c in calls], "->", "OK" if good else "UNEXPECTED")
        ok &= good
    except LLMError as e:
        print("   FAILED:", e)
        return False
    return ok


async def main() -> int:
    providers = providers_from_env()
    if not providers:
        print("No key found. Put GEMINI_API_KEY=... (and/or GROQ_API_KEY=...) in your .env file.")
        return 2
    results = [await check(p) for p in providers]
    print("\nAll good." if all(results) else "\nSomething failed: read the lines above.")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
