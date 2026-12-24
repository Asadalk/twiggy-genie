"""Genie may only name dishes and restaurants that a tool returned (FAILURES.md F14). Checked by code, per sentence.

How: runs of food words ("chicken fried rice") and capitalised names ("Spice House 7") are pulled out of the
sentence and each must be backed by evidence: a name from a tool result or the cart, or words already in the
conversation (the user asked for it, or an earlier checked reply said it).
Limit: this is a word list, not understanding. A made-up name without any food or venue word can slip through;
it still cannot be ordered, because add_to_cart needs a real dish id.
"""
import re
from dataclasses import dataclass, field

from twiggy.db import connect
from twiggy.hinglish import to_english_foods

# common foods that are NOT on our menus, so naming one is a likely invention
_OTHER_FOODS = frozenset(["pizza", "burger", "pasta", "sushi", "sandwich", "momo", "dumpling", "ramen", "taco", "burrito", "wrap", "fries", "nugget", "steak", "kebab", "kabab", "shawarma", "falafel", "hummus", "soup", "samosa", "pakora", "pakoda", "kachori", "jalebi", "kheer", "kulfi", "halwa", "barfi", "ladoo", "laddu", "rasgulla", "rabri", "falooda", "cake", "cheesecake", "pastry", "cookie", "donut", "doughnut", "waffle", "pancake", "pudding", "mousse", "tiramisu", "gelato", "sundae", "icecream", "lasagna", "spaghetti", "risotto", "naan", "roti", "kulcha", "chapati", "uttapam", "pongal", "poha", "pulao", "korma", "vindaloo", "tandoori", "haleem", "nihari", "keema", "rajma", "palak", "kofta", "raita", "lassi", "smoothie", "juice", "milkshake", "shake", "coffee", "tea", "vegetable", "tofu", "mushroom", "gobi", "cauliflower", "lamb", "beef", "pork", "duck", "turkey", "salmon", "tuna", "shrimp", "lobster", "squid", "omelette", "bread", "bun", "toast", "wing", "drumstick", "chowmein", "lollipop", "stew"])
_NOT_FOOD = frozenset(["special", "large", "combo", "regular", "coastal"])         # words in dish names that say nothing alone
_OTHER_VENUES = frozenset(["restaurant", "cafe", "kitchen", "dhaba", "bistro", "bakery", "palace", "corner", "house", "diner", "grill", "eatery", "bhavan", "bhawan"])
_FOOD_TALK = frozenset(["dessert", "food", "lunch", "dinner", "breakfast", "snack", "meal", "cuisine", "chinese", "seafood", "dish",
                        "khana", "nashta", "meetha", "mithai", "teekha"])
_SAFE_AFTER_FROM = frozenset(["rs", "inr", "twiggy", "genie", "our", "the", "your", "my", "this", "that"])


def _norm_word(w: str) -> str:
    if w in ("vegetable", "vegetables", "veggie", "veggies", "vegetarian"):
        return "veg"
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def words(text: str) -> list[str]:
    text = re.sub(r"[\u2010-\u2015\-_]", " ", text.lower()).replace("\u2019", "'")
    text = re.sub(r"\bnon veg\w*", "nonveg", text)
    return [_norm_word(w) for w in re.findall(r"[a-z]+|\d+", text)]


@dataclass(frozen=True)
class Vocabulary:
    menu_words: frozenset[str]           # every food word used in dish names
    one_word_dishes: frozenset[str]      # e.g. Rasmalai: one word that is a complete dish name
    dish_names: frozenset[frozenset[str]]       # the words of every dish name, all cities
    venue_words: frozenset[str]
    cities: frozenset[str]

    @property
    def food(self) -> frozenset[str]:
        return self.menu_words | _OTHER_FOODS


_VOCAB: Vocabulary | None = None


def vocabulary() -> Vocabulary:
    """Built once per process from the menus in the database."""
    global _VOCAB
    if _VOCAB is None:
        with connect() as c:
            dishes = {re.sub(r"\s*\(.*\)$", "", r["name"]) for r in c.execute("SELECT DISTINCT name FROM dishes")}
            rests = c.execute("SELECT DISTINCT name, city FROM restaurants").fetchall()
        split = [words(d) for d in dishes]
        _VOCAB = Vocabulary(frozenset(w for d in split for w in d) - _NOT_FOOD,
                            frozenset(d[0] for d in split if len(d) == 1), frozenset(map(frozenset, split)),
                            frozenset(w for r in rests for w in words(r["name"]) if not w.isdigit()) | _OTHER_VENUES,
                            frozenset(r["city"].lower() for r in rests))
    return _VOCAB


