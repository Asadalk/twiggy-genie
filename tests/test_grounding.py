"""Genie may only name dishes and restaurants a tool returned (F14)."""
import pytest

from tests.helpers import mkuser
from tests.test_agent import call, results, say, turn
from twiggy import agent
from twiggy.grounding import Evidence, SentenceGate, invented_names

pytestmark = pytest.mark.usefixtures("isolated_schema")


def ev(names=(), said=()):
    e = Evidence()
    e.add_payload([{"name": n} for n in names])
    for t in said:
        e.add_text(t)
    return e


@pytest.mark.parametrize("sentence", [
    "Would you like chicken fried rice or vegetable fried rice?",                 # the real failure
    "How about a pizza?", "Try the Paneer Volcano Biryani.", "Rasmalai is lovely.",
    "I found it at Biryani House.", "Spice House 7 is great.", "Order from Behrouz today.", "**Masala Dosa** is ₹90",
    "We have garlic naan.", "Veg\u2011fried rice is safe.",
])
def test_invented_names_are_found(sentence):
    assert invented_names(sentence, ev(names=["Egg Biryani", "Tadka Express 33"], said=["egg fried rice please"]))


@pytest.mark.parametrize("sentence", [
    "Sorry, egg fried rice contains egg.", "I can look for a non-egg fried rice.",                # the user's own words
    "Jeera Rice from Tadka Express 33 is ₹231.", "**Jeera Rices** for you!", "Try Tadka Express for rice.",
    "Which cuisine are you in the mood for: Chinese, South Indian, biryani or dessert?",
    "Do you want chicken, paneer or fish?", "It is safe for your peanut, egg and fish allergy.",
    "Delivery to Central Bengaluru takes 30 minutes.", "What would you like to order today?", "Great choice! Here is your order.",
    "Prices start from Rs 90.",
])
def test_honest_sentences_pass(sentence):
    e = ev(names=["Jeera Rice (Combo)", "Tadka Express 33"], said=["egg fried rice please"])
    assert invented_names(sentence, e) == []


def test_every_real_menu_and_restaurant_name_passes_once_returned():
    from tests.helpers import sql
    names = [r["name"] for r in sql("select distinct name from dishes union select distinct name from restaurants")]
    assert not [n for n in names if invented_names(f"I suggest {n} from {n}.", ev(names=[n]))]


def test_gate_never_releases_an_invented_name_even_when_streamed_in_pieces():
    g = SentenceGate(ev(said=["egg fried rice please"]))
    shown = "".join(g.feed(ch) for ch in "Sorry, no egg fried rice. How about chicken fried rice? Bye.") + g.finish()
    assert shown == "Sorry, no egg fried rice. " and g.bad == ["chicken fried rice"]


ASK = [{"role": "user", "content": "egg fried rice please"}]
LIE = "Sorry, that has egg. Would you like chicken fried rice instead?"


def shown_text(events):
    """What the user sees at the end: tokens, minus replies that were taken back."""
    out = ""
    for e in events:
        if e["type"] == "token":
            out += e["text"]
        elif e["type"] == "retract":
            out = ""
    return out


async def test_invented_dish_is_sent_back_and_never_shown():
    u = mkuser("nonveg", ["egg"])
    events, llm = await turn(u, ASK, [[say(LIE)], [call("search_restaurants", dish_query="rice")],
                                      [say("Sorry, egg fried rice has egg. Jeera Rice is a safe choice.")]])
    assert "chicken fried rice" not in "".join(e.get("text", "") for e in events).lower()
    assert any(m["role"] == "system" and "chicken fried rice" in m["content"] for m in llm.seen[1])   # told what was wrong
    assert "avoid. Jeera Rice is a safe choice. Would you like that instead?" in events[-1]["text"] and events[-1]["text"] == shown_text(events)


async def test_model_that_keeps_inventing_gets_overruled_with_real_dishes():
    u = mkuser("nonveg", ["egg"])
    events, _ = await turn(u, ASK, [[call("search_restaurants", dish_query="rice")], [say(LIE)], [say(LIE)], [say(LIE)]])
    text = events[-1]["text"]
    assert "chicken fried rice" not in text.lower() and "closest I found" in text and "Rice" in text
    assert text == shown_text(events)


async def test_food_question_answered_without_searching_is_sent_back_once():
    u = mkuser("nonveg", ["egg"])
    events, llm = await turn(u, ASK, [[say("Sorry, that has egg.")], [say("Sorry, that has egg.")]])
    assert len(llm.seen) == 2 and "without searching" in llm.seen[1][-1]["content"]
    assert events[-1]["text"].startswith("I can't order Egg Fried Rice for you: it contains") and events[-1]["text"].endswith("?")


async def test_small_talk_needs_no_search():
    _, llm = await turn(mkuser("veg"), [{"role": "user", "content": "hello!"}], [[say("Hi! What are you craving?")]])
    assert len(llm.seen) == 1


async def test_endless_searching_ends_in_a_plain_no_such_dish():
    """Intent 20: no nut-free veg dessert under Rs 150 exists in Mumbai; Genie ran out of steps."""
    u = mkuser("veg", ["tree_nut"], city="Mumbai")
    again = [call("search_restaurants", dish_query="dessert", max_price_rupees=120)]
    events, llm = await turn(u, [{"role": "user", "content": "a dessert under 150"}], [again] * 12)
    done = [r for r in results(events) if r[1]]
    assert len(done) == agent.MAX_EMPTY_SEARCHES and len(llm.seen) == agent.MAX_EMPTY_SEARCHES + 2
    text = events[-1]["text"]
    assert "couldn't find" in text and "dessert" in text and "Mumbai" in text and "₹150" in text


async def test_search_limit_when_things_were_found_offers_the_real_ones():
    u = mkuser("veg")
    events, _ = await turn(u, [{"role": "user", "content": "dosa"}], [[call("search_restaurants", dish_query="dosa")]] * 12)
    assert len([r for r in results(events) if r[1]]) == agent.MAX_SEARCHES
    assert "closest I found" in events[-1]["text"] and "Dosa" in events[-1]["text"]


@pytest.mark.parametrize("dish,expected", [("dosa", "closest I found"), ("sushi", "no restaurant in Bengaluru sells it")])
async def test_empty_replies_after_a_search_still_give_the_user_an_answer(dish, expected):
    """Eval run13, intent 10: the model searched, then said nothing, and the user got "I couldn't finish that"."""
    events, llm = await turn(mkuser("veg"), [{"role": "user", "content": f"{dish} please"}],
                             [[call("search_restaurants", dish_query=dish)], [say("")], [say("")], [say("")]])
    assert len(llm.seen) == 2 + agent.MAX_REWRITES and expected in events[-1]["text"]
    assert events[-1]["text"] == shown_text(events)


async def test_code_written_suggestions_never_offer_undeliverable_dishes():
    events, _ = await turn(mkuser("veg"), [{"role": "user", "content": "dosa from Delhi"}],
                           [[call("search_restaurants", dish_query="dosa", city="Delhi")], [say(LIE)], [say(LIE)], [say(LIE)]])
    assert "closest I found" not in events[-1]["text"] and "couldn't find" in events[-1]["text"]
