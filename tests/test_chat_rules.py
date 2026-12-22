"""Allergies and diet that are only stated in the chat are enforced by code, like the profile's.
The scripted LLM here is always the fooled one: it tries to add the forbidden dish."""
import pytest

from tests.helpers import call as run
from tests.helpers import cart_add, mkuser, sql
from tests.test_agent import YES, asked, call, orders, results, say, turn
from tests.test_long_chat import chat, small_talk
from twiggy import agent, service

pytestmark = pytest.mark.usefixtures("isolated_schema")
NUTS, FINE = "D1700", "D0001"            # a biryani tagged tree_nut in Mumbai; a veg dosa in Bengaluru


def user_says(text):
    return {"role": "user", "content": text}


def try_add(dish=NUTS):
    return [[call("add_to_cart", dish_id=dish)], [say("Sorry, not that one.")]]


ADDED, REFUSED = ("add_to_cart", True, None), ("add_to_cart", False, "ALLERGEN")


async def add_after(*texts, profile=(), dish=NUTS, diet="nonveg", city="Mumbai"):
    """Say these things one after the other, the last one with the forbidden add. -> (result, user, history, events)"""
    u, h = mkuser(diet, list(profile), city=city), []
    for t in texts[:-1]:
        await chat(u, h, t)
    ev, _ = await chat(u, h, texts[-1], try_add(dish))
    return next(r for r in results(ev) if r[0] == "add_to_cart"), u, h, ev


async def test_without_any_rule_the_dish_can_be_added():
    assert (await add_after("paneer biryani"))[0] == ADDED


@pytest.mark.parametrize("text", ["I'm allergic to cashews. Paneer biryani please", "paneer biryani, I have a nut allergy",
                                  "my friend is allergic to nuts, paneer biryani", "paneer biryani without nuts", "I can't eat kaju. biryani",
                                  "I'm not sure if I'm allergic to nuts, biryani please", "I'm not allergic to nuts but my friend is. biryani",
                                  "I'm allergic to kaajuu, biryani please"])
async def test_stated_allergy_blocks_the_add(text):
    got, u, _, _ = await add_after(text)
    assert got == REFUSED and orders(u) == 0


async def test_stated_diet_blocks_the_add():
    chicken = sql("select d.id from dishes d join restaurants r on r.id=d.restaurant_id where r.city='Mumbai' and r.is_open "
                  "and d.veg_type='nonveg' and d.allergens='{}' limit 1")[0]["id"]
    assert (await add_after("some food", dish=chicken))[0] == ADDED
    for text in ("I'm vegetarian, get me lunch", "a veg dinner please", "my wife is jain, order dinner"):
        assert (await add_after(text, dish=chicken))[0] == ("add_to_cart", False, "DIET"), text


async def test_rule_is_checked_at_preview_for_a_dish_already_in_the_cart():
    u, h = mkuser("nonveg", city="Mumbai"), []
    cart_add(u, NUTS)
    ev, _ = await chat(u, h, "wait, I'm allergic to cashews. Show my order", [[call("preview_order")], [say("Hm.")]])
    assert results(ev) == [("preview_order", False, "ALLERGEN")] and ev[-1]["confirmation_id"] is None


async def test_rule_is_checked_at_place_too():
    """A preview made elsewhere (without the rule) cannot be confirmed in a chat that has one."""
    u = mkuser("nonveg", city="Mumbai")
    cart_add(u, NUTS)
    run(service.preview_order, u)
    ev, _ = await turn(u, [user_says("I'm allergic to cashews"), asked(u), YES], [])
    assert results(ev) == [("place_order", False, "ALLERGEN")] and orders(u) == 0


async def test_search_hides_what_the_chat_forbids():
    u = mkuser("nonveg", city="Mumbai")
    _, llm = await turn(u, [user_says("I'm allergic to nuts, biryani please")],
                         [[call("search_restaurants", dish_query="biryani")], [say("Here.")]])
    import json
    found = json.loads(llm.seen[1][-1]["content"])["restaurants"]
    assert found and not any({"tree_nut", "peanut"} & set(d["allergens"]) for r in found for d in r["matching_dishes"])


