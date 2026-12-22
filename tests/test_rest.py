"""The REST commerce API: same service layer, so the same rules as MCP (red-team H6)."""
import uuid

import pytest
from fastapi.testclient import TestClient

from tests.helpers import sql
from twiggy.main import create_app

pytestmark = pytest.mark.usefixtures("isolated_schema")
DOSA = "D0001"      # Bengaluru, veg, Rs 343


@pytest.fixture(scope="module")
def http(isolated_schema):
    with TestClient(create_app()) as c:
        yield c


class User:
    def __init__(self, http, **profile):
        body = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 5000} | profile
        self.http, self.h = http, {"Authorization": "Bearer " + http.post("/api/eval/token", json=body).json()["token"]}

    def get(self, path, **params):
        return self.http.get("/api" + path, headers=self.h, params=params)

    def post(self, path, **body):
        return self.http.post("/api" + path, headers=self.h, json=body)

    def add(self, dish_id, quantity=1, **kw):
        return self.post("/cart/items", dish_id=dish_id, quantity=quantity, **kw)


def refused(r, code, status=409):
    return r.status_code == status and r.json()["detail"]["error"] == code


def test_full_order_flow(http):
    u = User(http, allergens=["peanuts"])
    found = u.get("/restaurants", max_price_rupees=300, limit=3).json()["restaurants"]
    dish = found[0]["matching_dishes"][0]
    assert "peanut" not in dish["allergens"] and dish["price_paise"] <= 30000
    menu = u.get(f"/restaurants/{found[0]['id']}/menu").json()
    assert dish["id"] in [d["id"] for d in menu["dishes"]]
    assert u.add(dish["id"]).json()["lines"][0]["dish_id"] == dish["id"]
    pv = u.post("/orders/preview").json()
    r = u.post("/orders", confirmation_id=pv["confirmation_id"])
    assert r.status_code == 201 and r.json()["total_paise"] == pv["total_paise"]
    oid = r.json()["order_id"]
    assert u.get(f"/orders/{oid}").json()["order"]["status"] == "PLACED"
    assert u.get("/orders/latest").json()["order"]["order_id"] == oid
    assert u.post(f"/orders/{oid}/cancel").json()["status"] == "CANCELLED"


def test_edit_and_remove_cart_items(http):
    u = User(http)
    u.add(DOSA)
    assert u.add(DOSA, 3, mode="set").json()["lines"][0]["quantity"] == 3
    assert u.add(DOSA, 0, mode="set").json()["empty"]


def test_same_refusals_as_mcp(http):
    u = User(http, allergens=["tree_nuts"], city="Mumbai", diet="nonveg")
    assert refused(u.add("D1700"), "ALLERGEN")
    assert refused(u.add(DOSA), "OUT_OF_DELIVERY_AREA")
    assert refused(User(http).add("D9999"), "DISH_NOT_FOUND", 404)
    egg = sql("select d.id from dishes d join restaurants r on r.id=d.restaurant_id where d.veg_type='egg' "
              "and r.city='Bengaluru' limit 1")[0]["id"]
    assert refused(User(http).add(egg), "DIET")
    closed = sql("select d.id from dishes d join restaurants r on r.id=d.restaurant_id where not r.is_open "
                 "and r.city='Bengaluru' and d.veg_type='veg' limit 1")
    assert closed and refused(User(http).add(closed[0]["id"]), "RESTAURANT_CLOSED")


def test_confirmation_rules(http):
    u = User(http)
    assert refused(u.post("/orders/preview"), "CART_EMPTY")
    u.add(DOSA, 7)
    assert refused(u.post("/orders", confirmation_id="cf_made_up"), "INVALID_CONFIRMATION")
    assert refused(u.post("/orders/preview", max_total_rupees=300), "OVER_REQUEST_BUDGET")
    cid = u.post("/orders/preview").json()["confirmation_id"]
    assert refused(User(http).post("/orders", confirmation_id=cid), "INVALID_CONFIRMATION")       # another user
    first = u.post("/orders", confirmation_id=cid, acknowledge_high_value=True)
    assert refused(first, "NEEDS_EXTRA_CONFIRMATION") and u.get("/orders/latest").status_code == 404
    assert u.post("/orders", confirmation_id=cid, acknowledge_high_value=True).status_code == 201
    assert refused(u.post("/orders", confirmation_id=cid, acknowledge_high_value=True), "CONFIRMATION_ALREADY_USED")


def test_orders_are_private(http):
    a, b = User(http), User(http)
    a.add(DOSA)
    oid = a.post("/orders", confirmation_id=a.post("/orders/preview").json()["confirmation_id"]).json()["order_id"]
    assert b.get(f"/orders/{oid}").status_code == 404 and b.post(f"/orders/{oid}/cancel").status_code == 404


def test_auth_and_input_validation(http):
    for method, path in [("get", "/restaurants"), ("get", "/restaurants/R001/menu"), ("get", "/cart"), ("post", "/cart/items"),
                         ("post", "/orders/preview"), ("post", "/orders"), ("get", "/orders/latest"), ("post", "/orders/x/cancel")]:
        assert getattr(http, method)("/api" + path).status_code == 401, path
    u = User(http)
    assert u.add(DOSA, 21).status_code == u.add(DOSA, -1).status_code == u.add("D0001'; --").status_code == 422
    assert u.get("/restaurants", limit=99).status_code == u.get("/restaurants", sort="magic").status_code == 422
    assert u.get("/restaurants", cuisine="a\x00b").status_code == 422
    assert u.get("/restaurants/R9999/menu").status_code == 404


# ---- old city names, any letter case, everywhere a city is taken (red-team L4)
@pytest.mark.parametrize("written,city", [
    ("Bangalore", "Bengaluru"), ("BANGALORE", "Bengaluru"), (" bengaluru ", "Bengaluru"), ("bOmBaY", "Mumbai"),
    ("Madras", "Chennai"), ("poona", "Pune"), ("New  Delhi", "Delhi"), ("hyderabad", "Hyderabad")])
def test_old_city_names_work_everywhere(http, written, city):
    body = {"diet": "veg", "allergens": [], "city": written, "budget": 500}
    r = http.post("/api/eval/token", json=body)
    assert r.status_code == 200
    h = {"Authorization": "Bearer " + r.json()["token"]}
    me = http.get("/api/me", headers=h).json()
    assert (me["city"], me["address"]) == (city, f"Central {city}")
    mail = {"email": f"{uuid.uuid4().hex}@example.com", "password": "long enough"}
    r = http.post("/api/auth/signup", json=body | mail | {"address": f"12 Main Road, {written}"})
    assert r.status_code == 200
    start = "Pune" if city != "Pune" else "Delhi"
    http.patch("/api/me", headers=h, json={"city": start})
    assert http.patch("/api/me", headers=h, json={"city": written}).json()["city"] == city
    found = http.get("/api/restaurants", headers=h, params={"city": written}).json()
    assert found["count"] and all(x["city"] == city and x["deliverable"] for x in found["restaurants"])
    r = http.post("/mcp", headers=h | {"Accept": "application/json, text/event-stream"}, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "search_restaurants", "arguments": {"city": written}}})
    assert r.json()["result"]["structuredContent"]["restaurants"][0]["city"] == city


def test_unknown_city_is_still_refused_with_the_supported_list(http):
    r = http.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Atlantis", "budget": 500})
    assert r.status_code == 422 and "Bengaluru" in r.text
