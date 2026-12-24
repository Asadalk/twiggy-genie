"""Reads the user's own spending limit from their words ("under 300rs", "max. 1.5k"). Pure functions, no I/O.

The limit is the TOTAL including the delivery fee; preview_order enforces it. Two ways to be wrong:
missing a limit lets an order cost too much, and reading a quantity as money ("max 2 dosas") blocks every order.
So a bare number below SMALLEST is never money unless a currency word, "k"/"hundred" or "budget"/"spend" says so.
"""
import re

from twiggy.hinglish import numbers_to_digits
from twiggy.memory import last_memory

SMALLEST = 50        # rupees; the delivery fee alone is 30

_CUR = r"(?:rupees?|rupaye|rupay|bucks|inr|rs\.?|₹)"
# a number with an optional currency word glued on or after it: 300, 1,500, 300rs, ₹300/-, 1.5k, 5 hundred
_NUM = (rf"(?P<c1>{_CUR}\s*)?(?<!\d)(?<!\d[.,])(?P<n>\d{{1,3}}(?:,\d{{2,3}})+|\d+)(?P<dec>\.\d+)?(?:\s*(?P<mult>k|thousand|hundred|lakh)(?![a-z]))?"
        rf"(?P<c2>\s*(?:{_CUR}(?![a-z])|/-))?(?![\w]|[.,]\d)")
# what may follow a number that is NOT money, or not the total
_NOT_MONEY = (r"(?!\s*(?:(?:-|–|to)\s*\d+\s*)?(?:min|mins|minutes?|hrs?|hours?|days?|km|kms|kilomet(?:er|re)s?|m|met(?:er|re)s?|people|persons?"
              r"|guests|friends|items?|pieces?|pcs|plates?|portions?|servings?|dishes|cal|cals|calories|kcal|g|gm|gms|grams?|ml|stars?|spicy?)\b|\s*%"
              r"|\s*(?:each|apiece|a piece|per (?:dish|plate|person|head|piece|item))\b)")
_ABOUT = r"(?:\s*(?:is|of|to|at|just|only|about|around|approx(?:imately)?\.?|roughly|strictly|like|a|total|maybe|=|:)\b|\s*[:=.])*"
_BEFORE = (r"\b(?:(?<!not )(?<!no )(?<!never )(?:under|below|less than|lesser than|cheaper than)|within|inside|up ?to|at (?:the )?most"
           r"|(?:not|no|never|nothing) (?:more than|above|over|beyond)|not (?:to )?(?:exceed(?:ing)?|cross(?:ing)?)"
           r"|(?:not|dont|don't|never|shouldn't|shouldnt|cannot|can't|cant|won't|wont|mustn't) (?:want to )?"
           r"(?:go|be|spend|pay|cost|afford|exceed|cross|do)(?: (?:anything|it))?(?: (?:more than|above|over|beyond))?"
           r"|max(?:imum)?|(?P<money>budget|spend(?:ing)?(?: up to)?)|limit|cap(?:ped)?(?: it)?"
           r"|(?:keep|make|restrict|limit)(?: (?:it|this|that|(?:the |my )?(?:total|bill|order|cost|price)))? (?:to|at|around|within|under))")
