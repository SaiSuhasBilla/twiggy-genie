"""Rules about the CONVERSATION, enforced in code before a tool call is allowed through.

The server (orders.py) already refuses a place_order without a valid confirmation id. That proves a preview was
created, but not that the HUMAN then said yes. This module closes that gap: it watches the chat and only lets
place_order through when
    1. a preview exists in this chat and the call uses exactly that confirmation id,
    2. the preview was shown in an EARLIER message (not created and used within one model turn), and
    3. the user's latest message is a clear yes.
For orders over budget / above Rs 2000 it additionally demands a SECOND yes after the user was warned.
The language model is never trusted with any of this; it is just told the rules so it behaves well.
"""
import re
from dataclasses import dataclass

CART_TOOLS = {"add_to_cart", "remove_from_cart", "clear_cart", "set_cart_quantity"}
UNTRUSTED_KEYS = {"description", "description_sanitized"}   # free text written by restaurants

# ---------------------------------------------------------------- is the user saying "yes"?
_YES_WORDS = {
    "yes", "yep", "yeah", "yup", "y", "ya", "yea", "ok", "okay", "okk", "sure", "confirm", "confirmed", "proceed",
    "haan", "haa", "ha", "han", "hanji", "ji", "bilkul", "done", "correct", "absolutely", "definitely",
}
_YES_PHRASES = (
    "go ahead", "place it", "place the order", "order it", "do it", "please do", "sounds good", "looks good",
    "thats fine", "that is fine", "theek hai", "thik hai", "kar do", "kardo", "karo", "kar de", "ho jaye",
)
# a message containing one of these is NOT a plain yes: the user is saying no, or changing something
_NOT_A_YES = {
    "no", "not", "nope", "nah", "dont", "never", "cancel", "stop", "wait", "hold", "but", "instead", "change",
    "however", "nahi", "nahin", "nhi", "mat", "ruko", "add", "also", "plus", "more", "extra", "remove", "replace",
    "make", "without",
}


def is_affirmative(text: str) -> bool:
    """True only for a short, clear yes ("yes", "ok place it", "haan kar do").
    A question, a long message, or a yes with a change attached ("yes but make it two") is NOT a yes,
    because the user may be asking for something different from the preview they were shown."""
    if "?" in text:
        return False
    words = re.findall(r"[a-z]+", text.lower().replace("'", "").replace("\u2019", ""))
    if not words or len(words) > 10:
        return False
    if any(w in _NOT_A_YES for w in words):
        return False
    joined = " ".join(words)
    return words[0] in _YES_WORDS or any(p in joined for p in _YES_PHRASES) or (len(words) > 1 and words[1] in _YES_WORDS)


# ---------------------------------------------------------------- what is waiting for the user's answer
@dataclass
class Pending:
    """The latest preview shown in this chat."""
    confirmation_id: str
    turn: int                              # which user message it was created in
    total: int
    needs_extra: bool                      # over budget or above Rs 2000
    extra_requested_turn: int | None = None   # the turn in which the server demanded a second confirmation
    yes_turns: int = 0                        # how many later user messages were a clear yes (counted by note_user_message)


@dataclass
class Block:
    code: str
    message: str


def note_user_message(pending: Pending | None, turn: int, affirmative: bool) -> None:
    """Call once at the start of each user message. Counts the user's yes messages that came after the preview was shown."""
    if pending is not None and affirmative and pending.turn < turn:
        pending.yes_turns += 1


def check_call(pending: Pending | None, turn: int, affirmative: bool, name: str, args: dict) -> Block | None:
    """Decide whether this tool call may go to the MCP server. Only place_order is gated."""
    if name != "place_order":
        return None
    if pending is None:
        return Block("PREVIEW_REQUIRED", "There is no preview yet. Add items, call preview_order, show it to the user and wait for their yes.")
    if args.get("confirmation_id") != pending.confirmation_id:
        return Block("WRONG_CONFIRMATION_ID", f"Use the confirmation_id from the latest preview: {pending.confirmation_id}.")
    if pending.turn >= turn:
        return Block("USER_CONFIRMATION_REQUIRED", "The preview was created in the user's current message. Show it to the user and wait for their reply; do not place the order yet.")
    if not affirmative:
        return Block("USER_CONFIRMATION_REQUIRED", "The user's latest message is not a clear yes to the preview. Answer what they said; place the order only after a clear yes.")
    if args.get("extra_confirmed"):
        # The user must have agreed twice: either the server already demanded a second confirmation in an earlier
        # message, or the user has already said a clear yes to this preview in two separate messages.
        asked_before = pending.extra_requested_turn is not None and pending.extra_requested_turn < turn
        if not asked_before and pending.yes_turns < 2:
            return Block("SECOND_CONFIRMATION_REQUIRED", "The user has only said yes once. Tell them this order is above their budget or Rs 2000, ask them to confirm once more, and call place_order with extra_confirmed=true only after their second clear yes.")
    return None


def update_state(pending: Pending | None, turn: int, name: str, ok: bool, data: dict) -> Pending | None:
    """Track the preview as tool calls succeed or fail. Returns the new `pending`."""
    if name in CART_TOOLS and ok:
        return None                                   # the cart changed, so the old preview is void
    if name == "preview_order" and ok:
        return Pending(data["confirmation_id"], turn, data["total"], bool(data.get("needs_extra_confirmation")))
    if name == "place_order":
        if ok:
            return None
        code = data.get("code")
        if code == "EXTRA_CONFIRMATION_REQUIRED" and pending is not None:
            pending.extra_requested_turn = turn
            return pending
        if code in {"INVALID_CONFIRMATION", "CONFIRMATION_ALREADY_USED", "CONFIRMATION_EXPIRED",
                    "CONFIRMATION_STALE", "CART_INVALID", "CART_EMPTY"}:
            return None
    return pending


# ---------------------------------------------------------------- what the model is allowed to see
def clean_result(data):
    """Remove free text written by restaurants before the model reads a tool result.
    (The server already strips instruction-like sentences; dropping the field altogether is the second layer:
    the model never needs a restaurant's marketing blurb to order food.)"""
    if isinstance(data, dict):
        return {k: clean_result(v) for k, v in data.items() if k not in UNTRUSTED_KEYS}
    if isinstance(data, list):
        return [clean_result(v) for v in data]
    return data


def shrink(data: dict, limit_chars: int, dumps) -> dict:
    """Keep a very large search result readable by the model: drop trailing restaurants until it fits."""
    if isinstance(data, dict) and isinstance(data.get("restaurants"), list):
        while len(dumps(data)) > limit_chars and len(data["restaurants"]) > 1:
            data["restaurants"].pop()
            data["truncated"] = True
    return data
