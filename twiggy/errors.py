"""One error type for every guardrail/validation failure. The `message` is written for an LLM
client: what failed, why, and what to try next. Anything else (a database error, a bug) is logged under a
short reference and replaced by `internal_error`, so its text never reaches a client."""
import logging
import secrets

from twiggy.trace import request_id

log = logging.getLogger("twiggy.errors")


class ToolError(Exception):
    def __init__(self, code: str, message: str, *, keep_writes: bool = False, **details):
        super().__init__(message)
        self.keep_writes = keep_writes      # commit what the tool wrote before refusing (see tools.execute)
        self.code = code
        self.message = message
        self.details = details

    def as_dict(self) -> dict:
        return {"ok": False, "error": self.code, "message": self.message, **self.details}


def internal_error(where: str, exc: BaseException) -> ToolError:
    """Log the real error (server logs only) and return a safe one that carries the same reference."""
    ref = secrets.token_hex(4)
    log.error("internal error %s in %s (request %s)", ref, where, request_id.get(), exc_info=exc)
    return ToolError("INTERNAL_ERROR", f"Something went wrong on our side (reference {ref}). Please try again. If you were "
                     "placing an order, call track_order first to see whether it went through.", reference=ref)
