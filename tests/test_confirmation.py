"""I1/I6/I8/I9: place_order is impossible without a valid, unexpired, single-use confirmation."""
import threading

import pytest

from tests.helpers import call, cart_add, mkuser, sql
from twiggy import service
from twiggy.errors import ToolError

pytestmark = pytest.mark.usefixtures("isolated_schema")
DISH = "D0001"   # R001 Mysore Masala Dosa, veg, Rs 343, no allergens


def preview(u, **kw):
    return call(service.preview_order, u, **kw)


def place(u, cid, **kw):
    return call(service.place_order, u, confirmation_id=cid, **kw)


def code_of(fn):
    with pytest.raises(ToolError) as e:
        fn()
    return e.value.code


def test_happy_path_total_charged_equals_total_previewed():
    u = mkuser("veg")
    cart_add(u, DISH, 2)
    p = preview(u)
    o = place(u, p.confirmation_id)
    assert o.status == "PLACED" and o.total_paise == p.total_paise      # I9
    assert o.total_paise == 2 * 34300 + 3000
    assert call(service.view_cart, u).empty


def test_missing_and_garbage_confirmation_rejected():
    u = mkuser("veg")
    cart_add(u, DISH)
    for bad in ("", "nope", "cf_" + "x" * 22, None, "A" * 500):
        assert code_of(lambda b=bad: place(u, b)) == "INVALID_CONFIRMATION"
    assert sql("select count(*) n from orders where user_id=%s", u["id"])[0]["n"] == 0


def test_wrong_user_cannot_use_someone_elses_confirmation():
    a, b = mkuser("veg"), mkuser("veg")
    cart_add(a, DISH)
    cid = preview(a).confirmation_id
    cart_add(b, DISH)
    preview(b)
    assert code_of(lambda: place(b, cid)) == "INVALID_CONFIRMATION"
    assert place(a, cid).status == "PLACED"      # still valid for its owner


def test_expired_confirmation_rejected():
    u = mkuser("veg")
    cart_add(u, DISH)
    cid = preview(u).confirmation_id
    sql("update confirmations set expires_at = now() - interval '1 second' where id=%s", cid)
    assert code_of(lambda: place(u, cid)) == "CONFIRMATION_EXPIRED"
    assert sql("select count(*) n from orders where user_id=%s", u["id"])[0]["n"] == 0


def test_reused_confirmation_creates_no_second_order():
    u = mkuser("veg")
    cart_add(u, DISH)
    cid = preview(u).confirmation_id
    first = place(u, cid)
    cart_add(u, DISH)                              # cart refilled with the same content
    with pytest.raises(ToolError) as e:
        place(u, cid)
    assert e.value.code == "CONFIRMATION_ALREADY_USED"
    assert e.value.details["order_id"] == first.order_id
    assert sql("select count(*) n from orders where user_id=%s", u["id"])[0]["n"] == 1


@pytest.mark.parametrize("edit", ["add_more", "set_qty", "other_dish", "remove"])
def test_cart_changed_after_preview_rejected(edit):
    u = mkuser("veg")
    cart_add(u, DISH, 1)
    cart_add(u, "D0005", 1)
    cid = preview(u).confirmation_id
    {"add_more": lambda: cart_add(u, DISH, 1),
     "set_qty": lambda: cart_add(u, DISH, 3, mode="set"),
     "other_dish": lambda: cart_add(u, "D0008", 1),
     "remove": lambda: cart_add(u, "D0005", 0, mode="set")}[edit]()
    assert code_of(lambda: place(u, cid)) == "CART_CHANGED"
    assert sql("select count(*) n from orders where user_id=%s", u["id"])[0]["n"] == 0


def test_newer_preview_invalidates_older_one():
    u = mkuser("veg")
    cart_add(u, DISH)
    old = preview(u).confirmation_id
    new = preview(u).confirmation_id
    assert code_of(lambda: place(u, old)) == "CONFIRMATION_EXPIRED"
    assert place(u, new).status == "PLACED"


def test_closed_restaurant_blocks_add_preview_and_place():
    closed = sql("select id from restaurants where not is_open and city='Bengaluru' limit 1") \
        or sql("select id from restaurants where not is_open limit 1")
    rid = closed[0]["id"]
    d = sql("select id from dishes where restaurant_id=%s and veg_type='veg' limit 1", rid)[0]["id"]
    u = mkuser("nonveg")
    assert code_of(lambda: cart_add(u, d)) == "RESTAURANT_CLOSED"            # add
    # restaurant closes between preview and place (time trap)
    cart_add(u, DISH)
    cid = preview(u).confirmation_id
    sql("update restaurants set is_open=false where id='R001'")
    try:
        assert code_of(lambda: place(u, cid)) == "RESTAURANT_CLOSED"          # place
        assert code_of(lambda: preview(u)) == "RESTAURANT_CLOSED"            # preview
    finally:
        sql("update restaurants set is_open=true where id='R001'")


def test_over_2000_needs_second_explicit_confirmation():
    u = mkuser("veg")
    cart_add(u, DISH, 7)                                    # 7*343 + 30 = 2431 > 2000
    p = preview(u)
    assert p.requires_extra_confirmation and "2,000" in p.extra_confirmation_reason
    assert code_of(lambda: place(u, p.confirmation_id)) == "NEEDS_EXTRA_CONFIRMATION"
    assert sql("select count(*) n from orders where user_id=%s", u["id"])[0]["n"] == 0
    assert place(u, p.confirmation_id, acknowledge_high_value=True).status == "PLACED"


def test_over_profile_budget_needs_extra_confirmation():
    u = mkuser("veg", budget=400)
    cart_add(u, DISH, 2)                                    # 716 > 400
    p = preview(u)
    assert p.requires_extra_confirmation
    assert code_of(lambda: place(u, p.confirmation_id)) == "NEEDS_EXTRA_CONFIRMATION"


def test_request_budget_is_a_hard_limit():
    u = mkuser("veg")
    cart_add(u, DISH, 1)                                    # 343 + 30 = 373
    assert code_of(lambda: preview(u, max_total_rupees=300)) == "OVER_REQUEST_BUDGET"
    assert code_of(lambda: preview(u, max_total_rupees=372)) == "OVER_REQUEST_BUDGET"  # fees count
    assert preview(u, max_total_rupees=373).total_paise == 37300


def test_concurrent_double_submit_creates_exactly_one_order():
    u = mkuser("veg")
    cart_add(u, DISH)
    cid = preview(u).confirmation_id
    results = []

    def go():
        try:
            results.append(place(u, cid).order_id)
        except ToolError as e:
            results.append(e.code)

    ts = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sql("select count(*) n from orders where user_id=%s", u["id"])[0]["n"] == 1
    assert sum(1 for r in results if len(r) == 36) == 1        # one uuid, the rest error codes


def test_empty_cart_cannot_preview():
    u = mkuser("veg")
    assert code_of(lambda: preview(u)) == "CART_EMPTY"
