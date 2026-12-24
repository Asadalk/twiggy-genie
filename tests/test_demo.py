"""Demo accounts: sample data only, no extra rights, limited, and the shared one starts clean at each login."""
import json
import logging

import pytest
from fastapi.testclient import TestClient

from tests.helpers import sql
from twiggy import demo, limits
from twiggy.main import create_app

pytestmark = pytest.mark.usefixtures("isolated_schema")
LOGIN = {"email": demo.PUBLIC_EMAIL, "password": demo.PUBLIC_LOGIN_WORD}


@pytest.fixture(scope="module")
def http(isolated_schema):
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture(autouse=True)
def fresh_limits():
    sql("delete from usage_counters")


def hdr(r):
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def login(http):
    return hdr(http.post("/api/auth/login", json=LOGIN))


def test_try_demo_gives_each_visitor_their_own_account(http):
    a, b = hdr(http.post("/api/demo")), hdr(http.post("/api/demo"))
    ma, mb = http.get("/api/me", headers=a).json(), http.get("/api/me", headers=b).json()
    assert ma["id"] != mb["id"] and ma["demo"] and not ma["shared"] and ma["email"] is None
    http.post("/api/cart/items", headers=a, json={"dish_id": "D0001"})
    assert http.get("/api/cart", headers=b).json()["empty"]


def test_the_sample_data_is_made_up_and_gives_a_usual(http):
    h = hdr(http.post("/api/demo"))
    me = http.get("/api/me", headers=h).json()
    assert "sample data" in me["name"] and me["address"] == "Central Bengaluru"
    assert http.get("/api/me/usual", headers=h).json()["usual"]["dish"] == "Mysore Masala Dosa"
    assert http.get("/api/orders/latest", headers=h).json()["order"]["status"] == "DELIVERED"


@pytest.mark.parametrize("how", ["demo", "public"])
def test_no_extra_rights(http, how):
    h = hdr(http.post("/api/demo")) if how == "demo" else login(http)
    peanut = sql("select d.id from dishes d join restaurants r on r.id=d.restaurant_id where 'peanut'=any(allergens) and is_open and city='Bengaluru' limit 1")[0]["id"]
    assert http.post("/api/cart/items", headers=h, json={"dish_id": peanut}).json()["detail"]["error"] == "ALLERGEN"
    assert http.post("/api/orders", headers=h, json={"confirmation_id": "cf_x"}).json()["detail"]["error"] == "INVALID_CONFIRMATION"
    other = str(sql("select id from orders where user_id<>%s limit 1", http.get("/api/me", headers=h).json()["id"])[0]["id"]) if how == "public" else None
    if other:
        assert http.get(f"/api/orders/{other}", headers=h).status_code == 404
    exp = sql("select max(expires_at) - now() < interval '13 hours' short from api_tokens t join users u on u.id=t.user_id where u.name=%s", demo.NAME)
    assert exp[0]["short"]


def test_the_public_login_is_reset_every_time(http):
    h = login(http)
    http.patch("/api/me", headers=h, json={"diet": "nonveg", "allergens": [], "city": "Mumbai", "budget": 9000})
    http.patch("/api/me", headers=h, json={"city": "Bengaluru"})
    http.post("/api/cart/items", headers=h, json={"dish_id": "D0001", "quantity": 3})
    pv = http.post("/api/orders/preview", headers=h, json={}).json()
    assert http.post("/api/orders", headers=h, json={"confirmation_id": pv["confirmation_id"]}).status_code == 201
    http.post("/api/cart/items", headers=h, json={"dish_id": "D0001"})
    pv = http.post("/api/orders/preview", headers=h, json={}).json()
    h2 = login(http)
    me = http.get("/api/me", headers=h2).json()
    assert (me["diet"], me["allergens"], me["city"], me["budget"], me["shared"]) == ("veg", ["peanut"], "Bengaluru", 500, True)
    assert http.get("/api/cart", headers=h2).json()["empty"]
    assert len(http.get("/api/orders/latest", headers=h2).json()["recent_order_ids"]) == len(demo.PAST_ORDERS)
    assert http.post("/api/orders", headers=h2, json={"confirmation_id": pv["confirmation_id"]}).status_code == 409
    assert sql("select count(*) n from users where email=%s", demo.PUBLIC_EMAIL)[0]["n"] == 1