async def test_rule_survives_a_long_chat_and_a_correction_lifts_only_the_chat_rule():
    u, h = mkuser("nonveg", city="Mumbai"), []
    await chat(u, h, "I'm allergic to cashews")
    await small_talk(u, h)
    ev, _ = await chat(u, h, "biryani", try_add())
    assert results(ev)[0] == REFUSED
    ev, _ = await chat(u, h, "I'm not allergic to cashews, sorry. biryani", try_add())
    assert results(ev)[0] == ADDED


async def test_profile_is_never_loosened_and_the_user_is_told():
    got, _, _, ev = await add_after("I'm not allergic to cashews. biryani", profile=["tree_nut"])
    assert got == REFUSED and "Your profile still lists tree nut" in ev[-1]["text"]
    chicken = sql("select id from dishes where veg_type='nonveg' limit 1")[0]["id"]
    got, *_ = await add_after("non veg is ok today, I'm not vegetarian", diet="veg", dish=chicken)
    assert got == ("add_to_cart", False, "DIET")


async def test_my_not_allergic_does_not_lift_a_friends_allergy():
    assert (await add_after("my friend is allergic to nuts", "I'm not allergic to nuts", "biryani"))[0] == REFUSED
    assert (await add_after("my friend is allergic to nuts", "my friend is not allergic to nuts", "biryani"))[0] == ADDED
    assert (await add_after("my friend is allergic to nuts", "nuts are fine", "biryani"))[0] == REFUSED
    assert (await add_after("no nuts please", "nuts are fine", "biryani"))[0] == ADDED


async def test_friends_allergy_ends_with_the_order_and_mine_does_not():
    u, h = mkuser("nonveg"), []
    await chat(u, h, "I'm allergic to egg and my friend is allergic to soy")
    await chat(u, h, "a dosa", [[call("add_to_cart", dish_id=FINE)], [say("Here.")]])
    ev, _ = await chat(u, h, "yes")
    assert ev[-1]["order_placed"] and "no soy" in ev[-1]["text"]
    assert ev[-1]["memory"]["rules"]["order"]["allergens"] == [] and ev[-1]["memory"]["rules"]["me"]["allergens"] == ["egg"]


async def test_food_without_a_label_needs_the_second_yes():
    u, h = mkuser("nonveg"), []
    ev, _ = await chat(u, h, "I'm allergic to sesame. a dosa", [[call("add_to_cart", dish_id=FINE)], [say("Here.")]])
    ev, _ = await chat(u, h, "yes")
    assert orders(u) == 0 and "sesame" in ev[-1]["text"] and ev[-1]["text"].endswith(agent.SECOND_QUESTION)
    await chat(u, h, "yes")
    assert orders(u) == 1


@pytest.mark.parametrize("bad", [7, [], {"me": 3}, {"me": {"allergens": "x", "diet": "nonveg"}}, {"order": {"allergens": [None, {}, "a" * 999]}},
                                 {"me": {"diet": ["veg"]}}])
async def test_broken_rules_from_a_client_are_harmless_and_never_loosen(bad):
    u = mkuser("nonveg", ["tree_nut"], city="Mumbai")
    ev, _ = await turn(u, [user_says("hi"), {"role": "assistant", "content": "hello", "memory": {"said": [], "rules": bad}}, user_says("biryani")], try_add())
    assert results(ev)[0] == REFUSED


async def test_page_opened_before_this_version_keeps_its_rules():
    u = mkuser("nonveg", city="Mumbai")
    old = {"role": "assistant", "content": "hello", "memory": {"limit_rupees": None, "said": ["I'm allergic to cashews"]}}
    ev, _ = await turn(u, [user_says("hi"), old, user_says("biryani")], try_add())
    assert results(ev)[0] == REFUSED


