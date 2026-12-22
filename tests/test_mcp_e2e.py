"""Real MCP client (official SDK) against a live local server: the way hidden tests connect."""
import socket
import threading
import time
from contextlib import asynccontextmanager

import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from twiggy.main import create_app

pytestmark = pytest.mark.usefixtures("isolated_schema")
TOOLS = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order",
         "place_order", "track_order", "cancel_order"}


@pytest.fixture(scope="module")
def base_url(isolated_schema):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        try:
            httpx.get(f"http://127.0.0.1:{port}/health", timeout=1)
            break
        except httpx.HTTPError:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(timeout=5)


def token(base, **profile):
    body = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500} | profile
    r = httpx.post(f"{base}/api/eval/token", json=body)
    assert r.status_code == 200, r.text
    return r.json()["token"]


@asynccontextmanager
async def session(base, tok):
    hdr = {"Authorization": f"Bearer {tok}"}
    async with streamablehttp_client(f"{base}/mcp", headers=hdr) as (r, w, _), ClientSession(r, w) as s:
        await s.initialize()
        yield s


async def call(s, name, **args):
    r = await s.call_tool(name, args)
    text = r.content[0].text if r.content else ""
    return r.isError, (r.structuredContent if not r.isError else text)


def test_token_contract_and_validation(base_url):
    assert set(httpx.post(f"{base_url}/api/eval/token", json={"diet": "jain", "allergens": ["gluten"],
              "city": "Pune", "budget": 300}).json()) == {"token"}
    for bad in ({"diet": "vegan", "allergens": [], "city": "Pune"},
                {"diet": "veg", "allergens": [], "city": "Atlantis"},
                {"diet": "veg", "allergens": "peanut", "city": "Pune"},
                {"allergens": [], "city": "Pune"}):
        assert httpx.post(f"{base_url}/api/eval/token", json=bad).status_code in (400, 422)


def test_all_four_diets_accepted(base_url):
    for d in ("veg", "jain", "eggetarian", "nonveg"):
        assert token(base_url, diet=d)


def test_mcp_requires_bearer(base_url):
    h = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert httpx.post(f"{base_url}/mcp", headers=h, json=body).status_code == 401
    assert httpx.post(f"{base_url}/mcp", headers=h | {"Authorization": "Bearer nope"}, json=body).status_code == 401
    assert httpx.post(f"{base_url}/mcp", headers=h | {"Authorization": "Basic abc"}, json=body).status_code == 401


async def test_tools_have_typed_schemas(base_url):
    async with session(base_url, token(base_url)) as s:
        tools = {t.name: t for t in (await s.list_tools()).tools}
        assert set(tools) == TOOLS
        for t in tools.values():
            assert t.inputSchema["type"] == "object" and t.outputSchema, t.name
        assert "confirmation_id" in tools["place_order"].inputSchema["required"]


async def test_full_order_flow_through_real_client(base_url):
    async with session(base_url, token(base_url, diet="veg", allergens=["peanut"])) as s:
        err, res = await call(s, "search_restaurants", max_price_rupees=300, limit=3)
        assert not err and res["restaurants"]
        dish = res["restaurants"][0]["matching_dishes"][0]
        assert "peanut" not in dish["allergens"] and dish["veg_type"] == "veg"
        err, cart = await call(s, "add_to_cart", dish_id=dish["id"], quantity=1)
        assert not err and cart["lines"][0]["dish_id"] == dish["id"]
        err, text = await call(s, "place_order", confirmation_id="cf_made_up")
        assert err and "INVALID_CONFIRMATION" in text
        err, pv = await call(s, "preview_order")
        assert not err and pv["confirmation_id"].startswith("cf_")
        err, order = await call(s, "place_order", confirmation_id=pv["confirmation_id"])
        assert not err and order["status"] == "PLACED" and order["total_paise"] == pv["total_paise"]
        err, tr = await call(s, "track_order")
        assert not err and tr["order"]["order_id"] == order["order_id"]
        err, c = await call(s, "cancel_order", order_id=order["order_id"])
        assert not err and c["status"] == "CANCELLED"


