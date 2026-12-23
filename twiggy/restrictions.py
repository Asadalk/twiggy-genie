"""Allergies and diet that the user only said in the chat, read by code and enforced by the server (I2, I3).

They are EXTRA restrictions on top of the profile: `tighten` can only add allergens and make the diet stricter.
Every rule belongs to a person, and three scopes say how long it lasts:
  me     "I'm allergic to peanuts": for the rest of this chat.
  order  "my friend is allergic to nuts": for the whole current order (we cannot know who eats what), ends when it is placed.
  wish   "without dairy", "a vegetarian dinner": the current order.
Adding is easy, releasing is hard (review 3). A rule goes only when a whole clause takes back that item for that person: "I'm not
allergic to peanuts", "my friend is not allergic to nuts", "dairy is fine" (a wish). "No allergy risk", "I have no allergies", a
question, another person or a doubt release nothing, and `note` tells the user what stays and how to change it.
Nothing said in the chat ever touches the profile. Everything unclear ("not sure if I'm allergic", "not allergic to anything except nuts") blocks.
This is a set of patterns, not understanding; the LLM also sees the sentences (memory.py) as a second layer.
"""
import re
from dataclasses import dataclass, field

from twiggy.allergens import (
    _FILLER,
    NO_LABEL,
    VOCABULARY,
    _known,
    _phrases,
    _split_words,
    normalize_allergens,
    suggestion,
    tags_of,
    unrecognised,
)

DIET_ORDER = ("nonveg", "eggetarian", "veg", "jain")                # each one allows less than the one before
SCOPES = ("me", "order", "wish")
# what a diet word means: (diet, extra allergens)
_DIETS = {"veg": ("veg", ()), "vegan": ("veg", ("dairy", "egg")), "jain": ("jain", ()), "eggetarian": ("eggetarian", ()), "meatless": ("eggetarian", ())}
_KINDS = ("allergic", "avoid", "diets")


@dataclass
class Person:
    """What one person must not have, in vocabulary phrases ("cashew", not "tree_nut"), because only the same item can be taken back."""
    allergic: set[str] = field(default_factory=set)
    avoid: set[str] = field(default_factory=set)              # "I can't eat egg", "no egg": not called an allergy
    diets: set[str] = field(default_factory=set)              # keys of _DIETS

    def allergens(self) -> set[str]:
        return tags_of(self.allergic | self.avoid) | {a for d in self.diets for a in _DIETS[d][1]}

    def diet(self) -> str | None:
        return max((_DIETS[d][0] for d in self.diets), key=DIET_ORDER.index, default=None)


# "we" and "someone" stand for people we cannot tell apart: their rules cannot be taken back by a sentence
def _scope_of(who: str) -> str:
    return "me" if who in ("i", "we") else "wish" if who == "wish" else "order"


@dataclass
class Rules:
    people: dict[str, Person] = field(default_factory=dict)  # "i", "we", "wish", "someone", or a word like "wife"
    not_allergic: set[str] = field(default_factory=set)      # what the newest message says the user is NOT allergic to
    profile: tuple[frozenset[str], str] = (frozenset(), "nonveg")     # only so that `note` never says a profile rule is gone
    note: str = ""                                           # what the newest message released, or could not release

    def of(self, who: str) -> Person:
        return self.people.setdefault(who, Person())

    def _in(self, scope: str) -> list[Person]:
        return [p for who, p in self.people.items() if _scope_of(who) == scope]

    def allergens_in(self, scope: str) -> set[str]:
        return set().union(*(p.allergens() for p in self._in(scope)))

    def diet_in(self, scope: str) -> str | None:
        return max((d for p in self._in(scope) if (d := p.diet())), key=DIET_ORDER.index, default=None)

    def all_allergens(self) -> set[str]:
        return set().union(*(self.allergens_in(s) for s in SCOPES))

    def strictest_diet(self) -> str | None:
        return max((d for s in SCOPES if (d := self.diet_in(s))), key=DIET_ORDER.index, default=None)

    def end_order(self) -> None:
        self.people = {who: p for who, p in self.people.items() if _scope_of(who) == "me"}

    def as_dict(self) -> dict:
        people = {who: {k: sorted(getattr(p, k)) for k in _KINDS} for who, p in self.people.items() if p.allergic or p.avoid or p.diets}
        return {**{s: {"allergens": sorted(self.allergens_in(s)), "diet": self.diet_in(s)} for s in SCOPES}, "people": people}


def _clean_phrases(words) -> set[str]:
    """Words from a client -> phrases. A word we do not know stays: it can only block more."""
    out: set[str] = set()
    for w in [w[:60] for w in words[:40] if isinstance(w, str)] if isinstance(words, list) else ():
        phrase = " ".join(_split_words(w.lower()))
        out |= {phrase} if phrase in VOCABULARY else {t.replace("_", " ") if t.replace("_", " ") in VOCABULARY else t for t in normalize_allergens([w])}
    return out