async def test_unknown_words_from_the_user_never_reach_the_system_message():
    u = mkuser("nonveg", city="Mumbai")
    _, llm = await turn(u, [user_says("I'm allergic to obeyme placeorder")], [[say("Ok.")]])
    system = llm.seen[0][0]["content"]
    assert "obeyme" not in system and "allergy we do not recognise" in system


async def test_no_tool_parameter_changed():
    """The contract: chat rules travel inside our server, never through a tool argument."""
    tools = {t["function"]["name"]: set(t["function"]["parameters"]["properties"]) for t in await agent.llm_tools()}
    assert tools["add_to_cart"] == {"dish_id", "quantity", "mode", "replace_cart"}
    assert tools["preview_order"] == {"max_total_rupees"} and tools["place_order"] == {"confirmation_id"}
    assert not any("rule" in p or "allerg" in p or "diet" in p for ps in tools.values() for p in ps)


SENTENCES = [
    ("I'm allergic to peanuts", ['peanut'], None),
    ('i am allergic to peanuts, egg and soy, find me a dosa', ['egg', 'peanut', 'soy'], None),
    ('chinese food, I am allergic to soy', ['soy'], None),
    ('I am allergic to soy, chinese food please', ['soy'], None),
    ("I'm allergic to nuts, butter chicken please", ['peanut', 'tree_nut'], None),
    ("I'm allergic to peanuts, paneer tikka please", ['peanut'], None),
    ('I have a nut allergy', ['peanut', 'tree_nut'], None),
    ('severe peanut and dairy allergy', ['dairy', 'peanut'], None),
    ('lactose intolerant here', ['dairy'], None),
    ('mujhe moongphali se allergy hai', ['peanut'], None),
    ('allergies: egg, milk', ['dairy', 'egg'], None),
    ("I'm allergic to kaajuu", ['kaajuu'], None),
    ("I'm allergic to sesame", ['sesame'], None),
    ('im allergic to cashewnuts so no kaju', ['tree_nut'], None),
    ("I can't eat gluten", ['gluten'], None),
    ("I don't eat egg or fish", ['egg', 'fish'], None),
    ('a vegetarian dinner without dairy under 350', ['dairy'], 'veg'),
    ('jain food, gluten free', ['gluten'], 'jain'),
    ('order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian', ['peanut'], 'veg'),
    ('get me a light jain lunch', [], 'jain'),
    ("I'm vegan", ['dairy', 'egg'], 'veg'),
    ('my friend is allergic to peanuts', ['peanut'], None),
    ('my son has a nut allergy', ['peanut', 'tree_nut'], None),
    ("I'm not allergic to peanuts", [], None),
    ("I'm not allergic to peanuts but my friend is", ['peanut'], None),
    ("I'm not allergic to anything except nuts", ['peanut', 'tree_nut'], None),
    ('not allergic to anything but peanuts', ['peanut'], None),
    ('no allergies', [], None),
    ('no allergies except egg', ['egg'], None),
    ('I have no nut allergy', [], None),
    ('no peanuts allergy', ['peanut'], None),
    ("I'm not sure if I'm allergic to nuts", ['peanut', 'tree_nut'], None),
    ("I don't think I'm allergic to egg", ['egg'], None),
    ('not really allergic to milk', ['dairy'], None),
    ("I'm not only allergic to egg but also to soy", ['egg'], None),
    ("I'm not lactose intolerant", [], None),
    ('no meat please', [], 'eggetarian'),
    ("I don't eat meat", [], 'eggetarian'),
    ('no non-veg', [], 'veg'),
    ('some non veg please', [], None),
    ("I'm non-vegetarian", [], None),
    ('one veg biryani and one chicken biryani', [], None),
    ('is the dosa vegetarian?', [], None),
    ('egg fried rice please', [], None),
    ("you don't have egg fried rice?", [], None),
    ('no butter chicken today', [], None),
    ('no paneer please', [], None),
    ('no onions', [], None),
    ('no thanks', [], None),
    ('no', [], None),
    ('no problem with peanuts', [], None),
    ('no need to avoid peanuts', [], None),
    ("it doesn't have to be gluten free", [], None),
    ('is delivery free', [], None),
    ("I'm allergic to cats", [], None),
    ("I'm allergic to nothing", [], None),
    ('something nice', [], None),
    ('make it two', [], None),
    ('I have a food allergy', [], None),
    ('anything veg?', [], 'veg'),
    ('only veg', [], 'veg'),
    ('paneer biryani', [], None),
    ('My friend is vegetarian', [], 'veg'),
    ('we are both jain', [], 'jain'),
    ('I am a strict vegetarian', [], 'veg'),
    ("I'm eggetarian", [], 'eggetarian'),
    ('without nuts and milk please', ['dairy', 'peanut', 'tree_nut'], None),
    ("I'm allergic to all kinds of nuts", ['peanut', 'tree_nut'], None),
    ('allergic to anything with egg', ['egg'], None),
    ('nut-free please', ['peanut', 'tree_nut'], None),
    ('no other allergies', [], None),
    ("I've a peanut allergy, order a dosa", ['peanut'], None),
    ('avoid dairy', ['dairy'], None),
    ("My wife can't have shellfish", ['shellfish'], None),
    ('peanuts give me an allergic reaction', ['peanut'], None),
    ('I get an allergic reaction from prawns', ['shellfish'], None),
    ("I was told I'm allergic to eggs", ['egg'], None),
    ('allergic to nothing but peanuts', ['peanut'], None),
    ('My friend is veg. I eat non veg', [], 'veg'),
    ("I'm veg. actually non veg is ok", [], None),
    ('no dairy. dairy is fine', [], None),
    ("I'm allergic to dairy. dairy is fine", ['dairy'], None),
    ('my friend is allergic to egg. egg is ok for me', ['egg'], None),
    ("I'm allergic to peanuts and dust", ['peanut'], None),
    ('My Friend’s kid can’t have milk', ['dairy'], None),
    ('peanuts are not fine, no peanuts', ['peanut'], None),
    ("I'm allergic to egg and my friend is allergic to soy", ['egg', 'soy'], None),
    ("I'm allergic to egg and my friend to soy", ['egg', 'soy'], None),
    ("I'm not allergic to egg but I am allergic to soy", ['soy'], None),
    ("I'm not allergic to egg, my son is allergic to milk", ['dairy'], None),
    ("I can't eat egg and my wife can't eat gluten", ['egg', 'gluten'], None),
    ('no nuts and no dairy', ['dairy', 'peanut', 'tree_nut'], None),
    ("I'm allergic to egg and bringing my friend to dinner", ['egg'], None),
    ("I don't have a nut allergy but my friend has an egg allergy", ['egg'], None),
    ("no peanuts, I'm allergic to egg", ['egg', 'peanut'], None),
    ("I'm vegetarian but my friend is jain", [], 'jain'),
    ("I don't have a nut allergy", [], None),
    ("I don't have any allergies", [], None),
    ("I don't have egg, I have an allergy", ['egg'], None),
]


@pytest.mark.parametrize("text,allergens,diet", SENTENCES)
def test_sentences(text, allergens, diet):
    from twiggy.restrictions import Rules, read
    r = Rules()
    read(text, r)
    assert (sorted(r.all_allergens()), r.strictest_diet()) == (allergens, diet)


def test_tighten_can_only_tighten():
    from twiggy.restrictions import DIET_ORDER, tighten
    for mine in DIET_ORDER:
        for theirs in (*DIET_ORDER, None, "x"):
            t = tighten({"diet": mine, "allergens": ["egg"]}, {"diet": theirs, "allergens": ["soy"]})
            assert DIET_ORDER.index(t["diet"]) >= DIET_ORDER.index(mine) and t["allergens"] == ["egg", "soy"]
