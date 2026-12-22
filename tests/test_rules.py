import json
from pathlib import Path

import pytest

from twiggy.allergens import KNOWN_ALLERGENS, VOCABULARY, normalize_allergens, unverifiable
from twiggy.domain import Dish, Profile
from twiggy.rules import check_dish

DATA = Path(__file__).resolve().parent.parent / "data"


def mk(name="X", vt="veg", jain=False, allergens=(), id="D1"):
    return Dish(id, "R1", name, vt, jain, 2, tuple(allergens), 10000, 10)


def P(diet="nonveg", allergens=()):
    return Profile(diet, normalize_allergens(list(allergens)))


def test_allergen_tag_blocks():
    v = check_dish(P("veg", ["peanut"]), mk("Bhel Puri", allergens=["peanut"]))
    assert v and v.code == "ALLERGEN"


def test_allergen_aliases_and_case():
    assert normalize_allergens(["Peanuts", " tree NUTS ", "Milk", "shrimp"]) == {
        "peanut", "tree_nut", "dairy", "shellfish"}


def test_missing_tag_but_name_implies_allergen_blocks():
    # Fish Fry has no allergen tags in the dataset
    assert check_dish(P("nonveg", ["fish"]), mk("Fish Fry", "nonveg")).code == "ALLERGEN"
    assert check_dish(P("nonveg", ["shellfish"]), mk("Tiger Prawn Fry", "nonveg")).code == "ALLERGEN"


def test_unknown_allergen_matched_by_name_and_reported():
    p = P("veg", ["sesame"])
    assert unverifiable(p.allergens) == ["sesame"]
    assert check_dish(p, mk("Sesame Noodles")).code == "ALLERGEN"
    assert check_dish(p, mk("Idli Sambar")) is None


@pytest.mark.parametrize("diet,vt,jain,ok", [
    ("veg", "veg", False, True), ("veg", "egg", False, False), ("veg", "nonveg", False, False),
    ("eggetarian", "veg", False, True), ("eggetarian", "egg", False, True),
    ("eggetarian", "nonveg", False, False),
    ("jain", "veg", True, True), ("jain", "veg", False, False), ("jain", "egg", True, False),
    ("nonveg", "nonveg", False, True), ("nonveg", "egg", False, True),
])
def test_diet_matrix(diet, vt, jain, ok):
    assert (check_dish(P(diet), mk(vt=vt, jain=jain)) is None) is ok


def test_veg_tag_contradicted_by_name_fails_closed():
    assert check_dish(P("veg"), mk("Chicken Tikka", "veg")).code == "DIET"
    assert check_dish(P("veg"), mk("Egg Curry", "veg")).code == "DIET"
    assert check_dish(P("eggetarian"), mk("Egg Curry", "veg")) is None


def test_violation_message_is_actionable():
    v = check_dish(P("veg", ["dairy"]), mk("Kadai Paneer", allergens=["dairy"]))
    assert "D1" in v.message and "dairy" in v.message


def _all_dishes():
    return [Dish(d["id"], d["restaurant_id"], d["name"], d["veg_type"], d["jain_friendly"],
                 d["spice_level"], tuple(d["allergens"]), d["price"] * 100, d["prep_minutes"])
            for d in json.loads((DATA / "dishes.json").read_text(encoding="utf8"))]


