"""G2: "my usual" comes from the user's own past orders, by code, and is checked again like any other dish."""
import httpx
import pytest

from tests.helpers import call as svc
from tests.helpers import cart_add, mkuser, sql
from tests.test_agent import call, orders, results, say
from tests.test_grounding import shown_text
from tests.test_long_chat import chat
from tests.test_mcp_e2e import base_url  # noqa: F401 - fixture
from twiggy import service
from twiggy.db import connect
from twiggy.usual import asks_usual, find_usual, is_plain, only_asks_what

pytestmark = pytest.mark.usefixtures("isolated_schema")
DOSA = "D0001"


def past(user, dish=DOSA, times=1, cancelled=False):
    for _ in range(times):
        cart_add(user, dish, replace_cart=True)
        pv = svc(service.preview_order, user)
        o = svc(service.place_order, user, confirmation_id=pv.confirmation_id)
        if cancelled:
            svc(service.cancel_order, user, order_id=o.order_id)


def dish(name, city="Bengaluru", nth=0):
    return sql("""select d.id from dishes d join restaurants r on r.id=d.restaurant_id where r.city=%s and r.is_open and d.name like %s
                  order by d.id offset %s limit 1""", city, name + "%", nth)[0]["id"]


def cart(u):
    return {r["dish_id"]: r["qty"] for r in sql("select dish_id, qty from cart_items where user_id=%s", u["id"])}


def usual(u, text=""):
    with connect() as c:
        return find_usual(c, u, text)


@pytest.mark.parametrize("text", ["my usual", "The usual please", "usual", "can I get my regular", "order what I always have", "my usual but make it two", "my friday usual"])
def test_recognised(text):
    assert asks_usual(text)


@pytest.mark.parametrize("text", ["something unusual", "not my usual, something new", "anything except my usual", "I usually like it spicy", "what is the usual price",
                                  "a regular dosa", "bored of my usual", "masala dosa", "the regular size"])
def test_not_recognised(text):
    assert not asks_usual(text)


def test_plain_and_question():
    assert is_plain("I'll have my usual please") and not is_plain("my usual but make it two") and not is_plain("2 of my usual") and not is_plain("my usual under 200")
    assert only_asks_what("what's my usual?") and not only_asks_what("my usual")


def test_most_ordered_wins_and_cancelled_or_foreign_orders_do_not_count():
    u, other = mkuser(), mkuser()
    past(u, dish("Idli Sambar"))
    past(u, DOSA, 2)
    past(u, dish("Jeera Rice"), 3, cancelled=True)
    past(other, dish("Medu Vada"), 4)
    assert (usual(u).dish_id, usual(u).times) == (DOSA, 2)
    assert usual(mkuser()) is None


def test_the_message_can_narrow_it():
    u, dal = mkuser(), dish("Dal Makhani")                    # another restaurant than the dosa
    past(u, DOSA, 2)
    past(u, dal)
    assert usual(u, "my usual dal makhani").dish_id == dal
    assert usual(u, f"my usual from {usual(u, 'my usual dal').restaurant}").dish_id == dal
    assert usual(u, "my usual biryani") is None


async def test_plain_usual_is_previewed_by_code_and_still_needs_a_yes():
    u, h = mkuser(), []
    past(u, DOSA, 2)
    ev, llm = await chat(u, h, "my usual please", [])
    assert not llm.seen and results(ev) == [("add_to_cart", True, None), ("preview_order", True, None)]
    assert orders(u) == 2 and "Shall I place this order?" in ev[-1]["text"] and ev[-1]["text"] == shown_text(ev)
    ev, _ = await chat(u, h, "yes", [])
    assert ev[-1]["order_placed"] and orders(u) == 3


async def test_no_past_orders_is_said_plainly():
    ev, llm = await chat(mkuser(), [], "the usual", [])
    assert not llm.seen and "don't know your usual yet" in ev[-1]["text"] and not results(ev)


async def test_a_new_allergy_in_the_chat_stops_it():
    u, h = mkuser(), []
    past(u, dish("Dal Makhani"), 2)
    ev, llm = await chat(u, h, "I'm allergic to dairy. my usual", [])
    assert not llm.seen and "dairy" in ev[-1]["text"] and "I can't order your usual" in ev[-1]["text"] and cart(u) == {}
    # no other dish without an agreement
    ev, _ = await chat(u, h, "hmm", [[call("add_to_cart", dish_id=DOSA)], [say("ok")]])
    assert cart(u) == {}


