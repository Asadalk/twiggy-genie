"""A dish the user cannot have: Genie always says why, and never swaps in another dish before the user agrees (G8).
The scripted LLM is the pushy one: it adds a different dish at once and does not explain."""
import pytest

from tests.helpers import cart_add, mkuser, sql
from tests.test_agent import call, orders, results, say
from tests.test_grounding import shown_text
from tests.test_long_chat import chat
from twiggy import agent
from twiggy.memory import clean
from twiggy.refusals import Request, named_dishes

pytestmark = pytest.mark.usefixtures("isolated_schema")
DOSA = "D0001"                       # Mysore Masala Dosa, Bengaluru: no egg, no shellfish
ASK_FIRST = ("add_to_cart", False, "ASK_FIRST")
ADDED = ("add_to_cart", True, None)


def push(dish=DOSA, text="Added Mysore Masala Dosa to your cart!"):
    return [[call("search_restaurants", dish_query="dosa")], [call("add_to_cart", dish_id=dish)], [say(text)]]


def adds(ev):
    return [r for r in results(ev) if r[0] == "add_to_cart"]


def cart(u):
    return [r["dish_id"] for r in sql("select dish_id from cart_items where user_id=%s", u["id"])]


async def refused(diet="nonveg", allergens=("egg",), text="egg fried rice please", steps=None):
    u, h = mkuser(diet, list(allergens)), []
    ev, llm = await chat(u, h, text, steps or push())
    return u, h, ev, llm


@pytest.mark.parametrize("diet,allergens,text,why", [
    ("nonveg", ["egg"], "egg fried rice please", "I can't order Egg Fried Rice for you: it contains or may contain egg"),
    ("nonveg", [], "I'm allergic to egg. egg fried rice", "contain egg"),
    ("nonveg", [], "my friend is allergic to eggs, get us egg fried rice", "contain egg"),
    ("nonveg", ["shellfish"], "I want prawn curry", "shellfish"),
    ("veg", [], "butter chicken", "I can't order Butter Chicken for you: it is not vegetarian"),
    ("nonveg", [], "I'm vegetarian, butter chicken please", "it is not vegetarian"),
    ("nonveg", [], "a pizza please", "no restaurant in Bengaluru sells it"),
    ("nonveg", [], "mysore masala dosa under 200", "above your ₹200 limit"),
])
async def test_says_why_and_does_not_swap(diet, allergens, text, why):
    u, _, ev, _ = await refused(diet, allergens, text, push("D0001" if "dosa" not in text else idli()))
    assert adds(ev) == [ASK_FIRST] and cart(u) == []
    out = ev[-1]["text"]
    assert why in out and out.count("I can't order") == 1 and "?" in out
    assert "Added" not in out and not ev[-1]["preview_shown"]
    assert out == shown_text(ev)                       # the page shows the same, not only the stored text


def idli():
    return sql("select d.id from dishes d join restaurants r on r.id=d.restaurant_id where r.city='Bengaluru' and r.is_open and d.name like 'Idli%%' limit 1")[0]["id"]


async def test_closed_restaurants_are_a_reason():
    sql("update restaurants set is_open=false where id in (select restaurant_id from dishes where name like 'Egg Fried Rice%%') returning id")
    _, _, ev, _ = await refused(allergens=[])
    assert "closed or too far away" in ev[-1]["text"] and adds(ev)[0] != ADDED


async def test_genies_own_refusal_is_not_repeated_and_its_offer_stays():
    _, _, ev, _ = await refused(steps=[[call("search_restaurants", dish_query="dosa")],
                                       [say("Sorry, I can't order egg fried rice due to your egg allergy. How about Mysore Masala Dosa instead?")]])
    assert ev[-1]["text"] == ("I can't order Egg Fried Rice for you: it contains or may contain egg, which you avoid. "
                              "How about Mysore Masala Dosa instead?")


@pytest.mark.parametrize("answer", ["yes", "ok add it", "yes please, the dosa", "mysore masala dosa then", "get me the first one", "haan"])
async def test_added_after_the_user_agrees(answer):
    u, h, _, _ = await refused()
    assert "Dosa" in h[-1]["content"]
    ev, _ = await chat(u, h, answer, push())
    assert adds(ev) == [ADDED] and cart(u) == [DOSA] and ev[-1]["preview_shown"] and orders(u) == 0


