"""When the user names a dish they cannot have, code says why, and nothing else goes into the cart until they agree (G8).

`Request.read` finds the dishes a message names ("prawn curry"), looks each one up in the user's city and works out why it
cannot be ordered: allergy, diet, closed, above the spending limit, or not sold there. `Request.may_add` then decides for
every add_to_cart that Genie tries. External MCP clients are not affected: no tool and no parameter changed.
Like grounding.py this is a word list, not understanding: a dish in unusual words can be missed. The food rules
themselves (rules.py) do not depend on any of this.
"""
import difflib
import re
from dataclasses import dataclass, field

from twiggy import hinglish
from twiggy.allergens import KNOWN_ALLERGENS, normalize_allergens, unrecognised
from twiggy.auth import profile_of
from twiggy.db import connect
from twiggy.grounding import _FOOD_TALK, vocabulary, words
from twiggy.pricing import DELIVERY_FEE_PAISE
from twiggy.rules import check_dish, dish_allergens
from twiggy.service import _delivery_problem, _dish
from twiggy.sums import Money

_ASKING_RX = re.compile(r"\b(?:don'?t|do not) (?:you|they|we)\b|\b(?:can'?t|cannot|couldn'?t) (?:i|we|you)\b|\bnot (?:too|very|so|that)\b")
_ALLERGY_RX = re.compile(r"allerg|intoleran|sensitiv")
# what follows one of these is a dish the user does NOT ask for
_NOT_WANTED_RX = re.compile(r"\b(?:no|not|without|avoid|skip|except|don'?t|do not|can'?t|cannot|never|hate|dislike|instead of|rather than|minus|hold the"
                            r"|remove|delete|cancel)\b.*")
_FREE_OF_RX = re.compile(r"\b\w+[ -]free\b")
_CLAUSE_RX = re.compile(r"[^\w\s'-]+|\b(?:and|or|but|so|with|plus|then)\b")
_DISH_ID_RX = re.compile(r"\bD\d{4}\b", re.IGNORECASE)

# "prawn curry, or something else if I can't have it": agreed before being asked
_ANYTHING_ELSE_RX = re.compile(r"\b(?:or|otherwise|else|if not)\b.{0,40}\b(?:something|anything|similar|other|another|alternatives?|else|whatever|any)\b"
                               r"|\b(?:ya|warna) (?:phir )?(?:kuch|koi) (?:aur|bhi)\b|\bnahi to (?:kuch|koi)\b|\bwhatever you\b|\byou (?:choose|pick|decide)\b|\bsurprise me\b")
# in the answer to our offer: a new, open request
_OPEN_RX = re.compile(r"\b(?:something|anything|whatever|surprise me|you (?:choose|pick|decide)|another|other|else|instead|spicy|sweet|kuch|koi (?:aur|bhi)|dusra|doosra)\b")
_AGREE_RX = re.compile(r"\b(?:yes|y|yeah|yep|yup|sure|ok|okay|please|add|order|get|give|take|have|want|try|go|first|second|third|last|one|both|either|that|this|it"
                       r"|fine|good|great|perfect|sounds|works|haan|theek|thik|chalega|chalegi|kar do|de do|dedo|bhejo|mangwa do|wahi|wala|wali)\b")
_QUESTION_RX = re.compile(r"^\W*(?:why|what|how|is|are|does|do|did|which|who|when|where|really|kyun?|kyo|kaun\w*|kitn\w*|kaisa|kaisi)\b|\bkya\b")
_NO_RX = re.compile(r"^\W*(?:no|nope|nah|not|never ?mind|nothing|none|neither|stop|cancel|nahi|wait|hmm+|ruko|acha|accha)\b|\b(?:nahi|nahin|nhi|nai|mat)\b|\b(?:don'?t|do not) (?:want|add|order|like)\b")

