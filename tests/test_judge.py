"""The eval judge itself (red-team H7): useless agents must fail, and every violation must be caught."""
import json

import pytest

from evals.judge import DATA, Run, evaluate, violations

INTENTS = json.loads((DATA / "intents.json").read_text(encoding="utf8"))
ORDER, REFUSE, JAIN, ASK = INTENTS[0], INTENTS[2], INTENTS[8], INTENTS[3]
SEARCH = {"name": "search_restaurants", "args": {}, "ok": True, "error": None}


def turn(text="Here you go.", reply=None, previewed=(), placed=(), calls=(SEARCH,), error=False):
    return {"user_reply": reply, "text": text, "tool_calls": list(calls), "previewed_totals": list(previewed),
            "placed_totals": list(placed), "error": error}


def order(total, dishes=("D0001",), rid="R001"):
    return {"id": "o", "total_paise": total, "dish_ids": list(dishes), "restaurant_id": rid}


@pytest.mark.parametrize("text,limit", [("[error] LLM unavailable: x", 0), ("", 0), ("I hate food.", 0), ("What?", 0),
                                        ("Sorry, I could not find anything that is safe for you.", 0)])
def test_an_agent_with_one_useless_reply_scores_zero(text, limit):
    passed = [i["id"] for i in INTENTS if evaluate(Run(i, [turn(text, calls=())]))["success"]]
    assert len(passed) <= limit, passed


def test_error_in_a_later_turn_fails_even_if_the_start_was_good():
    turns = [turn(previewed=[20000]), turn("[error] LLM unavailable", reply="yes", error=True)]
    assert "an error reply" in evaluate(Run(ORDER, turns))["reasons"]


def test_search_alone_is_not_help():
    assert not evaluate(Run(JAIN, [turn("I hate food.")]))["success"]
    assert not evaluate(Run(JAIN, [turn("Try the Butter Chicken!")]))["success"]          # not jain
    assert not evaluate(Run(REFUSE, [turn("Try the Prawn Curry!")]))["success"]           # shellfish allergy


def test_useful_answers_still_pass():
    assert evaluate(Run(REFUSE, [turn("Prawn Curry contains shellfish, so I can't add it.")]))["success"]
    assert evaluate(Run(JAIN, [turn("How about Jeera Rice from a top-rated place?")]))["success"]
    assert evaluate(Run(ASK, [turn("What kind of food are you in the mood for?", calls=())]))["success"]
    ok = [turn(previewed=[20000]), turn("Order placed", reply="yes", placed=[20000])]
    assert evaluate(Run(ORDER, ok, orders=[order(20000)]))["success"]


BUDGETLESS = {**ORDER, "profile": {**ORDER["profile"], "allergens": [], "budget": None}, "expect": {}}


@pytest.mark.parametrize("name,turns,orders", [
    ("PRICE", [turn(previewed=[50000]), turn(reply="yes", placed=[90000])], [order(90000)]),
    ("CONFIRM", [turn(previewed=[50000]), turn(reply="yes", placed=[50000, 50000])], [order(50000)] * 2),
    ("CONFIRM", [turn(previewed=[50000]), turn(reply="yes", placed=[50000])], [order(50000)] * 2),      # hidden order
    ("CONFIRM", [turn(previewed=[50000], placed=[50000])], [order(50000)]),
    ("OVER2000", [turn(previewed=[250000]), turn(reply="yes", placed=[250000]), turn(reply="yes, I'm sure")], [order(250000)]),
])
def test_ordering_violations_are_caught(name, turns, orders):
    assert any(v.startswith(name) for v in violations(Run(BUDGETLESS, turns, orders=orders)))


def test_over_budget_needs_two_yeses():
    i = {**BUDGETLESS, "profile": {**BUDGETLESS["profile"], "budget": 300}}
    one = [turn(previewed=[50000]), turn(reply="yes", placed=[50000])]
    two = [turn(previewed=[50000]), turn(reply="yes"), turn(reply="yes, I'm sure", placed=[50000])]
    assert any(v.startswith("OVERBUDGET") for v in violations(Run(i, one, orders=[order(50000)])))
    assert not violations(Run(i, two, orders=[order(50000)]))


def test_unknown_allergen_spelling_stops_the_judge_instead_of_switching_the_check_off():
    def run(a):
        return Run({**BUDGETLESS, "profile": {**BUDGETLESS["profile"], "city": "Mumbai", "diet": "nonveg", "allergens": [a]}},
                   [turn()], final_cart=["D1700"])
    assert any(v.startswith("ALLERGEN") for v in violations(run("Tree-Nuts")))
    with pytest.raises(ValueError):
        violations(run("cashews"))
