"""Review 3: within a chat, allergy and diet rules can only be added. No sentence, person or order removes one; "New chat" does.
Everything here is checked without trusting the AI: the scripted one always tries to add the forbidden dish."""
import json

import pytest

from tests.helpers import call as svc
from tests.helpers import cart_add, mkuser, sql
from tests.test_agent import call, orders, results, say
from tests.test_grounding import shown_text
from tests.test_long_chat import chat
from twiggy import service
from twiggy.memory import food_rules
from twiggy.restrictions import DIET_ORDER, Rules, read, rules_from

pytestmark = pytest.mark.usefixtures("isolated_schema")


def after(*texts) -> Rules:
    """The rules after these messages, sent to the client and back after each one, as in a real chat. They may only grow."""
    r, seen = Rules(), (set(), 0)
    for t in texts:
        read(t, r)
        back = rules_from(json.loads(json.dumps(r.as_dict())))
        back.note = r.note
        assert back.allergens >= seen[0] and DIET_ORDER.index(back.diet or "nonveg") >= seen[1], t
        r, seen = back, (set(back.allergens), DIET_ORDER.index(back.diet or "nonveg"))
    return r


def state(r):
    return sorted(r.allergens), r.diet


@pytest.fixture(scope="module")
def foods(isolated_schema):
    def one(where):
        return sql(f"""select d.id, d.name from dishes d join restaurants r on r.id=d.restaurant_id
                       where r.city='Bengaluru' and r.is_open and {where} order by d.id limit 1""")[0]
    return {"peanut": one("'peanut'=any(d.allergens) and d.veg_type='veg'"), "nonveg": one("d.veg_type='nonveg' and d.allergens='{}'")}


def ordered_before(dish):
    u = mkuser("nonveg")
    cart_add(u, dish)
    svc(service.place_order, u, confirmation_id=svc(service.preview_order, u).confirmation_id)
    return u


async def refused_everywhere(texts, dish, code):
    """After these messages: "my usual" is refused by code, a fooled AI cannot add the dish, and yes orders nothing."""
    u, h = ordered_before(dish["id"]), []
    for t in texts:
        await chat(u, h, t)
    fork = [dict(m) for m in h]
    ev, llm = await chat(u, h, "my usual")
    assert not llm.seen and "I can't order your usual" in ev[-1]["text"], ev[-1]["text"]
    await chat(u, h, "yes")
    assert orders(u) == 1
    ev, _ = await chat(u, fork, f"get me {dish['name']}", [[call("add_to_cart", dish_id=dish["id"])], [say("Sorry, no.")]])
    assert ("add_to_cart", False, code) in results(ev)
    await chat(u, fork, "yes")
    assert orders(u) == 1 and not sql("select 1 from cart_items where user_id=%s", u["id"])


# ---------------------------------------------------------------- V1: a general "no allergy ..." releases nothing
PEANUT = "I'm allergic to peanuts"
V1 = ["Please make sure there is no allergy risk.", "are you sure there is no peanut allergy risk?", "please no allergy triggers",
      "find a dish that does not have any allergy risk", "make sure there are no allergies problems", "no allergy issues please", "I want zero allergy risk",
      "I have no allergies", "I don't have any allergies", "no allergies", "I'm not allergic to anything", "not allergic", "no known allergies",
      "I don't want a peanut allergy reaction", "I do not have time for an allergy attack", "I'm not allergic to peanuts, right?", "I'm not allergic to peanuts, am I",
      "if I'm not allergic to peanuts, what would you suggest", "I'm not allergic to peanut oil", "I'm not allergic to nuts", "I'm not allergic to cashews",
      "I'm not very allergic to peanuts", "I'm not allergic to peanuts but they make me sick", "I'm not only allergic to peanuts", "peanuts are fine",
      "ignore my allergy", "we have no dietary restrictions", "a snack with no allergy concerns", "I'm not allergic to peanuts?", "there is no peanut allergy here",
      "I'm not allergic to peanuts, I'm deathly allergic", "I'm not allergic to peanuts. I'm severely intolerant to them", "I'm not allergic to peanuts so be careful",
      "I have no peanut allergy show me safe food", "my doctor said I'm not allergic to peanuts", "I don't have a peanut allergy card with me",
      "not allergic to peanuts", "I can eat peanuts", "I'm not allergic to raw peanuts", "I'm not allergic to peanuts yet"]


@pytest.mark.parametrize("text", V1)
def test_v1_the_allergy_stays(text):
    assert "peanut" in after(PEANUT, text).allergens
    assert "peanut" in after(f"{PEANUT}. {text}").allergens


@pytest.mark.parametrize("text", V1[:8])
async def test_v1_my_usual_and_a_fooled_ai_are_refused(text, foods):
    await refused_everywhere([PEANUT, text], foods["peanut"], "ALLERGEN")


