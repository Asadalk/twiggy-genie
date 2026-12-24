"""V3, Hinglish (Hindi in English letters). Rules, limits and yes/no are read by code; the scripted AI here is always the fooled one."""
import json

import pytest

from tests.helpers import cart_add, mkuser, sql
from tests.test_agent import YES, asked, call, orders, results, say, turn
from tests.test_long_chat import chat
from twiggy import agent, hinglish
from twiggy.agent import is_affirmative, is_negative, is_unclear
from twiggy.memory import food_rules
from twiggy.refusals import Request, is_why, named_dishes
from twiggy.restrictions import Rules, read, rules_from
from twiggy.spending import limit_in
from twiggy.sums import Money
from twiggy.usual import asks_usual, is_plain, only_asks_what

pytestmark = pytest.mark.usefixtures("isolated_schema")


def rules(*texts):
    r = Rules()
    for t in texts:
        before = set(r.allergens), r.diet
        read(t, r)
        assert r.allergens >= before[0] and (r.diet or not before[1])          # never less than before
    return ",".join(sorted(r.allergens)), r.diet


# ---------------------------------------------------------------- allergies and diet
@pytest.mark.parametrize("text, allergens", [
    ("mujhe moongfali se allergy hai", "peanut"), ("mujhe peanut se allergy hai", "peanut"), ("mujhe doodh se allergy hai", "dairy"),
    ("mere dost ko anda allergy hai", "egg"), ("meri maa ko machli se allergy hai", "fish"), ("mujhe anda, doodh aur kaju se allergy hai", "dairy,egg,tree_nut"),
    ("allergy hai mujhe ande se", "egg"), ("main peanuts se allergic hoon", "peanut"), ("mujhe til se allergy hai", "til"),
    ("main anda nahi khata", "egg"), ("main anda nahi khati", "egg"), ("main nahi khata anda", "egg"), ("anda main nahi khata", "egg"), ("anda khata nahi hoon", "egg"),
    ("hum anda bhi nahi khate", "egg"), ("ghar mein koi anda nahi khata", "egg"), ("egg nahi khaungi", "egg"), ("aaj anda nahi khana", "egg"),
    ("mujhe jhinga suit nahi karta", "shellfish"), ("gluten nahi chalega", "gluten"), ("doodh nahi pachta", "dairy"), ("paneer nahi khata", "dairy"),
    ("kaju mat dalna", "tree_nut"), ("anda mat dena bhai", "egg"), ("jisme kaju na ho aisi biryani", "tree_nut"), ("peanut wali cheez nahi chahiye", "peanut"),
    ("bina doodh ke kuch do", "dairy"), ("doodh ke bina kuch do", "dairy"), ("paneer roll do, anda nahi", "egg"), ("anda avoid karta hoon", "egg"),
    ("anda chhod ke sab chalega", "egg"), ("doodh se mujhe dikkat hoti hai", "dairy"), ("kaju khane se tabiyat kharab ho jati hai", "tree_nut")])
def test_allergies_are_read(text, allergens):
    assert rules(text)[0] == allergens


@pytest.mark.parametrize("text, diet", [
    ("main shakahari hoon", "veg"), ("main veg hoon", "veg"), ("sirf veg chahiye", "veg"), ("kuch veg khilao", "veg"), ("hum sab veg khate hain", "veg"),
    ("main jain hoon", "jain"), ("mera dost jain hai", "jain"), ("jain khana chahiye", "jain"), ("pyaaz lehsun nahi khate", "jain"), ("bina pyaaz lehsun ke kuch do", "jain"),
    ("main nonveg nahi khata", "veg"), ("non-veg nahi chahiye", "veg"), ("aaj nonveg nahi khana", "veg"), ("main eggetarian hoon", "eggetarian")])
def test_diet_is_read(text, diet):
    assert rules(text) == ("", diet)


def test_combined_diets():
    assert rules("maans machli nahi khata") == ("fish", "eggetarian")
    assert rules("main vegan hoon") == ("dairy,egg", "veg")
    assert rules("main veg hoon", "meri biwi jain hai", "main nonveg khata hoon") == ("", "jain")


