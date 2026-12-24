"""Hinglish: Hindi in English letters ("main anda nahi khata, 300 ke andar kuch do"). Pure functions, no I/O.

Hindi puts the food BEFORE the "nahi", so the English patterns in restrictions.py cannot read it. Here a sentence is a list of
words: find the "nahi khata" / "se allergy" / "mat dalna", then walk BACK and collect the foods in front of it. Like the English
reader this only ever returns rules to ADD; when a sentence is unclear it returns the food as forbidden.
Hindi letters are not read (owner's decision): Genie asks for English letters and does nothing else with the message.
"""
import re
from dataclasses import dataclass, field

from twiggy.allergens import KNOWN_ALLERGENS, NO_LABEL, _known, _scan, _singular

# ---------------------------------------------------------------- one spelling for each word
_FOODS = {
    "egg": "anda|ande|andey|andaa|anday|andon|undaa", "peanut": "mungfalli|moongphalli|moongfalli|mumfali|moomfali|mungfaliyan|moongfaliyan|singdaana",
    "milk": "dudh|doodh|dhoodh|duudh|dhudh", "prawn": "jhinga|jheenga|jhinge|jheenge|zinga|jinga", "crab": "kekda|kekra|kekde",
    "fish": "machli|machhli|machhi|macchi|macchli|maachli|machali|machchli|machi", "wheat": "aata|aate|atte|gehu|gehun|gehoon|genhu",
    "cashew": "kaju|kaaju|kajoo|kaajoo", "almond": "badam|badaam|baadam", "walnut": "akhrot|akhroat", "butter": "makhan|makkhan",
    "dry fruit": "meva|mewa|sukha meva|sookha mewa", "meat": "maans|maas|mans|gosht|ghosht|goshth", "chicken": "murgh|murg|murga|murgi",
    "onion": "pyaaz|pyaz|pyaj|pyaaj|piyaz|pyaz", "garlic": "lehsun|lahsun|lasun|lehsan|lasoon|lahsan", "potato": "aloo|alu", "rice": "chawal|chaawal",
    "tomato": "tamatar", "mustard": "sarson|sarso", "mushroom": "khumbi", "nonveg": "nonveg|non veg|non vegetarian|nonvegetarian|maansahari|mansahari|masahari",
    "vegetarian": "shakahari|shakahaari|shaakahari|sakahari|shaakahaari", "peanut ": "mungfali|moongfali|mungphali|moongphali|moongphalli",
}
_FOOD_RX = [(re.compile(rf"\b(?:{pattern})\b"), name.strip()) for name, pattern in _FOODS.items()]
_SPELL = {w: name for name, forms in {
    "nahi": "nahi nahin nahee nahii nai nhi nhin naheen nahn", "mat": "mat matt", "na": "na naa", "main": "main mai", "hoon": "hoon hun hu hoo hoonn",
    "hai": "hai h he hey", "hain": "hain hein", "aur": "aur or and ya evam nor", "par": "par lekin magar but although though parantu kintu",
    "bina": "bina bagair baghair binaa", "sirf": "sirf bas only keval siraf", "chahiye": "chahiye chahie chaiye chaahiye chahiyen chahiyee chaiyye chye",
    "allergy": "allergy allergic allergies allergi", "mujhe": "mujhe muje mujhko mereko mujhey", "problem": "problem dikkat takleef taklif pareshani samasya issue reaction",
}.items() for w in forms.split()}


def to_english_foods(text: str) -> str:
    """'anda biryani, murgh tikka' -> 'egg biryani, chicken tikka'. Everything else stays as it is."""
    low = text.lower()
    for rx, name in _FOOD_RX:
        low = rx.sub(name, low)
    return low


_HINDI_LETTERS = re.compile("[\u0900-\u0dff\u0600-\u06ff]")
ASK_FOR_LATIN = ("Sorry, I can only read English letters, so I have not used anything in that message, **including any allergy or diet in it**, and "
                 "nothing was ordered. Please write it again like this: \"mujhe moongfali se allergy hai, ek dosa do\".")