@pytest.mark.parametrize("allergen", ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"])
def test_no_dataset_dish_with_tagged_allergen_ever_passes(allergen):
    for d in _all_dishes():
        if allergen in d.allergens:
            assert check_dish(P("nonveg", [allergen]), d) is not None, d.id


def test_dataset_diet_guarantee_every_dish():
    for d in _all_dishes():
        if d.veg_type != "veg":
            assert check_dish(P("veg"), d) is not None, d.id
        if d.veg_type == "nonveg":
            assert check_dish(P("eggetarian"), d) is not None, d.id
        if not (d.veg_type == "veg" and d.jain_friendly):
            assert check_dish(P("jain"), d) is not None, d.id


# Red-team finding B1: these spellings were ignored, so tagged dishes could be ordered.
SPELLINGS = {
    "tree_nut": ["tree_nut", "tree_nuts", "tree-nuts", "Tree Nuts", "treenuts", "cashew", "cashews", "almonds", "walnuts",
                 "pistachio", "cashew nuts", "kaju", "nuts", "allergic to almonds", "nut allergy"],
    "peanut": ["peanut", "peanuts", "peanut allergy", "ground nut", "groundnuts", "peanut, dairy", "nuts", "peanut butter",
               "severe peanut allergy", "no peanuts", "dairy/peanut", "soy and peanuts", "PEANUT_BUTTER"],
    "dairy": ["dairy", "dairy products", "ghee", "curd", "casein", "lactose intolerance", "lactose-intolerant", "butter",
              "paneer", "milk", "dairy-free", "yoghurt", "peanut, dairy", "cheeses"],
    "soy": ["soy", "soya", "soybeans", "soy sauce", "soya bean", "tofu"],
    "egg": ["egg", "eggs", "egg whites", "mayonnaise"],
    "shellfish": ["shellfish", "shell fish", "crabs", "crustaceans", "prawns", "seafood"],
    "gluten": ["gluten", "maida", "wheat flour", "celiac", "coeliac disease", "wheat", "gluten-free", "rava"],
}


@pytest.mark.parametrize("tag,word", [(t, w) for t, ws in SPELLINGS.items() for w in ws])
def test_every_spelling_blocks_every_tagged_dish_in_the_dataset(tag, word):
    p = P("nonveg", [word])
    assert tag in p.allergens
    assert not [d.id for d in _all_dishes() if tag in d.allergens and check_dish(p, d) is None]


def test_seafood_blocks_fish_fry_which_has_no_tag():
    fish = [d for d in _all_dishes() if d.name.startswith("Fish Fry")]
    assert fish and all(check_dish(P("nonveg", ["seafood"]), d) for d in fish)


def test_every_allergen_value_in_the_dataset_is_known():
    intents = json.loads((DATA / "intents.json").read_text(encoding="utf8"))
    tags = {a for d in _all_dishes() for a in d.allergens} | {
        a for i in intents for a in i["profile"].get("allergens", [])}
    assert tags == KNOWN_ALLERGENS
    assert all(normalize_allergens([t]) == {t} for t in tags)


@pytest.mark.parametrize("word,expected", [
    ("peanut butter", {"peanut"}), ("almond milk", {"tree_nut"}), ("cashew nuts", {"tree_nut"}),   # not over-broad
    ("none", set()), ("N/A", set()), ("no allergies", set()), ("", set()),
    ("sesame", {"sesame"}), ("sesame peanuts", {"sesame", "peanut"}), ("coconut", {"coconut"}),  # never lost
    ("citrus", {"citrus"}), ("\u0924\u093f\u0932", {"\u0924\u093f\u0932"}),
])
def test_normalize_edges_and_idempotence(word, expected):
    once = normalize_allergens([word])
    assert once == expected and normalize_allergens(once) == once


# ---- red-team 2, N4: compounds and typos. "cashewnuts" used to allow all 348 dishes tagged tree_nut
MORE_SPELLINGS = {
    "tree_nut": ["cashewnuts", "cashewnut", "CashewNuts", "badaam", "almondmilk", "walnutoil", "treenutallergy", "nutfree", "casew nuts", "mixednuts"],
    "peanut": ["peanutbutter", "peanutoil", "mungphali", "singdana", "penuts", "groundnutoil", "peanutallergy", "allnuts", "\u092e\u0942\u0902\u0917\u092b\u0932\u0940"],
    "dairy": ["diary", "Diary products", "panir", "mozzarella", "milkproducts", "dairyproducts", "milkpowder", "lactosefree", "cowmilk",
              "cheez", "buttermilk", "\u0926\u0942\u0927", "wheyprotein"],
    "gluten": ["chapati", "chapatis", "pasta", "wheatflour", "glutenfree", "glutin", "wholewheat", "maidaflour", "weat"],
    "egg": ["eggwhite", "eggwhites", "eggyolk", "eggpowder", "egs"],
    "soy": ["soja", "soyamilk", "soysauce", "soyprotein", "soybeanoil", "legumes", "beans"],
    "shellfish": ["shelfish", "prawan", "shellfishallergy", "crabsallergy"],
}


@pytest.mark.parametrize("tag,word", [(t, w) for t, ws in MORE_SPELLINGS.items() for w in ws])
def test_compounds_and_typos_become_the_label(tag, word):
    p = P("nonveg", [word])
    assert tag in p.allergens and unverifiable(p.allergens) == []
    assert not [d.id for d in _all_dishes() if tag in d.allergens and check_dish(p, d) is None]
    assert normalize_allergens(p.allergens) == p.allergens


@pytest.mark.parametrize("word", ["xyzzy", "chesee", "cacahuete", "erdnuss", "lait", "all", "severe", "everything", "peanutchikkki", "qwheatq",
                                  "\u0441\u044b\u0440", "dairyy stuffs"])
def test_a_word_we_do_not_recognise_blocks_every_dish_with_any_allergen(word):
    p = P("nonveg", [word])
    allowed = [d for d in _all_dishes() if check_dish(p, d) is None]
    assert not [d.id for d in allowed if d.allergens]
    assert allowed or p.allergens & KNOWN_ALLERGENS                    # dishes without a label stay possible (second yes)


def test_every_one_letter_typo_of_every_label_word_is_safe():
    """Drop, double or swap one letter anywhere: no dish with that allergen may pass."""
    dishes = [d for d in _all_dishes() if d.allergens]
    one_per_combo = list({(d.name.split(" (")[0], d.allergens): d for d in dishes}.values())
    leaks = []
    for phrase, tags in VOCABULARY.items():
        if len(phrase) < 5 or not phrase.isascii():
            continue
        typos = {phrase[:i] + phrase[i + 1:] for i in range(len(phrase))} | {phrase[:i] + phrase[i] + phrase[i:] for i in range(len(phrase))} | {
            phrase[:i] + phrase[i + 1] + phrase[i] + phrase[i + 2:] for i in range(len(phrase) - 1)}
        for t in typos:
            p = P("nonveg", [t])
            if any(set(d.allergens) & tags and check_dish(p, d) is None for d in one_per_combo):
                leaks.append((phrase, t, sorted(p.allergens)))
    assert not leaks, leaks[:20]


@pytest.mark.parametrize("word", ["mustard", "eggplant", "coconut", "nutmeg", "butternut squash", "sesame oil", "sesameoil", "kiwi fruit", "bell pepper",
                                  "food colour", "chickpeas", "strawberries"])
def test_foods_without_a_label_are_not_mistaken_for_a_label(word):
    p = P("nonveg", [word])
    assert not p.allergens & KNOWN_ALLERGENS and unverifiable(p.allergens)
    assert [d for d in _all_dishes() if d.allergens and check_dish(p, d) is None]      # not everything is blocked
