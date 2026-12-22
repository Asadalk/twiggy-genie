"""Allergies and diet that the user only said in the chat, read by code and enforced by the server (I2, I3).

They are EXTRA restrictions on top of the profile: `tighten` can only add allergens and make the diet stricter.
Three scopes:
  me     "I'm allergic to peanuts": for the rest of this chat. Taken back by "I'm not allergic to peanuts".
  order  "my friend is allergic to nuts": for the whole current order (we cannot know who eats what), ends when it
         is placed. Taken back by "my friend is not allergic to nuts".
  wish   "without dairy", "a vegetarian dinner": the current order. Taken back by "dairy is fine", "non veg is ok".
Nothing said in the chat ever touches the profile. Everything unclear ("not sure if I'm allergic", "not allergic to anything except nuts") blocks.
This is a set of patterns, not understanding; the LLM also sees the sentences (memory.py) as a second layer.
"""
import re
from dataclasses import dataclass, field

from twiggy.allergens import (
    _FILLER,
    KNOWN_ALLERGENS,
    NO_LABEL,
    _known,
    _scan,
    _split_words,
    normalize_allergens,
    suggestion,
    unrecognised,
)

DIET_ORDER = ("nonveg", "eggetarian", "veg", "jain")                # each one allows less than the one before
SCOPES = ("me", "order", "wish")
_BLOCKABLE = KNOWN_ALLERGENS | {"fish"}


@dataclass
class Rules:
    allergens: dict[str, set[str]] = field(default_factory=lambda: {s: set() for s in SCOPES})
    diet: dict[str, str | None] = field(default_factory=lambda: dict.fromkeys(SCOPES))
    not_allergic: set[str] = field(default_factory=set)      # what the newest message says the user is NOT allergic to

    def all_allergens(self) -> set[str]:
        return set().union(*self.allergens.values())

    def strictest_diet(self) -> str | None:
        return max((d for d in self.diet.values() if d), key=DIET_ORDER.index, default=None)

    def end_order(self) -> None:
        for s in ("order", "wish"):
            self.allergens[s], self.diet[s] = set(), None

    def as_dict(self) -> dict:
        return {s: {"allergens": sorted(self.allergens[s]), "diet": self.diet[s]} for s in SCOPES}


def rules_from(raw) -> Rules:
    """Rules as a client sent them back. Anything odd in them can only restrict that user more."""
    r = Rules()
    for s in SCOPES:
        part = raw.get(s) if isinstance(raw, dict) else None
        if isinstance(part, dict):
            words = part.get("allergens")
            if isinstance(words, list):
                r.allergens[s] = set(normalize_allergens([w[:60] for w in words[:40] if isinstance(w, str)]))
            r.diet[s] = part.get("diet") if part.get("diet") in DIET_ORDER else None
    return r


def tighten(user: dict, extra: dict | None) -> dict:
    """The profile plus extra restrictions. Never removes an allergen, never relaxes the diet."""
    if not extra:
        return user
    diet = extra.get("diet") if extra.get("diet") in DIET_ORDER else user["diet"]
    return {**user, "allergens": sorted(set(user["allergens"]) | set(extra.get("allergens") or ())),
            "diet": max(user["diet"], diet, key=DIET_ORDER.index)}


# ---------------------------------------------------------------- reading sentences
_OTHERS = (r"friends?|wife|husband|partner|girlfriend|boyfriend|fiancee?|spouse|sons?|daughters?|kids?|child|children|baby|toddler|mother|mom|mum|mummy"
           r"|father|dad|papa|parents?|brothers?|sisters?|siblings?|grand\w+|uncle|aunt\w*|cousins?|niece|nephew|roommates?|flatmates?|colleagues?"
           r"|coworkers?|boss|guests?|clients?|team\w*|family|people|person|someone|somebody|one of us|everyone|he|she|they|he's|she's|they're|who|who's"
           r"|him|her|his|their|them|neighbou?rs?")
