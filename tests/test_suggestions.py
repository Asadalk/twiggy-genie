"""Dishes for the time of day, shown when a chat opens: right hour in India, only what can really be ordered, and nothing happens by itself."""
import json
import re
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from tests.helpers import call as svc
from tests.helpers import cart_add, mkuser, sql
from tests.test_mcp_e2e import base_url  # noqa: F401 - fixture
from tests.test_usual import past
from twiggy import service, suggestions
from twiggy.agent import is_affirmative, is_negative
from twiggy.db import connect
from twiggy.restrictions import chat_rules
from twiggy.spending import limit_in
from twiggy.suggestions import IST, SLOTS, slot_at, suggest
from twiggy.usual import asks_usual

pytestmark = pytest.mark.usefixtures("isolated_schema")
JS = (Path(__file__).parent.parent / "web" / "app.js").read_text(encoding="utf8")
HOURS = [8, 13, 17, 20, 1]                                    # one in every slot
CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]


def at(hour, minute=0):
    return datetime(2026, 12, 26, hour, minute, tzinfo=IST)


def got(u, hour=8):
    with connect() as c:
        return suggest(c, u, at(hour))[1]


def base(s):
    return s.dish.split(" (")[0]


@pytest.mark.parametrize("hour,minute,title", [
    (4, 59, "late at night"), (5, 0, "breakfast"), (10, 59, "breakfast"), (11, 0, "lunch"), (15, 59, "lunch"), (16, 0, "snack"), (18, 59, "snack"),
    (19, 0, "dinner"), (22, 59, "dinner"), (23, 0, "late at night"), (0, 0, "late at night")])
def test_every_hour_has_its_slot(hour, minute, title):
    assert title in slot_at(at(hour, minute))[0]


def test_the_hour_is_the_one_in_india_not_on_the_server():
    assert "breakfast" in slot_at(datetime(2026, 12, 26, 0, 0, tzinfo=UTC))[0]           # 05:30 in India
    assert "late at night" in slot_at(datetime(2026, 12, 25, 23, 29, tzinfo=UTC))[0]      # 04:59
    assert "dinner" in slot_at(datetime(2026, 12, 26, 14, 0, tzinfo=UTC))[0]              # 19:30


def test_every_dish_in_the_lists_is_on_a_menu():
    names = {r["n"] for r in sql("select distinct split_part(name, ' (', 1) as n from dishes")}
    assert {d for _, _, ds in SLOTS for d in ds} <= names


@pytest.mark.parametrize("city", CITIES)
@pytest.mark.parametrize("diet,allergens,budget", [
    ("nonveg", [], None), ("veg", ["peanut"], 500), ("jain", [], None), ("eggetarian", ["dairy"], 400), ("veg", ["gluten", "soy"], None),
    ("nonveg", ["fish", "shellfish", "tree_nut"], 300), ("jain", ["dairy", "peanut", "tree_nut", "gluten"], None), ("nonveg", ["egg"], 250)])
def test_every_suggestion_passes_the_real_order_checks(city, diet, allergens, budget):
    """Not a copy of the rules: each dish goes through add_to_cart and preview_order, and needs no second yes."""
    u = mkuser(diet, allergens, city, budget)
    for hour in HOURS:
        found = got(u, hour)
        assert len(found) <= 3 and len({base(s) for s in found}) == len(found)
        assert found or budget, "without a budget every one of these profiles has something at every hour"
        for s in found:
            assert base(s) in slot_at(at(hour))[1]
            sql("delete from cart_items where user_id=%s", u["id"])
            cart_add(u, s.dish_id, replace_cart=True)
            pv = svc(service.preview_order, u)
            assert not pv.requires_extra_confirmation and pv.restaurant_name == s.restaurant and pv.lines[0].unit_price_paise == s.price_paise
            assert budget is None or pv.total_paise <= budget * 100


def test_budget_includes_the_delivery_fee():
    price = got(mkuser(), 8)[0].price_paise // 100
    first = got(mkuser(), 8)[0].dish_id
    assert first in [s.dish_id for s in got(mkuser(budget=price + 30), 8)]
    assert first not in [s.dish_id for s in got(mkuser(budget=price + 29), 8)]
    assert got(mkuser(budget=50), 8) == []


def test_closed_restaurants_are_left_out():
    u = mkuser()
    first = got(u)[0]
    sql("update restaurants set is_open=false where id=%s", first.restaurant_id)
    try:
        assert got(u) and first.restaurant_id not in [s.restaurant_id for s in got(u)]
    finally:
        sql("update restaurants set is_open=true where id=%s", first.restaurant_id)


def test_too_far_away_or_a_wrong_address_gives_nothing():
    u = mkuser()
    assert got({**u, "address_lat": u["address_lat"] + 1}) == []                   # 111 km north
    assert got({**u, "address_text": "12 Marine Drive, Mumbai"}) == []             # ordering refuses it, so nothing is offered


@pytest.mark.parametrize("allergy", ["sesame", "mustard", "zzzz"])
def test_an_allergy_we_cannot_verify_gets_no_suggestions(allergy):
    assert got(mkuser(allergens=[allergy])) == []


