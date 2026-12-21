"""One error type for every guardrail/validation failure. The `message` is written for an LLM
client: what failed, why, and what to try next."""


class ToolError(Exception):
    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details

    def as_dict(self) -> dict:
        return {"ok": False, "error": self.code, "message": self.message, **self.details}