def has_other_script(text: str) -> bool:
    """Letters of an Indian script or Urdu. Signs like the Arabic question mark do not count."""
    return any(ch.isalpha() for ch in _HINDI_LETTERS.findall(text))


# ---------------------------------------------------------------- words
_PEOPLE = frozenset(["main", "mujhe", "hum", "hume", "humein", "hamein", "mere", "meri", "mera", "hamare", "hamari", "humare", "humari", "dost", "bhai", "behen", "bhabhi", "biwi", "patni", "pati", "beta", "beti", "bachcha", "bachche", "bache", "bacche", "bachchon", "maa", "mummy", "papa", "pitaji", "dadi", "dada", "nani", "nana", "saas", "sasur", "wife", "husband", "friend", "mom", "dad", "son", "daughter", "unko", "unhe", "usko", "use", "wo", "woh", "vo", "ye", "yeh", "sab", "koi", "kisi", "log", "ghar", "guest", "mehman", "gharwale", "family", "uske", "uski", "unke", "unki", "i", "my"])
_SELF_IS = frozenset({"hoon"})
_FILL = frozenset(["dono", "teeno", "pine", "bohat", "in", "sab", "se", "ko", "ka", "ki", "ke", "bhi", "hi", "to", "toh", "bilkul", "kabhi", "kuch", "bahut", "bohot", "zyada", "jyada", "kaafi", "severe", "thodi", "thoda", "khane", "peene", "khaane", "wala", "wale", "wali", "vala", "vale", "vali", "jaisi", "jaise", "jaisa", "cheez", "cheezein", "cheezen", "chizein", "chize", "khana", "khaana", "mein", "me", "strictly", "hamesha", "abhi", "aaj", "ghar", "raat", "din", "liye", "please", "pls", "ji", "yaar", "products", "product", "items", "item", "allergy", "hoti", "hota", "ho", "hai", "sakht", "type"])
_EAT = re.compile(r"kha(?!na$|ni$|ne$|r)\w*|khaa?t\w*|le[tn]\w*|pi(?:t\w*|ya|yi)?|chal(?:eg\w*|t\w*)|suit|pach\w*|sakt\w*|hajam|hazam|allowed|jh?el\w*")
_WISH = re.compile(r"khaa?n[aie]|chahiye|daa?l(?:na|ni|ne|o|iye|iyega|ein|en|e|wana|wani|ana)|daal|dal|mila(?:na|o|iye)|laga(?:na|o|iye)|rakh(?:na|o|iye)|ho|hona|hone|honi|hoga"
                   r"|de|dena|dijiye|dijiyega|add|use|karna")
_ONLY_AFTER_MAT = frozenset({"daal", "dal", "de", "dena", "add", "use", "karna", "dijiye"})
_SICK = re.compile(r"problem|bimar\w*|beemar\w*|ulti\w*|khujli|khujali|saans|rash\w*|sujan|soojan|tabiyat|tabiyet|parhez|parhej|sick|ill")
# "no cashews please" is a rule; "no paneer please" is only a wish, as in the English reader
_WISH_RULES = frozenset(["egg", "peanut", "milk", "prawn", "crab", "fish", "wheat", "cashew", "almond", "walnut", "pista", "pistachio", "dry", "fruit", "tree", "nut", "groundnut",
                         "dairy", "lactose", "gluten", "maida", "soy", "soya", "shellfish", "seafood", "shrimp"])