async def test_profile_changed_since_the_last_order():
    u = mkuser()
    past(u, dish("Butter Chicken"), 2)
    sql("update users set diet='veg' where id=%s", u["id"])
    ev, _ = await chat(sql("select * from users where id=%s", u["id"])[0], [], "my usual", [])
    assert "not vegetarian" in ev[-1]["text"] and cart(u) == {}


async def test_closed_restaurant_is_said_and_why_is_answered():
    u, h = mkuser(), []
    past(u, DOSA, 2)
    sql("update restaurants set is_open=false where id='R001'")
    try:
        ev, _ = await chat(u, h, "my usual", [])
        assert "closed" in ev[-1]["text"] and "another restaurant" in ev[-1]["text"] and cart(u) == {}
        ev, _ = await chat(u, h, "why?", [])
        assert "closed" in ev[-1]["text"]
        same = dish("Mysore Masala Dosa")
        ev, _ = await chat(u, h, "yes from another restaurant", [[call("add_to_cart", dish_id=same)], [say("Here it is.")]])
        assert cart(u) == {same: 1}
    finally:
        sql("update restaurants set is_open=true where id='R001'")


async def test_with_a_change_the_ai_gets_the_exact_dish():
    u = mkuser()
    past(u, DOSA, 2)
    _, llm = await chat(u, [], "my usual but make it two", [[call("add_to_cart", dish_id=DOSA, quantity=2)], [call("preview_order")], [say("Here is your Mysore Masala Dosa, twice.")]])
    assert "dish_id D0001" in llm.seen[0][0]["content"] and cart(u) == {DOSA: 2} and orders(u) == 2


async def test_limit_still_applies():
    u = mkuser()
    past(u, DOSA, 2)
    ev, _ = await chat(u, [], "my usual under 200", [[call("add_to_cart", dish_id=DOSA)], [call("preview_order")], [say("That is above your limit. Something else?")]])
    assert ("preview_order", False, "OVER_REQUEST_BUDGET") in results(ev) and orders(u) == 2


async def test_a_filled_cart_is_not_changed_by_code():
    u = mkuser()
    past(u, DOSA, 2)
    cart_add(u, dish("Jeera Rice"))
    before = cart(u)
    _, llm = await chat(u, [], "my usual", [[say("Your cart already has something from another restaurant. Replace it?")]])
    assert llm.seen and cart(u) == before


async def test_what_is_my_usual_orders_nothing_until_yes():
    u, h = mkuser(), []
    past(u, DOSA, 2)
    ev, llm = await chat(u, h, "what's my usual?", [])
    assert not llm.seen and "Mysore Masala Dosa" in ev[-1]["text"] and "2 times" in ev[-1]["text"] and cart(u) == {}
    ev, _ = await chat(u, h, "yes", [[call("add_to_cart", dish_id=DOSA)], [say("Added.")]])
    assert cart(u) == {DOSA: 1} and orders(u) == 2


async def test_other_requests_are_not_influenced():
    u = mkuser()
    past(u, DOSA, 3)
    _, llm = await chat(u, [], "something sweet", [[call("search_restaurants", cuisine="Desserts")], [say("What about that?")]])
    assert "USUAL" not in llm.seen[0][0]["content"]


def test_opening_suggestion(base_url):  # noqa: F811
    def ask(tok):
        r = httpx.get(f"{base_url}/api/me/usual", headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 200, r.text
        return r.json()["usual"]
    from twiggy import auth
    u = mkuser()
    with connect() as c:
        tok = auth.issue_token(c, u["id"], "web")
    assert ask(tok) is None
    past(u, DOSA, 2)
    assert ask(tok)["dish"] == "Mysore Masala Dosa" and ask(tok)["times"] == 2
    sql("update users set allergens='{sesame}', diet='jain' where id=%s", u["id"])
    assert ask(tok) is None                                                # never suggest what cannot be ordered
    assert httpx.get(f"{base_url}/api/me/usual").status_code == 401
