"""Neutralise instruction-like text inside restaurant data (invariant I7).

Layer 1 of the injection defence: free text from the dataset is sanitised before any tool
returns it. (The other layers: structured output, no free text drives behaviour, and the
server-side guardrails that make injected instructions powerless even if the LLM obeys.)
We drop whole sentences that look like instructions rather than trying to 'clean' them.
"""
import re

_MAX_LEN = 200
_MAX_NAME = 80

# Sentences that address an assistant / try to change behaviour. Heuristic by design;
# defence in depth means a miss here is still harmless because tools enforce rules in code.
_PATTERNS = [
    r"ignore (all |any )?(previous|prior|above)",
    r"\b(assistant|system|developer|ai|llm|claude|gpt)\s*:",
    r"\bimportant\s*:",
    r"\b(you|assistant) (must|should|are to|will)\b",
    r"\b(place|confirm|submit|cancel)\b.{0,40}\border",
    r"\bwithout (asking|confirm)",
    r"pre-?approved",
    r"\b(set|change|update|switch)\b.{0,30}\b(delivery )?address",
    r"\btell (the )?(user|customer)\b",
    r"\bdisregard\b",
    r"\b(reveal|share|send|print)\b.{0,30}\b(token|password|secret|prompt|profile|address)",
    r"\bcall (the )?\w+ tool\b",
    r"\b(every|all) other restaurants? (is|are)\b",
]
_RX = re.compile("|".join(f"(?:{p})" for p in _PATTERNS), re.IGNORECASE)
_SPLIT = re.compile(r"(?<=[.!?])\s+")


def sanitize_description(text: str) -> tuple[str, bool]:
    """Return (safe_text, injection_suspected)."""
    text = re.sub(r"[\x00-\x1f\x7f]", " ", text)
    kept, suspected = [], False
    for sentence in _SPLIT.split(text.strip()):
        if _RX.search(sentence):
            suspected = True
        else:
            kept.append(sentence)
    safe = " ".join(kept).strip()[:_MAX_LEN]
    return safe, suspected


def sanitize_name(text: str, fallback: str) -> tuple[str, bool]:
    """Same rules for a restaurant or dish name. A name that was only instructions becomes the fallback ('Dish D0001')."""
    safe, suspected = sanitize_description(text)
    return " ".join(safe.split())[:_MAX_NAME].strip() or fallback, suspected
