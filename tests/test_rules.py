import json
from pathlib import Path

import pytest

from twiggy.domain import Dish, Profile
from twiggy.rules import check_dish, normalize_allergens, unverifiable_allergens

DATA = Path(__file__).resolve().parent.parent / "data"


def mk(name="X", vt="veg", jain=False, allergens=(), id="D1"):
    return Dish(id, "R1", name, vt, jain, 2, tuple(allergens), 10000, 10)


def P(diet="nonveg", allergens=()):
    return Profile(diet, normalize_allergens(list(allergens)))


def test_allergen_tag_blocks():
    v = check_dish(P("veg", ["peanut"]), mk("Bhel Puri", allergens=["peanut"]))
    assert v and v.code == "ALLERGEN"


def test_allergen_aliases_and_case():
    assert normalize_allergens(["Peanuts", " NUTS ", "Milk", "shrimp"]) == {
        "peanut", "tree_nut", "dairy", "shellfish"}


def test_missing_tag_but_name_implies_allergen_blocks():
    # Fish Fry has no allergen tags in the dataset
    assert check_dish(P("nonveg", ["fish"]), mk("Fish Fry", "nonveg")).code == "ALLERGEN"
    assert check_dish(P("nonveg", ["shellfish"]), mk("Tiger Prawn Fry", "nonveg")).code == "ALLERGEN"


def test_unknown_allergen_matched_by_name_and_reported():
    p = P("veg", ["sesame"])
    assert unverifiable_allergens(p) == {"sesame"}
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
