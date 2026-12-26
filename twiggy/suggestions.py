"""A few dishes that suit the time of day in India, shown as buttons when a chat opens. Code only: no AI call, nothing stored,
and nothing the user wrote is read.

The time of day only picks from the lists below. Whether a dish may be shown is decided by the same functions that ordering uses:
diet and allergies (check_dish), address and delivery area, open or closed, and `_extra_reasons`. So a suggestion never breaks the
profile, one portion with the delivery fee fits the budget, and somebody with an allergy our menus cannot verify gets none.
Showing it changes nothing: a click sends the dish as a normal message, and add_to_cart, preview_order and the yes check again.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from twiggy.address import address_problem
from twiggy.auth import profile_of
from twiggy.pricing import compute_totals
from twiggy.rules import check_dish
from twiggy.service import _delivery_problem, _dish, _extra_reasons
from twiggy.usual import find_usual

IST = timezone(timedelta(hours=5, minutes=30))          # India has one time zone and no summer time
HOW_MANY = 3
# (from this hour on, title, dishes). Before the first hour it is still the last slot. In every city each list has something Jain without allergens.
SLOTS = (
    (5, "Good for breakfast", ("Idli Sambar", "Masala Dosa", "Mysore Masala Dosa", "Medu Vada", "Rava Upma", "Aloo Paratha",
                               "Chole Bhature", "Sprouts Chaat")),
    (11, "Good for lunch", ("Veg Thali", "Dal Makhani", "Chole Bhature", "Lemon Rice", "Jeera Rice", "Millet Khichdi", "Veg Dum Biryani",
                            "Hyderabadi Chicken Biryani", "Butter Chicken", "Fish Fry", "Quinoa Salad")),
    (16, "Good for an evening snack", ("Vada Pav", "Pav Bhaji", "Bhel Puri", "Pani Puri", "Dabeli", "Sprouts Chaat", "Medu Vada",
                                       "Chicken Kathi Roll", "Veg Manchurian")),
    (19, "Good for dinner", ("Paneer Butter Masala", "Kadai Paneer", "Dal Makhani", "Jeera Rice", "Butter Chicken", "Rogan Josh",
                             "Mutton Biryani", "Paneer Biryani", "Egg Biryani", "Prawn Curry", "Veg Hakka Noodles", "Millet Khichdi")),
    (23, "Good for late at night", ("Millet Khichdi", "Jeera Rice", "Egg Biryani", "Egg Fried Rice", "Schezwan Fried Rice", "Veg Hakka Noodles",
                                    "Chicken Kathi Roll", "Gulab Jamun", "Chocolate Brownie", "Fruit Custard")),
)


@dataclass(frozen=True)
class Suggestion:
    dish_id: str
    dish: str
    restaurant_id: str
    restaurant: str
    price_paise: int


def slot_at(now: datetime) -> tuple[str, tuple[str, ...]]:
    hour = now.astimezone(IST).hour
    _, title, dishes = next((s for s in reversed(SLOTS) if hour >= s[0]), SLOTS[-1])
    return title, dishes


def _base(name: str) -> str:
    """'Fish Fry (Coastal) (Large)' -> 'Fish Fry'"""
    return name.split(" (")[0]


def suggest(conn, user: dict, now: datetime | None = None) -> tuple[str, list[Suggestion]]:
    """(title, up to three different dishes, best rated first). `now` is only passed by tests."""
    title, names = slot_at(now or datetime.now(IST))
    if address_problem(user["address_text"], user["city"]):          # ordering refuses this address, so nothing can be offered
        return title, []
    # A restaurant whose description carried instructions is left out: a click puts its name into the user's own message.
    rests = {r["id"]: r for r in conn.execute("SELECT * FROM restaurants WHERE city=%s AND NOT injection_suspected", (user["city"],))
             if r["is_open"] and not _delivery_problem(user, r)}
    rows = conn.execute("SELECT * FROM dishes WHERE restaurant_id = ANY(%s) AND split_part(name, ' (', 1) = ANY(%s)",
                        (list(rests), list(names))).fetchall()
    profile, usual = profile_of(user), find_usual(conn, user)
    seen = {_base(usual.dish)} if usual and not usual.problem else set()      # "my usual" has its own button
    out = []
    for d in sorted(map(_dish, rows), key=lambda d: (-d.rating, d.price_paise, d.id)):
        if len(out) == HOW_MANY:
            break
        if _base(d.name) in seen or check_dish(profile, d) or _extra_reasons(user, compute_totals([(d.price_paise, 1)]).total_paise):
            continue
        seen.add(_base(d.name))
        out.append(Suggestion(d.id, d.name, d.restaurant_id, rests[d.restaurant_id]["name"], d.price_paise))
    return title, out