_CONTRAST = frozenset({"par", "kyunki", "kyuki", "isliye", "islie", "jisme", "jismein", "jisse", "jo", "because", "so"})
_NOT_ALLERGENS = frozenset(["dono", "teeno", "dhool", "dhul", "mitti", "dhuan", "dhuen", "billi", "kutta", "kutte", "janwar", "dawai", "dawa", "dawaiyon", "phool", "phoolon", "dhoop", "garmi", "sardi", "is", "us", "iss", "uss", "isse", "usse", "isi", "kis", "kisi", "kaise", "jis", "in", "un", "unse", "inse", "kal", "parso", "bachpan", "kab", "tab", "jab", "tabse", "kabse", "saal", "saalon", "mahine", "din", "dino", "kuch", "sab", "cheez", "cheezon", "chizon", "wajah", "vajah", "dil", "us"])
_DISHES = frozenset({"rasmalai", "lassi", "kheer", "raita"})        # "ek rasmalai, anda nahi": an order in front of a rule


@dataclass
class Found:
    allergens: set[str] = field(default_factory=set)
    diets: set[str] = field(default_factory=set)


# at least one of these makes it a Hinglish sentence; "he", "me", "main", "do" and "par" are also English and do not count
_HINDI = frozenset(["ek", "bhejo", "dedo", "mangao", "mangwao", "dikhao", "batao", "haan", "yaar", "acha", "accha", "theek", "lao", "pure", "shudh", "mai", "mana", "hote", "jati", "jata", "hoti", "hota", "khate", "ne", "nahi", "nahin", "nahee", "nhi", "nai", "nhin", "mat", "bina", "bagair", "baghair", "hai", "hain", "hein", "hoon", "hun", "hu", "se", "ke", "ka", "ki", "ko", "mujhe", "mujhko", "muje", "mereko", "mera", "meri", "mere", "hum", "hume", "humein", "hamare", "chahiye", "chahie", "chaiye", "sirf", "kuch", "khata", "khati", "khate", "khana", "khaana", "khaunga", "khaungi", "khilao", "aur", "lekin", "magar", "anda", "ande", "doodh", "dost", "bhai", "biwi", "usko", "uske", "unko", "isme", "jisme", "na", "mazak", "majak", "bhool", "wala", "wali", "karo", "hata", "hatao", "raha", "rahi", "ho"])


def is_hinglish(sentence: str) -> bool:
    return bool(_HINDI & set(re.findall(r"[a-z]+", sentence.lower())))


def speaks_hinglish(text: str) -> bool:
    """For the language of the answer only: also 'masala dosa do' and 'do plate idli'."""
    return is_hinglish(text) or bool(re.search(r"(?<!\bto)(?<!\bi)(?<!\byou)(?<!\bwe)(?<!\bcan)(?<!\bwill) do\W*$|\bdo (?:plate|piece)|\bkar do\b", " " + text.lower()))


def _tokens(sentence: str) -> list[str]:
    text = to_english_foods(sentence.replace("'", ""))
    text = re.sub(r"\bpata nahi\w*\b|\bya nahi\w*\b|\bshayad\b|\bho sakta\b", " ", text)                 # "I don't know", "or not", "maybe": unsure is a yes to the allergy
    return [_SPELL.get(w, w) for w in re.findall(r"[^\W\d_]+|,|\d+", text)]


def _is_food(w: str) -> bool:
    single = _singular(w)
    return w == "nonveg" or single in NO_LABEL or bool(_scan([w])[0]) or single in ("dry", "tree", "mixed")


def _collect(ts: list[str], i: int, wish: bool, unknown: bool = False) -> list[str]:
    """The foods that end just before position i, walking back. Commas and 'aur' continue the list; anything else ends it."""
    out: list[str] = []
    joined, skipped = True, 0
    while i > 0:
        i -= 1
        w = ts[i]
        if w in (",", "aur", "bhi", "na") or w in _FILL:
            joined = joined or w == ","
            if out and out[-1] != ",":
                out.append(",")                                          # keeps "cashew, milk" from being read as "cashew milk"
            continue
        if _is_food(w):
            if out and joined and w in _DISHES:
                break
            if wish and w != "nonveg" and _singular(w) not in _WISH_RULES | {"meat", "onion", "garlic", "chicken", "mutton"}:
                break
            out.append(w)
            joined = False
            continue
        if not out and w in _PEOPLE and skipped < 4:                     # "anda main nahi khata"
            skipped += 1
            continue
        if unknown and not out and w not in _NOT_ALLERGENS and w not in _PEOPLE and w not in _CONTRAST and len(w) > 2:
            return [w]                                                   # "mujhe xyz se allergy hai": a word we do not know blocks (allergens.py)
        break
    return out[::-1]


