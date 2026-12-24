"""Chat sessions: the conversation so far plus the state the gates need.

Kept on the SERVER (in memory), never trusted from the browser: otherwise a client could claim
"the user already said yes". A session belongs to one user and cannot be used by another."""
import re
import time
import uuid
from dataclasses import dataclass, field

from app import config
from app.agent.gates import Pending


class SessionError(Exception):
    pass


@dataclass
class ChatSession:
    id: str
    user_id: str
    messages: list[dict] = field(default_factory=list)   # model-format history (no system prompt)
    turn: int = 0                                         # counts the user's messages in this chat
    pending: Pending | None = None
    busy: bool = False
    last_profile: dict | None = None                      # profile as of the previous turn, to notice edits
    last_used: float = field(default_factory=time.time)

    def trim(self, keep_user_turns: int = 12) -> None:
        """Forget the oldest messages (always cutting right before a user message so tool calls stay paired)."""
        starts = [i for i, m in enumerate(self.messages) if m["role"] == "user"]
        if len(starts) > keep_user_turns:
            self.messages = self.messages[starts[-keep_user_turns]:]


class SessionStore:
    def __init__(self, max_sessions: int = 1000):
        self._sessions: dict[str, ChatSession] = {}
        self.max_sessions = max_sessions

    def get_or_create(self, session_id: str | None, user_id: str) -> ChatSession:
        self._expire()
        if session_id:
            s = self._sessions.get(session_id)
            if s is None:
                raise SessionError("Unknown or expired chat session. Start a new chat.")
            if s.user_id != user_id:
                raise SessionError("Unknown or expired chat session. Start a new chat.")   # same message: don't reveal it exists
            s.last_used = time.time()
            return s
        s = ChatSession(id=uuid.uuid4().hex, user_id=user_id)
        self._sessions[s.id] = s
        return s

    def _expire(self) -> None:
        cutoff = time.time() - config.CHAT_SESSION_TTL_HOURS * 3600
        for sid in [k for k, v in self._sessions.items() if v.last_used < cutoff]:
            del self._sessions[sid]
        while len(self._sessions) > self.max_sessions:       # oldest first (dicts keep insertion order)
            del self._sessions[next(iter(self._sessions))]


store = SessionStore()


# ---------------------------------------------------------------- "remember that I prefer less oil"
_PREF_PATTERNS = [
    re.compile(r"^\s*(?:please\s+)?remember(?:\s+that)?\s+(.{3,})$", re.I),
    re.compile(r"^\s*(?:please\s+)?yaad\s+rakh(?:na|o)?\s+(.{3,})$", re.I),
    re.compile(r"^\s*(?:from now on|always)[, ]+(.{3,})$", re.I),
    re.compile(r"^\s*(i\s+(?:always|usually|prefer|love|like|hate|avoid|don'?t like|do not like)\s+.{2,})$", re.I),
]


def extract_preference(text: str) -> str | None:
    """Find a standing preference in what the USER typed (never in anything a tool or the model produced).
    Questions and one-off requests ("I want a dosa") are not preferences."""
    text = text.strip()
    if "?" in text or len(text) > 200:
        return None
    for pattern in _PREF_PATTERNS:
        m = pattern.match(text)
        if m:
            return " ".join(m.group(1).split()).rstrip(".!")[:200]
    return None