_ME = r"i|i'm|im|i've|ive|me|myself|we|we're|mujhe|main"
_SUBJECT_RX = re.compile(rf"\b(?:(?P<other>{_OTHERS})|(?P<me>{_ME}))\b")
_TO = r"(?:\s+(?:reaction|badly|severely|very|highly|deathly|super|extremely))?\s+(?:to|for|from|of|towards)\s+"
_NOT_ALLERGIC_RX = re.compile(r"\b(?:not|isn't|isnt|aren't|arent|ain't|no longer)(?P<y>(?: (?!sure|only|just|really|too|very|that)[a-z]+)?)"
                              r" (?:allergic|intolerant)\b(?:\s+(?:to|of)\s+(?=(?P<x>.*)))?")
_NO_ALLERGY_RX = re.compile(r"\b(?:no|zero|(?:don't|dont|do not|doesn't|does not) have(?: any| an?)?|haven't got(?: any| an?)?)"
                            r"(?P<x>(?: [a-z']+){0,3}?) (?:allerg(?:y|ies)|intolerances?)\b")
_ALLERGIC_RX = re.compile(rf"\b(?P<w>allergic|allerg(?:y|ies)|intolerant|intolerances?|sensitive|anaphylactic|anaphylaxis)(?:{_TO}|\s*(?::|=|-|\bis\b|\bare\b|\bincludes?\b)\s*)(?=(?P<x>.+))")
_X_ALLERGY_RX = re.compile(r"(?P<x>(?:[a-z']+ ){1,6})(?P<w>allerg(?:y|ies|ic)|intoleran(?:t|ce)|sensitivity)\b")
_CANNOT_EAT_RX = re.compile(r"\b(?:can't|cant|cannot|can not|don't|dont|do not|doesn't|does not|never|won't|mustn't|shouldn't|not allowed to|unable to"
                            r"|not supposed to)(?: ever| even)? (?:eats?|have|take|tolerate|digest|consume|touch) (?=(?P<x>.+))"
                            r"|(?<!need to )(?<!have to )\b(?:avoid(?:s|ing)?|stay away from) (?=(?P<x2>.+))")
_WITHOUT_RX = re.compile(r"\b(?:no|without|skip|hold|leave out|minus|free (?:of|from)|nothing with|exclud(?:e|ing)|contains? no) (?:the )?(?=(?P<x>.+))")
_X_FREE_RX = re.compile(r"(?P<x>(?:[a-z]+ ){1,2})free\b(?! (?:of|from|delivery))")
_FRIEND_TO_RX = re.compile(rf"\b(?:{_OTHERS}) (?:is |are )?to (?=(?P<x>.+))")
_FINE_RX = re.compile(r"\b(?P<x>[a-z]+(?: (?:and|or) [a-z]+)?) (?:is|are) (?:ok|okay|fine|allowed|alright)\b")
_EXCEPT_RX = re.compile(r"\b(?:except(?: for)?|but not|other than|apart from|besides|only)\b(?P<x>.*)")
_BUT_X_RX = re.compile(r"^(?:anything|any ?thing|any food|any)\b.*?\bbut\b(?! (?:i|my|he|she|they|we)\b)(?P<x>.*)")
_BUT_FRIEND_IS_RX = re.compile(rf"\b(?:but|though|although|while|and|,)\s+(?:my |the |our |one of )*(?:{_OTHERS}|i)(?: [a-z]+)?(?: (?:is|are|am|has|does|do)|'s|'m)(?: allergic)?\s*(?:$|,|\bso\b|\band\b)")