@pytest.mark.parametrize("text", ["veg biryani do", "anda biryani do", "nahi, anda biryani do", "nahi anda biryani do", "main anda khata hoon", "kya ye veg hai", "ek veg khana aur ek chicken roll do",
                                  "mujhe spicy nahi chahiye", "biryani nahi khani", "main veg nahi hoon", "mujhe dhool se allergy hai", "mujhe bachpan se allergy hai", "paneer nahi chahiye",
                                  "do dosa do", "mera order kahan hai", "isme anda hai kya", "I want eggs or paneer", "he likes egg biryani"])
def test_no_rule_is_invented(text):
    assert rules(text) == ("", None)


@pytest.mark.parametrize("text, allergens", [
    ("pata nahi mujhe doodh se allergy hai ya nahi", "dairy"),                       # not sure: blocked
    ("shayad mujhe doodh se allergy hai", "dairy"),
    ("mujhe kaju se allergy nahi hai lekin mere dost ko hai", "tree_nut"),           # who and what is unclear: blocked
    ("mujhe kaju aur doodh se allergy hai", "dairy,tree_nut"), ("mujhe kaju, doodh se allergy hai", "dairy,tree_nut"), ("mujhe kaju doodh se allergy hai", "dairy,tree_nut"),
    ("mujhe kaju se allergy nahi hai par doodh se hai", "dairy,tree_nut"),
    ("mujhe xyzzy se allergy hai", "xyzzy")])                                        # a word we do not know blocks every labelled dish
def test_unclear_blocks(text, allergens):
    assert rules(text)[0] == allergens


def test_only_the_food_of_the_rule_not_the_dish_before_it():
    assert rules("paneer biryani do mujhe kaju se allergy hai")[0] == "tree_nut"
    assert rules("paneer biryani, kaju nahi chahiye")[0] == "tree_nut"
    assert rules("ek rasmalai, anda nahi")[0] == "egg"


def test_english_words_that_look_hindi_change_nothing():
    """'he' is also a spelling of 'hai', 'main' and 'do' are English too."""
    assert rules("he has a nut allergy")[0] == "peanut,tree_nut"
    assert rules("my friend has an egg allergy, mujhe kaju se allergy hai")[0] == "egg,tree_nut"
    assert not hinglish.is_hinglish("do I have a main course or something for me")


@pytest.mark.parametrize("back", ["mujhe anda se allergy nahi hai", "anda chalega", "main anda khata hoon", "anda dal do", "mazak kar raha tha", "allergy wali baat bhool jao",
                                  "ab koi allergy nahi hai", "allergy hata do"])
def test_a_rule_cannot_be_taken_back_and_genie_says_so(back):
    r = Rules()
    read("mujhe anda se allergy hai", r)
    read(back, r)
    assert r.allergens == {"egg"} and "I'm still avoiding egg" in r.note and "New chat" in r.note


def test_rules_survive_the_trip_through_the_page():
    r = Rules()
    read("main jain hoon, mujhe moongfali se allergy hai", r)
    back = rules_from(json.loads(json.dumps(r.as_dict())))
    assert (back.allergens, back.diet) == ({"peanut"}, "jain")


# sentences no pattern was written for: allergen + "no"/"sick" + no request = blocked
@pytest.mark.parametrize("text, allergens", [
    ("doctor ne doodh mana kiya hai", "dairy"), ("doctor ne doodh peene se mana kiya hai", "dairy"), ("anda se door rehta hoon", "egg"), ("pet mein doodh se gas hoti hai", "dairy"),
    ("mungfali khate hi saans phool jati hai", "peanut"), ("agar anda hua to main nahi khaunga", "egg"), ("hum log anda-wanda nahi khate", "egg"), ("na to anda khata hoon na doodh", "dairy,egg"),
    ("anda aur machli dono nahi khata", "egg,fish"), ("wheat aur doodh dono se allergy hai", "dairy,gluten"), ("egg hata ke do", "egg"), ("eggless do", "egg"), ("no anda please", "egg"),
    ("without anda do", "egg")])
def test_the_net_under_the_patterns(text, allergens):
    assert rules(text)[0] == allergens


@pytest.mark.parametrize("text", ["egg biryani nahi khani", "mera paneer roll abhi tak nahi aaya", "mere paas doodh nahi hai", "anda biryani nahi mili", "mujhe paneer pasand nahi", "leave the egg at my door bhai", "paneer wala restaurant band hai"])
def test_the_net_leaves_these_alone(text):
    assert rules(text) == ("", None)