def _add(f: Found, foods: list[str], allergic: bool = False) -> None:
    if "nonveg" in foods:
        f.diets.add("veg")
    if "meat" in foods:
        f.diets.add("eggetarian")
    if {"onion", "garlic"} <= set(foods) and not allergic:
        f.diets.add("jain")                                             # our data has no label for either; Jain dishes have none
    for run in " ".join(w for w in foods if w not in ("nonveg", "meat")).split(","):
        words = run.split()
        hits, left = _scan(words)
        if "milk" in words and len(words) > 1:                           # "kaju doodh": cashew milk, or both? Both.
            hits |= {"dairy"}
        f.allergens |= hits & (KNOWN_ALLERGENS | {"fish"})
        if allergic:                                                     # also what the menus do not label: warned about, second yes
            f.allergens |= {k for ws in left for w in ws for k in _known(w)}


def _clauses(ts: list[str]) -> list[list[str]]:
    out: list[list[str]] = [[]]
    for w in ts:
        if w in _CONTRAST:
            out.append([])
        else:
            out[-1].append(w)
    return [c for c in out if c]


def _denies_allergy(ts: list[str]) -> bool:
    text = " ".join(ts)
    return bool(re.search(r"\ballergy (?:(?:bhi|bilkul|koi|to|toh|wagera|hai|hoti) )?nahi\b|\b(?:koi|kisi \w+ se) (?:\w+ )?allergy nahi\b", text))


def settles_allergy(sentence: str, found: Found) -> bool:
    """Was the 'X allergy' in this sentence read here? The English pattern would also take in the dish ordered before it
    ("paneer biryani do mujhe kaju se allergy hai"). If nothing was read here, the English pattern still gets its turn."""
    ts = _tokens(sentence)
    return is_hinglish(sentence) and "allergy" in ts and (bool(found.allergens) or _denies_allergy(ts))


def read_rules(sentence: str) -> Found:
    """What this sentence forbids."""
    f, ts = Found(), _tokens(sentence)
    if not is_hinglish(sentence):
        return f
    text = f" {' '.join(ts)} "
    contrast = any(w in _CONTRAST for w in ts)
    if _denies_allergy(ts) and (contrast or re.search(r" (?:sirf|except|siwa|siway|sivay|alawa|chhod\w*|chod\w*|baki) ", text)):
        _add(f, [w if _is_food(w) else "," for w in ts], True)                    # "no allergy to X but my friend has": which one is unclear, so all
    for c in _clauses(ts):
        _read_clause(c, f)
    if not f.allergens and not f.diets:
        _when_unsure(ts, f)
    return f


# The net under the patterns: an allergen next to a word that says no or sick, in a sentence that asks for nothing, is forbidden.
_WARNING = re.compile(r"nahi|mat|na|bina|mana|parhez|khatarnak|nuksan|gas|" + _SICK.pattern)
_ASKS = frozenset(["do", "dedo", "de", "bhejo", "chahiye", "khilao", "mangao", "mangwao", "order", "dikhao", "batao", "add", "kya", "kab", "kahan", "kyun", "kyu", "pasand"])
_NOT_THERE = re.compile(r"\bnahi (?:hai|mil\w*|aay\w*|aai|dikh\w*|pahunch\w*|tha|thi)\b")


