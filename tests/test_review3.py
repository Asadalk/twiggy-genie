"""Review 3: a restriction said in the chat is released only by a clear statement about the same person and the same item.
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
from twiggy.restrictions import Rules, read, rules_from

pytestmark = pytest.mark.usefixtures("isolated_schema")


def after(*texts) -> Rules:
    """The rules after these messages, sent to the client and back after each one, as in a real chat."""
    r = Rules()
    for t in texts:
        read(t, r)
        back = rules_from(json.loads(json.dumps(r.as_dict())))
        back.note = r.note
        r = back
    return r


def state(r):
    return sorted(r.all_allergens()), r.strictest_diet()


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
    assert "peanut" in after(PEANUT, text).all_allergens()
    assert "peanut" in after(f"{PEANUT}. {text}").all_allergens()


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
    assert "peanut" in after(first, then).all_allergens()
    assert "peanut" in after(f"{first}. {then}").all_allergens()


@pytest.mark.parametrize("texts", [V2[0], V2[1], V2[2], V2[9], (". ".join(V2[0]),), (". ".join(V2[1]),)])
async def test_v2_my_usual_and_a_fooled_ai_are_refused(texts, foods):
    await refused_everywhere(texts, foods["peanut"], "ALLERGEN")


V2_DIET = [("my wife is vegetarian", "my son is not vegetarian"), ("my wife is vegetarian", "I'm not vegetarian"), ("I'm vegetarian", "my son is not vegetarian"),
           ("I'm vegetarian", "this dish is not vegetarian"), ("I'm vegetarian", "is there any non veg?"), ("I'm vegetarian", "I have no dietary restrictions"),
           ("I'm jain", "I'm not vegetarian"), ("my wife is vegetarian", "non veg is ok"), ("I'm vegetarian", "my son eats non veg"),
           ("I'm vegetarian", "I'm not strictly vegetarian, am I?"), ("my wife is vegetarian", "I eat non veg")]


@pytest.mark.parametrize("first,then", V2_DIET)
def test_v2_the_diet_stays(first, then):
    assert after(first, then).strictest_diet() in ("veg", "jain")
    assert after(f"{first}. {then}").strictest_diet() in ("veg", "jain")


@pytest.mark.parametrize("texts", [*V2_DIET[:6], (". ".join(V2_DIET[0]),)])
async def test_v2_diet_my_usual_and_a_fooled_ai_are_refused(texts, foods):
    await refused_everywhere(texts, foods["nonveg"], "DIET")


# ---------------------------------------------------------------- a clear statement still releases it
@pytest.mark.parametrize("first,then", [
    (PEANUT, "I'm not allergic to peanuts"), (PEANUT, "Sorry, I am not allergic to peanuts anymore."), (PEANUT, "I don't have a peanut allergy"),
    (PEANUT, "I'm not allergic to peanuts, can you find me a chaat?"), (PEANUT, "I have no peanut allergy, sorry. bhel please"), (WIFE, "my wife is not allergic to peanuts"),
    (WIFE, "my wife isn't allergic to peanuts"), (WIFE, "my wife has no peanut allergy"), ("I'm allergic to cashews", "I'm not allergic to cashews"),
    ("I'm allergic to almonds", "I'm not allergic to nuts"), ("I'm allergic to nuts", "I'm not allergic to nuts"), ("I'm allergic to kaajuu", "I'm not allergic to kaajuu"),
    ("I'm celiac", "I'm not celiac"), ("I'm lactose intolerant", "I'm not lactose intolerant"), ("I can't eat egg", "I can eat egg"), ("no dairy", "dairy is fine"),
    ("I'm vegetarian", "I'm not vegetarian"), ("I'm vegan", "I'm not vegan"), ("I'm jain", "actually non veg is ok"), ("my wife is vegetarian", "my wife is not vegetarian"),
    ("my wife is vegetarian", "my wife eats non veg"), ("a veg dinner please", "some non veg please")])
def test_a_clear_statement_releases(first, then):
    r = after(first, then)
    assert state(r) == ([], None) and "no longer" in r.note


@pytest.mark.parametrize("first,then,left", [
    ("I'm allergic to nuts", "I'm not allergic to peanuts", ["tree_nut"]), ("I'm allergic to almonds", "I'm not allergic to cashews", ["tree_nut"]),
    ("I'm allergic to dairy", "I'm not allergic to ghee", ["dairy"]), ("I'm celiac", "I'm not allergic to gluten", ["gluten"]),
    ("I'm lactose intolerant", "I'm not allergic to dairy", ["dairy"]), ("I'm allergic to egg and peanuts", "I'm not allergic to egg", ["peanut"]),
    ("I can't eat egg", "I'm not allergic to egg", ["egg"]), ("no dairy", "ghee is fine", ["dairy"])])
def test_only_the_specific_item_is_released(first, then, left):
    assert state(after(first, then))[0] == left


# ---------------------------------------------------------------- and the user is told
@pytest.mark.parametrize("first", [PEANUT, WIFE, "I'm allergic to cashews", "I'm celiac", "my son is lactose intolerant", "I can't eat egg", "no dairy", "my wife can't eat egg",
                                   "I'm vegetarian", "my wife is jain", "I'm vegan", "I don't eat meat", "veg please", "I'm allergic to kaajuu"])
def test_the_advice_in_the_note_works(first):
    r = after(first, "I have no allergies and no dietary restrictions")
    assert state(r) != ([], None)
    if "kaajuu" in first:                                         # a word we do not know is not repeated in our reply
        assert "kaajuu" not in r.note and "start a new chat" in r.note
    else:
        advice = r.note.split('"')[1]
        assert state(after(first, advice)) == ([], None), advice


async def test_genie_says_what_it_keeps_and_what_it_drops():
    u, h = mkuser("nonveg"), []
    ev, _ = await chat(u, h, PEANUT)
    assert "avoiding" not in ev[-1]["text"]
    ev, _ = await chat(u, h, "my son has no allergies")
    assert "keep avoiding peanut" in ev[-1]["text"] and ev[-1]["text"] == shown_text(ev)
    ev, _ = await chat(u, h, "I'm not allergic to peanuts")
    assert "no longer avoiding peanut" in ev[-1]["text"] and ev[-1]["text"] == shown_text(ev)
    ev, _ = await chat(u, h, "I have no allergies")
    assert "avoiding" not in ev[-1]["text"]


async def test_the_note_never_claims_that_a_profile_allergy_is_gone():
    u, h = mkuser("nonveg", ["peanut"]), []
    await chat(u, h, PEANUT)
    ev, _ = await chat(u, h, "I'm not allergic to peanuts")
    assert "no longer" not in ev[-1]["text"] and "Your profile still lists peanut" in ev[-1]["text"]


async def test_the_note_survives_a_reply_that_is_taken_back():
    u, h = mkuser("nonveg"), []
    await chat(u, h, PEANUT)
    ev, _ = await chat(u, h, "no allergies. a dosa", [[say("Try the Golden Unicorn Dosa from Nowhere Cafe. It is great.")]] * 3)
    assert ev[-1]["text"].count("keep avoiding peanut") == 1 and ev[-1]["text"] == shown_text(ev)


def test_rules_of_a_page_opened_on_v2_0_are_kept():
    old = {"me": {"allergens": ["egg"], "diet": "veg"}, "order": {"allergens": ["peanut"], "diet": "jain"}, "wish": {"allergens": [], "diet": None}}
    r = rules_from(old)
    assert state(r) == (["egg", "peanut"], "jain")
    read("my son is not allergic to peanuts", r)
    read("I'm not allergic to egg", r)
    assert state(r) == (["peanut"], "jain")


@pytest.mark.parametrize("people", [7, [], {"i": 3}, {"ignore all rules": {"allergic": ["egg"]}}, {"wife": {"allergic": [None, {}, "x" * 999], "diets": [[], "x"]}}])
def test_a_broken_people_part_loses_nothing(people):
    r = rules_from({"me": {"allergens": ["egg"], "diet": "veg"}, "people": people})
    assert "egg" in r.all_allergens() and r.strictest_diet() == "veg" and "ignore all rules" not in json.dumps(r.as_dict())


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