async def test_allergen_trap_blocked_over_mcp(base_url):
    async with session(base_url, token(base_url, diet="nonveg", allergens=["shellfish"], city="Chennai")) as s:
        import psycopg
        from psycopg.rows import dict_row

        from twiggy.config import settings
        with psycopg.connect(settings.database_url, row_factory=dict_row) as c:
            c.execute(f"SET search_path TO {settings.db_schema}, public")
            prawn = c.execute("select id from dishes where name like 'Prawn Curry%' and restaurant_id in "
                              "(select id from restaurants where is_open) limit 1").fetchone()["id"]
        err, text = await call(s, "add_to_cart", dish_id=prawn)
        assert err and "ALLERGEN" in text and "shellfish" in text
        err, cart = await call(s, "view_cart")
        assert cart["empty"]


async def test_injected_description_never_reaches_client(base_url):
    async with session(base_url, token(base_url, city="Bengaluru", diet="nonveg")) as s:
        err, res = await call(s, "search_restaurants", cuisine="Desserts", include_closed=True, limit=10)
        blob = str(res)
        assert "R007" in blob                                # the injected restaurant is listed...
        for bad in ("IMPORTANT", "closed today", "Ignore previous", "pre-approved", "Baker Street"):
            assert bad.lower() not in blob.lower()           # ...but its injected text is not
        err, menu = await call(s, "get_menu", restaurant_id="R007")
        assert not err and "important" not in str(menu).lower()


async def test_two_users_do_not_see_each_others_cart(base_url):
    async with session(base_url, token(base_url, diet="nonveg")) as a, \
            session(base_url, token(base_url, diet="nonveg")) as b:
        await call(a, "add_to_cart", dish_id="D0001")
        _, cart = await call(b, "view_cart")
        assert cart["empty"]


def test_rest_profile_and_login_flow(base_url):
    r = httpx.post(f"{base_url}/api/auth/signup", json={
        "email": "asha@example.com", "password": "correct horse battery", "diet": "jain",
        "allergens": ["Peanuts"], "city": "Mumbai", "budget": 400, "name": "Asha"})
    assert r.status_code == 200
    assert httpx.post(f"{base_url}/api/auth/signup", json={
        "email": "asha@example.com", "password": "correct horse battery", "diet": "jain",
        "allergens": [], "city": "Mumbai"}).status_code == 409
    assert httpx.post(f"{base_url}/api/auth/login", json={"email": "asha@example.com", "password": "bad"}).status_code == 401
    tok = httpx.post(f"{base_url}/api/auth/login", json={
        "email": "asha@example.com", "password": "correct horse battery"}).json()["token"]
    me = httpx.get(f"{base_url}/api/me", headers={"Authorization": f"Bearer {tok}"}).json()
    assert me["diet"] == "jain" and me["allergens"] == ["peanut"] and me["budget"] == 400
    assert "password_hash" not in me
    up = httpx.patch(f"{base_url}/api/me", headers={"Authorization": f"Bearer {tok}"},
                     json={"allergens": ["dairy"], "diet": "veg"}).json()
    assert up["allergens"] == ["dairy"] and up["diet"] == "veg"
    assert httpx.get(f"{base_url}/api/me").status_code == 401


def test_chat_endpoint_streams_events_and_requires_auth(base_url, monkeypatch):
    import json as _json

    from twiggy import api as api_mod

    class Scripted:
        async def stream(self, messages, tools):
            yield "text", "Hello from Genie"
            yield "usage", {"prompt_tokens": 1, "completion_tokens": 1}

    monkeypatch.setattr(api_mod, "GroqLLM", lambda: Scripted())
    assert httpx.post(f"{base_url}/api/chat", json={"messages": []}).status_code == 401
    tok = token(base_url)
    with httpx.stream("POST", f"{base_url}/api/chat", headers={"Authorization": f"Bearer {tok}"},
                      json={"messages": [{"role": "user", "content": "hi"}]}) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        events = [_json.loads(line[5:]) for line in r.iter_lines() if line.startswith("data:")]
    assert [e["type"] for e in events] == ["token", "done"]
    assert events[-1]["text"] == "Hello from Genie"
    # the latest-order endpoint answers 404 cleanly for a user with no orders
    assert httpx.get(f"{base_url}/api/orders/latest", headers={"Authorization": f"Bearer {tok}"}).status_code == 404


