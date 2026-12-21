"""Plain typed data shapes used by the pure business rules."""
from dataclasses import dataclass, field

DIETS = ("veg", "jain", "eggetarian", "nonveg")


@dataclass(frozen=True)
class Dish:
    id: str
    restaurant_id: str
    name: str
    veg_type: str            # veg | egg | nonveg
    jain_friendly: bool
    spice_level: int
    allergens: tuple[str, ...]
    price_paise: int
    prep_minutes: int
    rating: float = 0.0


@dataclass(frozen=True)
class Profile:
    diet: str
    allergens: frozenset[str] = field(default_factory=frozenset)  # already normalised


@dataclass(frozen=True)
class Violation:
    code: str        # stable machine code, e.g. ALLERGEN, DIET
    message: str     # actionable text a client LLM can act on