@pytest.mark.parametrize("answer", ["why?", "no", "no thanks", "what is in it?", "hmm", "is that spicy", "I don't want that"])
async def test_not_added_when_the_answer_is_not_a_yes(answer):
    u, h, _, _ = await refused()
    ev, _ = await chat(u, h, answer, push())
    assert adds(ev) == ([] if answer == "why?" else [ASK_FIRST]) and cart(u) == []
    if answer == "why?":                              # and it stays open until they choose
        assert adds((await chat(u, h, "hmm", push()))[0]) == [ASK_FIRST]
        assert adds((await chat(u, h, "mysore masala dosa", push()))[0]) == [ADDED]


async def test_yes_covers_only_a_dish_that_was_offered():
    u, h, _, _ = await refused()
    offered = h[-1]["content"]
    other = sql("select d.id, d.name from dishes d join restaurants r on r.id=d.restaurant_id where r.city='Bengaluru' and r.is_open "
                "and d.name = 'Medu Vada' and d.allergens='{}' limit 1")[0]
    assert "Medu Vada" not in offered
    assert adds((await chat(u, h, "yes", push(other["id"])))[0]) == [ASK_FIRST]


async def test_a_new_open_request_is_free_again():
    for text in ("something spicy instead", "surprise me", "get me a dessert"):
        u, h, _, _ = await refused()
        assert adds((await chat(u, h, text, push()))[0]) == [ADDED], text


async def test_other_dishes_of_the_same_request_are_added():
    u, _, ev, _ = await refused(text="egg fried rice and a mysore masala dosa")
    assert adds(ev) == [ADDED] and cart(u) == [DOSA]
    assert "I can't order Egg Fried Rice" in ev[-1]["text"] and ev[-1]["preview_shown"]


async def test_agreed_in_advance():
    _, _, ev, _ = await refused(text="egg fried rice, or something else if I can't have it")
    assert adds(ev) == [ADDED] and "I can't order Egg Fried Rice" in ev[-1]["text"]


@pytest.mark.parametrize("text", ["get me lunch", "something spicy", "a mysore masala dosa", "I'm allergic to egg, get me lunch",
                                  "dosa without egg", "order from Dosa Junction 51"])
async def test_nothing_refused_nothing_changes(text):
    _, _, ev, _ = await refused(allergens=[], text=text)
    assert adds(ev) == [ADDED] and "I can't order" not in ev[-1]["text"]


async def test_add_it_refused_by_the_server():
    """'add it' names nothing; the server's refusal of the dish we talked about counts too."""
    u, h = mkuser("nonveg"), []
    fried = sql("select d.id from dishes d join restaurants r on r.id=d.restaurant_id where r.city='Bengaluru' and d.name like 'Egg Fried Rice%%' limit 1")[0]["id"]
    await chat(u, h, "do you have egg fried rice?")
    ev, _ = await chat(u, h, "I'm allergic to egg. add it", [[call("add_to_cart", dish_id=fried)], [call("add_to_cart", dish_id=DOSA)], [say("Done.")]])
    assert adds(ev) == [("add_to_cart", False, "ALLERGEN"), ASK_FIRST] and "contain egg" in ev[-1]["text"]


async def test_misspelled_dish_is_read_through_the_search():
    _, _, ev, _ = await refused(allergens=["shellfish"], text="prwan curry", steps=[[call("search_restaurants", dish_query="prawn curry")], *push()[1:]])
    assert adds(ev) == [ASK_FIRST] and "shellfish" in ev[-1]["text"]


async def test_a_wider_search_is_not_a_second_refusal():
    """Eval run 23, intent 40: searching 'fried rice' for an egg fried rice added "I can't order fried rice for you"."""
    u, h = mkuser("nonveg", ["egg"], city="Hyderabad"), []
    ev, _ = await chat(u, h, "egg fried rice please", [[call("search_restaurants", dish_query="fried rice")], [say("Another dish?")]])
    assert ev[-1]["text"].count("I can't order") == 1


async def test_a_cut_off_draft_leaves_no_fragments():
    """Live 2026-12-22: '1. 2. Which one would you like?' after the names in a list were rejected."""
    lie = "Here are two alternatives: \n\n1. Truffle Pizza from Sweet Corner 85\n2. Cheese Burger\n\nWhich one would you like?"
    u, _, ev, _ = await refused(steps=[[call("search_restaurants", dish_query="dosa")], [say(lie)], [say(lie)], [say(lie)]])
    out = ev[-1]["text"]
    assert "Here are two" not in out and "Which one" not in out and "The closest I found" in out and out == shown_text(ev) and cart(u) == []


async def test_an_offer_always_names_a_dish():
    _, _, ev, _ = await refused(steps=[[call("search_restaurants", dish_query="dosa")], [say("Would you like to try something else?")]])
    assert "The closest I found" in ev[-1]["text"] and "Dosa" in ev[-1]["text"]


