"""Clients get our own messages, never raw exceptions (red-team M3)."""
import json

import psycopg
import pytest
from fastapi.testclient import TestClient

from twiggy import mcp_server, service, tools
from twiggy.main import create_app

pytestmark = pytest.mark.usefixtures("isolated_schema")
SECRET = 'connection to server at "ep-secret-host.neon.tech" (10.1.2.3), user "neondb_owner" failed: SELECT * FROM users'
LEAKS = ("secret", "neon", "psycopg", "select", "postgres", "traceback", "pydantic", "10.1.2.3", "nul ", "0x00", "error executing")


@pytest.fixture(scope="module")
def http(isolated_schema):
    with TestClient(create_app(), raise_server_exceptions=False) as c:
        c.headers["Authorization"] = "Bearer " + c.post("/api/eval/token", json={
            "diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500}).json()["token"]
        yield c


def mcp(http, name, args):
    r = http.post("/mcp", headers={"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}, content=json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}).encode())
    return r.json()["result"]


def clean(text, code):
    return code in text and not [x for x in LEAKS if x in text.lower()]


def broken(*a, **kw):
    raise psycopg.OperationalError(SECRET)


def test_nul_character_the_reviewers_repro(http):
    r = mcp(http, "get_menu", {"restaurant_id": "R\x00"})
    assert r["isError"] and clean(r["content"][0]["text"], "[INVALID_INPUT]")


BAD = {"search_restaurants": ["city", "name", "cuisine", "dish_query"], "get_menu": ["restaurant_id", "query"],
       "add_to_cart": ["dish_id"], "place_order": ["confirmation_id"], "track_order": ["order_id"], "cancel_order": ["order_id"]}


@pytest.mark.parametrize("value", ["a\x00b", "\ud800", "x" * 5000, "\x1b[31m", "'; DROP TABLE users;--", 7, None, ["x"], {"a": 1}])
def test_odd_values_in_every_text_field_of_every_tool(http, value):
    for tool, fields in BAD.items():
        for f in fields:
            base = {"restaurant_id": "R001"} if tool == "get_menu" else {}
            r = mcp(http, tool, base | {f: value})
            if r.get("isError"):
                text = r["content"][0]["text"]
                assert text.startswith("[") and "INTERNAL" not in text and clean(text, "["), (tool, f, text)


@pytest.mark.parametrize("tool", list(tools.REGISTRY))
def test_database_failure_in_any_tool_stays_private(http, monkeypatch, tool, caplog):
    args = {"get_menu": {"restaurant_id": "R001"}, "add_to_cart": {"dish_id": "D0001"}, "place_order": {"confirmation_id": "x"},
            "cancel_order": {"order_id": "x"}}.get(tool, {})
    monkeypatch.setitem(tools.REGISTRY, tool, broken)
    text = mcp(http, tool, args)["content"][0]["text"]
    assert clean(text, "[INTERNAL_ERROR]") and "track_order" in text
    ref = text.split("reference ")[1][:8]
    assert ref in caplog.text and "ep-secret-host" in caplog.text                 # we can still find the cause in our logs


def test_connection_failure_everywhere(http, monkeypatch):
    monkeypatch.setattr(tools, "connect", broken)
    assert clean(mcp(http, "view_cart", {})["content"][0]["text"], "[INTERNAL_ERROR]")
    r = http.get("/api/cart")
    assert r.status_code == 500 and clean(r.text, "INTERNAL_ERROR")
    monkeypatch.setattr(mcp_server, "connect", broken)
    r = http.post("/mcp", json={})
    assert r.status_code == 503 and clean(r.text, "INTERNAL_ERROR")
    from twiggy import api
    monkeypatch.setattr(api, "connect", broken)
    r = http.post("/api/auth/login", json={"email": "a@example.com", "password": "x"})
    assert r.status_code == 500 and clean(r.text, "INTERNAL_ERROR")


def test_bad_arguments_and_unknown_tools_are_readable(http):
    text = mcp(http, "add_to_cart", {"dish_id": "D0001", "quantity": 99})["content"][0]["text"]
    assert clean(text, "[INVALID_INPUT] quantity:") and "20" in text
    assert clean(mcp(http, "drop_tables", {})["content"][0]["text"], "[UNKNOWN_TOOL]")


def test_our_own_refusals_keep_their_code(http):
    assert mcp(http, "add_to_cart", {"dish_id": "D0051"})["content"][0]["text"].startswith("[OUT_OF_DELIVERY_AREA]")


@pytest.mark.parametrize("field", ["city", "address", "name"])
def test_rest_rejects_control_characters(http, field):
    assert http.patch("/api/me", json={field: "ab\x00c"}).status_code == 422
    assert service.__name__                                                        # app still alive:
    assert http.get("/api/me").status_code == 200


def test_chat_failure_is_a_clean_event(http, monkeypatch):
    from twiggy import agent
    monkeypatch.setattr(agent, "_load_state", broken)
    r = http.post("/api/chat", json={"messages": [{"role": "user", "content": "hi"}]})
    assert '"type": "error"' in r.text and clean(r.text, "Something went wrong")