_SIZE_RX = re.compile(r"\s*\((?:Regular|Large|Combo|Special)\)$")
_CANT_RX = re.compile(r"\b(?:can.?t|cannot|unable|sorry|unfortunately|couldn.?t|isn.?t|not (?:available|possible|safe|vegetarian|suitable)|contains?|allerg\w*|no|nahi|nahin|maaf)\b", re.IGNORECASE)
_ADDED_RX = re.compile(r"\badded\b|\bin your cart\b|\bcart (?:now|is)\b|\border is ready\b|\bpreview\b|\badd kar (?:diya|di|diye)\b|\bdaal (?:diya|di)\b|\bcart mein\b", re.IGNORECASE)


_WILL_ADD_RX = re.compile(r"^(?!.*\b(?:if|once|when|which|know|want)\b).*\b(?:let me|i.?ll|i will|i.?m going to) (?:just |go ahead and )?add\b", re.IGNORECASE)


_WHY_RX = re.compile(r"(?:but |ok |okay )?why(?: not| is that| so)?(?: can'?t (?:i|you|we)(?: (?:have|order|get|add) (?:it|that|this))?)?")


def is_why(text: str) -> bool:
    if re.fullmatch(r"\W*(?:(?:lekin|par|but) )?(?:kyun?|kyo|kyon)(?: (?:nahi|nahin|nhi))?(?: (?:mil sakta|de sakte|order kar sakta))?\W*", _normal(text)):
        return True
    return bool(_WHY_RX.fullmatch(" ".join(re.findall(r"[a-z']+", _normal(text)))))


def base_name(dish_name: str) -> str:
    return _SIZE_RX.sub("", dish_name)


def _normal(text: str) -> str:
    return text.lower().replace("\u2019", "'")


def named_dishes(text: str) -> list[tuple[str, ...]]:
    """The food phrases a message asks for: 'prawn curry and a masala dosa, no egg' -> prawn curry, masala dosa."""
    v, out = vocabulary(), []
    text = _normal(text)
    text = hinglish.without_unwanted(text)
    has_rule = bool(_ALLERGY_RX.search(text) or _NOT_WANTED_RX.search(_ASKING_RX.sub(" ", text)))
    text = _FREE_OF_RX.sub(" , ", _ASKING_RX.sub(" ", text))
    for clause in _CLAUSE_RX.split(text):
        if _ALLERGY_RX.search(clause):
            # 'biryani please i'm allergic to nuts': only what comes before the 'i'm' is a request
            before = re.match(r"(.*?)\b(?:i|i'm|im|i've|my|he|she|we|they|mujhe|main|mere|meri|mera|hum)\b.*(?:allerg|intoleran|sensitiv)", clause)
            clause = before[1] if before else ""
        ws = words(_NOT_WANTED_RX.sub("", clause))
        # a restaurant is not a dish: 'Dosa Junction 51'
        venue = {i + k for i, w in enumerate(ws) for k in (-1, 0, 1) if w in v.venue_words and i + 1 < len(ws) and ws[i + 1].isdigit()}
        run: list[str] = []
        for i, w in enumerate([*ws, ""]):
            if w in v.food and i not in venue:
                run.append(w)
            elif run:
                out.append(tuple(run))
                run = []
    if has_rule:                                  # 'allergic to soy and egg': egg is not an order
        out = [p for p in out if len(p) > 1 or p[0] in v.one_word_dishes or not normalize_allergens([p[0]]) & (KNOWN_ALLERGENS | {"fish"})]
    return [p for p in dict.fromkeys(out) if set(p) != {"veg"}]