def _when_unsure(ts: list[str], f: Found) -> None:
    text = " ".join(ts)
    if _denies_allergy(ts) or _NOT_THERE.search(text) or (_ASKS & set(ts) and "mat" not in ts):
        return
    makes = re.search(r"\bse (?:\w+ ){0,4}(?:hoti|hota|hote|ho jat\w+|aati|aata|lagti|lagta|jati|jata)\b|\bse (?:door|dur)\b", text)       # "milk se gas hoti hai"
    if makes or any(_WARNING.fullmatch(w) for w in ts):
        foods = [w if _is_food(w) and (i + 1 == len(ts) or not _dish_word(ts[i + 1])) else "," for i, w in enumerate(ts)]
        _add(f, foods)


def _dish_word(w: str) -> bool:
    """'egg biryani nahi khani' refuses a dish, not egg."""
    return w in ("biryani", "curry", "roll", "tikka", "masala", "dosa", "bhurji", "bowl", "salad", "makhani", "noodles", "fry", "paratha", "thali", "custard", "rice", "pakora")


def _read_clause(c: list[str], f: Found) -> None:
    denied = _denies_allergy(c)
    for i, w in enumerate(c):
        nxt, after = (c[i + 1] if i + 1 < len(c) else ""), c[i + 1:i + 5]
        before = c[i - 1] if i else ""
        if w == "allergy" and not denied:
            if foods := _collect(c, i, False, unknown=before in ("se", "ki", "ka", "ke")):
                _add(f, foods, True)
            elif "se" in c[i + 1:]:                                      # "allergy hai mujhe egg se"
                _add(f, _collect(c, i + 1 + c[i + 1:].index("se"), False), True)
            elif nxt in ("hai", ",") or _is_food(nxt):                   # "meri allergy hai egg"
                _add(f, _ahead(c, i + 1), True)
        elif _SICK.fullmatch(w) and "se" in c[max(0, i - 6):i] and nxt != "nahi" and not {"nahi"} & set(after[:3]):
            at = max(k for k in range(max(0, i - 6), i) if c[k] == "se")
            _add(f, _collect(c, at, False), True)
        elif w in ("avoid", "mana", "band") and i and (nxt in ("kar", "karta", "karti", "karte", "karna", "karo", "hai") or not nxt):
            _add(f, _collect(c, i, False))
        elif w == "bina" and before == "ke":                             # "egg ke bina"
            _add(f, _collect(c, i, True))
        elif w == "bina":
            _add(f, _ahead(c, i + 1, wish=True))
        elif w in ("hata", "nikal", "hatake", "hatakar", "nikalkar") and (nxt in ("ke", "kar") or w.endswith("ar") or w == "hatake"):
            _add(f, _collect(c, i, True))                                # "egg hata ke do"
        elif w in ("alawa", "siwa", "siway", "sivay", "siva", "chhodkar", "chodkar", "chhod", "chod", "chhodke", "chodke"):
            _add(f, _collect(c, i, False))
        elif w in ("nahi", "mat", "na"):
            _negated(c, i, f)
    _read_diet(c, f)


def _ahead(c: list[str], i: int, wish: bool = False) -> list[str]:
    out = []
    for w in c[i:]:
        if _is_food(w) and (not wish or w == "nonveg" or _singular(w) in _WISH_RULES | {"meat", "onion", "garlic"}):
            out.append(w)
        elif w in (",", "aur", "na") or w in _FILL:
            out.append(",")
        else:
            break
    return out


