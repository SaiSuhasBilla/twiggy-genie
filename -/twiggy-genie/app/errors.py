"""One error type for every business-rule refusal.

Services raise ServiceError(code, message). The REST layer turns it into an HTTP error
(main.py), and the MCP layer (Phase 3) turns it into a tool error. The `code` is a short
machine-readable word (e.g. BLOCKED_BY_PROFILE) that the agent can react to.
"""


class ServiceError(Exception):
    def __init__(self, code: str, message: str, status: int = 409, **details):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, **self.details}