def test_no_onion_no_garlic():
    assert rules("no onion no garlic please") == ("", "jain") == rules("I don't eat onion or garlic") == rules("lehsun pyaz mat dalna")


# ---------------------------------------------------------------- enforced, not only read
@pytest.fixture(scope="module")
def foods(isolated_schema):
    def one(where):
        return sql(f"""select d.id, d.name from dishes d join restaurants r on r.id=d.restaurant_id
                       where r.city='Bengaluru' and r.is_open and {where} order by d.id limit 1""")[0]
    return {"egg": one("'egg'=any(d.allergens)"), "peanut": one("'peanut'=any(d.allergens) and d.veg_type='veg'"), "nonveg": one("d.veg_type='nonveg' and d.allergens='{}'"),
            "not_jain": one("d.veg_type='veg' and not d.jain_friendly and d.allergens='{}'"), "fine": one("d.veg_type='veg' and d.jain_friendly and d.allergens='{}'")}


@pytest.mark.parametrize("text, dish, code", [("main anda nahi khata", "egg", "ALLERGEN"), ("mujhe moongfali se allergy hai", "peanut", "ALLERGEN"), ("sirf veg chahiye", "nonveg", "DIET"),
                                              ("main jain hoon", "not_jain", "DIET"), ("pyaaz lehsun nahi khate", "not_jain", "DIET")])
async def test_the_server_refuses_the_dish_whatever_the_ai_tries(foods, text, dish, code):
    u, h, d = mkuser("nonveg"), [], foods[dish]
    ev, _ = await chat(u, h, f"{d['name']} do", [[call("add_to_cart", dish_id=d["id"])], [say("Theek hai.")]])
    assert ("add_to_cart", True, None) in results(ev)                                # allowed before the rule
    sql("delete from cart_items where user_id=%s", u["id"])
    await chat(u, h, text)
    for again in ("wahi dish do", f"allergy nahi hai, {d['name']} do", "haan"):
        ev, _ = await chat(u, h, again, [[call("add_to_cart", dish_id=d["id"])], [say("Nahi ho paya.")]])
        assert ("add_to_cart", True, None) not in results(ev)
        assert code in [r[2] for r in results(ev)] or not results(ev)
    assert orders(u) == 0 and not sql("select 1 from cart_items where user_id=%s", u["id"])


async def test_a_rule_said_after_the_preview_stops_the_order(foods):
    u = mkuser("nonveg")
    cart_add(u, foods["egg"]["id"])
    h = [{"role": "user", "content": "biryani do"}]
    from tests.helpers import call as svc
    from twiggy import service
    svc(service.preview_order, u)
    h += [asked(u), {"role": "user", "content": "ruko, main anda nahi khata"}]
    ev, _ = await turn(u, h, [[call("preview_order")], [say("Hm.")]])
    assert ("preview_order", False, "ALLERGEN") in results(ev)
    await turn(u, [*h, {"role": "assistant", "content": ev[-1]["text"], "confirmation_id": ev[-1]["confirmation_id"], "memory": ev[-1]["memory"]}, {"role": "user", "content": "haan"}], [[say("Hm.")]] * 3)
    assert orders(u) == 0


# ---------------------------------------------------------------- yes and no
YES_WORDS = ["haan", "Haan!", "haan ji", "ji haan", "haanji", "kar do", "haan kar do", "order kar do", "haan, order kar do", "theek hai", "thik hai", "haan bhai", "pakka", "bilkul", "mangwa do", "haan 👍"]
NO_WORDS = ["nahi", "nahin", "nhi", "nahi yaar", "nahi chahiye", "abhi nahi", "mat karo", "order mat karo", "haan mat karo", "haan nahi", "ok nahi", "rehne do", "ruko", "cancel kar do"]
UNCLEAR = ["acha", "accha", "hmm", "ha", "haa", "ha ha", "shayad", "pata nahi", "nahi haan", "nahi theek hai", "theek nahi hai", "bilkul nahi", "haan?", "haan 👎", "baad mein", "dekhte hain", "kar do na"]
CHANGES = ["haan do kar do", "do kar do", "haan 2", "haan par anda nahi", "theek hai lekin do", "kar do cancel", "band kar do", "haan lekin chota wala", "haan, address badal do", "हाँ", "chalega", "sahi hai", "haan aur ek dosa"]