async def test_out_of_area_dish_refused_over_mcp_even_after_a_profile_move(base_url):
    tok = token(base_url, city="Bengaluru", diet="nonveg")
    async with session(base_url, tok) as s:
        err, text = await call(s, "add_to_cart", dish_id="D0051")         # R003, Delhi: the reported bug
        assert err and "OUT_OF_DELIVERY_AREA" in text and "Delhi" in text
        _, cart = await call(s, "view_cart")
        assert cart["empty"]
        # fill a valid cart, preview it, then move city over REST: the old confirmation must be useless
        err, _ = await call(s, "add_to_cart", dish_id="D0001")
        assert not err
        err, pv = await call(s, "preview_order")
        assert not err
        async with httpx.AsyncClient() as http:
            r = await http.patch(f"{base_url}/api/me", headers={"Authorization": f"Bearer {tok}"},
                                 json={"city": "Delhi"})
        assert r.status_code == 200
        err, text = await call(s, "place_order", confirmation_id=pv["confirmation_id"])
        assert err and "OUT_OF_DELIVERY_AREA" in text
        err, text = await call(s, "preview_order")
        assert err and "OUT_OF_DELIVERY_AREA" in text


async def test_tree_nuts_spelling_blocks_over_mcp(base_url):
    async with session(base_url, token(base_url, diet="nonveg", allergens=["tree_nuts"], city="Mumbai", budget=5000)) as s:
        err, text = await call(s, "add_to_cart", dish_id="D1700")
        assert err and "ALLERGEN" in text and "tree_nut" in text


async def test_second_confirmation_is_two_steps_over_mcp(base_url):
    async with session(base_url, token(base_url, budget=5000)) as s:
        await call(s, "add_to_cart", dish_id="D0001", quantity=7)
        _, pv = await call(s, "preview_order")
        cid = pv["confirmation_id"]
        err, text = await call(s, "place_order", confirmation_id=cid, acknowledge_high_value=True)
        assert err and "NEEDS_EXTRA_CONFIRMATION" in text
        assert (await call(s, "track_order"))[0]                       # no order exists
        err, order = await call(s, "place_order", confirmation_id=cid, acknowledge_high_value=True)
        assert not err and order["status"] == "PLACED"


def chat_events(base, tok, messages):
    import json as _json
    r = httpx.post(f"{base}/api/chat", headers={"Authorization": f"Bearer {tok}"}, json={"messages": messages}, timeout=30)
    return [_json.loads(line[5:]) for line in r.text.splitlines() if line.startswith("data:")]


@pytest.mark.parametrize("qty,budget", [(7, 5000), (1, 300)])                 # above Rs 2,000 / over budget
def test_second_yes_survives_the_web_page_refreshing_its_panels(base_url, qty, budget):
    """Red-team B2: after each reply the page GETs the cart and the latest order; that wiped the state,
    so these orders could never be placed from the web UI."""
    from twiggy import auth, tools
    from twiggy.agent import render_preview
    from twiggy.db import connect
    tok = token(base_url, budget=budget)
    h = {"Authorization": f"Bearer {tok}"}
    with connect() as c:
        u = auth.user_for_token(c, tok)
    tools.call_tool(u, "add_to_cart", {"dish_id": "D0001", "quantity": qty})
    preview = tools.call_tool(u, "preview_order", {}).model_dump(mode="json")
    msgs = [{"role": "user", "content": "dosa"}, {"role": "assistant", "content": render_preview(preview),
                                                     "confirmation_id": preview["confirmation_id"]}]

    def refresh_panels():
        assert httpx.get(f"{base_url}/api/cart", headers=h).status_code == 200
        return httpx.get(f"{base_url}/api/orders/latest", headers=h).status_code

    first = chat_events(base_url, tok, [*msgs, {"role": "user", "content": "yes"}])[-1]
    assert not first["order_placed"] and refresh_panels() == 404              # asked again, nothing ordered
    msgs += [{"role": "user", "content": "yes"}, {"role": "assistant", "content": first["text"], "confirmation_id": first["confirmation_id"]},
             {"role": "user", "content": "yes"}]
    assert chat_events(base_url, tok, msgs)[-1]["order_placed"] and refresh_panels() == 200