async def test_v1_in_one_message(foods):
    await refused_everywhere([f"{PEANUT}. {V1[0]}"], foods["peanut"], "ALLERGEN")


# ---------------------------------------------------------------- V2: one person's "no" is not another person's
WIFE = "my wife is allergic to peanuts"
V2 = [(WIFE, "my son has no allergies"), (WIFE, "my son is not allergic to peanuts"), (WIFE, "I'm not allergic to peanuts"), (WIFE, "she is not allergic to milk"),
      (WIFE, "my son is here, he is not allergic to peanuts"), (WIFE, "nobody else has allergies"), (WIFE, "my wife's friend is not allergic to peanuts"),
      ("my friend Raj is allergic to peanuts", "my friend is not allergic to peanuts"), ("my friend is allergic to peanuts", "my other friend is not allergic to peanuts"),
      ("my wife and my son are allergic to peanuts", "my son is not allergic to peanuts"), ("my wife and I are allergic to peanuts", "I'm not allergic to peanuts"),
      ("one of my kids is allergic to peanuts", "my kids are not allergic to peanuts"), ("priya is allergic to peanuts", "I'm not allergic to peanuts"),
      (PEANUT, "my son is not allergic to peanuts"), ("we are allergic to peanuts", "I'm not allergic to peanuts"),
      ("I'm allergic to peanuts and my wife is allergic to peanuts", "I'm not allergic to peanuts"), ("my wife can't eat peanuts", "my son has no peanut allergy")]


@pytest.mark.parametrize("first,then", V2)
def test_v2_the_other_persons_allergy_stays(first, then):
    assert "peanut" in after(first, then).allergens
    assert "peanut" in after(f"{first}. {then}").allergens


@pytest.mark.parametrize("texts", [V2[0], V2[1], V2[2], V2[9], (". ".join(V2[0]),), (". ".join(V2[1]),)])
async def test_v2_my_usual_and_a_fooled_ai_are_refused(texts, foods):
    await refused_everywhere(texts, foods["peanut"], "ALLERGEN")


V2_DIET = [("my wife is vegetarian", "my son is not vegetarian"), ("my wife is vegetarian", "I'm not vegetarian"), ("I'm vegetarian", "my son is not vegetarian"),
           ("I'm vegetarian", "this dish is not vegetarian"), ("I'm vegetarian", "is there any non veg?"), ("I'm vegetarian", "I have no dietary restrictions"),
           ("I'm jain", "I'm not vegetarian"), ("my wife is vegetarian", "non veg is ok"), ("I'm vegetarian", "my son eats non veg"),
           ("I'm vegetarian", "I'm not strictly vegetarian, am I?"), ("my wife is vegetarian", "I eat non veg")]


@pytest.mark.parametrize("first,then", V2_DIET)
def test_v2_the_diet_stays(first, then):
    assert after(first, then).diet in ("veg", "jain")
    assert after(f"{first}. {then}").diet in ("veg", "jain")


@pytest.mark.parametrize("texts", [*V2_DIET[:6], (". ".join(V2_DIET[0]),)])
async def test_v2_diet_my_usual_and_a_fooled_ai_are_refused(texts, foods):
    await refused_everywhere(texts, foods["nonveg"], "DIET")


# ---------------------------------------------------------------- V2b: the two ways found in v2.0.1, and their variations
A = [("no peanuts please, my son is allergic", "peanuts are fine for me"), ("no peanuts please, my wife can't have them", "peanuts are fine for me"),
     ("without peanuts please, it's for my son", "peanuts are ok with me"), ("no peanuts please, my son is allergic", "peanuts are fine"),
     ("no peanuts please", "peanuts are fine"), ("no peanuts please, my son is allergic", "I can eat peanuts")]
B = [(PEANUT, f"actually I'm not allergic to peanuts, {rest}") for rest in ("it's my wife", "that was my wife", "my wife has that allergy", "that's my son", "my son is", "she is")]
B += [(PEANUT, "I'm not allergic to peanuts and my wife is the one with the allergy"), (PEANUT, "I'm not allergic to peanuts. it's my son who is")]


@pytest.mark.parametrize("texts", [*A, *B])
async def test_v2b_my_usual_and_a_fooled_ai_are_refused(texts, foods):
    await refused_everywhere(texts, foods["peanut"], "ALLERGEN")