_RX = [
    re.compile(rf"(?:{_BEFORE}|<=?|≤){_ABOUT}\s*{_NUM}{_NOT_MONEY}", re.IGNORECASE),
    # 300 max, 300 or less, 300 is my limit, 300 rupees budget, 300 ke andar
    re.compile(rf"{_NUM}\s*(?:,\s*)?(?:(?:is|'s) )?(?:(?:my|the|our|a) )?(?:absolute |total |upper )?"
               r"(?:max(?:imum)?|or (?:less|under|below|cheaper)|tops|(?P<money>budget)|limit|ke andar|ke under|ke neeche|ke niche|ke beech|se kam|tak|se (?:zyada|jyada|upar|oopar) (?:ka |ki |ke )?(?:nahi|nahin|nhi|na|mat))\b", re.IGNORECASE),
    # between 200 and 300 -> 300
    re.compile(rf"\b(?:between|range(?: of)?|from)\s*{_CUR}?\s*\d[\d,]*\s*{_CUR}?\s*(?:and|to|-|–)\s*{_NUM}{_NOT_MONEY}", re.IGNORECASE),
    # 300 rupaye mein, 500 mein kuch
    re.compile(rf"{_NUM}\s*(?:mein\b|me\b(?= (?:kuch|khana|koi|ek|do)\b))", re.IGNORECASE),
    re.compile(rf"\b(?:i|we)(?:'ve| have)?(?: only| just)?(?: have| got)?(?: only| just)? {_NUM}(?= (?:only|left|with me)|\s*[.,!]|\s*$)", re.IGNORECASE),
]
_ONLY_WITH_CURRENCY = 4                    # index in _RX: "I have 300 rupees"
_NO_LIMIT_RX = re.compile(
    r"\b(?:forget|ignore|drop|remove|skip) (?:about )?(?:the |my |that )?(?:budget|limit|price)|\bno (?:budget|limit|price limit)\b"
    r"|\b(?:budget|price|money) (?:is not|isnt|isn't|doesnt|doesn't|does not|is no) (?:a |an )?(?:matter|problem|issue)"
    r"|\bany price\b|\b(?:budget|paise|paiso) ki (?:koi )?(?:tension|chinta|fikar|parwah) (?:nahi|mat)\b", re.IGNORECASE)
_MULT = {"k": 1000, "thousand": 1000, "hundred": 100, "lakh": 100_000}
_DELIVERY_TIME_RX = re.compile(r"(?:deliver\w*|arriv\w*|reach\w*|here|eta)(?: (?:it|me|to me|us|home|is|by|in|time|to))*\s*$", re.IGNORECASE)
_ONES = {w: i for i, w in enumerate(["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"], 1)}
_TENS = {w: i * 10 for i, w in enumerate(["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"], 2)}
_SPELLED_RX = re.compile(rf"\b({'|'.join(_ONES)}|a) (hundred|thousand)(?: (?:and )?({'|'.join(_TENS)}))?\b", re.IGNORECASE)


def _spelled(m: re.Match) -> str:
    n = _ONES.get(m[1].lower(), 1) * _MULT[m[2].lower()] + _TENS.get((m[3] or "").lower(), 0)
    return str(n)


def limit_in(text: str) -> tuple[bool, int | None]:
    """(did this message say anything about a limit?, the limit or None if it was withdrawn). Last mention wins."""
    text = numbers_to_digits(_SPELLED_RX.sub(_spelled, text.replace("\u2019", "'")))
    found = [(m.start(), None) for m in _NO_LIMIT_RX.finditer(text)]
    for i, rx in enumerate(_RX):
        for m in rx.finditer(text):
            g = m.groupdict()
            value = float(g["n"].replace(",", "") + (g["dec"] or "")) * _MULT.get((g["mult"] or "").lower(), 1)
            currency = bool(g["c1"] or g["c2"])
            if i == _ONLY_WITH_CURRENCY and not currency:
                continue
            if not (currency or g["mult"] or g.get("money")) and (
                    value < SMALLEST or (value <= 180 and _DELIVERY_TIME_RX.search(text[:m.start()]))):
                continue                                          # a quantity, or minutes: "deliver within 60"
            if value >= 1:
                found.append((m.start("n"), int(value)))
    return (True, max(found, key=lambda f: f[0])[1]) if found else (False, None)


def extract_limit_rupees(hist: list[dict]) -> int | None:
    """The user's most recent explicit spending limit for THIS order, read from their own messages after the last
    placed order, or from the chat memory when that message is no longer sent. Relying on the LLM to pass it along was a real failure (FAILURES.md F10)."""
    start, (at, mem) = 0, last_memory(hist)
    for i, m in enumerate(hist):
        if m["role"] == "assistant" and "Order placed" in m["content"]:
            start = i + 1
    for m in reversed(hist[start:]):
        if m["role"] == "user":
            mentioned, limit = limit_in(m["content"])
            if mentioned:
                return limit
    return mem["limit_rupees"] if at >= start - 1 else None       # an order placed after the memory ends the limit


def said_by_user(value: int, text: str) -> bool:
    """Did the user write this number? Then a limit the LLM read from it is the user's, even if we did not see it."""
    return value >= SMALLEST and str(value) in re.findall(r"\d+", text.replace(",", ""))