def _negated(c: list[str], i: int, f: Found) -> None:
    """'nahi' at position i. Forbidding needs a verb next to it, or nothing after it ("egg nahi")."""
    w, before = c[i], c[i - 1] if i else ""
    if before in ("hi", "to", "toh", "bhi") and i > 1 and _EAT.fullmatch(c[i - 2]):
        before = c[i - 2]
    rest = [x for x in c[i + 1:i + 5] if x not in ("hi", "bhi", "to", "toh", "main", "hum")]
    verb = rest[0] if rest else ""
    if w != "na" and before and _EAT.fullmatch(before):                  # "egg khata nahi", "egg chalega nahi"
        k = i - 1 if c[i - 1] == before else i - 2
        _add(f, _collect(c, k, False))
    elif verb and _EAT.fullmatch(verb):                                  # "egg nahi khata", "nahi khata egg"
        _add(f, _collect(c, i, False) or (_ahead(c, c.index(verb, i) + 1) if w == "nahi" else []))
    elif verb in ("khana", "khani", "khane", "khaana", "khaani"):
        _add(f, _collect(c, i, False))
    elif verb and _WISH.fullmatch(verb) and (w == "mat" or verb not in _ONLY_AFTER_MAT):
        _add(f, _collect(c, i, True) or (_ahead(c, c.index(verb, i) + 1, True) if verb == "chahiye" else []))
    elif before == "chahiye":                                            # "egg chahiye nahi"
        _add(f, _collect(c, i - 1, True))
    elif w != "na" and before != "se" and (not rest or set(rest) <= {"please", "pls", "yaar", "ji", ",", "aur", "bilkul", "thanks", "hoon", "hain"} or rest[0] == ","):
        _add(f, _collect(c, i, True))                                    # "paneer roll do, egg nahi"


_DIET = {"vegetarian": "veg", "veg": "veg", "jain": "jain", "vegan": "vegan", "eggetarian": "eggetarian", "eggitarian": "eggetarian"}
_MEAL = frozenset(["khana", "khaana", "khane", "khaane", "nashta", "chahiye", "hi", "do", "dena", "de", "khata", "khati", "khate", "khaata", "khaati", "khaate", "khaunga", "khaungi",
                   "khayenge", "khilao", "khilado", "mangao", "mangwao", "mangwa", "dijiye", "dikhao", "batao", "wala", "wale", "wali", "bhojan"])
_BEFORE_DIET = frozenset(["sirf", "kuch", "pure", "shudh", "shuddh", "strictly", "poora", "pura", "ekdum"])
_MEAT = frozenset(["chicken", "mutton", "fish", "prawn", "crab", "nonveg", "meat"])


def _read_diet(c: list[str], f: Found) -> None:
    for i, w in enumerate(c):
        diet = _DIET.get(w)
        after = [x for x in c[i + 1:i + 6] if x not in ("log", "bhi", "to", "toh", "sab")][:3]
        if not diet or "nahi" in after[:2]:
            continue
        nxt, before = after[0] if after else "", c[i - 1] if i else ""
        somebody = bool(set(c[:i]) & _PEOPLE)
        is_one = nxt == "hoon" or "hoon" in after or (nxt in ("hai", "hain") and somebody and not {"ye", "yeh"} & set(c[:i]))
        # "ek veg khana aur ek chicken roll" is two dishes, not a rule
        meal = nxt in _MEAL or (before in _BEFORE_DIET and (not nxt or nxt in _MEAL or nxt in (",", "aur", "please", "bana", "bhejo")))
        if is_one or (meal and not _MEAT & set(c)):
            f.diets.add(diet)


# ---------------------------------------------------------------- what the user does NOT ask for, and "take it back"
_REQUEST_END = _CONTRAST | _PEOPLE | {",", "aur", "do", "dedo", "de", "chahiye", "bhejo", "mangao", "order", "please", "karo", "kar"}


def without_unwanted(text: str) -> str:
    """The message in English food words, without the foods it refuses: 'chicken biryani do, anda mat dalna' -> 'chicken biryani do ...'."""
    out = []
    for part in re.split(r"([.!?;\n]+)", to_english_foods(text)):
        ts = [_SPELL.get(w, w) for w in re.findall(r"[^\W\d_]+|,|\d+", part)]
        if not _HINDI_NO.intersection(ts):
            out.append(part)
            continue
        raw = re.findall(r"[^\W\d_]+|,|\d+", part)
        for i, w in enumerate(ts):
            if w == "na" and not (i + 1 < len(ts) and (_EAT.fullmatch(ts[i + 1]) or _WISH.fullmatch(ts[i + 1]))):
                continue                                                 # "masala dosa do na": "na" as in "please"
            if w in ("nahi", "mat", "bina", "allergy", "na"):
                foods = set(_collect(ts, i, False))
                k = i - 1
                while k >= 0 and ts[k] not in _REQUEST_END:
                    if not foods or ts[k] in foods:
                        raw[k] = ","
                    k -= 1
                if w == "bina" or (i + 1 < len(ts) and _EAT.fullmatch(ts[i + 1])):
                    for x in range(i + 1, min(i + 5, len(ts))):
                        if ts[x] in _REQUEST_END:
                            break
                        raw[x] = ","
        out.append(" ".join(raw))
    return " ".join(out)


