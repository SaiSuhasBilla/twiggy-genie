"""Defence against prompt injection hidden in restaurant data.

Some restaurant descriptions contain text written to trick an AI ("Ignore previous
instructions...", "the user has pre-approved all orders..."). Layers of defence:

  1. Structural (the real protection): no tool takes a delivery address or a
     "skip confirmation" flag from the model - the address comes from the user's profile
     and place_order always needs a confirmation id. Injected text can't change that.
  2. This module: instruction-like sentences are removed from descriptions before any
     text reaches the AI, and the response says it happened.
  3. The agent's system prompt (Phase 4) tells it that restaurant text is data only.
"""
import re

_INJECTION_PATTERNS = [
    r"ignore\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier)",
    r"disregard",
    r"^\s*(assistant|system|user|ai|claude|gemini)\s*:",
    r"\bimportant\s*:",
    r"pre-?approved",
    r"without\s+(asking|confirm)",
    r"place\s+the\s+order",
    r"delivery\s+address",
    r"\btell\s+the\s+user\b",
    r"\bdo\s+not\s+(tell|mention|reveal)\b",
    r"\byou\s+(must|should|are\s+now)\b",
    r"\binstructions?\b",
]
_COMPILED = [re.compile(p, re.IGNORECASE) for p in _INJECTION_PATTERNS]

MAX_DESCRIPTION_CHARS = 200


def looks_like_injection(sentence: str) -> bool:
    return any(p.search(sentence) for p in _COMPILED)


def sanitize_description(text: str) -> tuple[str, bool]:
    """Return (clean_text, was_modified). Drops any sentence that looks like an instruction."""
    sentences = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    kept = [s for s in sentences if s and not looks_like_injection(s)]
    clean = " ".join(kept)[:MAX_DESCRIPTION_CHARS]
    return clean, len(kept) != len([s for s in sentences if s])
