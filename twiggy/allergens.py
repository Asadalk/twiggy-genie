"""The ONE place that turns allergy words into allergens (I2). Pure functions, no I/O.

People write 'tree_nuts', 'cashews', 'dairy products', 'allergic to ghee' or 'peanut, dairy'. All of it
must end up as the dataset's tags, because a word we fail to recognise cannot block a tagged dish.
The same vocabulary also reads dish NAMES, for dishes whose tags are incomplete.
Two kinds of words are left over, and both are kept as they are (`unverifiable`, every order needs a second yes):
  * foods we know but the dataset has no label for ('sesame', NO_LABEL): dishes naming them are blocked;
  * words we do not recognise at all ('xyzzy'): they may be any allergen, so every dish with ANY allergen
    label is blocked (`unrecognised`). When unsure we block. We only SUGGEST what was meant: guessing
    would be dangerous, 'mustard' is one letter away from 'custard'.
"""
import difflib
import re
import unicodedata
from functools import lru_cache

# What the dataset tags dishes with.
KNOWN_ALLERGENS = frozenset({"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"})

_TREE_NUTS = ("almond", "cashew", "walnut", "pistachio", "hazelnut", "pecan", "macadamia", "brazil",
              "chestnut", "pine")
# allergen(s) -> words and phrases, singular. One word may mean several allergens.
_WORDS: dict[tuple[str, ...], tuple[str, ...]] = {
    ("peanut",): ("peanut", "pea nut", "peanut butter", "groundnut", "ground nut", "monkey nut",
                  "moongphali", "mungfali", "mungphali", "moongfali", "singdana", "arachis", "penut", "peanutt", "peanat", "pnut",
                  "मूंगफली"),
    ("tree_nut",): ("tree nut", "treenut", "badam", "kaju", "akhrot", "pista", "marzipan", "praline",
                    "almond milk", "cashew milk", "almond butter", "cashew butter",
                    "badaam", "cashewnut", "casew", "cashe", "cashu", "almnd", "allmond", "wallnut", "pistacio", "filbert",
                    "काजू", "बादाम",
                    *(w for w in _TREE_NUTS if w not in ("brazil", "pine")), *(f"{w} nut" for w in _TREE_NUTS)),
    ("peanut", "tree_nut"): ("nut", "mixed nut", "dry fruit", "nutz"),
    ("peanut", "soy"): ("legume", "pulse", "bean"),              # the family both belong to
    ("dairy",): ("dairy", "milk", "cow milk", "lactose", "cheese", "butter", "ghee", "curd", "yogurt",
                 "yoghurt", "paneer", "cream", "ice cream", "whey", "casein", "khoya", "mawa", "buttermilk",
                 "butter milk", "dahi", "doodh", "malai", "rasmalai", "lassi", "custard", "diary", "dairi", "dary",
                 "dairry", "milc", "mlik", "panir", "panneer", "cheez", "chese", "mozzarella", "cheddar", "parmesan", "lactos", "yogurth",
                 "butterfat", "raita", "rabri", "kheer", "दूध", "दही", "घी", "पनीर"),
    ("gluten",): ("gluten", "wheat", "whole wheat", "flour", "wheat flour", "maida", "atta", "semolina",
                  "sooji", "suji", "rava", "barley", "rye", "malt", "celiac", "coeliac", "seitan", "bread",
                  "roti", "naan", "chapati", "chapatti", "paratha", "kulcha", "pasta", "biscuit", "batter", "dough", "couscous", "spelt", "oat",
                  "glutin", "glutten", "gluton", "weat", "wheet", "गेहूं", "मैदा", "आटा"),
    ("soy",): ("soy", "soya", "soybean", "soyabean", "soy bean", "soya bean", "soy sauce", "soya sauce",
               "soy milk", "soya milk", "soja", "soi", "tofu", "edamame", "tempeh", "miso"),
    ("egg",): ("egg", "egg white", "egg yolk", "yolk", "albumen", "albumin", "mayonnaise", "mayo", "omelette",
               "omelet", "anda", "egs", "eg", "meringue", "अंडा"),
    ("shellfish",): ("shellfish", "shell fish", "prawn", "shrimp", "crab", "lobster", "crayfish", "crustacean",
                     "mollusc", "mollusk", "oyster", "mussel", "clam", "scallop", "squid", "calamari", "jhinga", "shelfish", "shrim", "prwan", "prawan", "झींगा"),
    ("fish",): ("fish", "tuna", "salmon", "anchovy", "sardine", "cod", "mackerel", "machli", "machhli", "मछली"),
    ("fish", "shellfish"): ("seafood", "sea food"),
}
VOCABULARY = {phrase: frozenset(tags) for tags, phrases in _WORDS.items() for phrase in phrases}
_MAX_WORDS = max(len(p.split()) for p in VOCABULARY)
# words around an allergen that carry no meaning for us
_FILLER = frozenset(["allergy", "allergic", "allergen", "intolerance", "intolerant", "intolerent", "sensitive", "sensitivity", "product", "item", "based", "free", "to", "any", "all", "the", "a", "an", "of", "i", "am", "im", "have", "my", "no", "not", "non", "severe", "severely", "mild", "strong", "disease", "roasted", "raw", "fresh", "oil", "powder", "protein", "food", "stuff", "and", "containing", "contain", "with", "in", "is", "are", "very", "please", "allergies"])
_NEGATIONS = frozenset({"no", "not", "non", "none", "nothing", "without", "zero"})
# Foods people are allergic to that the dataset has no label for. Knowing them matters: they are NOT a misspelt label.
NO_LABEL = frozenset(["sesame", "til", "mustard", "celery", "lupin", "lupine", "corn", "maize", "coconut", "nutmeg", "butternut", "garlic", "onion", "tomato", "potato", "brinjal", "eggplant", "aubergine", "mushroom", "okra", "banana", "mango", "lemon", "lime", "orange", "citrus", "apple", "strawberry", "berry", "blueberry", "raspberry", "kiwi", "pineapple", "papaya", "peach", "plum", "cherry", "grape", "melon", "watermelon", "avocado", "jackfruit", "guava", "fig", "date", "chicken", "mutton", "beef", "pork", "lamb", "meat", "rice", "millet", "quinoa", "buckwheat", "jowar", "bajra", "ragi", "chickpea", "chana", "gram", "besan", "lentil", "dal", "rajma", "pea", "spinach", "capsicum", "pepper", "bell", "black", "red", "green", "white", "yellow", "chilli", "chili", "chile", "ginger", "turmeric", "cinnamon", "cardamom", "clove", "cumin", "jeera", "coriander", "parsley", "cilantro", "mint", "basil", "fenugreek", "methi", "saffron", "asafoetida", "hing", "tamarind", "vanilla", "fennel", "spice", "sugar", "jaggery", "honey", "salt", "vinegar", "msg", "ajinomoto", "monosodium", "glutamate", "sulphite", "sulfite", "sulphur", "sulfur", "dioxide", "nitrate", "benzoate", "preservative", "additive", "food", "colour", "color", "dye", "artificial", "sweetener", "aspartame", "coffee", "tea", "chocolate", "cocoa", "caffeine", "alcohol", "wine", "beer", "gelatin", "gelatine", "yeast", "latex", "pollen", "carob", "carrot", "beetroot", "cucumber", "pumpkin", "squash", "cauliflower", "cabbage", "broccoli", "radish", "sunflower", "poppy", "seed", "chia", "flax", "linseed", "fruit", "vegetable", "root", "leaf"])
_NONE = frozenset({"none", "nil", "na", "n/a", "nothing", "no", "-", "none known"})
_VOCAB_WORDS = frozenset(w for p in VOCABULARY for w in p.split()) | _FILLER | NO_LABEL
# phrases written without the space: 'cashewnut', 'eggwhite', 'peanutbutter'
_GLUED = {p.replace(" ", ""): p for p in VOCABULARY}
_PARTS = {**_GLUED, **{w: w for w in _FILLER | NO_LABEL if len(w) >= 3}}


