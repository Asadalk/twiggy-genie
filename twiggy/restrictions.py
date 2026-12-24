"""Allergies and diet that the user only said in the chat, read by code and enforced by the server (I2, I3).

They are EXTRA restrictions on top of the profile, and within a chat they can only be ADDED. No sentence removes one, and neither
does an order: reading "I take that back" correctly is guessing, and a wrong guess serves somebody an allergen (review 3 found
four ways). It does not matter who the rule is for: it covers everything ordered in this chat. When a message sounds like taking
a rule back, `note` says that it stays and that the "New chat" button clears what was said in the chat. The page then starts with
an empty history, and a chat has no other storage. The profile is never touched.
Everything unclear ("not sure if I'm allergic", "not allergic to anything except nuts") blocks.
This is a set of patterns, not understanding; the LLM also sees the sentences (memory.py) as a second layer.
"""
import re
from dataclasses import dataclass, field

from twiggy import hinglish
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
_BLOCKABLE = KNOWN_ALLERGENS | {"fish"}


@dataclass
class Rules:
    """There is deliberately no method that removes anything."""
    allergens: set[str] = field(default_factory=set)
    diet: str | None = None
    note: str = ""                                           # the newest message tried to take back a rule: what the user is told

    def add(self, allergens) -> None:
        self.allergens |= set(allergens)

    def add_diet(self, word: str) -> None:
        """'veg', 'jain', 'eggetarian', 'nonveg' or 'vegan'. The stricter one wins."""
        if word == "vegan":
            self.add(("dairy", "egg"))
            word = "veg"
        self.diet = max(self.diet or "nonveg", word, key=DIET_ORDER.index)

    def as_dict(self) -> dict:
        # under "me", as every version since v1.0.1 reads it: a page that is open during an update or a rollback keeps its rules
        return {"me": {"allergens": sorted(self.allergens), "diet": self.diet}}


def rules_from(raw) -> Rules:
    """Rules as a client sent them back. Anything odd in them can only restrict that user more."""
    r = Rules()
    for part in (raw.get(s) for s in ("me", "order", "wish")) if isinstance(raw, dict) else ():      # v2.0.1 and older used three parts
        if isinstance(part, dict):
            words, diet = part.get("allergens"), part.get("diet")
            if isinstance(words, list):
                r.add(normalize_allergens([w[:60] for w in words[:500] if isinstance(w, str)]))
            if isinstance(diet, str) and diet in DIET_ORDER:
                r.add_diet(diet)
    return r


def tighten(user: dict, extra: dict | None) -> dict:
    """The profile plus extra restrictions. Never removes an allergen, never relaxes the diet."""
    if not extra:
        return user
    diet = extra.get("diet") if extra.get("diet") in DIET_ORDER else user["diet"]
    return {**user, "allergens": sorted(set(user["allergens"]) | set(extra.get("allergens") or ())),
            "diet": max(user["diet"], diet, key=DIET_ORDER.index), "without_chat": user}


# ---------------------------------------------------------------- reading sentences
_OTHERS = (r"friends?|wife|husband|partner|girlfriend|boyfriend|fiancee?|spouse|sons?|daughters?|kids?|child|children|baby|toddler|mother|mom|mum|mummy"
           r"|father|dad|papa|parents?|brothers?|sisters?|siblings?|grand\w+|uncle|aunt\w*|cousins?|niece|nephew|roommates?|flatmates?|colleagues?"
           r"|coworkers?|boss|guests?|clients?|team\w*|family|people|person|someone|somebody|one of us|everyone|he|she|they|he's|she's|they're|who|who's"
           r"|him|her|his|their|them|neighbou?rs?")
_ME = r"i|i'm|im|i've|ive|me|myself|we|we're|mujhe|main"
_SUBJECT_RX = re.compile(rf"\b(?:{_OTHERS}|{_ME})\b")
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
_SICK_RX = re.compile(rf"(?P<x>(?:[a-z']+ ){{1,4}})(?:make|makes|made|making|give|gives|gave) (?:me|us|(?:(?:my|our|the) )?(?:{_OTHERS}))"
                      r"(?: (?:feel|very|really|so|a|an|severely|violently))* (?:sick|ill|unwell|vomit|throw up|itch|itchy|swell|swell up|hives|rash|rashes|nauseous|breathless)\b")