@dataclass
class Evidence:
    """What Genie is allowed to name in this turn."""
    names: list[frozenset[str]] = field(default_factory=list)       # words of each returned dish/restaurant name
    texts: list[str] = field(default_factory=list)                  # normalised text that may be echoed

    def add_text(self, text: str) -> None:
        self.texts.append(f" {' '.join(words(text))} ")

    def add_payload(self, obj) -> None:
        """Collect names and the server's own notes/messages from any tool result."""
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in ("name", "restaurant_name") and isinstance(v, str):
                    self.names.append(frozenset(words(v)))
                elif k == "message" and isinstance(v, str):
                    self.add_text(v)
                elif k in ("notes", "warnings") and isinstance(v, list):
                    for t in v:
                        self.add_text(str(t))
                else:
                    self.add_payload(v)
        elif isinstance(obj, list):
            for v in obj:
                self.add_payload(v)

    def backs(self, ws: list[str]) -> bool:
        """'fried rice' is backed by a returned 'Egg Fried Rice'; 'chicken fried rice' is not."""
        return any(set(ws) <= n for n in self.names) or any(f" {' '.join(ws)} " in t for t in self.texts)


def mentions_food(text: str) -> bool:
    return bool(set(words(to_english_foods(text))) & (vocabulary().food | _FOOD_TALK))


def invented_names(sentence: str, ev: Evidence) -> list[str]:
    """Dish or restaurant names in this sentence that nothing backs (empty list = the sentence is fine)."""
    v, bad = vocabulary(), []
    # 1) runs of food words; punctuation and ordinary words end a run
    for part in re.split(r"[^\w\s'\u2019\u2010-\u2015\-]+", sentence):
        run: list[str] = []
        for w in [*words(part), ""]:
            if w in v.food:
                run.append(w)
                continue
            alone_ok = len(run) == 1 and run[0] in v.menu_words and run[0] not in v.one_word_dishes
            if run and not alone_ok and not ev.backs(run):
                bad.append(" ".join(run))
            run = []
    # 2) capitalised names with a food or venue word: 'Biryani House', 'Spice House 7'
    for m in re.finditer(r"[A-Z][\w'\u2019]*(?:\s+[A-Z][\w'\u2019]*)+(?:\s+\d+)?", sentence):
        ws = words(m.group())
        rest = ws[1:]                                       # the first word may just start the sentence: 'Try Spice House'
        for cand in (ws, rest):
            if set(cand) & v.venue_words and len(cand) > 1 and not ev.backs(cand):
                continue
            break
        else:
            bad.append(m.group())
    # 3) 'from X' / 'at X'
    for m in re.finditer(r"\b(?:from|at)\s+([A-Z][\w'\u2019]*(?:\s+(?:[A-Z][\w'\u2019]*|\d+))*)", sentence):
        ws = words(m.group(1))
        if ws and ws[0] not in _SAFE_AFTER_FROM and not set(ws) & {_norm_word(c) for c in v.cities} and not ev.backs(ws):
            bad.append(m.group(1))
    return list(dict.fromkeys(bad))


class SentenceGate:
    """Holds streamed text until a sentence is complete and checked, so an invented name is never shown."""

    def __init__(self, ev: Evidence, money=None, leave_out=None):
        self.ev, self.money, self.leave_out, self.buf, self.kept, self.bad = ev, money, leave_out, "", "", []

    def _check(self, sentence: str) -> str:
        names = invented_names(sentence, self.ev)
        if names or self.bad:                                # nothing after a bad sentence is shown, so it is not kept either
            self.bad += names
            return ""
        if self.leave_out and self.leave_out(sentence):     # refusals.py: code says this itself, or it is not true
            return ""
        if self.money:                                      # sums.py: totals and "fits your limit" come from code
            sentence = self.money.checked(sentence)
        self.kept += sentence
        return sentence

    def feed(self, delta: str) -> str:
        """Returns the text that may be shown now. After the first bad sentence nothing more is released."""
        self.buf += delta
        out = ""
        while m := re.search(r"(?:(?<!\b[Rr]s)(?<!^\d)\.|[!?])\s+|\n+", self.buf):
            sentence, self.buf = self.buf[:m.end()], self.buf[m.end():]
            out += self._check(sentence)
        return out

    def finish(self) -> str:
        rest, self.buf = self.buf, ""
        return self._check(rest) if rest else ""