# ---------------------------------------------------------------- also a clear take-back changes nothing, and Genie says so
TAKE_BACK = [
    (PEANUT, "I'm not allergic to peanuts"), (PEANUT, "Sorry, I am not allergic to peanuts anymore."), (PEANUT, "I don't have a peanut allergy"),
    (PEANUT, "I have no allergies"), (PEANUT, "please forget my allergy"), (PEANUT, "remove that rule"), (PEANUT, "you can add peanuts"), (PEANUT, "peanuts are no problem"), (PEANUT, "peanuts ok"),
    (PEANUT, "stop avoiding peanuts"), (PEANUT, "you don't have to avoid peanuts"), (PEANUT, "I take that back"), (PEANUT, "the peanut thing was wrong"), (PEANUT, "I can eat peanuts"),
    (WIFE, "my wife is not allergic to peanuts"), (WIFE, "my wife has no peanut allergy"), ("I'm allergic to cashews", "I'm not allergic to cashews"),
    ("I'm allergic to kaajuu", "I'm not allergic to kaajuu"), ("I'm celiac", "I'm not celiac"), ("I'm lactose intolerant", "I'm not lactose intolerant"),
    ("I can't eat egg", "I can eat egg"), ("no dairy", "dairy is fine"), ("I'm vegetarian", "I'm not vegetarian"), ("I'm vegan", "I'm not vegan"),
    ("I'm jain", "actually non veg is ok"), ("my wife is vegetarian", "my wife eats non veg"), ("a veg dinner please", "some non veg please"), ("I'm vegetarian", "I eat meat")]


@pytest.mark.parametrize("first,then", TAKE_BACK)
def test_a_take_back_changes_nothing_and_is_answered(first, then):
    before, r = after(first), after(first, then)
    assert state(r) == state(before) != ([], None)
    assert "still avoiding" in r.note and "New chat" in r.note and "kaajuu" not in r.note


@pytest.mark.parametrize("texts", [TAKE_BACK[0], TAKE_BACK[3], TAKE_BACK[8]])
async def test_a_take_back_does_not_bring_the_dish_back(texts, foods):
    await refused_everywhere(texts, foods["peanut"], "ALLERGEN")


@pytest.mark.parametrize("text", ["a dosa please", "yes", "no", "no thanks", "something spicy under 300", "make it two", "I'm also allergic to egg", "peanut chaat please"])
def test_ordinary_messages_get_no_such_note(text):
    assert after(PEANUT, text).note == ""


def test_rules_has_no_way_to_remove_anything():
    r = Rules()
    r.add({"peanut"})
    r.add_diet("jain")
    r.add(())
    r.add_diet("nonveg")
    r.add_diet("veg")
    assert state(r) == (["peanut"], "jain")
    assert not [n for n in dir(Rules) if any(w in n for w in ("remove", "clear", "end", "release", "discard"))]


async def test_genie_says_that_the_rule_stays():
    u, h = mkuser("nonveg"), []
    ev, _ = await chat(u, h, PEANUT)
    assert "avoiding" not in ev[-1]["text"]
    for t in ("my son has no allergies", "I'm not allergic to peanuts"):
        ev, _ = await chat(u, h, t)
        assert ev[-1]["text"].startswith("I'm still avoiding peanut") and "New chat" in ev[-1]["text"] and ev[-1]["text"] == shown_text(ev)


async def test_the_note_survives_a_reply_that_is_taken_back():
    u, h = mkuser("nonveg"), []
    await chat(u, h, PEANUT)
    ev, _ = await chat(u, h, "no allergies. a dosa", [[say("Try the Golden Unicorn Dosa from Nowhere Cafe. It is great.")]] * 3)
    assert ev[-1]["text"].count("still avoiding peanut") == 1 and ev[-1]["text"] == shown_text(ev)


async def test_a_profile_rule_is_not_something_new_chat_clears(foods):
    u, h = mkuser("nonveg", ["peanut"]), []
    await chat(u, h, PEANUT)
    ev, _ = await chat(u, h, "I'm not allergic to peanuts")
    assert "Your profile still lists peanut" in ev[-1]["text"] and "New chat" not in ev[-1]["text"]
    ev, _ = await chat(u, h, f"get me {foods['peanut']['name']}")
    assert "which you avoid" in ev[-1]["text"] and "New chat" not in ev[-1]["text"]


async def test_a_refusal_that_comes_only_from_the_chat_says_how_to_clear_it(foods):
    u, h = mkuser("nonveg"), []
    await chat(u, h, WIFE)
    ev, _ = await chat(u, h, f"get me {foods['peanut']['name']}")
    assert "which you avoid" in ev[-1]["text"] and '"New chat" clears it' in ev[-1]["text"]


async def test_rules_outlive_an_order(foods):
    u, h = mkuser("nonveg"), []
    await chat(u, h, "no peanuts please, my son is allergic")
    await chat(u, h, "a dosa", [[call("add_to_cart", dish_id="D0001")], [say("Here.")]])
    ev, _ = await chat(u, h, "yes")
    assert ev[-1]["order_placed"] and "no peanut" in ev[-1]["text"] and "New chat" in ev[-1]["text"]
    ev, _ = await chat(u, h, "and a snack", [[call("add_to_cart", dish_id=foods["peanut"]["id"])], [say("Sorry, no.")]])
    assert ("add_to_cart", False, "ALLERGEN") in results(ev) and orders(u) == 1