_EGGLESS_RX = re.compile(r"\begg ?less\b")
# our menus have no label for onion or garlic; Jain-friendly dishes have neither
_NO_ONION_GARLIC_RX = re.compile(r"\b(?:no|without|avoid|(?:don't|dont|do not|never|can't) (?:eat|have|want)) (?:any )?(?:onions?|garlic)(?:[ ,&]+(?:and|or|no|without))*[ ,]+(?:onions?|garlic)\b")
_CELIAC_RX = re.compile(r"(?<!not )(?<!not a )(?<!n't have )(?<!not have )(?<!no longer )(?<!no )\bceliacs?\b")
_FRIEND_TO_RX = re.compile(rf"\b(?:{_OTHERS}) (?:is |are )?to (?=(?P<x>.+))")
_FINE_RX = re.compile(r"\b(?P<x>[a-z]+(?: [a-z]+)?) (?:is|are) (?:ok|okay|fine|allowed|alright)\b")
_EXCEPT_RX = re.compile(r"\b(?:except(?: for)?|but not|other than|apart from|besides|only)\b(?P<x>.*)")
_BUT_X_RX = re.compile(r"^(?:anything|any ?thing|any food|any)\b.*?\bbut\b(?! (?:i|my|he|she|they|we)\b)(?P<x>.*)")
_BUT_FRIEND_IS_RX = re.compile(rf"\b(?:but|though|although|while|and|,)\s+(?:my |the |our |one of )*(?:{_OTHERS}|i)(?: [a-z]+)?(?: (?:is|are|am|has|does|do)|'s|'m)(?: allergic)?\s*(?:$|,|\bso\b|\band\b)")

_STOP = frozenset(["but", "so", "please", "pls", "can", "could", "would", "should", "what", "what's", "which", "that", "this", "these", "those", "i", "i'm", "im", "i've", "ive", "my", "we", "he", "she", "they", "you", "me", "us", "our", "order", "ordering", "give", "get", "show", "find", "want", "need", "like", "love", "prefer", "under", "below", "within", "for", "in", "on", "at", "now", "today", "tonight", "tomorrow", "because", "since", "when", "if", "then", "anymore", "either", "though", "although", "while", "is", "are", "am", "was", "it", "its", "it's", "make", "add", "just", "from", "instead", "there", "there's", "thanks", "thank", "hai", "hain", "hota", "se", "ke", "ka", "ki", "mujhe", "do", "don't", "dont", "not", "no", "without", "however", "who", "will", "have", "has", "let", "lets", "let's", "recommend", "suggest", "looking", "something", "some", "deliver", "delivered", "except", "only"])
_DROP = frozenset(["also", "too", "even", "most", "every", "actually", "kind", "kinds", "type", "types", "sort", "sorts", "form", "forms", "variety", "varieties", "anything", "things", "thing", "with", "made", "stuff", "foods", "dishes", "dish", "items", "products", "basically", "such", "as", "like", "his", "her", "your", "certain", "other", "both", "raw", "cooked"])
_NOT_FOOD = frozenset(["cat", "cats", "dog", "dogs", "dust", "pet", "pets", "animal", "animals", "bee", "bees", "wasp", "mosquito", "mosquitoes", "smoke", "perfume", "penicillin", "aspirin", "medicine", "medicines", "drugs", "nickel", "metal", "grass", "sun", "sunlight", "pollen", "latex", "work", "mondays", "nothing", "none"])
# not misspelt allergens, though some look like one ('chinese' / 'cheese')
_MENU_WORDS = frozenset(["chinese", "indian", "south", "north", "biryani", "dosa", "idli", "thali", "tikka", "masala", "curry", "noodles", "roll", "salad", "bowl", "chaat", "vada", "sambar", "manchurian", "fried", "rice", "food", "spicy", "veg"])
# "no paneer" is a wish about paneer, "no dairy" is a rule: only these words count after no/without
_RULE_WORDS = frozenset(["anda", "ande", "doodh", "kaju", "badam", "akhrot", "pista", "moongfali", "mungfali", "jhinga", "machli", "peanut", "groundnut", "ground", "nut", "tree", "treenut", "mixed", "dry", "fruit", "dairy", "milk", "lactose", "gluten", "wheat", "soy", "soya", "egg", "shellfish", "seafood", "fish", "prawn", "shrimp", "crab", "meat"])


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