def _forms(word: str) -> list[str]:
    """The word and its possible singulars: 'cashews' -> cashew, 'anchovies' -> anchovy."""
    out = [word]
    if word.endswith("s") and len(word) > 3:
        out.append(word[:-1])
        if word.endswith("es"):
            out.append(word[:-2])
        if word.endswith("ies"):
            out.append(word[:-3] + "y")
    return out


def _singular(word: str) -> str:
    return next((f for f in _forms(word) if f in _VOCAB_WORDS), word)


@lru_cache(maxsize=2048)
def _split_compound(word: str) -> tuple[str, ...] | None:
    """'milkproducts' -> (milk, products), using the fewest known parts of 3+ letters; None if a part is unknown."""
    if len(word) > 60:
        return None
    best: list[tuple[str, ...] | None] = [()] + [None] * len(word)
    for end in range(3, len(word) + 1):
        for start in range(end - 2):
            part = next((f for f in _forms(word[start:end]) if f in _PARTS), None)
            if best[start] is not None and part and (best[end] is None or len(best[start]) + 1 < len(best[end])):
                best[end] = (*best[start], _PARTS[part])
    return best[-1]


def _known(word: str) -> list[str]:
    """One written word -> words we know, or the word itself."""
    single = _singular(word)
    if single in _VOCAB_WORDS:
        return [single]
    # joined back into words, so 'peanutbutter' is read exactly like 'peanut butter' (peanut, not dairy)
    return [w for part in _split_compound(word) or (single,) for w in part.split()]