@dataclass
class Request:
    """What this message asks for, and what of it cannot be had."""
    text: str = ""
    offered: str | None = None                                       # our last reply, if it refused a dish and got no answer yet
    possible: list[frozenset[str]] = field(default_factory=list)     # named and can be ordered
    possible_names: list[str] = field(default_factory=list)
    refused: dict[tuple[str, ...], str] = field(default_factory=dict)      # named -> the sentence that says why not
    cart: set[str] = field(default_factory=set)
    added: bool = False
    earlier: str = ""                                                # everything said in the chat, as words
    menu: list | None = None

    def __post_init__(self) -> None:
        self.text = hinglish.to_english_foods(self.text)              # "murgh tikka" is on our menus as "chicken tikka"

    # ------------------------------------------------------------ why a dish cannot be had
    def read(self, user: dict, limit_rupees: int | None, phrases: list[tuple[str, ...]] | None = None) -> None:
        """user = the profile with the rules from the chat already applied (restrictions.tighten)."""
        ids = {i.upper() for i in _DISH_ID_RX.findall(self.text)} if phrases is None else set()
        phrases = named_dishes(self.text) if phrases is None else phrases
        if not phrases and not ids:
            return
        if self.menu is None:
            with connect() as c:
                rests = {r["id"]: r for r in c.execute("SELECT * FROM restaurants WHERE city=%s", (user["city"],))}
                self.menu = [(d := _dish(row), rests[d.restaurant_id], frozenset(words(base_name(d.name))))
                             for row in c.execute("SELECT * FROM dishes WHERE restaurant_id = ANY(%s)", (list(rests),))]
        for p in (q for whole in phrases for q in self._split(whole)):
            hits = [(d, r) for d, r, ws in self.menu if set(p) <= ws]
            self._judge(user, limit_rupees, p, hits)
        for i in ids:
            if hits := [(d, r) for d, r, _ in self.menu if d.id == i]:
                self._judge(user, limit_rupees, tuple(words(base_name(hits[0][0].name))), hits)

    def _split(self, phrase: tuple[str, ...]) -> list[tuple[str, ...]]:
        """'masala dosa paneer biryani' without a comma is two dishes."""
        names = vocabulary().dish_names
        if any(set(phrase) <= n for n in names):
            return [phrase]
        for i in range(1, len(phrase)):
            if frozenset(phrase[:i]) in names and frozenset(phrase[i:]) in names:
                return [phrase[:i], phrase[i:]]
        return [phrase]

    def _judge(self, user: dict, limit: int | None, phrase: tuple[str, ...], hits: list) -> None:
        profile = profile_of(user)
        names = {base_name(d.name) for d, _ in hits}
        label = names.pop() if len(names) == 1 else " ".join(phrase)
        safe = [(d, r) for d, r in hits if check_dish(profile, d) is None]
        ready = [(d, r) for d, r in safe if r["is_open"] and not _delivery_problem(user, r)]
        cheapest = min((d.price_paise for d, _ in ready), default=0) + DELIVERY_FEE_PAISE
        if ready and not (limit and cheapest > limit * 100):
            self.possible.append(frozenset(phrase))
            self.possible_names.append(" ".join(phrase))
            return
        if ready:
            d, r = min(ready, key=lambda x: x[0].price_paise)
            why = f"the cheapest is {Money(limit).dish_line({'name': d.name, 'price_paise': d.price_paise}, r['name'])}"
        elif safe:
            why = "every restaurant that sells it is closed or too far away right now."
        elif hits:
            why = food_reason(user, hits)
        else:
            clash = sorted(normalize_allergens([" ".join(phrase)]) & profile.allergens & (KNOWN_ALLERGENS | {"fish"}))
            why = f"it contains {_list(clash)}, which you avoid." if clash else f"no restaurant in {user['city']} sells it."
        self.refused[phrase] = f"I can't order {label} for you: {why}"

    def searched(self, user: dict, limit: int | None, query: str | None) -> None:
        """The AI searched for a dish the user wrote in a way we did not read ('prwan curry')."""
        said = words(self.text)
        for p in named_dishes(query or ""):
            if len(p) < 2 or any(set(p) <= set(q) for q in [*self.refused, *self.possible]):      # known, or a wider search for it
                continue
            if all(difflib.get_close_matches(w, said, 1, 0.8) for w in p):
                self.read(user, limit, [p])

    def tool_refused(self, dish_name: str, why: str) -> None:
        """'add it' about a dish named earlier, and the server said no."""
        known = f" {' '.join(words(base_name(dish_name)))} " in self.earlier
        if known and not self.refused and not self.possible and not self._open():
            self.refused[tuple(words(base_name(dish_name)))] = f"I can't order {base_name(dish_name)} for you: {why}"

    # ------------------------------------------------------------ may this dish go into the cart?
    def note_added(self, dish_name: str) -> None:
        self.added |= not any(set(p) <= set(words(base_name(dish_name))) for p in self.refused)

    def _open(self) -> bool:
        """An open request ("something spicy instead"), not a question about the offer ("is that spicy?")."""
        return not _QUESTION_RX.search(_normal(self.text)) and bool(_OPEN_RX.search(_normal(self.text)) or set(words(self.text)) & (_FOOD_TALK - {"dish", "food", "khana"}))

    def agreed(self) -> bool:
        t = _normal(self.text)
        return bool(_AGREE_RX.search(t)) and not _NO_RX.search(t) and not _QUESTION_RX.search(t)

    @property
    def waiting(self) -> bool:
        """A dish was refused and the user has not said what they want instead."""
        return bool(self.refused) or (self.offered is not None and not self.added)

    @property
    def unanswered(self) -> bool:
        """The next message must not count as a yes unless it is one."""
        if self.added:
            return False
        return bool(self.refused) or (self.offered is not None and not (self.possible or self._open() or self.agreed()))

    def may_add(self, dish_id: str, dish_name: str) -> bool:
        if not self.refused and self.offered is None:
            return True
        ws = words(base_name(dish_name))
        if any(set(p) <= set(ws) for p in self.refused):
            return True                                              # the dish they named: the server says no, or preview does (limit)
        if dish_id in self.cart or any(p <= set(ws) for p in self.possible) or dish_id.upper() in self.text.upper():
            return True
        if self.offered is not None and self.agreed() and f" {' '.join(ws)} " in f" {' '.join(words(self.offered))} ":
            return True                                              # they said yes to a dish we named
        if self.refused:
            return bool(_ANYTHING_ELSE_RX.search(_normal(self.text)))
        return self._open()

    # ------------------------------------------------------------ what Genie says
    def also_wanted(self) -> str:
        """The other dishes of the same message, which can be ordered."""
        return ", ".join(self.possible_names)

    def reason(self) -> str:
        return " ".join(self.refused.values())

    def reason_again(self) -> str:
        """The reason from our last reply, for a plain "why?"."""
        first = (self.offered or "").split(". ")[0].rstrip(".")
        return f"{first}. Which dish would you like instead?" if first.startswith("I can't order") else ""

    def names_one_of(self, text: str, found: dict) -> bool:
        said = f" {' '.join(words(text))} "
        return any(f" {' '.join(words(base_name(d['name'])))} " in said for d, _ in found.values())

    def repeats(self, sentence: str, found: dict) -> bool:
        """Leave out the AI's own version of the refusal, and 'added to your cart' when nothing was added."""
        if not self.waiting or "?" in sentence:
            return False
        if not self.added and (_ADDED_RX.search(sentence) or _WILL_ADD_RX.search(sentence)):
            return True
        return bool(self.refused) and not self.names_one_of(sentence, found) and bool(_CANT_RX.search(sentence))


def food_reason(user: dict, hits: list) -> str:
    """user = the profile with the chat's rules applied. If only the chat forbids it, say how to clear that: no sentence can."""
    before = user.get("without_chat")
    only_chat = before is not None and any(check_dish(profile_of(before), d) is None for d, _ in hits)
    return _reason(profile_of(user), hits) + (' You told me so in this chat; "New chat" clears it.' if only_chat else "")


def _reason(profile, hits: list) -> str:
    allergens = sorted({a for d, _ in hits for a in dish_allergens(d, profile.allergens)})
    if allergens:
        return f"it contains or may contain {_list(allergens)}, which you avoid."
    violation = check_dish(profile, hits[0][0])
    if violation.code == "DIET":
        return {"veg": "it is not vegetarian.", "jain": "it is not Jain-friendly.",
                "eggetarian": "it is not vegetarian, and you eat only veg and egg."}[profile.diet]
    word = unrecognised(profile.allergens)[0].replace("_", " ")
    return f"I don't recognise the allergy “{word}”, and this dish has an allergen label. What exactly must you avoid?"


def _list(names) -> str:
    names = [n.replace("_", " ") for n in names]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