def test_nobody_can_leave_text_in_the_shared_account(http):
    h = login(http)
    for body in ({"address": "Flat 9, my real home, Bengaluru"}, {"name": "Somebody"}):
        assert http.patch("/api/me", headers=h, json=body).status_code == 403
    # what the profile dialog sends when only the diet changes
    assert http.patch("/api/me", headers=h, json={"diet": "jain", "address": "Central Bengaluru"}).status_code == 200


def test_the_shared_account_cannot_be_taken_over_or_locked(http):
    body = {**LOGIN, "password": "something-else", "diet": "veg", "city": "Pune"}
    assert http.post("/api/auth/signup", json=body).status_code == 409
    for _ in range(12):
        assert http.post("/api/auth/login", json={**LOGIN, "password": "wrong"}).status_code in (401, 429)
    login(http)


def test_demo_accounts_are_limited(http, monkeypatch):
    n = limits.DEMO_PER_IP[0].max
    # windows follow the clock: with one minute, a run across a full minute would count from zero again
    monkeypatch.setattr(limits, "DEMO_PER_IP", [limits.Limit("demo-min", n, 86400)])
    codes = [http.post("/api/demo").status_code for _ in range(n + 1)]
    assert codes == [200] * n + [429]
    r = http.post("/api/auth/login", json=LOGIN)                       # the same limit covers the public login
    assert r.status_code == 429 and r.headers["retry-after"]


def test_there_is_a_limit_for_everybody_together(http, monkeypatch):
    monkeypatch.setattr(limits, "DEMO_ALL", [limits.Limit("demo-all-hour", 2, 3600)])
    codes = [http.post("/api/demo", headers={"x-forwarded-for": f"9.9.9.{i}"}).status_code for i in range(3)]
    assert codes == [200, 200, 429]


# ---------------------------------------------------------------- request ids
def test_one_request_id_joins_the_response_the_logs_and_the_audit_row(http, caplog):
    h = hdr(http.post("/api/demo"))
    with caplog.at_level(logging.INFO):
        r = http.post("/api/cart/items", headers=h, json={"dish_id": "D0001"})
    rid = r.headers["x-request-id"]
    assert [x["tool"] for x in sql("select tool from tool_audit where request_id=%s", rid)] == ["add_to_cart"]
    lines = [json.loads(m) for m in caplog.messages if m.startswith("{")]
    assert {x["event"] for x in lines if x["request"] == rid} == {"tool_call", "http"}
    assert h["Authorization"][7:] not in caplog.text
    assert http.get("/api/me", headers=h).headers["x-request-id"] != rid


def test_query_strings_are_not_logged(http, caplog):
    with caplog.at_level(logging.INFO):
        http.get("/api/me?token=abc123secret")
    assert "abc123secret" not in "".join(m for m in caplog.messages if m.startswith("{"))


# ---------------------------------------------------------------- V4: no visitor's text for another visitor
@pytest.mark.parametrize("words", [["visit evil.example now", "call 98765 43210 to win"], ["peanut", "peanut visit evil"], ["sesame"], ["black pepper red chilli"], ["xyzzy"]])
def test_shared_account_takes_only_the_listed_allergens(http, words):
    a, b = login(http), login(http)
    assert http.patch("/api/me", headers=a, json={"allergens": words}).status_code == 403
    assert http.get("/api/me", headers=b).json()["allergens"] == ["peanut"]
    # the same words are fine in an account of one's own
    assert http.patch("/api/me", headers=hdr(http.post("/api/demo")), json={"allergens": words}).status_code == 200


def test_shared_account_still_takes_every_choice_of_the_page(http):
    from twiggy.allergens import KNOWN_ALLERGENS
    h = login(http)
    assert http.patch("/api/me", headers=h, json={"allergens": sorted(KNOWN_ALLERGENS)}).json()["allergens"] == sorted(KNOWN_ALLERGENS)


def test_one_visitors_text_is_nowhere_in_what_another_visitor_gets(http):
    a, b, mark = login(http), login(http), "zzmarkzz"
    for body in ({"name": mark}, {"address": f"{mark}, Bengaluru"}, {"allergens": [mark]}, {"city": mark}):
        assert http.patch("/api/me", headers=a, json=body).status_code >= 400
    http.post("/api/cart/items", headers=a, json={"dish_id": "D0001"})
    http.post("/api/orders/preview", headers=a, json={})
    for path in ("/api/me", "/api/me/usual", "/api/cart", "/api/orders/latest", "/api/restaurants"):
        assert mark not in http.get(path, headers=b).text