def _scan(words: list[str]) -> tuple[set[str], list[list[str]]]:
    """Returns (allergens, runs of words we do not know)."""
    phrases, unknown = _phrases(words)
    return tags_of(phrases), unknown


def tags_of(phrases) -> set[str]:
    """'cashew' -> tree_nut. A word that is not in the vocabulary stands for itself."""
    return {t for p in phrases for t in VOCABULARY.get(p, (p,))}


def _phrases(words: list[str]) -> tuple[set[str], list[list[str]]]:
    """Longest vocabulary phrase first ('peanut butter' is peanut, not dairy).
    Returns (the phrases as in the vocabulary, runs of words we do not know)."""
    words = [k for w in words for k in _known(w)]
    hits: set[str] = set()
    unknown: list[list[str]] = [[]]
    i = 0
    while i < len(words):
        for n in range(min(_MAX_WORDS, len(words) - i), 0, -1):
            phrase = " ".join(words[i:i + n])
            if phrase in VOCABULARY:
                hits.add(phrase)
                unknown.append([])
                i += n
                break
        else:
            if words[i] not in _FILLER:
                unknown[-1].append(words[i])
            i += 1
    return hits, [u for u in unknown if u]


def _split_words(text: str) -> list[str]:
    # drop punctuation only: letters of every script must survive so an unknown word is never lost
    return re.sub(r"[\s_\-–—'’\".()\[\]!?:*]+", " ", text).split()


def normalize_allergens(raw: list[str] | tuple[str, ...] | frozenset[str]) -> frozenset[str]:
    """Free text -> dataset tags, plus unknown words unchanged. Safe to apply twice."""
    out: set[str] = set()
    for entry in raw:
        text = unicodedata.normalize("NFKC", entry or "").casefold().strip()
        if text in _NONE:
            continue
        for piece in re.split(r"[,;/|&+\n]|\band\b|\bor\b", text):
            words = _split_words(piece)
            hits, unknown = _scan(words)
            if words and not hits and not unknown and not _NEGATIONS & set(words):
                unknown = [words]                     # only filler, e.g. 'all' or 'severe': they meant something
            out |= hits
            out |= {"_".join(u) for u in unknown}
    return frozenset(out)


def allergens_in_name(dish_name: str) -> set[str]:
    """Allergens a dish name implies ('Kadai Paneer' -> dairy). Used only to block more, never less."""
    return _scan(re.findall(r"[a-z]+", dish_name.lower()))[0]


def names_unknown(dish_name: str, unknown: str) -> bool:
    """Does the dish name contain this unknown allergen ('lemons' vs 'Lemon Rice')?"""
    name = dish_name.casefold()
    return any(form in name for word in unknown.split("_") if len(word) > 2 for form in _forms(word))


def unrecognised(allergens: frozenset[str]) -> list[str]:
    """Words that are neither a label, nor fish, nor a food we know has no label: they could mean anything."""
    return sorted(a for a in allergens - KNOWN_ALLERGENS - {"fish"}
                  if not all(_singular(w) in NO_LABEL for w in a.split("_")))


def suggestion(word: str) -> str | None:
    """'chesee' -> 'dairy': shown as a question, never used to decide."""
    close = difflib.get_close_matches(word, [w for w in _GLUED if len(w) > 3], n=1, cutoff=0.75)
    return " or ".join(sorted(VOCABULARY[_GLUED[close[0]]])).replace("_", " ") if close else None


def unverifiable(allergens: frozenset[str]) -> list[str]:
    """User allergens the dataset has no tag for, so no dish can be proven free of them (includes fish)."""
    return sorted(allergens - KNOWN_ALLERGENS)