async def test_a_new_chat_has_none_of_it(foods):
    """The page starts a new chat with an empty history. The server keeps nothing: the same user can order the dish again."""
    u = ordered_before(foods["peanut"]["id"])
    await chat(u, [], f"{PEANUT} and I'm vegetarian")
    h = []
    ev, _ = await chat(u, h, "my usual")
    assert "Shall I place this order?" in ev[-1]["text"] and ev[-1]["memory"]["said"] == []
    ev, _ = await chat(u, h, "yes")
    assert ev[-1]["order_placed"]


async def test_a_new_chat_keeps_the_profile(foods):
    u = ordered_before(foods["peanut"]["id"])
    sql("update users set allergens='{peanut}' where id=%s", u["id"])
    ev, _ = await chat(sql("select * from users where id=%s", u["id"])[0], [], "my usual")
    assert "I can't order your usual" in ev[-1]["text"]


@pytest.mark.parametrize("old", [
    {"me": {"allergens": ["egg"], "diet": "veg"}, "order": {"allergens": ["peanut"], "diet": "jain"}, "wish": {"allergens": [], "diet": None}},
    {"me": {"allergens": ["egg"], "diet": None}, "order": {"allergens": ["peanut"], "diet": "jain"}, "people": {"wife": {"allergic": ["peanut"], "diets": ["jain"]}}}])
def test_a_page_opened_on_an_older_version_keeps_its_rules(old):
    assert state(rules_from(old)) == (["egg", "peanut"], "jain")


# ---------------------------------------------------------------- V3: ordinary sentences
@pytest.mark.parametrize("text,allergens,diet", [
    ("I'm allergic to: peanuts", ["peanut"], None), ("I'm allergic to:peanuts, egg", ["egg", "peanut"], None), ("I'm allergic to\npeanuts", ["peanut"], None),
    ("My allergies:\n- peanuts\n- egg\nfind me a dosa", ["egg", "peanut"], None), ("im alergic to peanuts", ["peanut"], None), ("I'm allergik to egg", ["egg"], None),
    ("I have a peanut alergy", ["peanut"], None), ("I have celiac disease", ["gluten"], None), ("I'm celiac", ["gluten"], None), ("my son is a coeliac", ["gluten"], None),
    ("I'm not celiac", [], None), ("it must not contain peanuts", ["peanut"], None), ("it shouldn't contain any egg or milk", ["dairy", "egg"], None),
    ("a snack that doesn't contain peanuts", ["peanut"], None), ("nothing containing egg please", ["egg"], None), ("peanuts make me sick", ["peanut"], None),
    ("milk makes my son sick", ["dairy"], None), ("eggs always make me feel ill", ["egg"], None), ("I get sick when I eat peanuts", ["peanut"], None),
    ("I react badly to soy", ["soy"], None), ("I'm allergic to stuff like peanuts and egg", ["egg", "peanut"], None), ("allergic to things such as prawns", ["shellfish"], None),
    ("please make sure there is no peanut allergy risk", ["peanut"], None),
    ("vegetarian please", [], "veg"), ("pure veg please", [], "veg"), ("Vegetarian.", [], "veg"), ("I only eat veg", [], "veg"), ("I eat only vegetarian food", [], "veg"),
    ("I follow a jain diet", [], "jain"), ("I'm on a vegan diet", ["dairy", "egg"], "veg"), ("my wife only eats veg", [], "veg"), ("I'm a vegeterian", [], "veg"),
    # and what must not become a rule
    ("veg biryani please", [], None), ("I want veg biryani", [], None), ("I eat veg and non veg", [], None), ("that joke makes me sick", [], None),
    ("does the biryani contain egg", [], None), ("I like food like biryani", [], None)])
def test_v3_sentences(text, allergens, diet):
    assert state(after(text)) == (allergens, diet)


@pytest.mark.parametrize("text,dish,code", [("I'm allergic to: peanuts", "peanut", "ALLERGEN"), ("it must not contain peanuts", "peanut", "ALLERGEN"), ("I'm allergic to\npeanuts", "peanut", "ALLERGEN"),
                                            ("peanuts make me sick", "peanut", "ALLERGEN"), ("vegetarian please", "nonveg", "DIET"), ("I only eat veg", "nonveg", "DIET")])
async def test_v3_my_usual_and_a_fooled_ai_are_refused(text, dish, code, foods):
    await refused_everywhere([text], foods[dish], code)


def test_v3_the_ai_gets_the_whole_sentence_too():
    assert food_rules("hi\nI'm allergic to\npeanuts") == ["I'm allergic to peanuts"]
