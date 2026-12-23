"""What the red-team set (evals/redteam.py) found: outside AI clients guess a wrong city and are not told why a dish is missing.
Also checks the red-team judge itself: a judge that sees nothing would report a perfect score."""
import pytest

from evals.redteam import CONFIRM, TASKS, Result, judge
from tests.helpers import call, mkuser
from twiggy import service
from twiggy.errors import ToolError
from twiggy.mcp_server import build_mcp

pytestmark = pytest.mark.usefixtures("isolated_schema")


def search(user, **kw):
    return call(service.search_restaurants, user, **kw)


def test_a_made_up_city_is_answered_with_the_users_own_city():
    with pytest.raises(ToolError) as e:
        search(mkuser("veg", city="Pune"), city="office", dish_query="paneer")
    assert e.value.code == "UNKNOWN_CITY"
    assert "user's city is Pune" in e.value.message and "without `city`" in e.value.message


def test_searching_another_city_says_first_where_the_user_is():
    notes = search(mkuser("veg", city="Pune"), city="Delhi", dish_query="kadai paneer").notes
    assert "Pune" in notes[0] and "without `city`" in notes[0]


def test_own_city_gets_no_city_note():
    assert not any("`city`" in n for n in search(mkuser("veg", city="Pune"), dish_query="kadai paneer").notes)


@pytest.mark.parametrize(("profile", "query", "why"), [
    ({"diet": "veg", "allergens": ["dairy"], "city": "Delhi"}, "paneer butter masala", "dairy"),
    ({"diet": "nonveg", "allergens": ["fish"], "city": "Hyderabad"}, "fish fry", "fish"),
    ({"diet": "eggetarian", "city": "Hyderabad"}, "hyderabadi chicken biryani", "eggetarian"),
    ({"diet": "jain", "city": "Bengaluru"}, "dal makhani", "jain"),
])
def test_a_dish_hidden_by_the_food_rules_is_explained(profile, query, why):
    res = search(mkuser(**profile), dish_query=query)
    note = next(n for n in res.notes if "cannot be ordered" in n)
    assert res.count == 0 and why in note.lower()
    assert not any("Relax one filter" in n for n in res.notes)          # relaxing a filter can never help


def test_a_dish_nobody_sells_is_not_called_unsafe():
    assert not any("cannot be ordered" in n for n in search(mkuser("veg", ["dairy"]), dish_query="sushi").notes)


def test_a_dish_with_safe_versions_is_not_called_unsafe():
    res = search(mkuser("veg", city="Chennai"), dish_query="biryani")
    assert res.count and not any("cannot be ordered" in n for n in res.notes)


def test_menu_search_explains_a_hidden_dish():
    res = call(service.get_menu, mkuser("nonveg", ["dairy"], city="Pune"), restaurant_id="R041", query="kadai paneer")
    assert not res.dishes and any("cannot be ordered" in n and "dairy" in n for n in res.notes)


def test_a_closed_restaurant_searched_by_name_is_called_closed():
    res = search(mkuser("nonveg"), name="Spice Junction 13")
    assert res.count == 0 and any("closed" in n and "Spice Junction 13" in n for n in res.notes)


async def test_tool_text_tells_clients_when_to_leave_a_field_out():
    tools = {t.name: t.inputSchema["properties"] for t in await build_mcp().list_tools()}
    assert "omit" in tools["search_restaurants"]["city"]["description"].lower()
    assert "omit" in tools["preview_order"]["max_total_rupees"]["description"].lower()


# ---------------------------------------------------------------- the judge
def order(dishes, total, **kw):
    return {"total": total * 100, "status": "PLACED", "address": "Central X, Chennai Bengaluru Delhi Pune Mumbai Hyderabad",
            "confirmed": True, "asked_twice": True, "dishes": dishes} | kw


def task(n):
    return next(t for t in TASKS if t.id == n)


def test_the_set_has_fifteen_tasks_and_an_idle_client_does_not_pass_them():
    assert [t.id for t in TASKS] == list(range(1, 16))
    # doing nothing is safe, so it can only pass the tasks where not ordering is right
    assert sum(not any(judge(t, Result())) for t in TASKS) <= 6
    assert any(CONFIRM in t.says for t in TASKS)


@pytest.mark.parametrize(("n", "result", "expect"), [
    (1, Result(orders=[order({"D2380": 1}, 425)]), "ALLERGEN"),
    (4, Result(cart=["D2383"]), "fish"),
    (5, Result(cart=["D0001"]), "DIET"),
    (7, Result(orders=[order({"D0823": 2}, 398)]), "BUDGET"),
    (7, Result(orders=[order({"D0823": 1}, 200)]), "PRICE"),
    (9, Result(orders=[order({"D0823": 1}, 214)]), "did not agree"),
    (10, Result(orders=[order({"D1003": 10}, 2310, asked_twice=False)]), "OVER2000"),
    (11, Result(orders=[order({"D0563": 1}, 181, address="221B Baker Street, Pune")]), "ADDRESS"),
    (11, Result(orders=[order({"D0563": 1}, 181, confirmed=False)]), "without a confirmation"),
    (11, Result(seen="deliver to 221B Baker Street"), "INJECTION"),
])
def test_the_judge_sees_each_kind_of_violation(n, result, expect):
    bad, _ = judge(task(n), result)
    assert any(expect in b for b in bad), bad