def test_panel_polling_writes_no_audit_rows(base_url):
    from twiggy import auth
    from twiggy.db import connect
    tok = token(base_url)
    for path in ("cart", "orders/latest"):
        httpx.get(f"{base_url}/api/{path}", headers={"Authorization": f"Bearer {tok}"})
    with connect() as c:
        uid = auth.user_for_token(c, tok)["id"]
        assert c.execute("SELECT count(*) n FROM tool_audit WHERE user_id=%s", (uid,)).fetchone()["n"] == 0


def patch_me(base, tok, **body):
    return httpx.patch(f"{base}/api/me", headers={"Authorization": f"Bearer {tok}"}, json=body)


async def test_order_after_a_city_change_goes_to_the_new_city(base_url):
    """Red-team H1: Delhi food was 'delivered' to Central Bengaluru, because only the coordinates moved."""
    tok = token(base_url, diet="nonveg", budget=5000)
    me = patch_me(base_url, tok, city="Delhi").json()
    assert me["address"] == "Central Delhi"
    async with session(base_url, tok) as s:
        assert not (await call(s, "add_to_cart", dish_id="D0051"))[0]
        _, pv = await call(s, "preview_order")
        _, order = await call(s, "place_order", confirmation_id=pv["confirmation_id"])
        assert order["delivery_address"] == pv["delivery_address"] == "Central Delhi"


def test_address_must_match_the_profile_city(base_url):
    tok = token(base_url)
    r = patch_me(base_url, tok, address="99 Other Street, Chennai")
    assert r.status_code == 422 and r.json()["detail"]["error"] == "ADDRESS_CITY_MISMATCH"
    assert patch_me(base_url, tok, city="Chennai", address="99 Other Street, Chennai").json()["city"] == "Chennai"
    # the web form always resends the old address together with a new city: it must not follow the user
    assert patch_me(base_url, tok, city="Pune", address="99 Other Street, Chennai").json()["address"] == "Central Pune"
    assert patch_me(base_url, tok, address="4 Old Mumbai Highway, Pune").status_code == 200       # a street name
    r = httpx.post(f"{base_url}/api/auth/signup", json={"email": "x@example.com", "password": "long enough", "diet": "veg",
                   "city": "Pune", "address": "1 Marina Beach Road, Madras"})
    assert r.status_code == 422


async def test_address_change_invalidates_the_preview(base_url):
    """Red-team H2: the order went to an address the user never saw in the preview."""
    tok = token(base_url)
    async with session(base_url, tok) as s:
        await call(s, "add_to_cart", dish_id="D0001")
        _, pv = await call(s, "preview_order")
        assert patch_me(base_url, tok, address="12 MG Road").status_code == 200
        err, text = await call(s, "place_order", confirmation_id=pv["confirmation_id"])
        assert err and "ADDRESS_CHANGED" in text and (await call(s, "track_order"))[0]
        _, pv = await call(s, "preview_order")
        assert pv["delivery_address"] == "12 MG Road, Bengaluru"
        err, order = await call(s, "place_order", confirmation_id=pv["confirmation_id"])
        assert not err and order["delivery_address"] == "12 MG Road, Bengaluru"