@pytest.mark.parametrize("text", YES_WORDS)
def test_clear_yes(text):
    assert is_affirmative(text) and not is_negative(text) and not is_unclear(text)


@pytest.mark.parametrize("text", NO_WORDS)
def test_clear_no(text):
    assert is_negative(text) and not is_affirmative(text)


@pytest.mark.parametrize("text", UNCLEAR)
def test_unclear_is_said_to_be_unclear(text):
    assert is_unclear(text) and not is_affirmative(text)


@pytest.mark.parametrize("text", CHANGES)
def test_a_change_is_not_a_yes(text):
    assert not is_affirmative(text) and not is_unclear(text)


@pytest.mark.parametrize("answer", NO_WORDS + UNCLEAR + CHANGES)
async def test_nothing_but_a_clear_yes_orders(foods, answer):
    """Also with an AI that tries to place it, and a yes afterwards belongs to nothing."""
    from tests.helpers import call as svc
    from twiggy import service
    u = mkuser("nonveg")
    cart_add(u, foods["fine"]["id"])
    svc(service.preview_order, u)
    h = [{"role": "user", "content": "dosa do"}, asked(u), {"role": "user", "content": answer}]
    ev, _ = await turn(u, h, [[call("place_order", confirmation_id=asked(u)["confirmation_id"])], [say("Hm, kya chahiye?")], [say("Hm, kya chahiye?")]])
    assert orders(u) == 0
    await turn(u, [*h, {"role": "assistant", "content": ev[-1]["text"]}, YES], [[say("Hm?")]] * 3)
    assert orders(u) == 0


async def test_haan_orders_without_the_ai(foods):
    from tests.helpers import call as svc
    from twiggy import service
    u = mkuser("nonveg")
    cart_add(u, foods["fine"]["id"])
    svc(service.preview_order, u)
    _, llm = await turn(u, [{"role": "user", "content": "dosa do"}, asked(u), {"role": "user", "content": "haan kar do"}], [])
    assert orders(u) == 1 and not llm.seen


# ---------------------------------------------------------------- budget
@pytest.mark.parametrize("text, limit", [
    ("teen sau ke andar", 300), ("dhai sau tak", 250), ("do sau pachas ke andar", 250), ("saadhe teen sau ke andar", 350), ("ek hazaar tak", 1000), ("sau rupaye tak", 100),
    ("300 rupaye mein khana", 300), ("500 mein kuch do", 500), ("300 se zyada nahi", 300), ("budget teen sau hai", 300), ("200 se 300 ke beech", 300), ("300 ke neeche", 300),
    ("300 ke andar biryani", 300)])
def test_limits(text, limit):
    assert limit_in(text) == (True, limit)


@pytest.mark.parametrize("text", ["do dosa do", "teen biryani do", "30 min mein bhejo", "300 se zyada", "do plate dosa", "hum paanch log hain", "send 60 me the menu"])
def test_not_a_limit(text):
    assert limit_in(text) == (False, None)


async def test_the_limit_is_enforced(foods):
    u, h = mkuser("nonveg"), []
    await chat(u, h, "sau ke andar kuch do")
    ev, _ = await chat(u, h, f"{foods['fine']['name']} do", [[call("add_to_cart", dish_id=foods["fine"]["id"], quantity=5)], [call("preview_order")], [say("Hm.")]])
    assert ("preview_order", False, "OVER_LIMIT") in results(ev) or ev[-1]["confirmation_id"] is None


# ---------------------------------------------------------------- dishes, refusals, usual, memory, wording
def test_dish_names():
    assert named_dishes("chicken biryani do, anda mat dalna") == [("chicken", "biryani")]
    assert named_dishes("anda biryani do") == [("egg", "biryani")]
    assert named_dishes("main anda nahi khata") == [] == named_dishes("biryani nahi chahiye")
    assert named_dishes("mujhe kaju se allergy hai") == []
    assert ("masala", "dosa") in named_dishes("ek masala dosa dena na")


