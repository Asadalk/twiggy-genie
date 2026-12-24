"""G2: "my usual". Read from the user's own past orders; nothing extra is stored and the AI guesses nothing.

The usual is the dish they ordered most often (cancelled orders do not count, the newest wins a tie). It is only used when
the user says "usual", and as one suggestion when a chat opens. It never changes any other request. A past order proves nothing
about today: the dish is checked again here, and then goes through add_to_cart, preview_order and the yes like any other.
"""
import re
from dataclasses import dataclass

from twiggy.auth import profile_of
from twiggy.grounding import words
from twiggy.refusals import base_name, food_reason, named_dishes
from twiggy.rules import check_dish
from twiggy.service import _delivery_problem, _dish

_USUAL_RX = re.compile(r"\b(?:my|the|our|mera|meri|mere|hamara|humara) (?:\w+ )?(?:usual|regular)\b(?! (?:price|size|time|one|menu|delivery))|^\W*usual\b|\bjo (?:main |hum )?(?:hamesha|roz|usually) (?:khat[aie]|let[aie]|manga?t[aie]|order kart[aie])\b|\bwhat i (?:usually|always) (?:have|get|order|eat)\b", re.IGNORECASE)
_NOT_RX = re.compile(r"\b(?:not|no|don'?t|instead of|except|other than|different from|tired of|bored of)\b.*\b(?:usual|usually|always)\b|\b(?:usual|regular|hamesha)\b.*\b(?:nahi|nahin|nhi|mat|alawa|chhod\w*)\b", re.IGNORECASE)
_WHAT_RX = re.compile(r"^\W*(?:what|which|do you (?:know|remember))\b|\bkya (?:hai|tha)\b", re.IGNORECASE)
# with only these words around it, "my usual" is the whole request and code can answer it without the AI
_PLAIN = frozenset([
    "my", "the", "our", "usual", "regular", "what", "i", "usually", "always", "have", "get", "order", "eat", "please", "want", "ill",
    "id", "like", "would", "will", "can", "could", "you", "give", "me", "just", "a", "hi", "hey", "hello", "genie", "thanks",
    "thank", "again", "now", "today", "for", "one", "lets", "let", "us", "do", "go", "with", "ok", "okay", "yes", "send",
    "bring", "know", "remember", "is", "s", "whats", "dish", "which",
    "mera", "meri", "mere", "wahi", "wala", "wali", "do", "de", "dedo", "kar", "bhai", "yaar", "chahiye", "mangwa", "bhejo", "phir", "phirse", "se", "mujhe", "jo", "main",
    "hamesha", "roz", "khata", "khati", "hoon", "hun", "mangata", "mangwata", "leta", "leti"])


@dataclass(frozen=True)
class Usual:
    dish_id: str
    dish: str
    restaurant_id: str
    restaurant: str
    price_paise: int
    times: int
    problem: str | None          # why it cannot be ordered right now, in words for the user
    same_elsewhere: bool = False  # only this restaurant is the problem

    @property
    def label(self) -> str:
        return f"{self.dish} from {self.restaurant}"


def asks_usual(text: str) -> bool:
    text = text.replace("\u2019", "'")
    return bool(_USUAL_RX.search(text)) and not _NOT_RX.search(text)


def only_asks_what(text: str) -> bool:
    """"What's my usual?" is a question, not an order."""
    return bool(_WHAT_RX.search(text))


def is_plain(text: str) -> bool:
    return not re.search(r"\d", text) and set(re.findall(r"[a-z]+", re.sub(r"['\u2019]", "", text.lower()))) <= _PLAIN


def find_usual(conn, user: dict, text: str = "") -> Usual | None:
    """user = the profile, with the chat's food rules already applied. `text` can narrow it: "my usual biryani", "... from Tadka Cafe"."""
    rows = conn.execute(
        """SELECT i.dish_id, count(*) AS times, max(o.placed_at) AS last FROM orders o JOIN order_items i ON i.order_id = o.id
           WHERE o.user_id = %s AND o.cancelled_at IS NULL GROUP BY i.dish_id ORDER BY times DESC, last DESC, i.dish_id""",
        (user["id"],)).fetchall()
    if not rows:
        return None
    ids = [r["dish_id"] for r in rows]
    dishes = {d["id"]: d for d in conn.execute("SELECT * FROM dishes WHERE id = ANY(%s)", (ids,))}
    rests = {r["id"]: r for r in conn.execute("SELECT * FROM restaurants WHERE id = ANY(%s)", ([d["restaurant_id"] for d in dishes.values()],))}
    wanted, said = named_dishes(text), f" {' '.join(re.findall(r'[a-z0-9]+', text.lower()))} "
    from_a = {r["id"] for r in rests.values() if f" {_venue(r['name'])} " in said}
    for row in rows:
        d, r = _dish(dishes[row["dish_id"]]), rests[dishes[row["dish_id"]]["restaurant_id"]]
        if (from_a and r["id"] not in from_a) or (not from_a and wanted and not any(set(p) <= set(words(base_name(d.name))) for p in wanted)):
            continue
        problem, elsewhere = None, False
        if check_dish(profile_of(user), d):
            problem = food_reason(user, [(d, r)])
        elif _delivery_problem(user, r):
            problem = f"{r['name']} is too far from your address."
        elif not r["is_open"]:
            problem, elsewhere = f"{r['name']} is closed right now.", True
        return Usual(d.id, d.name, r["id"], r["name"], d.price_paise, row["times"], problem, elsewhere)
    return None


def _venue(name: str) -> str:
    """'Tadka Cafe 73' is called 'Tadka Cafe' by people."""
    return " ".join(w for w in re.findall(r"[a-z0-9]+", name.lower()) if not w.isdigit())