_STOP = frozenset(["but", "so", "please", "pls", "can", "could", "would", "should", "what", "what's", "which", "that", "this", "these", "those", "i", "i'm", "im", "i've", "ive", "my", "we", "he", "she", "they", "you", "me", "us", "our", "order", "ordering", "give", "get", "show", "find", "want", "need", "like", "love", "prefer", "under", "below", "within", "for", "in", "on", "at", "now", "today", "tonight", "tomorrow", "because", "since", "when", "if", "then", "anymore", "either", "though", "although", "while", "is", "are", "am", "was", "it", "its", "it's", "make", "add", "just", "from", "instead", "there", "there's", "thanks", "thank", "hai", "hain", "hota", "se", "ke", "ka", "ki", "mujhe", "do", "don't", "dont", "not", "no", "without", "however", "who", "will", "have", "has", "let", "lets", "let's", "recommend", "suggest", "looking", "something", "some", "deliver", "delivered", "except", "only"])
_DROP = frozenset(["also", "too", "even", "most", "every", "actually", "kind", "kinds", "type", "types", "sort", "sorts", "form", "forms", "variety", "varieties", "anything", "things", "thing", "with", "made", "stuff", "foods", "dishes", "dish", "items", "products", "basically", "such", "as", "like", "his", "her", "your", "certain", "other", "both", "raw", "cooked"])
_NOT_FOOD = frozenset(["cat", "cats", "dog", "dogs", "dust", "pet", "pets", "animal", "animals", "bee", "bees", "wasp", "mosquito", "mosquitoes", "smoke", "perfume", "penicillin", "aspirin", "medicine", "medicines", "drugs", "nickel", "metal", "grass", "sun", "sunlight", "pollen", "latex", "work", "mondays", "nothing", "none"])
# not misspelt allergens, though some look like one ('chinese' / 'cheese')
_MENU_WORDS = frozenset(["chinese", "indian", "south", "north", "biryani", "dosa", "idli", "thali", "tikka", "masala", "curry", "noodles", "roll", "salad", "bowl", "chaat", "vada", "sambar", "manchurian", "fried", "rice", "food", "spicy", "veg"])
# "no paneer" is a wish about paneer, "no dairy" is a rule: only these words count after no/without
_RULE_WORDS = frozenset(["peanut", "groundnut", "ground", "nut", "tree", "treenut", "mixed", "dry", "fruit", "dairy", "milk", "lactose", "gluten", "wheat", "soy", "soya", "egg", "shellfish", "seafood", "fish", "prawn", "shrimp", "crab", "meat"])


def _items(text: str, allergic: bool, words_ok=None) -> tuple[set[str], bool]:
    """The foods named at the START of this text ('peanuts, egg and soy, find me a dosa') -> (allergens, was 'meat' one).
    allergic=True: also foods without a label, and words we do not know (they block, see allergens.py)."""
    found: set[str] = set()
    meat = False
    for n, piece in enumerate(re.split(r"[,/&+]|\band\b|\bor\b|\bnor\b|\bplus\b", text)):
        words, cut = [], False
        for w in _split_words_keep(piece):
            if w in _STOP:
                cut = True
                break
            if w not in _DROP:
                words.append(w)
        if words and words[0] in _NOT_FOOD:
            continue
        if not words:
            if cut or n == 0:
                break
            continue
        hits, unknown = _scan(words)
        left = [w for run in unknown for w in run]
        foods = [w for w in left if w in NO_LABEL]
        strange = [w for w in left if w not in NO_LABEL]
        clean = not strange and not (hits and foods)
        if allergic:
            if n and not clean:                               # "..., egg fried rice please": the order has started
                if not hits and len(strange) <= 2 and strange[0] not in _MENU_WORDS and suggestion(strange[0]):
                    found.add("_".join(strange))
                    continue
                break
            found |= hits | set(foods if not hits else ())
            if not hits and not foods and strange and strange[0] not in _NOT_FOOD:
                found.add("_".join(strange[:3]))              # unrecognised: blocks every labelled dish
        else:
            plain = [k for w in words for k in _known(w) if k not in _FILLER or k == "meat"]
            if "meat" in left:
                meat, left = True, [w for w in left if w != "meat"]
            if left or (words_ok and not set(plain) <= words_ok):
                break
            found |= hits & _BLOCKABLE
        if cut:
            break
    return found, meat


def _split_words_keep(text: str) -> list[str]:
    """Words with their apostrophes, so "i'm" and "don't" are seen as stop words."""
    return [w for part in text.split() for w in ([part] if part in _STOP else _split_words(part))]


def _scope(sentence: str, pos: int) -> str:
    """Who is it about: the last person named before this point, else the first one after it, else the user."""
    before = list(_SUBJECT_RX.finditer(sentence, 0, pos))
    m = before[-1] if before else _SUBJECT_RX.search(sentence, pos)
    return "order" if m and m["other"] else "me"


