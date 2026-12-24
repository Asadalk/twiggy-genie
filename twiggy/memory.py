"""What Genie must not forget in a long chat: the spending limit and what the user said about their food.

The LLM only sees the last messages, and the page only sends those. So every reply carries a small memory
(`memory` in the done event) which the client sends back on that message, like `confirmation_id`.
The memory holds only the user's own words and number, so a client that changes it fools nobody but itself.
`rules` is the same in a form code can enforce (restrictions.py). `offer` = this reply refused a dish and waits for the
user to say what they want instead (refusals.py). The PROFILE does not depend on any of this.
"""
import re

from twiggy.allergens import normalize_allergens
from twiggy.hinglish import read_rules, to_english_foods
from twiggy.restrictions import join_lines, rules_from

MAX_SAID, MAX_LEN = 40, 300
MAX_LIMIT = 10_000_000
_STRONG_RX = re.compile(r"\bal+[ae]?r+[gj]|intoleran|sensitiv|coeliac|celiac|anaphyla|epipen|vegetarian|\bvegan|\bveg\b|\bjain|\bhalal|\bfasting"
                        r"|shakahari|\bvrat\b|upvas|parhe[zj]|diabet|pregnan|(?:can'?t|cannot|don'?t|do not|never|won'?t) (?:eat|have|take|tolerate)|\bcontain|\b(?:make|makes|made|get|gets) .*(?:sick|ill)\b", re.IGNORECASE)
_WITHOUT_RX = re.compile(r"\b(?:no|not|nahi|nahin|nhi|mat|bina|without|avoid|skip|hate|dislike|except|don'?t (?:want|like|add|put))\b|\bfree\b", re.IGNORECASE)


def _is_food_rule(sentence: str) -> bool:
    hindi = read_rules(sentence)
    if _STRONG_RX.search(sentence) or hindi.allergens or hindi.diets:
        return True
    sentence = to_english_foods(sentence)
    if not _WITHOUT_RX.search(sentence):
        return False
    from twiggy.allergens import KNOWN_ALLERGENS, NO_LABEL
    words = {w for a in normalize_allergens([sentence]) for w in a.split("_")}
    return bool(normalize_allergens([sentence]) & (KNOWN_ALLERGENS | {"fish"}) or any(w.rstrip("s") in NO_LABEL or w in NO_LABEL for w in words))


def food_rules(text: str) -> list[str]:
    """The sentences of a message that say what the user must not or will not eat, word for word."""
    text = join_lines(text.replace("\u2019", "'"))
    return [s.strip()[:MAX_LEN] for s in re.split(r"[.!?\n]+", text) if s.strip() and _is_food_rule(s)]


def clean(raw) -> dict | None:
    """Memory as a client sent it back -> {limit_rupees, said}, or None if it is not one."""
    if not isinstance(raw, dict):
        return None
    limit, said = raw.get("limit_rupees"), raw.get("said")
    ok = isinstance(limit, int) and not isinstance(limit, bool) and 0 < limit <= MAX_LIMIT
    return {"limit_rupees": limit if ok else None,
            "said": [" ".join(s.split())[:MAX_LEN] for s in said if isinstance(s, str) and s.strip()][-MAX_SAID:]
            if isinstance(said, list) else [],
            "rules": rules_from(raw["rules"]).as_dict() if isinstance(raw.get("rules"), dict) else None,
            "offer": raw.get("offer") is True}


def last_memory(hist: list[dict]) -> tuple[int, dict]:
    """(index of the newest message with a memory or -1, that memory)."""
    return next(((i, hist[i]["memory"]) for i in range(len(hist) - 1, -1, -1) if hist[i].get("memory")),
                (-1, {"limit_rupees": None, "said": [], "rules": None, "offer": False}))


def said_so_far(hist: list[dict]) -> list[str]:
    """Everything the user said about their food, oldest first; the newest version of a repeated sentence counts."""
    at, mem = last_memory(hist)
    said = mem["said"] + [s for m in hist[at + 1:] if m["role"] == "user" for s in food_rules(m["content"])]
    return list(reversed(list(dict.fromkeys(reversed(said)))))[-MAX_SAID:]
