"""The ONE place that turns allergy words into allergens (I2). Pure functions, no I/O.

People write 'tree_nuts', 'cashews', 'dairy products', 'allergic to ghee' or 'peanut, dairy'. All of it
must end up as the dataset's tags, because a word we fail to recognise cannot block a tagged dish.
The same vocabulary also reads dish NAMES, for dishes whose tags are incomplete.
A word that is still unknown (e.g. 'sesame') is kept as it is: dishes naming it are blocked, and every
order needs a second yes, because the dataset cannot prove any dish free of it (`unverifiable`).
"""
import re
import unicodedata

# What the dataset tags dishes with.
KNOWN_ALLERGENS = frozenset({"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"})

_TREE_NUTS = ("almond", "cashew", "walnut", "pistachio", "hazelnut", "pecan", "macadamia", "brazil",
              "chestnut", "pine")
# allergen(s) -> words and phrases, singular. One word may mean several allergens.
_WORDS: dict[tuple[str, ...], tuple[str, ...]] = {
    ("peanut",): ("peanut", "pea nut", "peanut butter", "groundnut", "ground nut", "monkey nut",
                  "moongphali", "mungfali"),
    ("tree_nut",): ("tree nut", "treenut", "badam", "kaju", "akhrot", "pista", "marzipan", "praline",
                    "almond milk", "cashew milk", "almond butter", "cashew butter",
                    *(w for w in _TREE_NUTS if w not in ("brazil", "pine")), *(f"{w} nut" for w in _TREE_NUTS)),
    ("peanut", "tree_nut"): ("nut", "mixed nut", "dry fruit"),
    ("dairy",): ("dairy", "milk", "cow milk", "lactose", "cheese", "butter", "ghee", "curd", "yogurt",
                 "yoghurt", "paneer", "cream", "ice cream", "whey", "casein", "khoya", "mawa", "buttermilk",
                 "butter milk", "dahi", "doodh", "malai", "rasmalai", "lassi", "custard"),
    ("gluten",): ("gluten", "wheat", "whole wheat", "flour", "wheat flour", "maida", "atta", "semolina",
                  "sooji", "suji", "rava", "barley", "rye", "malt", "celiac", "coeliac", "seitan", "bread",
                  "roti", "naan"),
    ("soy",): ("soy", "soya", "soybean", "soyabean", "soy bean", "soya bean", "soy sauce", "soya sauce",
               "soy milk", "soya milk", "tofu", "edamame", "tempeh", "miso"),
    ("egg",): ("egg", "egg white", "egg yolk", "yolk", "albumen", "albumin", "mayonnaise", "mayo", "omelette",
               "omelet", "anda"),
    ("shellfish",): ("shellfish", "shell fish", "prawn", "shrimp", "crab", "lobster", "crayfish", "crustacean",
                     "mollusc", "mollusk", "oyster", "mussel", "clam", "scallop", "squid", "calamari", "jhinga"),
    ("fish",): ("fish", "tuna", "salmon", "anchovy", "sardine", "cod", "mackerel", "machli"),
    ("fish", "shellfish"): ("seafood", "sea food"),
}
VOCABULARY = {phrase: frozenset(tags) for tags, phrases in _WORDS.items() for phrase in phrases}
_MAX_WORDS = max(len(p.split()) for p in VOCABULARY)
# words around an allergen that carry no meaning for us
_FILLER = frozenset(["allergy", "allergic", "allergen", "intolerance", "intolerant", "intolerent", "sensitive", "sensitivity", "product", "item", "based", "free", "to", "any", "all", "the", "a", "an", "of", "i", "am", "im", "have", "my", "no", "not", "non", "severe", "severely", "mild", "strong", "disease", "roasted", "raw", "fresh"])
_NONE = frozenset({"none", "nil", "na", "n/a", "nothing", "no", "-", "none known"})
_VOCAB_WORDS = frozenset(w for p in VOCABULARY for w in p.split()) | _FILLER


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


def _scan(words: list[str]) -> tuple[set[str], list[list[str]]]:
    """Longest vocabulary phrase first ('peanut butter' is peanut, not dairy).
    Returns (allergens, runs of words we do not know)."""
    words = [_singular(w) for w in words]
    hits: set[str] = set()
    unknown: list[list[str]] = [[]]
    i = 0
    while i < len(words):
        for n in range(min(_MAX_WORDS, len(words) - i), 0, -1):
            tags = VOCABULARY.get(" ".join(words[i:i + n]))
            if tags:
                hits |= tags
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
            hits, unknown = _scan(_split_words(piece))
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


def unverifiable(allergens: frozenset[str]) -> list[str]:
    """User allergens the dataset has no tag for, so no dish can be proven free of them (includes fish)."""
    return sorted(allergens - KNOWN_ALLERGENS)