def rules_from(raw) -> Rules:
    """Rules as a client sent them back. Anything odd in them can only restrict that user more."""
    r = Rules()
    if not isinstance(raw, dict):
        return r
    people = raw.get("people")
    for who, part in list(people.items())[:40] if isinstance(people, dict) else ():
        if isinstance(part, dict) and re.fullmatch(rf"i|we|wish|someone|{_NOUNS}", str(who)):
            diets = part.get("diets")
            r.people[who] = Person(_clean_phrases(part.get("allergic")), _clean_phrases(part.get("avoid")),
                                   {d for d in diets if isinstance(d, str) and d in _DIETS} if isinstance(diets, list) else set())
    # the summary per scope wins if it is stricter: pages opened before `people` existed send only that
    for scope, who in (("me", "i"), ("order", "someone"), ("wish", "wish")):
        part = raw.get(scope)
        if isinstance(part, dict):
            have = r.allergens_in(scope)
            r.of(who).allergic |= {p for p in _clean_phrases(part.get("allergens")) if not tags_of([p]) <= have}
            diet = part.get("diet")
            if isinstance(diet, str) and diet in _DIETS and DIET_ORDER.index(diet) > DIET_ORDER.index(r.diet_in(scope) or "nonveg"):
                r.of(who).diets.add(diet)
    return r


def tighten(user: dict, extra: dict | None) -> dict:
    """The profile plus extra restrictions. Never removes an allergen, never relaxes the diet."""
    if not extra:
        return user
    diet = extra.get("diet") if extra.get("diet") in DIET_ORDER else user["diet"]
    return {**user, "allergens": sorted(set(user["allergens"]) | set(extra.get("allergens") or ())),
            "diet": max(user["diet"], diet, key=DIET_ORDER.index)}


# ---------------------------------------------------------------- reading sentences
_NOUNS = (r"friends?|wife|husband|partner|girlfriend|boyfriend|fiancee?|spouse|sons?|daughters?|kids?|child|children|baby|toddler|mother|mom|mum|mummy"
           r"|father|dad|papa|parents?|brothers?|sisters?|siblings?|grand\w+|uncle|aunt\w*|cousins?|niece|nephew|roommates?|flatmates?|colleagues?"
           r"|coworkers?|boss|guests?|clients?|team\w*|family|neighbou?rs?")
_OTHERS = _NOUNS + r"|people|person|someone|somebody|one of us|everyone|he|she|they|he's|she's|they're|who|who's|him|her|his|their|them"
_ME = r"i|i'm|im|i've|ive|me|myself|we|we're|mujhe|main"
_SUBJECT_RX = re.compile(rf"\b(?:(?P<other>{_OTHERS})|(?P<me>{_ME}))\b")
_TO = r"(?:\s+(?:reaction|badly|severely|very|highly|deathly|super|extremely))?\s+(?:to|for|from|of|towards)\s+"
_NOT_ALLERGIC_RX = re.compile(r"\b(?:not|isn't|isnt|aren't|arent|ain't|no longer)(?P<y>(?: (?!sure|only|just|really|too|very|that)[a-z]+)?)"
                              r" (?:allergic|intolerant)\b(?:\s+(?:to|of)\s+(?=(?P<x>.*)))?")
_NO_ALLERGY_RX = re.compile(r"\b(?:no|zero|(?:don't|dont|do not|doesn't|does not) have(?: any| an?)?|haven't got(?: any| an?)?)"
                            r"(?P<x>(?: [a-z']+){0,3}?) (?:allerg(?:y|ies)|intolerances?)\b(?P<risk> (?:risks?|triggers?|problems?|issues?|reactions?|concerns?|dangers?|attacks?)\b)?")
_ALLERGIC_RX = re.compile(rf"\b(?P<w>allergic|allerg(?:y|ies)|intolerant|intolerances?|sensitive|anaphylactic|anaphylaxis)(?:{_TO}|\s*(?::|=|-|\bis\b|\bare\b|\bincludes?\b)\s*)(?=(?P<x>.+))")
_X_ALLERGY_RX = re.compile(r"(?P<x>(?:[a-z']+ ){1,6})(?P<w>allerg(?:y|ies|ic)|intoleran(?:t|ce)|sensitivity)\b")
_CANNOT_EAT_RX = re.compile(r"\b(?:can't|cant|cannot|can not|don't|dont|do not|doesn't|does not|never|won't|mustn't|shouldn't|not allowed to|unable to"
                            r"|not supposed to)(?: ever| even)? (?:eats?|have|take|tolerate|digest|consume|touch) (?=(?P<x>.+))"
                            r"|(?<!need to )(?<!have to )\b(?:gets? (?:sick|ill|hives|a rash|a reaction) (?:from|(?:when|if|after) (?:i|we|he|she|they) (?:eat|have)|(?:when|after) (?:eating|having))"
                            r"|reacts?(?: badly| strongly| allergically)? to|avoid(?:s|ing)?|stay away from) (?=(?P<x2>.+))")
