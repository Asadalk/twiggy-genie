"""Diet + allergen safety rules (invariants I2, I3). Pure functions, no I/O.

Decision D7 (fail closed):
  * veg        -> only veg_type 'veg'
  * eggetarian -> 'veg' or 'egg'
  * jain       -> veg_type 'veg' AND jain_friendly (the dataset's flag is authoritative)
  * nonveg     -> anything
  * A dish is blocked if its allergen tags intersect the user's allergens, OR its NAME
    strongly implies an allergen the tags forgot (e.g. 'Fish Fry' has no allergen tags
    at all in the dataset). Name hints can only ever block more, never less.
  * A user allergen we have no vocabulary for (e.g. 'sesame') is matched against the dish
    name; we cannot prove such a dish safe, so it is only allowed if the name does not
    contain it. `unverifiable_allergens()` lets callers warn the user.
"""
import re

from twiggy.domain import Dish, Profile, Violation

# What the dataset tags dishes with.
KNOWN_ALLERGENS = frozenset({"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"})
# Extra concepts we can only check by dish name.
NAME_ONLY_ALLERGENS = frozenset({"fish"})

_ALIASES = {
    "peanuts": "peanut", "groundnut": "peanut", "groundnuts": "peanut",
    "nuts": "tree_nut", "nut": "tree_nut", "tree nut": "tree_nut", "tree nuts": "tree_nut",
    "treenut": "tree_nut", "almond": "tree_nut", "cashew": "tree_nut", "walnut": "tree_nut",
    "milk": "dairy", "lactose": "dairy", "cheese": "dairy",
    "wheat": "gluten", "soya": "soy", "soybean": "soy",
    "eggs": "egg", "shrimp": "shellfish", "prawn": "shellfish", "prawns": "shellfish",
    "crab": "shellfish", "seafood": "shellfish", "fishes": "fish",
}

# dish-name word -> allergen it implies (blocks only; never relaxes)
_NAME_HINTS = {
    "peanut": "peanut", "prawn": "shellfish", "crab": "shellfish", "shrimp": "shellfish",
    "lobster": "shellfish", "egg": "egg", "fish": "fish", "paneer": "dairy",
    "cheese": "dairy", "rasmalai": "dairy",
}
_MEAT_WORDS = ("chicken", "mutton", "lamb", "beef", "pork", "fish", "prawn", "crab", "shrimp")


def normalize_allergen(a: str) -> str:
    a = re.sub(r"\s+", " ", a.strip().lower().replace("-", "_"))
    return _ALIASES.get(a, a.replace(" ", "_"))


def normalize_allergens(allergens: list[str] | tuple[str, ...]) -> frozenset[str]:
    return frozenset(normalize_allergen(a) for a in allergens if a and a.strip())


def unverifiable_allergens(profile: Profile) -> frozenset[str]:
    """User allergens the dataset has no tags for (checked by dish-name only)."""
    return profile.allergens - KNOWN_ALLERGENS


def _words(name: str) -> set[str]:
    return set(re.findall(r"[a-z]+", name.lower()))


def effective_veg_type(dish: Dish) -> str:
    """Tag, but fail closed if the name contradicts it (a 'veg' dish named 'Chicken ...')."""
    words = _words(dish.name)
    if dish.veg_type == "veg":
        if any(m in words for m in _MEAT_WORDS):
            return "nonveg"
        if "egg" in words:
            return "egg"
    return dish.veg_type


def dish_allergens(dish: Dish, profile_allergens: frozenset[str]) -> set[str]:
    """Which of the user's allergens this dish (possibly) contains."""
    hit = set(dish.allergens) & profile_allergens
    words = _words(dish.name)
    for word, allergen in _NAME_HINTS.items():
        if word in words and allergen in profile_allergens:
            hit.add(allergen)
    # unknown allergens: plain substring match on the name (e.g. 'sesame' in 'Sesame Chicken')
    for a in profile_allergens - KNOWN_ALLERGENS - NAME_ONLY_ALLERGENS:
        if a.replace("_", " ") in dish.name.lower():
            hit.add(a)
    return hit


def check_dish(profile: Profile, dish: Dish) -> Violation | None:
    """None if the dish is allowed for this profile, else the first violation."""
    hit = dish_allergens(dish, profile.allergens)
    if hit:
        names = ", ".join(sorted(hit))
        return Violation(
            "ALLERGEN",
            f"'{dish.name}' ({dish.id}) contains or may contain {names}, which the user is "
            f"allergic to. Do not add it; suggest a different dish that is free of {names}.",
        )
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
