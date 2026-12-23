"""Runs a tool call with audit + logging. The MCP server and the Genie agent both go through here.

Every call: opens a transaction, runs the service function (which enforces all guardrails),
writes an audit row (even for failures) and a structured log line. Tokens are never logged.
"""
import json
import logging
import time
import unicodedata

from twiggy import service
from twiggy.db import connect
from twiggy.errors import ToolError, internal_error
from twiggy.restrictions import tighten
from twiggy.trace import event, request_id

log = logging.getLogger("twiggy.tools")


def execute(conn, user: dict, fn, args: dict):
    """One tool call in one transaction. A refusal rolls everything back, unless the refusal itself must be
    remembered (keep_writes): e.g. 'the second confirmation was asked' has to survive."""
    kept: ToolError | None = None
    res = None
    # Only Genie sets this (allergies and diet the user stated in the chat). It is not a tool argument.
    chat_rules = user.get("chat_rules")
    with conn.transaction():
        # The caller's copy of the profile may be seconds old (a Genie turn streams for a while). Use the current
        # one and hold it until commit, so diet, allergens, budget and address cannot change mid-call.
        user = conn.execute("SELECT * FROM users WHERE id=%s FOR SHARE", (user["id"],)).fetchone() or user
        user = tighten(user, chat_rules)
        try:
            res = fn(conn, user, **args)
        except ToolError as e:
            if not e.keep_writes:
                raise
            kept = e
    if kept:
        raise kept
    return res


def run_tool(user: dict, tool: str, fn, args: dict, *, audit: bool = True):
    """Execute one tool call for an authenticated user. Raises ToolError on any block.
    audit=False is only for the web page refreshing its own panels (it polls every 4 s)."""
    _check_text(args)
    try:
        return _run_audited(user, tool, fn, args, audit)
    except ToolError:
        raise
    except Exception as e:  # noqa: BLE001 - whatever it is, its text must not reach the client
        raise internal_error(tool, e) from None


def _check_text(args: dict) -> None:
    """Text no tool can use: control characters (Postgres rejects NUL), broken Unicode, absurd length."""
    for name, v in args.items():
        if isinstance(v, str) and (len(v) > 200 or any(unicodedata.category(ch) in ("Cc", "Cs") for ch in v)):
            raise ToolError("INVALID_INPUT", f"'{name}' must be plain text of at most 200 characters.")


def _run_audited(user: dict, tool: str, fn, args: dict, audit: bool):
    t0 = time.perf_counter()
    err: ToolError | None = None
    res = None
    with connect() as conn:
        try:
            res = execute(conn, user, fn, args)
        except ToolError as e:
            err = e
        ms = int((time.perf_counter() - t0) * 1000)
        if audit:
            conn.execute(
                "INSERT INTO tool_audit(user_id,tool,args,ok,error_code,ms,request_id) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (user["id"], tool, json.dumps(args, default=str), err is None,
                 err.code if err else None, ms, request_id.get()))
    log.info(event("tool_call", tool=tool, user=str(user["id"])[:8], ok=err is None, error=err.code if err else None, ms=ms))
    if err:
        raise err
    return res


# tool name -> service function. The typed MCP definitions (schemas) live in mcp_server.py.
REGISTRY = {
    "search_restaurants": service.search_restaurants,
    "get_menu": service.get_menu,
    "add_to_cart": service.add_to_cart,
    "view_cart": service.view_cart,
    "preview_order": service.preview_order,
    "place_order": service.place_order,
    "track_order": service.track_order,
    "cancel_order": service.cancel_order,
}


def call_tool(user: dict, name: str, args: dict, *, audit: bool = True):
    """Call a tool by name (used by Genie). Unknown names are a ToolError, not a crash."""
    if name not in REGISTRY:
        raise ToolError("UNKNOWN_TOOL", f"No tool '{name}'. Tools: {sorted(REGISTRY)}.")
    return run_tool(user, name, REGISTRY[name], args, audit=audit)
