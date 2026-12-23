"""Rate limits (cost and password-guessing protection). Counters live in Postgres because serverless instances
share no memory. /mcp has NO limit here on purpose: it costs no LLM money and clients call it in quick bursts.

Tokens are free (/api/eval/token), so per-user limits alone stop nobody: every limit is per IP, and LLM calls also
have one daily cap for the whole site.
"""
from collections.abc import AsyncIterator
from dataclasses import dataclass

import anyio

from twiggy.config import settings
from twiggy.db import connect
from twiggy.llm import LLMError


@dataclass(frozen=True)
class Limit:
    name: str
    max: int
    seconds: int


# per IP is generous: judges may share one network. Per user stays low.
CHAT_PER_IP = [Limit("chat-min", 60, 60), Limit("chat-hour", 600, 3600)]
CHAT_PER_USER = [Limit("chat-user-min", 15, 60)]
LOGIN_FAILS_PER_IP = [Limit("login-ip", 20, 900)]
LOGIN_FAILS_PER_EMAIL = [Limit("login-email", 10, 900)]
SIGNUP_PER_IP = [Limit("signup-ip", 20, 3600)]
# "Try demo" and the public login: each one writes a few rows
DEMO_PER_IP = [Limit("demo-min", 5, 60), Limit("demo-hour", 30, 3600)]
DEMO_ALL = [Limit("demo-all-hour", 300, 3600)]
DAY = 86400


class RateLimited(Exception):
    def __init__(self, retry_after: int):
        super().__init__("rate limited")
        self.retry_after = retry_after


def hit(limits: list[Limit], key: str) -> None:
    """Count one event; raises RateLimited when over. The upsert is atomic, so parallel requests cannot slip past."""
    with connect() as conn:
        over = None
        for lim in limits:
            row = conn.execute(
                """INSERT INTO usage_counters(bucket, window_start, n)
                   VALUES (%(b)s, to_timestamp(floor(extract(epoch FROM now()) / %(s)s) * %(s)s), 1)
                   ON CONFLICT (bucket, window_start) DO UPDATE SET n = usage_counters.n + 1
                   RETURNING n, window_start, ceil(extract(epoch FROM window_start) + %(s)s - extract(epoch FROM now()))::int AS left""",
                {"b": f"{lim.name}:{key}", "s": lim.seconds}).fetchone()
            if row["n"] == 1:                   # first event of a new window: drop this key's old windows
                conn.execute("DELETE FROM usage_counters WHERE bucket=%s AND window_start < %s",
                             (f"{lim.name}:{key}", row["window_start"]))
            if row["n"] > lim.max:
                over = max(over or 0, row["left"], 1)
    if over:
        raise RateLimited(over)


def refund(limits: list[Limit], key: str) -> None:
    """Take one event back (a successful login is not a failed guess)."""
    with connect() as conn:
        for lim in limits:
            conn.execute(
                """UPDATE usage_counters SET n = greatest(n - 1, 0) WHERE bucket=%s AND window_start =
                   to_timestamp(floor(extract(epoch FROM now()) / %s) * %s)""",
                (f"{lim.name}:{key}", lim.seconds, lim.seconds))


class MeteredLLM:
    """Wraps the real LLM: every call counts against this IP's daily share and the whole site's daily cap."""

    def __init__(self, llm, ip_key: str):
        self.llm, self.ip_key = llm, ip_key

    async def stream(self, messages: list[dict], tools: list[dict]) -> AsyncIterator[tuple]:
        def count():
            # the IP's own share first: a blocked IP must not eat into everybody's cap
            hit([Limit("llm-ip-day", settings.llm_daily_calls_per_ip, DAY)], self.ip_key)
            hit([Limit("llm-day", settings.llm_daily_calls, DAY)], "all")
        try:
            await anyio.to_thread.run_sync(count)
        except RateLimited:
            raise LLMError("Genie has reached its AI limit for today. Your cart is safe, a pending order can still be "
                           "confirmed with yes, and the MCP and REST APIs keep working") from None
        async for ev in self.llm.stream(messages, tools):
            yield ev