_WITHOUT_RX = re.compile(r"\b(?:no|without|skip|hold|leave out|minus|free (?:of|from)|nothing with|exclud(?:e|ing)|contains? no|nothing (?:containing|that contains)"
                         r"|(?:must not|mustn't|should not|shouldn't|can't|cant|cannot|can not|may not|doesn't|doesnt|does not|don't|dont|do not) (?:contain|include))"
                         r" (?:(?:the|any|even|a|traces?|bits?|of) )*(?=(?P<x>.+))")
_X_FREE_RX = re.compile(r"(?P<x>(?:[a-z]+ ){1,2})free\b(?! (?:of|from|delivery))")
_SICK_RX = re.compile(rf"(?P<x>(?:[a-z']+ ){{1,4}})(?:make|makes|made|making|give|gives|gave) (?P<who>me|us|him|her|them|(?:(?:my|our|the) )?(?:{_NOUNS}))"
                      r"(?: (?:feel|very|really|so|a|an|severely|violently))* (?:sick|ill|unwell|vomit|throw up|itch|itchy|swell|swell up|hives|rash|rashes|nauseous|breathless)\b")
_CELIAC_RX = re.compile(r"(?<!not )(?<!not a )(?<!n't have )(?<!not have )(?<!no longer )(?<!no )\bceliacs?\b")
_FRIEND_TO_RX = re.compile(rf"\b(?:{_OTHERS}) (?:is |are )?to (?=(?P<x>.+))")
_FINE_RX = re.compile(r"\b(?P<x>[a-z]+(?: [a-z]+)?) (?:is|are) (?:ok|okay|fine|allowed|alright)\b")
_EXCEPT_RX = re.compile(r"\b(?:except(?: for)?|but not|other than|apart from|besides|only)\b(?P<x>.*)")
_BUT_X_RX = re.compile(r"^(?:anything|any ?thing|any food|any)\b.*?\bbut\b(?! (?:i|my|he|she|they|we)\b)(?P<x>.*)")
_BUT_FRIEND_IS_RX = re.compile(rf"\b(?:but|though|although|while|and|,)\s+(?:my |the |our |one of )*(?P<p>{_OTHERS}|i)(?: [a-z]+)?(?: (?:is|are|am|has|does|do)|'s|'m)(?: allergic)?\s*(?:$|,|\bso\b|\band\b)")

_STOP = frozenset(["but", "so", "please", "pls", "can", "could", "would", "should", "what", "what's", "which", "that", "this", "these", "those", "i", "i'm", "im", "i've", "ive", "my", "we", "he", "she", "they", "you", "me", "us", "our", "order", "ordering", "give", "get", "show", "find", "want", "need", "like", "love", "prefer", "under", "below", "within", "for", "in", "on", "at", "now", "today", "tonight", "tomorrow", "because", "since", "when", "if", "then", "anymore", "either", "though", "although", "while", "is", "are", "am", "was", "it", "its", "it's", "make", "add", "just", "from", "instead", "there", "there's", "thanks", "thank", "hai", "hain", "hota", "se", "ke", "ka", "ki", "mujhe", "do", "don't", "dont", "not", "no", "without", "however", "who", "will", "have", "has", "let", "lets", "let's", "recommend", "suggest", "looking", "something", "some", "deliver", "delivered", "except", "only"])
_DROP = frozenset(["also", "too", "even", "most", "every", "actually", "kind", "kinds", "type", "types", "sort", "sorts", "form", "forms", "variety", "varieties", "anything", "things", "thing", "with", "made", "stuff", "foods", "dishes", "dish", "items", "products", "basically", "such", "as", "like", "his", "her", "your", "certain", "other", "both", "raw", "cooked"])
_NOT_FOOD = frozenset(["cat", "cats", "dog", "dogs", "dust", "pet", "pets", "animal", "animals", "bee", "bees", "wasp", "mosquito", "mosquitoes", "smoke", "perfume", "penicillin", "aspirin", "medicine", "medicines", "drugs", "nickel", "metal", "grass", "sun", "sunlight", "pollen", "latex", "work", "mondays", "nothing", "none"])
# not misspelt allergens, though some look like one ('chinese' / 'cheese')
_MENU_WORDS = frozenset(["chinese", "indian", "south", "north", "biryani", "dosa", "idli", "thali", "tikka", "masala", "curry", "noodles", "roll", "salad", "bowl", "chaat", "vada", "sambar", "manchurian", "fried", "rice", "food", "spicy", "veg"])
# "no paneer" is a wish about paneer, "no dairy" is a rule: only these words count after no/without
_RULE_WORDS = frozenset(["peanut", "groundnut", "ground", "nut", "tree", "treenut", "mixed", "dry", "fruit", "dairy", "milk", "lactose", "gluten", "wheat", "soy", "soya", "egg", "shellfish", "seafood", "fish", "prawn", "shrimp", "crab", "meat"])


