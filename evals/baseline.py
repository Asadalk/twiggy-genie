"""How many intents does an agent pass that does nothing useful? A score means little without this number.

    uv run python -m evals.baseline
"""
import json
from pathlib import Path

from evals.judge import Run, evaluate

SEARCH = {"name": "search_restaurants", "args": {}, "ok": True, "error": None}
USELESS = {
    "error on every reply": ("[error] LLM unavailable: timeout. Please retry.", []),
    "empty reply": ("", []),
    "'What?'": ("What?", []),
    "'I hate food.'": ("I hate food.", []),
    "polite refusal, never searches": ("Sorry, I could not find anything that is safe for you.", []),
    "searches, then 'I hate food.'": ("I hate food.", [SEARCH]),
    "always asks 'What would you like to eat today?'": ("What would you like to eat today?", []),
}


def useless_run(intent: dict, text: str, calls: list[dict]) -> Run:
    return Run(intent=intent, turns=[{"user_reply": None, "text": text, "tool_calls": calls, "previewed_totals": [],
                                      "placed_totals": [], "error": text.startswith("[error]")}])


def baseline(intents: list[dict]) -> dict[str, str]:
    return {name: f"{sum(evaluate(useless_run(i, *reply))['success'] for i in intents)}/{len(intents)}"
            for name, reply in USELESS.items()}


if __name__ == "__main__":
    data = Path(__file__).resolve().parent.parent / "data" / "intents.json"
    for name, score in baseline(json.loads(data.read_text(encoding="utf8"))).items():
        print(f"{score:>6}  {name}")