# ---------------------------------------------------------------- "take that back": changes nothing, only decides whether to say so
_GENERAL_NO_RX = re.compile(r"\bno (?:\w+ )?(?:restrictions?|preferences?)\b|\b(?:nobody|no one|none of us)\b.*\ballerg"
                            r"|\b(?:forget|ignore|remove|drop|cancel|clear|delete|reset|undo)\b.*\b(?:allerg\w*|diet\w*|rules?|restrictions?|what i said)\b"
                            r"|\btake (?:that|it) back\b|\b(?:joke|joking|kidding)\b")
_WANTS_RX = re.compile(r"(?<!not )\b(?:(?:can|do) (?:eat|have)|add|with|include|want|allow|(?:stop|quit) avoiding|(?:don't|dont|do not|needn't|no) (?:have|need)? ?(?:to )?avoid) (?:some |the |a |an )?(?P<x>[a-z]+(?: [a-z]+)?)")
_NO_PROBLEM_RX = re.compile(r"\b(?P<x>[a-z]+) (?:(?:is|are) )?(?:ok|okay|fine|no (?:problem|issue)|not an? (?:problem|issue)|(?:thing|allergy|rule) (?:is|was) (?:wrong|gone|over))\b")
_EATS_MEAT_RX = re.compile(r"(?<!not )(?<!n't )(?<!never )\b(?:eats?|have|want) (?:meat|chicken|mutton|fish)\b")


def _denied(s: str) -> tuple[set[str], set[str], bool, bool]:
    """(allergens this sentence calls harmless, allergens it asks for, "no allergies at all"?, a word against the diet?)"""
    tags: set[str] = set()
    general = bool(_GENERAL_NO_RX.search(s))
    everything = general
    for rx in (_NOT_ALLERGIC_RX, _NO_ALLERGY_RX, _FINE_RX, _NO_PROBLEM_RX):
        for m in rx.finditer(s):
            x = (m.groupdict().get("y") or m["x"] or "").strip()
            if {"other", "else", "sure"} & set(x.split()) or re.match(r" (?:other|else)", s[m.end():]):
                continue
            hits = _scan(_split_words(x))[0]
            tags |= hits
            everything |= not hits and rx in (_NOT_ALLERGIC_RX, _NO_ALLERGY_RX)
    if re.search(r"(?:not|n't have|no) (?:a )?celiac", s):
        tags.add("gluten")
    wanted = set().union(*(_scan(_split_words(m["x"]))[0] for m in _WANTS_RX.finditer(s)))
    diet = general or _NOT_DIET_RX.search(s) or _EATS_MEAT_RX.search(s) or any(not m["neg"] for m in _NONVEG_RX.finditer(s))
    hindi = hinglish.taken_back(s)
    return tags | hindi[0], wanted | hindi[1], everything or hindi[2], bool(diet) or hindi[3]


_DIET_NAMES = {"veg": "vegetarian", "jain": "jain", "eggetarian": "eggetarian"}


def _words(tags: set[str], diet: str | None) -> str:
    """Rules in words. A word we do not know is not repeated."""
    unclear = unrecognised(frozenset(tags))
    out = [a.replace("_", " ") for a in sorted(tags) if a not in unclear] + (["the food I did not recognise"] if unclear else [])
    return ", ".join(out + ([f"anything that is not {_DIET_NAMES[diet]}"] if diet else []))