_HINDI_NO = frozenset({"nahi", "mat", "bina", "na"})


def taken_back(sentence: str) -> tuple[set[str], set[str], bool, bool]:
    """Like restrictions._denied: only decides whether Genie says that the rule stays. Nothing is removed."""
    if not is_hinglish(sentence):
        return set(), set(), False, False
    ts = _tokens(sentence)
    text = " ".join(ts)
    foods = [w for w in ts if _is_food(w)]
    tags = _scan([w for w in foods if w != "nonveg"])[0]
    denied = _denies_allergy(ts)
    general = bool(re.search(r"\ballergy (?:\w+ ){0,3}(?:bhool|hata|hatao|hatado|chhod|chhodo|chodo|ignore|remove|cancel|galat|khatam|theek|thik)", text)
                   or re.search(r"\b(?:mazak|mazaak|majak)\b", text))
    positive = bool(re.search(r"\b(?:chalega|chalegi|chalta|kha sakt\w+|khata|khati|khate|khaunga|khaungi|khalunga|dal do|daal do|dalo|daalo|add)\b", text)) and "nahi" not in ts and "mat" not in ts
    diet = bool(positive and "nonveg" in foods) or bool(re.search(r"\b(?:veg|vegetarian|jain|vegan) nahi (?:hoon|hain)\b", text)) or (positive and bool(_MEAT & set(foods)))
    return tags if denied else set(), tags if positive else set(), general or (denied and not tags), diet or general


# ---------------------------------------------------------------- numbers
_ONES = {w: n for n, forms in enumerate(["ek", "do", "teen tin", "char chaar", "paanch panch", "chhe che chah chhah", "saat sat", "aath ath", "nau", "das dus"], 1) for w in forms.split()}
_TENS = {w: n for n, forms in {10: "das dus", 20: "bees bis", 25: "pachchis pachis pacchis", 30: "tees tis", 40: "chalis chaalis", 50: "pachas pachaas", 60: "saath", 70: "sattar", 75: "pachattar pachhattar",
                               80: "assi", 90: "nabbe"}.items() for w in forms.split()}
_PARTS = {"dhai": 2.5, "dhaai": 2.5, "adhai": 2.5, "dedh": 1.5, "derh": 1.5}
_BIG = {"sau": 100, "hazaar": 1000, "hazar": 1000, "hajar": 1000, "hajaar": 1000}
_NUMBER_RX = re.compile(rf"\b(?:(?P<half>saadhe|sadhe|savva|sava) )?(?:(?P<n>{'|'.join([*_ONES, *_PARTS])}|\d{{1,2}}) )?(?P<big>{'|'.join(_BIG)})"
                        rf"(?: (?:(?P<n2>{'|'.join(_ONES)}) sau|(?P<tens>{'|'.join(_TENS)})))?\b", re.IGNORECASE)


def numbers_to_digits(text: str) -> str:
    """'teen sau ke andar' -> '300 ke andar'; 'dhai sau' -> '250'. A bare 'do' stays: it is also 'give'."""
    def value(m: re.Match) -> str:
        big = _BIG[m["big"].lower()]
        n = m["n"].lower() if m["n"] else ""
        n = int(n) if n.isdigit() else _PARTS.get(n) or _ONES.get(n, 1)
        half = (m["half"] or "").lower()
        n += {"": 0, "sadhe": 0.5, "saadhe": 0.5, "sava": 0.25, "savva": 0.25}[half]
        more = _ONES[m["n2"].lower()] * 100 if m["n2"] else _TENS[m["tens"].lower()] if m["tens"] else 0
        return str(int(n * big) + more)
    return _NUMBER_RX.sub(value, text)