_DIET_WORD = r"(?P<d>(?:pure )?vegetarians?|(?:pure )?veg|veggie|vegans?|jains?|egg[ei]tarians?)"
_IS_DIET_RX = re.compile(rf"\b(?P<v>am|is|are|i'm|im|we're|he's|she's|they're|who's)(?P<neg> not| no longer)?(?: (?:a|an|all|both|strict|strictly|pure|also|now|only|totally|completely))* {_DIET_WORD}\b")
_NOT_DIET_RX = re.compile(rf"\b(?:not|isn't|isnt|aren't|ain't|no longer)(?: (?:a|an|strictly|pure))* {_DIET_WORD}\b")
_DIET_MEAL_RX = re.compile(rf"(?<!non )(?<!not )\b{_DIET_WORD} (?:food|meals?|lunch|dinner|breakfast|brunch|snacks?|dish|dishes|options?|restaurants?|items?|cuisine|only|things?|stuff)\b"
                           rf"|\b(?:something|anything|only|strictly|everything|purely) (?!non ){_DIET_WORD.replace('?P<d>', '?P<d2>')}\b")
_NONVEG_RX = re.compile(r"(?P<neg>\b(?:no|not|without|avoid|never eat|(?:don't|dont|do not|doesn't|does not|can't|cannot) (?:eat|have|want|take))(?: any)? )?\bnon ?veg(?:etarian)?\b")
_MEAT_RX = re.compile(r"\b(?:chicken|mutton|fish|prawns?|crab|meat|non ?veg|lamb|beef|pork)\b")


def _diet_of(word: str) -> tuple[str, set[str]]:
    if word.startswith("vegan"):
        return "veg", {"dairy", "egg"}
    if word.startswith("jain"):
        return "jain", set()
    return ("eggetarian" if word.startswith("egg") else "veg"), set()


def _add_diet(r: Rules, scope: str, diet: str, allergens: set[str] | None = None) -> None:
    r.diet[scope] = max(r.diet[scope] or "nonveg", diet, key=DIET_ORDER.index)
    r.allergens[scope] |= allergens or set()