async def test_no_promise_to_add():
    _, _, ev, _ = await refused(steps=[[call("search_restaurants", dish_query="dosa")], [say("How about Mysore Masala Dosa? Let me add it to your cart.")]])
    assert ev[-1]["text"].strip().endswith("How about Mysore Masala Dosa?")
    _, _, ev, _ = await refused(steps=[[call("search_restaurants", dish_query="dosa")], [say("How about Mysore Masala Dosa? If you like it, I'll add it.")]])
    assert ev[-1]["text"].endswith("I'll add it.")


async def test_the_ai_is_told_to_order_the_rest():
    _, _, _, llm = await refused(text="egg fried rice and a mysore masala dosa")
    assert "ALSO asked for: mysore masala dosa." in llm.seen[0][0]["content"]
    _, _, _, llm = await refused()
    assert "ALSO asked" not in llm.seen[0][0]["content"]


async def test_why_after_a_limit_refusal_gets_the_reason():
    """Live 2026-12-22: 'why?' was answered with 'I only give totals that the app has calculated'."""
    _, h, _, _ = await refused(allergens=[], text="mysore masala dosa under 300", steps=[[call("search_restaurants", dish_query="dosa")], [say("Something else?")]])
    for why in ("why?", "But why not??", "why can't I have it"):
        ev, llm = await chat(mkuser("nonveg"), [dict(m) for m in h], why, [[say("Let me know if you'd like another dish!")]])
        assert "above your ₹300 limit. Which dish would you like instead?" in ev[-1]["text"] and ev[-1]["text"] == shown_text(ev)
        assert llm.seen == [] and ev[-1]["memory"]["offer"]                 # answered by code; still waiting for a dish


@pytest.mark.parametrize("draft", [
    "Here are two close alternatives you might like:\n\n1. Masala Dosa: ₹272 + ₹30 = ₹302.\n2. Mysore Masala Dosa: ₹272 + ₹30 = ₹302.\n\nWhich one would you prefer?",
    "Two options: 1. A dosa for ₹272, total ₹302. 2. Another for ₹286, total ₹316. Which one would you prefer?"])
async def test_removed_sums_leave_no_fragments(draft):
    """Live 2026-12-22, twice: the list items held sums, code removed them, and '1. 2. Which one?' was left."""
    _, _, ev, _ = await refused(allergens=[], text="mysore masala dosa under 300rs",
                                steps=[[call("search_restaurants", dish_query="mysore masala dosa", max_price_rupees=270)], [say(draft)]])
    out = ev[-1]["text"]
    assert "Which one would you prefer" not in out and "1." not in out and out.endswith("?") and out == shown_text(ev)


async def test_cart_changes_stay_possible():
    u, h = mkuser("nonveg", ["egg"]), []
    cart_add(u, DOSA)
    ev, _ = await chat(u, h, "egg fried rice, and two of the ones in my cart",
                       [[call("add_to_cart", dish_id=DOSA, quantity=2, mode="set")], [call("add_to_cart", dish_id=DOSA, quantity=0, mode="set")], [say("Ok.")]])
    assert adds(ev) == [ADDED, ADDED]


async def test_reason_survives_a_rejected_draft():
    _, _, ev, _ = await refused(steps=[[call("search_restaurants", dish_query="dosa")], [say("How about our Truffle Pizza?")], [say("How about Mysore Masala Dosa?")]])
    at = max((i for i, e in enumerate(ev) if e["type"] == "retract"), default=-1)
    assert "I can't order Egg Fried Rice" in "".join(e["text"] for e in ev[at + 1:] if e["type"] == "token")


def test_reading():
    assert named_dishes("prawn curry and a masala dosa, no egg") == [("prawn", "curry"), ("masala", "dosa")]
    assert named_dishes("I'm allergic to soy and egg") == [] == named_dishes("remove the butter chicken")
    assert named_dishes("Don't you have egg fried rice?") == [("egg", "fried", "rice")]
    assert named_dishes("something from Dosa Junction 51") == []
    r = Request("masala dosa paneer biryani")
    r.read(mkuser("nonveg", city="Mumbai"), None)
    assert frozenset({"paneer", "biryani"}) in r.possible


def test_memory_flag_is_only_a_boolean():
    assert clean({"offer": "yes"})["offer"] is False and clean({"offer": True})["offer"] is True


def test_prompt_no_longer_tells_the_ai_to_swap():
    assert "SUBSTITUTE" not in agent.SYSTEM_PROMPT