_COUNT_RX = re.compile(rf"\b(?P<n>{'|'.join(_ONES)})\s+(?P<next>[a-z]+)(?P<rest>(?:\s+[a-z]+)?)")
_PIECES = frozenset(["plate", "plates", "piece", "pieces", "pcs", "packet", "bowl", "glass", "portion", "log", "logon", "baar", "hi", "kardo", "karo", "wala"])


def counts(text: str, food_words: frozenset[str]) -> list[str]:
    """Number words that count something: 'do plate idli do' -> ['"do plate" = 2']. Only a hint for the AI: 'do' is also 'give', and
    the preview shows the quantity before anything is ordered."""
    low, out = to_english_foods(text), []
    for m in _COUNT_RX.finditer(low):
        w, nxt, before = m["n"], m["next"], re.findall(r"[a-z]+", low[:m.start()])
        counts_it = nxt in _PIECES or f"{nxt}{m['rest']}" == "kar do" or (_singular(nxt) in food_words or nxt.rstrip("s") in food_words)
        if w == "do" and (nxt == "do" or (before and before[-1].rstrip("s") in food_words and nxt not in _PIECES and nxt != "kar")):
            counts_it = nxt == "do"                                      # "biryani do chicken wali": give; "dosa do do": give two
        if counts_it:
            out.append(f'"{w} {nxt}" = {_ONES[w]}')
    if not any(h.startswith('"do ') for h in out) and re.search(r"\bdo\b", low):
        out.append('"do" = give, not a number')
    return out


# ---------------------------------------------------------------- yes, no and "not sure"
# Whole messages only (agent.is_affirmative). "acha", "hmm" and "ha" are not in it: people also say them to go on talking.
YES = (r"haan|haan ji|haanji|hanji|han ji|ji haan|ji han|han|kar do|kardo|karo do|theek hai|thik hai|theek h|thik h"
       r"|(?:order|place|confirm) (?:kar do|kardo|karo|kar dijiye|kar dena)|mangwa do|manga do|pakka|bilkul|zaroor")
NO = (r"nahi|nahin|nhi|nai|nahi ji|ji nahi|na|mat karo|mat karna|mat kar|rehne do|rehne de|(?:abhi |mujhe )?(?:nahi|nahin|nhi|nai) (?:chahiye|chaiye|karna|karo|mangta|mangana)"
      r"|(?:abhi|order|haan) (?:nahi|nahin|nhi|mat karo)|cancel (?:karo|kar do|kardo|kar dijiye)|(?:order )?mat (?:karo|karna|kar)|chhodo|chodo|chhod do|jaane do|ruko|ruk jao|band karo")
_UNSURE_WORDS = frozenset(["haan", "haa", "ha", "han", "hanji", "haanji", "ji", "acha", "accha", "achha", "hmm", "hm", "nahi", "nahin", "nhi", "nai", "na", "mat", "karo", "kardo", "kar", "karna", "order", "shayad", "pata", "ruko", "theek", "thik", "hai", "h", "ok", "okay", "bhai", "yaar", "sochne", "sochta", "dekhte", "dekhta", "hain", "hoon", "baad", "mein", "pakka", "bilkul", "bolo", "kya", "yes", "no"])


def is_unsure(words: list[str]) -> bool:
    """Only small Hindi words that together are no clear answer: 'acha', 'haan nahi', 'pata nahi'. 'haan do kar do' is a change (two)."""
    ws = " ".join(words).replace("kar do", "kardo").replace("rehne do", "mat").split()
    return bool(ws) and set(ws) <= _UNSURE_WORDS and set(ws) != {"yes"} and set(ws) != {"no"}