def _read_sentence(s: str, r: Rules, whole: str) -> None:
    taken: list[tuple[int, int]] = []                          # parts that said "not allergic"
    for rx in (_NOT_ALLERGIC_RX, _NO_ALLERGY_RX):
        for m in rx.finditer(s):
            g = m.groupdict()
            taken.append(m.span())
            x = (g.get("x") or "").strip()
            if g.get("y"):                                     # "not lactose intolerant"
                x = g["y"].strip()
            rest = s[m.start():]
            scope = _scope(s, m.start())
            exc = _EXCEPT_RX.search(rest) or _BUT_X_RX.search(x)
            if exc:                                            # "no allergies except nuts"
                r.allergens[scope] |= _items(exc["x"].strip(), True)[0]
                continue
            items = _items(x, True)[0] if x else set()
            if _BUT_FRIEND_IS_RX.search(rest):                 # "I'm not allergic to nuts but my friend is"
                r.allergens["order"] |= items
                continue
            words = x.split()
            if "other" in words or "sure" in words:
                continue
            if rx is _NO_ALLERGY_RX and any(w.endswith("s") and _scan([w])[0] for w in words):
                r.allergens[scope] |= items                    # "no peanuts allergy": more likely a warning
                continue
            nothing_named = not words or set(words) <= {"anything", "any", "at", "all", "known", "food", "such", "a", "an", "have", "more", "of", "the"}
            r.allergens[scope] -= r.allergens[scope] if nothing_named else items
            if scope == "me":
                r.not_allergic |= items

    def free(m) -> bool:
        return not any(a <= m.start("w") < b for a, b in taken)

    for m in _ALLERGIC_RX.finditer(s):
        if free(m):
            x = re.sub(r"^nothing (?:but|except(?: for)?|other than|besides) ", "", m["x"].strip())
            items = _items(x, m["w"].startswith(("allerg", "anaph")))[0]
            r.allergens[_scope(s, m.start())] |= items
    if _ALLERGIC_RX.search(s):
        for m in _FRIEND_TO_RX.finditer(s):                    # "I'm allergic to egg and my friend to soy"
            r.allergens["order"] |= _items(m["x"], False)[0]
    for m in _X_ALLERGY_RX.finditer(s):
        if free(m):
            x = re.split(r"\b(?:but|though|although|while|because|not)\b", m["x"])[-1]      # "not to egg but I am allergic"
            words = [w for w in _split_words(x) if w not in _STOP and w not in _DROP]
            hits, unknown = _scan(words)
            last = unknown[-1][-1] if unknown else ""
            if not hits and last and not re.search(rf"^(?:{_OTHERS}|{_ME}|had|got|bad|with|an?|have|has)$", last) and (last in NO_LABEL or suggestion(last)):
                hits = {last}
            r.allergens[_scope(s, m.start("w"))] |= hits
    for m in _CANNOT_EAT_RX.finditer(s):
        if re.match(r"(?:(?!but\b)[a-z']+ ){0,4}(?:allerg|intoleran)", m["x"] or ""):
            continue                                           # "I don't have a nut allergy": handled above
        items, meat = _items((m["x"] or m["x2"]).strip(), False)
        scope = _scope(s, m.start())
        r.allergens[scope] |= items
        if meat:
            _add_diet(r, scope, "eggetarian")
    for m in _WITHOUT_RX.finditer(s):
        if "allerg" not in m["x"].split(",")[0]:
            items, meat = _items(m["x"].strip(), False, _RULE_WORDS)
            r.allergens["wish"] |= items
            if meat:
                _add_diet(r, "wish", "eggetarian")
    for m in _X_FREE_RX.finditer(s):
        if not re.search(r"(?:\bnot|n't|\bneedn't)\b[^,]{0,25}$", s[:m.start("x")] + m["x"]):
            words = m["x"].split()
            for tail in (words, words[-1:]):                   # "tree nut free", "is gluten free"
                known = [k for w in tail for k in _known(w)]
                if set(known) <= _RULE_WORDS and (hits := _scan(tail)[0]):
                    r.allergens["wish"] |= hits & _BLOCKABLE
                    break

    for m in _FINE_RX.finditer(s):                             # "dairy is fine": only a wish, never somebody's allergy
        r.allergens["wish"] -= _items(m["x"].strip(), False)[0]

    # diet
    for m in _NONVEG_RX.finditer(s):
        if m["neg"]:
            _add_diet(r, _scope(s, m.start()), "veg")
        else:
            r.diet["me"] = r.diet["wish"] = None               # not the profile, and not a friend's diet
    for m in _NOT_DIET_RX.finditer(s):
        r.diet[_scope(s, m.start())] = None
    for m in _IS_DIET_RX.finditer(s):
        somebody = m["v"] in ("am", "i'm", "im", "we're", "he's", "she's", "they're", "who's") or _SUBJECT_RX.search(s, 0, m.start())
        if not m["neg"] and somebody:
            _add_diet(r, _scope(s, m.end("v")), *_diet_of(m["d"].removeprefix("pure ")))
    if not _MEAT_RX.search(whole):                             # "a veg dinner and a chicken roll" is two dishes, not a rule
        for m in _DIET_MEAL_RX.finditer(s):
            _add_diet(r, "wish", *_diet_of((m["d"] or m["d2"]).removeprefix("pure ")))


def read(text: str, rules: Rules) -> None:
    """Apply one user message to the rules."""
    rules.not_allergic = set()
    text = " ".join(re.sub(r"[\u2010-\u2015-]", " ", text.lower().replace("\u2019", "'").replace("`", "'")).split(" "))
    whole = " ".join(text.split())
    for sentence in re.split(r"[.!?;\n]+", text):
        if s := " ".join(sentence.split()):
            _read_sentence(s, rules, whole)


def named(rules: Rules) -> str:
    """The rules in words. Only words we know: an unrecognised one is client text and stays out of system messages."""
    words = rules.all_allergens()
    unclear = unrecognised(frozenset(words))
    out = [f"no {a.replace('_', ' ')}" for a in sorted(words) if a not in unclear]
    if unclear:
        out.append("an allergy we do not recognise, so every dish with an allergen label is blocked")
    if diet := rules.strictest_diet():
        out.append(f"{diet} only")
    return ", ".join(out)


def chat_rules(hist: list[dict]) -> Rules:
    """Rules after the whole chat: from the memory on our last message, plus everything the user said since."""
    from twiggy.memory import last_memory
    at, mem = last_memory(hist)
    rules = rules_from(mem.get("rules"))
    if not mem.get("rules"):                                   # a page opened before rules existed: only the sentences
        for sentence in mem["said"]:
            read(sentence, rules)
    for m in hist[at + 1:]:
        if m["role"] == "user":
            read(m["content"], rules)
        elif "Order placed" in m["content"]:
            rules.end_order()
    return rules