def test_a_restaurant_with_injected_text_is_left_out():
    u = mkuser()
    first = got(u)[0]
    sql("update restaurants set injection_suspected=true where id=%s", first.restaurant_id)
    try:
        assert first.restaurant_id not in [s.restaurant_id for s in got(u)]
    finally:
        sql("update restaurants set injection_suspected=false where id=%s", first.restaurant_id)


def test_the_usual_is_not_suggested_twice(monkeypatch):
    u = mkuser()
    first = got(u)[0]
    past(u, first.dish_id)
    assert got(u) and base(first) not in [base(s) for s in got(u)]
    monkeypatch.setattr(suggestions, "HOW_MANY", 99)                        # the whole list, not only the best three
    assert base(first) not in [base(s) for s in got(u)]
    # the usual has no button while its restaurant is closed: then the same dish from another one is welcome
    sql("update restaurants set is_open=false where id=%s", first.restaurant_id)
    try:
        assert base(first) in [base(s) for s in got(u)]
    finally:
        sql("update restaurants set is_open=true where id=%s", first.restaurant_id)


def test_the_text_of_a_click_is_only_a_dish_request():
    """Whatever dish and restaurant it names, no code reads a yes, a no, a limit, a food rule or "my usual" into it."""
    names = [r["n"] for r in sql("select distinct name as n from dishes") if r["n"].split(" (")[0] in {d for _, _, ds in SLOTS for d in ds}]
    rests = [r["name"] for r in sql("select name from restaurants where not injection_suspected")]
    for text in {f"{n} from {rests[0]}" for n in names} | {f"Masala Dosa from {r}" for r in rests}:
        rules = chat_rules([{"role": "user", "content": text}])
        assert not is_affirmative(text) and not is_negative(text) and not asks_usual(text) and limit_in(text) == (False, None), text
        assert not rules.allergens and rules.diet is None and not rules.note, text


def test_the_endpoint_reads_and_changes_nothing(base_url):  # noqa: F811
    token = httpx.post(f"{base_url}/api/eval/token", json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}).json()["token"]
    head = {"Authorization": f"Bearer {token}"}
    count = "select (select count(*) from cart_items) + (select count(*) from confirmations) + (select count(*) from orders) as n"
    before = sql(count)
    r = httpx.get(f"{base_url}/api/me/suggestions", headers=head)
    assert r.status_code == 200 and len(r.json()["dishes"]) == 3 and r.json()["title"].startswith("Good for")
    assert set(r.json()["dishes"][0]) == {"dish", "restaurant", "price_paise"}
    assert sql(count) == before and httpx.get(f"{base_url}/api/cart", headers=head).json()["empty"]
    assert httpx.get(f"{base_url}/api/me/suggestions").status_code == 401


def test_no_ai_is_involved():
    src = Path(suggestions.__file__).read_text(encoding="utf8")
    assert not re.search(r"import.*(llm|agent)|INSERT|UPDATE|DELETE", src)


# ---------------------------------------------------------------- the page, in Node with a fake document
node = pytest.mark.skipif(not shutil.which("node"), reason="needs Node (CI has it)")


def run(body: str):
    code = re.search(r"async function suggestTime\(\).*?\n}\n", JS, re.DOTALL)[0] + re.search(r"^const inr = .*$", JS, re.MULTILINE)[0]
    js = """
    const row = { kids: [], replaceChildren(...k) { this.kids = k; } }, $ = () => row, sent = [], send = (t) => sent.push(t);
    globalThis.document = { createElement: () => ({}) };
    const state = { me: { id: "u" }, history: [] }, DOSA = { title: "Good for lunch", dishes: [{ dish: "Veg Thali", restaurant: "Sea Pearl 4", price_paise: 31900 }] };
    const answers = [], api = () => new Promise((ok, no) => answers.push({ ok, no })), tick = () => new Promise((r) => setTimeout(r, 5));
    """ + code + "(async () => {" + body + "})().then((r) => { console.log(JSON.stringify(r)); process.exit(0); });"
    return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True, encoding="utf8").stdout)


@node
def test_page_shows_them_and_sends_only_on_a_click():
    r = run("""suggestTime(); answers[0].ok(DOSA); await tick(); const before = sent.length, b = row.kids[1]; b.onclick();
        return { title: row.kids[0], text: b.textContent, before, sent };""")
    assert r == {"title": "Good for lunch:", "text": "Veg Thali from Sea Pearl 4 (₹319)", "before": 0, "sent": ["Veg Thali from Sea Pearl 4"]}


@node
@pytest.mark.parametrize("meanwhile", ["state.history.push({ role: 'user', content: 'hi' });", "state.history = [];", "state.me = { id: 'u' };"])
def test_page_drops_an_answer_that_comes_too_late(meanwhile):
    assert run(f"suggestTime(); {meanwhile} answers[0].ok(DOSA); await tick(); return row.kids.length;") == 0


@node
def test_page_shows_nothing_in_a_running_chat_or_after_an_error():
    assert run("state.history.push({}); suggestTime(); await tick(); return [answers.length, row.kids.length];") == [0, 0]
    assert run("suggestTime(); answers[0].no(new Error('x')); await tick(); return row.kids.length;") == 0
    assert run("suggestTime(); answers[0].ok({ title: 'x', dishes: [] }); await tick(); return row.kids.length;") == 0
