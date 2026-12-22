"""Diet + allergen safety rules (invariants I2, I3). Pure functions, no I/O.

Decision D7 (fail closed):
  * veg        -> only veg_type 'veg'
  * eggetarian -> 'veg' or 'egg'
  * jain       -> veg_type 'veg' AND jain_friendly (the dataset's flag is authoritative)
  * nonveg     -> anything
  * A dish is blocked if its allergen tags intersect the user's allergens, OR its NAME
    strongly implies an allergen the tags forgot (e.g. 'Fish Fry' has no allergen tags
    at all in the dataset). Name hints can only ever block more, never less.
  * Allergy words are normalised in twiggy.allergens. One the dataset has no tag for (e.g. 'sesame') is
    matched against the dish name; the service also warns and asks for a second yes (owner's decision).
  * A word we do not recognise at all may mean any allergen: it blocks every dish that has an allergen.
"""
import re

from twiggy.allergens import allergens_in_name, names_unknown, unrecognised, unverifiable
from twiggy.domain import Dish, Profile, Violation

_MEAT_WORDS = ("chicken", "mutton", "lamb", "beef", "pork", "fish", "prawn", "crab", "shrimp")


def _words(name: str) -> set[str]:
    return set(re.findall(r"[a-z]+", name.lower()))


def effective_veg_type(dish: Dish) -> str:
    """Tag, but fail closed if the name contradicts it (a 'veg' dish named 'Chicken ...')."""
    words = _words(dish.safety_text)
    if dish.veg_type == "veg":
        if any(m in words for m in _MEAT_WORDS):
            return "nonveg"
        if "egg" in words:
            return "egg"
    return dish.veg_type


def dish_allergens(dish: Dish, profile_allergens: frozenset[str]) -> set[str]:
    """Which of the user's allergens this dish (possibly) contains."""
    hit = (set(dish.allergens) | allergens_in_name(dish.safety_text)) & profile_allergens
    return hit | {a for a in unverifiable(profile_allergens) if names_unknown(dish.safety_text, a)}


def _unclear_allergy(dish: Dish, allergens: frozenset[str]) -> str | None:
    """The unrecognised allergy word, if this dish has any allergen that it could stand for."""
    words = unrecognised(allergens)
    return words[0].replace("_", " ") if words and (dish.allergens or allergens_in_name(dish.safety_text)) else None


def check_dish(profile: Profile, dish: Dish) -> Violation | None:
    """None if the dish is allowed for this profile, else the first violation."""
    hit = dish_allergens(dish, profile.allergens)
    if hit:
        names = ", ".join(sorted(hit))
        return Violation(
            "ALLERGEN",
            f"'{dish.name}' ({dish.id}) contains or may contain {names}, which the user "
            f"must avoid. Do not add it; suggest a different dish that is free of {names}.",
        )
    if word := _unclear_allergy(dish, profile.allergens):
        has = ", ".join(sorted(set(dish.allergens) | allergens_in_name(dish.safety_text)))
        return Violation(
            "ALLERGEN",
            f"'{dish.name}' ({dish.id}) contains {has}, and we do not recognise the allergy '{word}', so it could mean "
            "one of these. Do not add it. Ask the user what they are allergic to (and to correct it in the profile, if it is there).")
    vt = effective_veg_type(dish)
    d = profile.diet
    if d == "veg" and vt != "veg":
        return Violation("DIET", f"'{dish.name}' ({dish.id}) is not vegetarian "
                         f"(it is {vt}); the user is vegetarian. Pick a veg dish.")
    if d == "eggetarian" and vt == "nonveg":
        return Violation("DIET", f"'{dish.name}' ({dish.id}) is non-vegetarian; the user is "
                         "an eggetarian (veg and egg only). Pick a veg or egg dish.")
    if d == "jain" and not (vt == "veg" and dish.jain_friendly):
        return Violation("DIET", f"'{dish.name}' ({dish.id}) is not Jain-friendly. "
                         "Pick a dish marked jain_friendly.")
    return None