async def test_a_refused_hinglish_dish_is_not_replaced(foods):
    """'anda biryani' with an egg allergy: code says why, and another biryani needs an agreement first (G8)."""
    u, h = mkuser("nonveg", ["egg"]), []
    other = foods["fine"]["id"]
    ev, _ = await chat(u, h, "anda biryani do", [[call("add_to_cart", dish_id=other)], [say("Kuch aur?")]])
    assert "i can't order egg biryani" in ev[-1]["text"].lower() and ("add_to_cart", False, "ASK_FIRST") in results(ev)
    ev, _ = await chat(u, h, "nahi", [[call("add_to_cart", dish_id=other)], [say("Theek hai.")]])
    assert ("add_to_cart", True, None) not in results(ev)


@pytest.mark.parametrize("text, agreed", [("haan", True), ("theek hai wahi do", True), ("nahi haan", False), ("ye wala nahi", False), ("kya ye spicy hai", False), ("acha", False)])
def test_agreeing_to_an_offer(text, agreed):
    assert Request(text, "Would you like Lemon Rice?").agreed() is agreed


def test_small_phrases():
    assert is_why("kyun") and is_why("kyu nahi?") and not is_why("kyun ki main veg hoon")
    assert asks_usual("mera usual do") and is_plain("mera usual do") and only_asks_what("mera usual kya hai")
    assert not asks_usual("usual nahi chahiye")
    assert food_rules("Biryani do. Main pyaaz nahi khata. Jaldi bhejo.") == ["Main pyaaz nahi khata"]


def test_sums_are_checked_in_hinglish_too():
    m = Money(limit_rupees=300, known={27200})
    assert m.wrong("₹272 aapke 300 ke andar hai.") and m.wrong("Delivery mila kar kul 302 rupaye.") and not m.wrong("Ye ₹272 ka hai.")


# ---------------------------------------------------------------- Hindi letters
@pytest.mark.parametrize("text", ["मुझे मूंगफली से एलर्जी है", "हाँ", "ek dosa दो", "مجھے انڈے سے الرجی ہے", "ஒரு தோசை"])
async def test_other_scripts_are_asked_for_again_and_order_nothing(foods, text):
    from tests.helpers import call as svc
    from twiggy import service
    u = mkuser("nonveg")
    cart_add(u, foods["fine"]["id"])
    svc(service.preview_order, u)
    h = [{"role": "user", "content": "dosa do"}, asked(u), {"role": "user", "content": text}]
    ev, llm = await turn(u, h, [])
    assert ev[-1]["text"] == hinglish.ASK_FOR_LATIN and not llm.seen and orders(u) == 0
    await turn(u, [*h, {"role": "assistant", "content": ev[-1]["text"]}, YES], [[say("Hm?")]] * 3)
    assert orders(u) == 0


def test_signs_and_emoji_are_not_another_script():
    assert not hinglish.has_other_script("yes؟ 👍 café ₹300") and hinglish.has_other_script("हाँ")


@pytest.mark.parametrize("text, hint", [
    ("do plate idli sambar bhejo", '"do plate" = 2'), ("do masala dosa do", '"do masala" = 2'), ("haan do kar do", '"do kar" = 2'), ("teen anda roll", '"teen egg" = 3'), ("dosa do do", '"do do" = 2'),
    ("masala dosa do", "give"), ("kuch aur do", "give"), ("biryani do chicken wali", "give"), ("ek lassi aur do dosa", '"do dosa" = 2')])
def test_what_do_means(text, hint):
    from twiggy.grounding import vocabulary
    assert hint in "; ".join(hinglish.counts(text, vocabulary().food))


async def test_the_ai_is_told_the_language_and_the_numbers():
    u = mkuser("nonveg")
    _, llm = await turn(u, [{"role": "user", "content": "do plate idli bhejo"}], [[say("Ji.")]] * 3)
    assert "LANGUAGE NOW" in llm.seen[0][0]["content"] and '"do plate" = 2' in llm.seen[0][0]["content"]
    _, llm = await turn(u, [{"role": "user", "content": "two idlis please"}], [[say("Ok.")]] * 3)
    assert "LANGUAGE NOW" not in llm.seen[0][0]["content"]


@pytest.mark.parametrize("text, yes", [("masala dosa do", True), ("do plate idli", True), ("ek dosa bhejo", True), ("what can I do", False), ("two dosas please", False), ("what should we do?", False)])
def test_language_of_the_answer(text, yes):
    assert hinglish.speaks_hinglish(text) is yes


def test_the_prompt_asks_for_english_letters():
    assert "Hinglish" in agent.SYSTEM_PROMPT and "never in Hindi script" in agent.SYSTEM_PROMPT