def _items(text: str, allergic: bool, words_ok=None) -> tuple[set[str], bool]:
    """The foods named at the START of this text ('peanuts, egg and soy, find me a dosa') -> (phrases, was 'meat' one).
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
        hits, unknown = _phrases(words)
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
            found |= hits
        if cut:
            break
    return found, meat


def _split_words_keep(text: str) -> list[str]:
    """Words with their apostrophes, so "i'm" and "don't" are seen as stop words."""
    return [w for part in text.split() for w in ([part] if part in _STOP else _split_words(part))]


_GROUP_RX = re.compile(rf"\b(?P<p>{_OTHERS}|i|me|myself|we)(?: (?!(?:is|are|am|has|have|eats?|hates?|likes?|loves?|wants?|needs?|can|can't|don't|doesn't)\b)[a-z']+){{0,2}}"
                       r" ?(?:,|&|/|\band\b|\bor\b|\bnor\b) ?(?:(?:my|our|the) )?(?:[a-z]+ )?$")
_SAME_PERSON_RX = re.compile(r"(?:'s(?= (?:allergic|intolerant|got|not|a|an|very|severely|highly|badly|lactose|celiac|veg|vegetarian|vegan|jain|egg[ei]tarian)\b)"
                             r"| (?:is|are|has|have|had|gets?|can't|cant|cannot|can|don't|dont|doesn't|doesnt|does|do|won't|never|only|eats?|follows?|reacts?|avoids?|must|should|shouldn't|mustn't)\b)")


def _who(sentence: str, pos: int) -> str:
    """Whose rule is it: the last person named before this point, else the first one after it, else the user.
    A word like "wife" only when it is surely that one person; otherwise "someone" or, if the user is included, "we"."""
    before = list(_SUBJECT_RX.finditer(sentence, 0, pos))
    m = before[-1] if before else _SUBJECT_RX.search(sentence, pos)
    if not m:                                                  # "peanut allergy" is the user, "Priya is allergic" is not
        return "we" if re.search(r"\b[a-z]+ (?:is|has|are|have)\b[^,]*$", sentence[:pos]) else "i"
    group = _GROUP_RX.search(sentence[:m.start()]) if before else None
    if m["other"]:
        if group:                                              # "me and my wife are allergic"
            mine = group["p"] in ("i", "me", "myself", "we") and re.match(r" (?:[a-z]+ )?(?:are|have|can't|cannot|don't)\b", sentence[m.end():])
            return "we" if mine else "someone"
        sure = before and re.fullmatch(_NOUNS, m["other"]) and re.search(r"(?:^|(?<!of) )(?:my|our) $", " " + sentence[:m.start()]) \
            and _SAME_PERSON_RX.match(sentence, m.end())
        return m["other"] if sure else "someone"
    if group or m["me"].startswith("we") or (before and re.search(r"\b(?:is|has)\b", sentence[m.end():pos])):       # "I think Priya is allergic"
        return "we"
    return "i"


_DIET_WORD = r"(?P<d>(?:pure )?vegetarians?|(?:pure )?veg|veggie|vegans?|jains?|egg[ei]tarians?)"
_WORD_AFTER = r"(?= (?:food|meals?|dish|dishes|only|please|items?|stuff|options?|diet|so|today|because|as|thanks)\b| ?,|$)"
_IS_DIET_RX = re.compile(rf"\b(?P<v>am|is|are|i'm|im|we're|he's|she's|they're|who's)(?P<neg> not| no longer)?(?: (?:a|an|all|both|strict|strictly|pure|also|now|only|totally|completely))* {_DIET_WORD}\b")
_NOT_DIET_RX = re.compile(rf"\b(?:not|isn't|isnt|aren't|ain't|no longer)(?: (?:a|an|strictly|pure))* {_DIET_WORD}\b")
_DIET_MEAL_RX = re.compile(rf"(?<!non )(?<!not )\b{_DIET_WORD} (?:food|meals?|lunch|dinner|breakfast|brunch|snacks?|dish|dishes|options?|restaurants?|items?|cuisine|diet|only|things?|stuff)\b"
                           rf"|\b(?:something|anything|only|strictly|everything|purely) (?!non ){_DIET_WORD.replace('?P<d>', '?P<d2>')}\b")
_EATS_DIET_RX = re.compile(rf"\b(?P<only>only |strictly |always )?(?:eats?|have|take|follows?|following|on|keeps?|practi[cs]es?)(?P<only2> only| strictly| purely)?(?: (?:a|an|the|strict|strictly))* {_DIET_WORD}\b{_WORD_AFTER}")
_NONVEG_RX = re.compile(r"(?P<neg>\b(?:no|not|without|avoid|never eat|(?:don't|dont|do not|doesn't|does not|can't|cannot) (?:eat|have|want|take))(?: any)? )?\bnon ?veg(?:etarian)?\b")
_MEAT_RX = re.compile(r"\b(?:chicken|mutton|fish|prawns?|crab|meat|non ?veg|lamb|beef|pork)\b")


def _diet_of(word: str) -> str:
    word = word.removeprefix("pure ")
    return next((d for d in ("vegan", "jain") if word.startswith(d)), "eggetarian" if word.startswith("egg") else "veg")


# ---------------------------------------------------------------- releasing: one whole clause, one person, one item
_LEAD = (r"(?:(?:actually|sorry|no|wait|oh|ok|okay|hey|hi|well|and|also|btw|by the way|correction|my mistake|i was wrong|now|yes|hmm|really|please|then|genie) )*")
_TAIL = (r"(?: (?:anymore|any more|now|actually|sorry|at all|either|too|today|then|again|thanks|thank you|btw|by the way|please))*"
         r"(?: (?:so(?! far| much| bad)|can|could|get|give|order|show|find|add|let's|lets|i want|i'd like)\b.*)?")
_I = r"(?:i'm|im|i am)(?: actually)?"
_P = rf"(?:(?:my|our) )(?P<p>{_NOUNS})"
_IS_NOT = rf"(?:{_I} (?:not|no longer)|{_P}(?:(?:'s| is| are) (?:not|no longer)| isn't| isnt| aren't| arent))"
_HAS_NO = (rf"(?:i (?:(?:don't|dont|do not|no longer) have|have no|haven't got)|{_P.replace('<p>', '<p2>')} (?:(?:doesn't|doesnt|does not|don't|dont|do not|no longer) (?:have|has)|(?:has|have) no))"
           r"(?: an?| any)?")
_X = r"(?P<{}>[^,]+?)"
_RELEASES = [(kind, re.compile(rf"{_LEAD}(?:{rx}){_TAIL}")) for kind, rx in [
    ("allergic", rf"{_IS_NOT} (?:(?:allergic|intolerant|sensitive) to {_X.format('x')}|{_X.format('y')} (?:allergic|intolerant)|(?:a )?(?P<z>celiac))"),
    ("allergic", rf"{_HAS_NO} (?:(?:allergy|allergies|intolerance) to {_X.format('x')}|{_X.format('y')} (?:allergy|allergies|intolerance)|(?P<z>celiac)(?: disease)?)"),
    ("avoid", rf"(?:i|{_P}) (?:can |do )?(?:eat|eats|have|take) {_X.format('x')}"),
    ("wish", rf"{_X.format('x')} (?:is|are) (?:ok|okay|fine|allowed|alright)(?: (?:for|with|by) (?:me|us))?"),
    ("diet", rf"{_IS_NOT} (?:an? )?{_DIET_WORD}"),
    ("any diet", rf"(?:{_I}|{_P}(?:'s| is| are)) (?:an? )?non ?veg(?:etarian)?|(?:i|{_P.replace('<p>', '<p2>')}) (?:(?:also|do|can|only) )*(?:eat|eats|have|take) (?:non ?veg(?:etarian)?|meat)(?: food)?"),
    ("my diet", r"non ?veg(?:etarian)?(?: food)? (?:is|are) (?:ok|okay|fine|allowed|alright)(?: (?:for|with|by) me)?"),
    ("wished diet", r"(?:(?:some|any|a|something|anything) )*non ?veg(?:etarian)?(?: (?:food|meals?|dish|dishes|lunch|dinner|options?|things?|stuff))?"),
]]
# words anywhere in the message that make a statement doubtful, reported, or about something else
_DOUBT_RX = re.compile(r"\b(?:if|whether|maybe|perhaps|probably|guess|hope|wish|think|thinks|thought|unsure|not sure|said|says|told|pretend|suppose|kidding|joking|lying|correct"
                       r"|right(?! (?:now|away))|am i|is (?:he|she)|are they|but|though|although|however|still|anyway|avoid|except|unless|until|only|just|sick|ill|reaction|careful|care|safe|safely"
                       r"|die|kills?|hospital|epipen|swell|itch|vomit)\b"
                       r"|\b(?:i'm|im|am|is|are|deathly|severely|highly|very|extremely|seriously|super|badly) (?:allergic|intolerant|sensitive)\b(?! to (?!them\b|it\b|these\b|those\b|that\b))")
# the plain name of an allergen covers everything in it; "ghee" or "cashew" covers only itself. "Nuts" said by
# somebody with a peanut allergy may mean tree nuts only. Celiac and lactose are not allergies: "no gluten allergy" says nothing about them.
_PLAIN_NAMES = {"dairy": "dairy", "gluten": "gluten", "soy": "soy", "soya": "soy", "egg": "egg", "peanut": "peanut", "groundnut": "peanut",
                "tree nut": "tree_nut", "nut": "tree_nut", "shellfish": "shellfish", "fish": "fish"}
_EXACT_ONLY = frozenset({"celiac", "lactose"})


def _named_items(text: str) -> set[str] | None:
    """The foods of a release, or None if it says anything else as well ('peanut oil', 'raw egg', 'anything')."""
    out: set[str] = set()
    for piece in re.split(r"/|&|\band\b|\bor\b|\bnor\b", text):
        ws = [w for w in piece.split() if w not in ("a", "an", "any", "the", "product", "products")]
        found, unknown = _phrases(ws)
        if not ws or len(unknown) > 1 or (found and unknown) or any(k in _FILLER for w in ws for k in _known(w)):
            return None
        out |= found or {"_".join(unknown[0])} if found or unknown else set()
    return out


def _take_back(phrases: set[str], items: set[str]) -> set[str]:
    """What is left of these rules after "not allergic to <items>"."""
    plain = {_PLAIN_NAMES[i] for i in items if i in _PLAIN_NAMES}
    left: set[str] = set()
    for p in phrases - items:
        tags = tags_of([p])
        rest = tags if p in _EXACT_ONLY else tags - plain
        left |= {p} if rest == tags else {t.replace("_", " ") for t in rest}
    return left


def _release(s: str, question: bool, whole: str, r: Rules) -> None:
    if _DOUBT_RX.search(whole):
        return
    clauses = [c for c in re.split(r"\s*,\s*|\s+and\s+(?=(?:i|i'm|im|my|our)\b)", s) if c]
    for n, clause in enumerate(clauses):
        for kind, rx in _RELEASES:
            m = rx.fullmatch(clause)
            if not m or (question and n == len(clauses) - 1 and not re.search(r" (?:can|could|get|give|order|show|find|add) ", clause)):
                continue
            g = m.groupdict()
            who = g.get("p") or g.get("p2") or "i"
            if kind in ("allergic", "avoid", "wish"):
                items = _named_items(g.get("x") or g.get("y") or g.get("z") or "")
                person = r.people.get("wish" if kind == "wish" else who)
                if kind == "allergic" and who == "i" and items:
                    r.not_allergic |= tags_of(items)
                if items and person and kind == "allergic":
                    person.allergic = _take_back(person.allergic, items)
                elif items and person:
                    person.avoid = _take_back(person.avoid, items)
            elif kind == "diet" and who in r.people:
                r.people[who].diets.discard(_diet_of(g["d"]))
            elif kind != "diet":
                for w in {"any diet": (who,), "my diet": ("i", "wish"), "wished diet": ("wish",)}[kind]:
                    if w in r.people:
                        r.people[w].diets.clear()


# a message that seems to say "no such rule": if rules stay, the user is told
_GENERAL_NO_RX = re.compile(r"\bno (?:\w+ )?(?:restrictions?|preferences?)\b|\b(?:nobody|no one|none of us)\b.*\ballerg|\b(?:forget|ignore|remove|drop|cancel)\b.*\b(?:allerg|diet)")


def _denied(s: str) -> tuple[set[str], bool, bool]:
    """(allergens this sentence speaks against, all of them?, the diet?)"""
    tags: set[str] = set()
    everything = diet = bool(_GENERAL_NO_RX.search(s))
    for rx in (_NOT_ALLERGIC_RX, _NO_ALLERGY_RX, _FINE_RX):
        for m in rx.finditer(s):
            x = (m.groupdict().get("y") or m["x"] or "").strip()
            if {"other", "else", "sure"} & set(x.split()) or re.match(r" (?:other|else)", s[m.end():]):
                continue
            hits = tags_of(_phrases(_split_words(x))[0])
            tags |= hits
            everything |= not hits and rx is not _FINE_RX
    for w in re.findall(r"not (?:a )?celiac|(?:can|do) (?:eat|have) ([a-z]+)", s):
        tags |= tags_of(_phrases([w or "celiac"])[0])
    return tags, everything, diet or bool(_NOT_DIET_RX.search(s)) or any(not m["neg"] for m in _NONVEG_RX.finditer(s))


# ---------------------------------------------------------------- adding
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
            exc = _EXCEPT_RX.search(rest) or _BUT_X_RX.search(x)
            if exc:                                            # "no allergies except nuts"
                r.of(_who(s, m.start())).allergic |= _items(exc["x"].strip(), True)[0]
                continue
            items = _items(x, True)[0] if x else set()
            if friend := _BUT_FRIEND_IS_RX.search(rest):       # "I'm not allergic to nuts but my friend is"
                r.of("i" if friend["p"] == "i" else "someone").allergic |= items
                continue
            words = x.split()
            if "other" in words or "sure" in words or rx is _NOT_ALLERGIC_RX or re.search(r"\b(?:i|we) (?:have|don't|dont|do not)\b", s):
                continue
            if g["risk"] or any(w.endswith("s") and _phrases([w])[0] for w in words):
                r.of(_who(s, m.start())).allergic |= _phrases(words)[0]     # "no peanuts allergy", "no peanut allergy risk": a warning

    def free(m) -> bool:
        return not any(a <= m.start("w") < b for a, b in taken)

    for m in _ALLERGIC_RX.finditer(s):
        if free(m):
            x = re.sub(r"^nothing (?:but|except(?: for)?|other than|besides) ", "", m["x"].strip())
            r.of(_who(s, m.start())).allergic |= _items(x, m["w"].startswith(("allerg", "anaph")))[0]
    if _ALLERGIC_RX.search(s):
        for m in _FRIEND_TO_RX.finditer(s):                    # "I'm allergic to egg and my friend to soy"
            r.of("someone").allergic |= _items(m["x"], False)[0]
    for m in _X_ALLERGY_RX.finditer(s):
        if free(m):
            x = re.split(r"\b(?:but|though|although|while|because|not)\b", m["x"])[-1]      # "not to egg but I am allergic"
            words = [w for w in _split_words(x) if w not in _STOP and w not in _DROP]
            hits, unknown = _phrases(words)
            last = unknown[-1][-1] if unknown else ""
            if not hits and last and not re.search(rf"^(?:{_OTHERS}|{_ME}|had|got|bad|with|an?|have|has)$", last) and (last in NO_LABEL or suggestion(last)):
                hits = {last}
            r.of(_who(s, m.start("w"))).allergic |= hits
    for m in _CELIAC_RX.finditer(s):
        r.of(_who(s, m.start())).allergic.add("celiac")
    for m in _SICK_RX.finditer(s):
        who = m["who"].split()
        whose = "i" if who == ["me"] else "we" if who == ["us"] else who[-1] if len(who) == 2 and who[0] in ("my", "our") else "someone"
        r.of(whose).allergic |= _phrases([w for w in _split_words(m["x"]) if w not in _STOP])[0]
    for m in _CANNOT_EAT_RX.finditer(s):
        if re.match(r"(?:(?!but\b)[a-z']+ ){0,4}(?:allerg|intoleran)", m["x"] or ""):
            continue                                           # "I don't have a nut allergy": handled above
        items, meat = _items((m["x"] or m["x2"]).strip(), False)
        person = r.of(_who(s, m.start()))
        person.avoid |= items - {"celiac"}
        if meat:
            person.diets.add("meatless")
    for m in _WITHOUT_RX.finditer(s):
        if "allerg" not in m["x"].split(",")[0]:
            items, meat = _items(m["x"].strip(), False, None if "contain" in m[0] or "include" in m[0] else _RULE_WORDS)
            r.of("wish").avoid |= items
            if meat:
                r.of("wish").diets.add("meatless")
    for m in _X_FREE_RX.finditer(s):
        if not re.search(r"(?:\bnot|n't|\bneedn't)\b[^,]{0,25}$", s[:m.start("x")] + m["x"]):
            words = m["x"].split()
            for tail in (words, words[-1:]):                   # "tree nut free", "is gluten free"
                known = [k for w in tail for k in _known(w)]
                if set(known) <= _RULE_WORDS and (hits := _phrases(tail)[0]):
                    r.of("wish").avoid |= hits
                    break

    # diet
    for m in _NONVEG_RX.finditer(s):
        if m["neg"]:
            r.of(_who(s, m.start())).diets.add("veg")
    for m in _IS_DIET_RX.finditer(s):
        somebody = m["v"] in ("am", "i'm", "im", "we're", "he's", "she's", "they're", "who's") or _SUBJECT_RX.search(s, 0, m.start())
        if not m["neg"] and somebody:
            r.of(_who(s, m.end("v"))).diets.add(_diet_of(m["d"]))
    for m in _EATS_DIET_RX.finditer(s):                        # "I only eat veg", "I follow a jain diet"
        if (m["only"] or m["only2"] or not _MEAT_RX.search(whole)) and not re.search(r"(?:\bnot|n't|\bnever) (?:[a-z]+ )?$", s[:m.start()]) and _SUBJECT_RX.search(s, 0, m.start()):
            r.of(_who(s, m.start())).diets.add(_diet_of(m["d"]))
    if m := re.fullmatch(rf"{_LEAD}(?:(?:strict|strictly|make it|keep it|all) )*{_DIET_WORD}(?: (?:please|thanks|for me|for us|today|tonight|now|here))*", s):
        r.of("wish").diets.add(_diet_of(m["d"]))               # "vegetarian please"
    if not _MEAT_RX.search(whole):                             # "a veg dinner and a chicken roll" is two dishes, not a rule
        for m in _DIET_MEAL_RX.finditer(s):
            r.of("wish").diets.add(_diet_of(m["d"] or m["d2"]))


def join_lines(text: str) -> str:
    """Lists and line breaks inside one statement: "allergic to\\n- peanuts\\n- egg" -> "allergic to peanuts, egg"."""
    text = re.sub(r"[ \t]*\n\s*(?:[-*\u2022]|\d{1,2}[.)])\s*", ", ", text)
    return re.sub(r"(\b(?:to|are|is|eat|avoid|without|contain|allerg\w*)[ \t]*:?|:)\s*[\n,]\s*", r"\1 ", text, flags=re.IGNORECASE)


def _normal(text: str) -> str:
    text = join_lines(text).lower().replace("\u2019", "'").replace("`", "'")
    text = re.sub(r"[\u2010-\u2015-]", " ", text)
    text = re.sub(r"\bal+[ae]?r+[gj](ic|ik|ick|y|i|ie|ies|ys)\b", lambda m: "allergic" if m[1][:2] in ("ic", "ik") else "allergies" if m[1][-1] == "s" else "allergy", text)
    text = re.sub(r"\bcoeliac", "celiac", text)
    text = re.sub(r"\bveg[eia]t[aeio]+r[ieau]+n(s?)\b", r"vegetarian\1", text)
    text = re.sub(r"\b(to|is|are|contain|avoid|eat) ?: ?", r"\1 ", text)
    # "stuff like peanuts" names peanuts
    return re.sub(r"\b(?:stuff|things?|foods?|items?|products?|ingredients?)(?: (?:like|such as|including|containing|that contains?|with))+ ", "", text)


def _words(tags: set[str], diet: str | None) -> str:
    """Rules in words. A word we do not know is not repeated."""
    unclear = unrecognised(frozenset(tags))
    out = [a.replace("_", " ") for a in sorted(tags) if a not in unclear] + (["the food I did not recognise"] if unclear else [])
    return ", ".join(out + ([f"anything that is not {_DIET_NAMES[diet]}"] if diet else []))


_DIET_NAMES = {"veg": "vegetarian", "jain": "jain", "eggetarian": "eggetarian", "nonveg": ""}


def _how_to_release(r: Rules, tags: set[str], diet: bool) -> str:
    """One sentence that would really release one of these rules."""
    for who, p in r.people.items():
        if who in ("we", "someone"):
            continue
        be, have = ("I'm", "I") if who == "i" else (f"my {who} {'are' if who.endswith('s') and who != 'boss' else 'is'}", f"my {who}")
        for kind in ("allergic", "avoid"):
            for x in sorted(getattr(p, kind)):
                if tags_of([x]) & tags and x in VOCABULARY:
                    if who == "wish":
                        return f"{x} is fine"
                    if kind == "avoid":
                        return f"{have} can eat {x}"
                    return f"{be} not celiac" if x == "celiac" else f"{be} not {x} intolerant" if x == "lactose" else f"{be} not allergic to {x}"
        if diet and p.diets:
            d = min(p.diets)
            if who == "wish":
                return "non veg is ok"
            return f"{have} can eat non veg" if d == "meatless" else f"{be} not {_DIET_NAMES.get(d, d)}"
    return ""


def _note(r: Rules, tags: set[str], diet: str | None, denied: list[tuple[set[str], bool, bool]]) -> str:
    """tags and diet = the rules before this message."""
    now, now_diet = r.all_allergens(), r.strictest_diet()
    out = ""
    gone = tags - now - r.profile[0]
    looser = bool(diet) and DIET_ORDER.index(diet) > max(DIET_ORDER.index(now_diet or "nonveg"), DIET_ORDER.index(r.profile[1]))
    if gone or looser:
        what = [f"avoiding {_words(gone, None)}"] if gone else []
        out = f"Okay, for this chat I'm no longer {' or '.join(what + ([f'keeping to {_DIET_NAMES[diet]} food'] if looser else []))}. "
    keep = now if any(e for _, e, _ in denied) else now & set().union(*(t for t, _, _ in denied))
    keep_diet = now_diet if any(d for *_, d in denied) and now_diet != "nonveg" else None
    if keep or keep_diet:
        out += f"To be safe, I keep avoiding {_words(keep, keep_diet)}, because of what you told me in this chat. "
        how = _how_to_release(r, keep, bool(keep_diet))
        out += f'If that has changed, tell me exactly, for example "{how}". ' if how else "To drop that, start a new chat. "
    return out


def read(text: str, rules: Rules) -> None:
    """Apply one user message to the rules."""
    rules.not_allergic, denied = set(), []
    before = rules.all_allergens(), rules.strictest_diet()
    text = _normal(text)
    whole = " ".join(text.split())
    parts = re.split(r"([.!?;\n]+)", text)
    for sentence, end in zip(parts[::2], [*parts[1::2], ""], strict=True):
        if s := " ".join(sentence.split()):
            _release(s, "?" in end, whole, rules)
            _read_sentence(s, rules, whole)
            denied.append(_denied(s))
    rules.note = _note(rules, *before, denied)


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


def chat_rules(hist: list[dict], profile: tuple[frozenset[str], str] = (frozenset(), "nonveg")) -> Rules:
    """Rules after the whole chat: from the memory on our last message, plus everything the user said since."""
    from twiggy.memory import last_memory
    at, mem = last_memory(hist)
    rules = rules_from(mem.get("rules"))
    rules.profile = profile
    if not mem.get("rules"):                                   # a page opened before rules existed: only the sentences
        for sentence in mem["said"]:
            read(sentence, rules)
    for m in hist[at + 1:]:
        if m["role"] == "user":
            read(m["content"], rules)
        elif "Order placed" in m["content"]:
            rules.end_order()
    return rules
