"""Rate limits: chat, login, signup and LLM calls are limited; /mcp never is."""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from tests.helpers import mkuser, sql
from twiggy import agent, api, limits
from twiggy.config import settings
from twiggy.main import create_app

pytestmark = pytest.mark.usefixtures("isolated_schema")
REAL = [(x.max, x.seconds) for x in limits.CHAT_PER_IP + limits.CHAT_PER_USER]
HELLO = {"messages": [{"role": "user", "content": "hello"}]}


class Scripted:
    calls = 0

    async def stream(self, messages, tools):
        Scripted.calls += 1
        yield "text", "Hi! What are you craving?"


@pytest.fixture(scope="module")
def http(isolated_schema):
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    sql("delete from usage_counters")
    Scripted.calls = 0
    monkeypatch.setattr(api, "GroqLLM", Scripted)
    # same maximums, but year-long windows: a test that runs across a minute boundary must not reset the count
    for name in ("CHAT_PER_IP", "CHAT_PER_USER", "LOGIN_FAILS_PER_IP", "LOGIN_FAILS_PER_EMAIL", "SIGNUP_PER_IP"):
        monkeypatch.setattr(limits, name, [replace(x, seconds=365 * 86400) for x in getattr(limits, name)])
    monkeypatch.setattr(limits, "DAY", 365 * 86400)


def ip(n):
    return {"X-Forwarded-For": f"203.0.113.{n}"}


def token(http, headers=None):
    body = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500}
    r = http.post("/api/eval/token", json=body, headers=headers or {})
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["token"]}


def test_fresh_tokens_do_not_get_around_the_chat_limit(http):
    codes = [http.post("/api/chat", json=HELLO, headers=token(http) | ip(1)).status_code for _ in range(62)]
    assert codes == [200] * 60 + [429] * 2 and Scripted.calls == 60
    r = http.post("/api/chat", json=HELLO, headers=token(http) | ip(1))
    assert r.json()["detail"]["error"] == "rate_limited" and int(r.headers["Retry-After"]) >= 1
    assert http.post("/api/chat", json=HELLO, headers=token(http) | ip(2)).status_code == 200       # others unaffected


def test_one_user_on_many_ips_is_limited_too(http):
    me = token(http)
    assert [http.post("/api/chat", json=HELLO, headers=me | ip(n)).status_code for n in range(16)] == [200] * 15 + [429]


def chat_error(http, headers):
    events = [json.loads(x[5:]) for x in http.post("/api/chat", json=HELLO, headers=headers).text.splitlines() if x.startswith("data:")]
    return next((e["message"] for e in events if e["type"] == "error"), None)


def test_daily_caps_on_llm_calls(http, monkeypatch):
    monkeypatch.setattr(settings, "llm_daily_calls_per_ip", 3)
    monkeypatch.setattr(settings, "llm_daily_calls", 5)
    assert [bool(chat_error(http, token(http) | ip(1))) for _ in range(6)] == [False] * 3 + [True] * 3
    # the blocked calls of IP 1 did not use up the site's cap: two are left for others
    assert [bool(chat_error(http, token(http) | ip(2))) for _ in range(3)] == [False, False, True]
    assert Scripted.calls == 5 and "AI limit for today" in chat_error(http, token(http) | ip(3))


async def test_a_pending_order_can_still_be_confirmed_when_the_cap_is_reached(monkeypatch):
    from twiggy import tools
    monkeypatch.setattr(settings, "llm_daily_calls", 0)
    u = mkuser("veg")
    tools.call_tool(u, "add_to_cart", {"dish_id": "D0001"})
    pv = tools.call_tool(u, "preview_order", {}).model_dump(mode="json")
    hist = [{"role": "user", "content": "dosa"}, {"role": "assistant", "content": agent.render_preview(pv), "confirmation_id": pv["confirmation_id"]},
            {"role": "user", "content": "yes"}]
    ev = [e async for e in agent.chat_turn(u, hist, limits.MeteredLLM(Scripted(), "x"))]
    assert ev[-1]["order_placed"]


def signup(http, email, n):
    return http.post("/api/auth/signup", headers=ip(n), json={"email": email, "password": "right password", "diet": "veg", "city": "Pune"})


def login(http, email, password, n):
    return http.post("/api/auth/login", headers=ip(n), json={"email": email, "password": password}).status_code


def test_password_guessing_is_limited_per_account_and_per_ip(http):
    assert signup(http, "victim@example.com", 9).status_code == 200
    assert [login(http, "victim@example.com", "guess", n) for n in range(11)] == [401] * 10 + [429]      # many IPs, one account
    assert login(http, "victim@example.com", "right password", 50) == 429
    codes = [login(http, f"user{i}@example.com", "guess", 60) for i in range(21)]                       # one IP, many accounts
    assert codes == [401] * 20 + [429]


def test_successful_logins_never_lock_anyone_out(http):
    signup(http, "fan@example.com", 9)
    assert {login(http, "fan@example.com", "right password", 70) for _ in range(25)} == {200}


def test_parallel_guesses_cannot_slip_past(http):
    with ThreadPoolExecutor(8) as ex:
        codes = list(ex.map(lambda i: login(http, "nobody@example.com", f"g{i}", 80), range(24)))
    assert codes.count(401) == 10 and codes.count(429) == 14


def test_signup_limit(http):
    assert [signup(http, f"s{i}@example.com", 90).status_code for i in range(21)] == [200] * 20 + [429]


def test_mcp_and_tokens_are_not_throttled_for_the_judges(http, monkeypatch):
    """15 tasks from one address: a fresh token each and a burst of tool calls, right after the chat limit was hit."""
    monkeypatch.setattr(limits, "CHAT_PER_IP", [limits.Limit("chat-min", 2, 365 * 86400)])
    for _ in range(3):
        http.post("/api/chat", json=HELLO, headers=token(http) | ip(1))
    h = {"Accept": "application/json, text/event-stream"} | ip(1)

    def task(_):
        me = token(http, ip(1)) | h
        return {http.post("/mcp", headers=me, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "view_cart", "arguments": {}}}).status_code for _ in range(20)}
    with ThreadPoolExecutor(5) as ex:
        assert set().union(*ex.map(task, range(15))) == {200}                  # 300 calls


def test_window_ends_and_the_numbers_are_the_documented_ones():
    one = [limits.Limit("w", 1, 1)]
    limits.hit(one, "k")
    time.sleep(1.1)
    limits.hit(one, "k")                                   # a new window: allowed again
    assert REAL == [(60, 60), (600, 3600), (15, 60)]
    defaults = type(settings).model_fields
    assert (defaults["llm_daily_calls"].default, defaults["llm_daily_calls_per_ip"].default) == (2000, 1500)


def test_a_no_that_hits_the_rate_limit_still_cancels(http, monkeypatch):
    me = token(http) | ip(30)
    http.post("/api/cart/items", headers=me, json={"dish_id": "D0001"})
    pv = http.post("/api/orders/preview", headers=me, json={}).json()
    monkeypatch.setattr(limits, "CHAT_PER_USER", [limits.Limit("none-left", 0, 86400)])
    msgs = [{"role": "user", "content": "dosa"}, {"role": "assistant", "content": agent.render_preview(pv),
            "confirmation_id": pv["confirmation_id"]}, {"role": "user", "content": "no, cancel that"}]
    assert http.post("/api/chat", headers=me, json={"messages": msgs}).status_code == 429
    r = http.post("/api/orders", headers=me, json={"confirmation_id": pv["confirmation_id"]})
    assert r.status_code == 409 and r.json()["detail"]["error"] == "CONFIRMATION_EXPIRED"