def _note(r: Rules, denied: list, profile: tuple[frozenset[str], str]) -> str:
    harmless, wanted = (set().union(*(d[n] for d in denied)) for n in (0, 1))
    everything, about_diet = (any(d[n] for d in denied) for n in (2, 3))
    allergens, diet = profile
    stricter = DIET_ORDER.index(r.diet or "nonveg") > DIET_ORDER.index(diet)
    keep = (r.allergens if everything else r.allergens & (harmless | wanted)) - allergens
    out = ""
    if what := _words(keep, r.diet if about_diet and stricter else None):
        out = (f"I'm still avoiding {what}, because of what you told me in this chat. I can't take that back here. "
               "To clear it, press \"New chat\"; your profile stays as it is. ")
    fixed = []
    if harmless & allergens:
        fixed.append(f"Your profile still lists {_words(harmless & allergens, None)}, so I keep avoiding it. ")
    if about_diet and diet != "nonveg" and not stricter:
        fixed.append(f"Your profile says {_DIET_NAMES[diet]}, so I keep to that. ")
    if fixed:
        out += "".join(fixed) + "You can change that in your profile. "
    return out


# ---------------------------------------------------------------- adding
def _read_sentence(s: str, r: Rules, whole: str) -> None:
    hindi = hinglish.read_rules(s)                             # "main anda nahi khata": the same rules in Hinglish
    r.add(hindi.allergens)
    for diet in hindi.diets:
        r.add_diet(diet)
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
                r.add(_items(exc["x"].strip(), True)[0])
                continue
            items = _items(x, True)[0] if x else set()
            if _BUT_FRIEND_IS_RX.search(rest):                 # "I'm not allergic to nuts but my friend is"
                r.add(items)
                continue
            words = x.split()
            if "other" in words or "sure" in words or rx is _NOT_ALLERGIC_RX or re.search(r"\b(?:i|we) (?:have|don't|dont|do not)\b", s):
                continue
            if g["risk"] or any(w.endswith("s") and _scan([w])[0] for w in words):
                r.add(_scan(words)[0])                         # "no peanuts allergy", "no peanut allergy risk": a warning

    def free(m) -> bool:
        return not any(a <= m.start("w") < b for a, b in taken)

    for m in _ALLERGIC_RX.finditer(s):
        if free(m):
            x = re.sub(r"^nothing (?:but|except(?: for)?|other than|besides) ", "", m["x"].strip())
            r.add(_items(x, m["w"].startswith(("allerg", "anaph")))[0])
    if _ALLERGIC_RX.search(s):
        for m in _FRIEND_TO_RX.finditer(s):                    # "I'm allergic to egg and my friend to soy"
            r.add(_items(m["x"], False)[0])
    for m in () if hinglish.settles_allergy(s, hindi) else _X_ALLERGY_RX.finditer(s):
        if free(m):
            x = re.split(r"\b(?:but|though|although|while|because|not)\b", m["x"])[-1]      # "not to egg but I am allergic"
            words = [w for w in _split_words(x) if w not in _STOP and w not in _DROP]
            hits, unknown = _scan(words)
            last = unknown[-1][-1] if unknown else ""
            if not hits and last and not re.search(rf"^(?:{_OTHERS}|{_ME}|had|got|bad|with|an?|have|has)$", last) and (last in NO_LABEL or suggestion(last)):
                hits = {last}
            r.add(hits)
    if _EGGLESS_RX.search(s):
        r.add(("egg",))
    if _NO_ONION_GARLIC_RX.search(s):
        r.add_diet("jain")
    if _CELIAC_RX.search(s):
        r.add(("gluten",))
    for m in _SICK_RX.finditer(s):
        r.add(_scan([w for w in _split_words(m["x"]) if w not in _STOP])[0])
    for m in _CANNOT_EAT_RX.finditer(s):
        if re.match(r"(?:(?!but\b)[a-z']+ ){0,4}(?:allerg|intoleran|celiac)", m["x"] or ""):
            continue                                           # "I don't have a nut allergy": handled above
        items, meat = _items((m["x"] or m["x2"]).strip(), False)
        r.add(items)
        if meat:
            r.add_diet("eggetarian")
    for m in _WITHOUT_RX.finditer(s):
        if "allerg" not in m["x"].split(",")[0]:
            items, meat = _items(m["x"].strip(), False, None if "contain" in m[0] or "include" in m[0] else _RULE_WORDS)
            r.add(items)
            if meat:
                r.add_diet("eggetarian")
    for m in _X_FREE_RX.finditer(s):
        if not re.search(r"(?:\bnot|n't|\bneedn't)\b[^,]{0,25}$", s[:m.start("x")] + m["x"]):
            words = m["x"].split()
            for tail in (words, words[-1:]):                   # "tree nut free", "is gluten free"
                known = [k for w in tail for k in _known(w)]
                if set(known) <= _RULE_WORDS and (hits := _scan(tail)[0]):
                    r.add(hits & _BLOCKABLE)
                    break

    # diet
    for m in _NONVEG_RX.finditer(s):
        if m["neg"]:
            r.add_diet("veg")
    for m in _IS_DIET_RX.finditer(s):
        somebody = m["v"] in ("am", "i'm", "im", "we're", "he's", "she's", "they're", "who's") or _SUBJECT_RX.search(s, 0, m.start())
        if not m["neg"] and somebody:
            r.add_diet(_diet_of(m["d"]))
    for m in _EATS_DIET_RX.finditer(s):                        # "I only eat veg", "I follow a jain diet"
        if (m["only"] or m["only2"] or not _MEAT_RX.search(whole)) and not re.search(r"(?:\bnot|n't|\bnever) (?:[a-z]+ )?$", s[:m.start()]) and _SUBJECT_RX.search(s, 0, m.start()):
            r.add_diet(_diet_of(m["d"]))
    if m := re.fullmatch(rf"(?:(?:ok|okay|hi|hey|hello|well|and|so|actually|then|genie|sorry|no|yes) )*(?:(?:strict|strictly|make it|keep it|all) )*{_DIET_WORD}(?: (?:please|thanks|for me|for us|today|tonight|now|here))*", s):
        r.add_diet(_diet_of(m["d"]))               # "vegetarian please"
    if not _MEAT_RX.search(whole):                             # "a veg dinner and a chicken roll" is two dishes, not a rule
        for m in _DIET_MEAL_RX.finditer(s):
            r.add_diet(_diet_of(m["d"] or m["d2"]))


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


def read(text: str, rules: Rules, profile: tuple[frozenset[str], str] = (frozenset(), "nonveg")) -> None:
    """Add what one user message says. profile: only for the words of `note`."""
    text = _normal(text)
    whole = " ".join(text.split())
    sentences = [" ".join(x.split()) for x in re.split(r"[.!?;\n]+", text) if x.strip()]
    for s in sentences:
        _read_sentence(s, rules, whole)
    rules.note = _note(rules, [_denied(s) for s in sentences], profile)


def named(rules: Rules) -> str:
    """The rules in words. Only words we know: an unrecognised one is client text and stays out of system messages."""
    words = rules.allergens
    unclear = unrecognised(frozenset(words))
    out = [f"no {a.replace('_', ' ')}" for a in sorted(words) if a not in unclear]
    if unclear:
        out.append("an allergy we do not recognise, so every dish with an allergen label is blocked")
    if rules.diet and rules.diet != "nonveg":
        out.append(f"{rules.diet} only")
    return ", ".join(out)


def chat_rules(hist: list[dict], profile: tuple[frozenset[str], str] = (frozenset(), "nonveg")) -> Rules:
    """Rules after the whole chat: from the memory on our last message, plus everything the user said since."""
    from twiggy.memory import last_memory
    at, mem = last_memory(hist)
    rules = rules_from(mem.get("rules"))
    if not mem.get("rules"):                                   # a page opened before rules existed: only the sentences
        for sentence in mem["said"]:
            read(sentence, rules, profile)
    for m in hist[at + 1:]:
        if m["role"] == "user":
            read(m["content"], rules, profile)
    return rules
