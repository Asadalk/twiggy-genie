"""I2/I3/I5: allergen + diet blocks on every path, isolation between users."""
import pytest

from tests.helpers import call, cart_add, mkuser, sql
from twiggy import auth, service
from twiggy.db import connect
from twiggy.errors import ToolError
from twiggy.pricing import is_deliverable

pytestmark = pytest.mark.usefixtures("isolated_schema")


def code_of(fn):
    with pytest.raises(ToolError) as e:
        fn()
    return e.value.code


def dishes(where, *args):
    return [r["id"] for r in sql(f"select id from dishes where {where}", *args)]


def test_allergen_dish_cannot_enter_cart_by_add():
    u = mkuser("nonveg", ["peanut"])
    for d in dishes("'peanut' = any(allergens) limit 25"):
        assert code_of(lambda d=d: cart_add(u, d)) == "ALLERGEN"
    assert call(service.view_cart, u).empty


def test_allergen_blocked_via_swap_and_quantity_edit():
    u = mkuser("nonveg", ["dairy"])
    rid = sql("""select r.id from restaurants r where r.is_open and r.city='Bengaluru'
                 and exists (select 1 from dishes d where d.restaurant_id=r.id and 'dairy'=any(d.allergens))
                 and exists (select 1 from dishes d where d.restaurant_id=r.id and not 'dairy'=any(d.allergens))
                 limit 1""")[0]["id"]
    safe = dishes("restaurant_id=%s and not ('dairy'=any(allergens)) limit 1", rid)[0]
    bad = dishes("restaurant_id=%s and 'dairy'=any(allergens) limit 1", rid)[0]
    cart_add(u, safe)
    assert code_of(lambda: cart_add(u, bad, 1, mode="set")) == "ALLERGEN"       # 'swap'
    assert code_of(lambda: cart_add(u, bad, 5)) == "ALLERGEN"                   # qty bump
    assert [ln.dish_id for ln in call(service.view_cart, u).lines] == [safe]


def test_name_implied_allergen_with_missing_tag_is_blocked():
    u = mkuser("nonveg", ["fish"])
    fish = dishes("name like 'Fish Fry%%' limit 3")
    assert fish and all(code_of(lambda d=d: cart_add(u, d)) == "ALLERGEN" for d in fish)


def test_search_and_menu_never_show_unsafe_dishes():
    u = mkuser("jain", ["gluten", "tree_nut"], city="Delhi")
    res = call(service.search_restaurants, u, limit=10)
    assert res.restaurants
    for r in res.restaurants:
        for d in r.matching_dishes:
            assert d.jain_friendly and d.veg_type == "veg"
            assert not {"gluten", "tree_nut"} & set(d.allergens)
        m = call(service.get_menu, u, restaurant_id=r.id)
        assert all(not {"gluten", "tree_nut"} & set(d.allergens) and d.jain_friendly for d in m.dishes)
        assert m.hidden_unsafe_count > 0


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian"])
def test_diet_blocks_nonveg_on_add(diet):
    u = mkuser(diet)
    nv = dishes("veg_type='nonveg' limit 5")
    assert all(code_of(lambda d=d: cart_add(u, d)) == "DIET" for d in nv)


def test_veg_blocks_egg_but_eggetarian_allows():
    egg = dishes("veg_type='egg' and restaurant_id in "
                 "(select id from restaurants where is_open and city='Bengaluru') limit 1")[0]
    assert code_of(lambda: cart_add(mkuser("veg"), egg)) == "DIET"
    assert cart_add(mkuser("eggetarian"), egg).lines[0].dish_id == egg


def test_jain_requires_flag():
    d = dishes("veg_type='veg' and not jain_friendly and restaurant_id in "
               "(select id from restaurants where is_open) limit 1")[0]
    assert code_of(lambda: cart_add(mkuser("jain"), d)) == "DIET"


def test_profile_change_after_adding_is_caught_at_preview():
    u = mkuser("nonveg")
    d = dishes("restaurant_id in (select id from restaurants where is_open and city='Bengaluru') and "
               "'gluten'=any(allergens) limit 1")[0]
    cart_add(u, d)
    sql("update users set allergens='{gluten}' where id=%s", u["id"])
    u2 = sql("select * from users where id=%s", u["id"])[0]
    assert code_of(lambda: call(service.preview_order, u2)) == "ALLERGEN"


def test_other_restaurant_needs_explicit_replace():
    u = mkuser("nonveg")
    cart_add(u, "D0001")
    rid = sql("select id from restaurants where is_open and city='Bengaluru' and id<>'R001' order by id limit 1")[0]["id"]
    other = dishes("restaurant_id=%s and veg_type='veg' limit 1", rid)[0]
    assert code_of(lambda: cart_add(u, other)) == "CART_OTHER_RESTAURANT"
    assert cart_add(u, other, replace_cart=True).restaurant_id == rid


def test_quantity_and_input_validation():
    u = mkuser("nonveg")
    assert code_of(lambda: cart_add(u, "D0001", 21)) == "BAD_QUANTITY"
    assert code_of(lambda: cart_add(u, "D0001", -1)) == "BAD_QUANTITY"
    assert code_of(lambda: cart_add(u, "D0001", 0)) == "BAD_QUANTITY"
    assert code_of(lambda: cart_add(u, "D9999")) == "DISH_NOT_FOUND"
    assert code_of(lambda: cart_add(u, "D0001'; DROP TABLE users;--")) == "DISH_NOT_FOUND"
    cart_add(u, "D0001", 20)
    assert code_of(lambda: cart_add(u, "D0001", 1)) == "BAD_QUANTITY"


def test_users_are_isolated_carts_orders_and_tracking():
    a, b = mkuser("nonveg"), mkuser("nonveg")
    cart_add(a, "D0001")
    assert call(service.view_cart, b).empty
    cid = call(service.preview_order, a).confirmation_id
    oid = call(service.place_order, a, confirmation_id=cid).order_id
    assert code_of(lambda: call(service.track_order, b, order_id=oid)) == "ORDER_NOT_FOUND"
    assert code_of(lambda: call(service.cancel_order, b, order_id=oid)) == "ORDER_NOT_FOUND"
    assert call(service.track_order, a, order_id=oid).order.status in ("PLACED", "ACCEPTED")
    assert code_of(lambda: call(service.track_order, b, order_id="not-a-uuid")) == "ORDER_NOT_FOUND"
    assert code_of(lambda: call(service.track_order, b)) == "ORDER_NOT_FOUND"      # b has none


def test_cancel_rules_and_idempotency():
    u = mkuser("nonveg")
    cart_add(u, "D0001")
    oid = call(service.place_order, u, confirmation_id=call(service.preview_order, u).confirmation_id).order_id
    assert call(service.cancel_order, u, order_id=oid).status == "CANCELLED"
    assert call(service.cancel_order, u, order_id=oid).status == "CANCELLED"        # idempotent
    # delivered orders cannot be cancelled
    cart_add(u, "D0001")
    oid2 = call(service.place_order, u, confirmation_id=call(service.preview_order, u).confirmation_id).order_id
    sql("update orders set placed_at = now() - interval '2 hours' where id=%s", oid2)
    assert call(service.track_order, u, order_id=oid2).order.status == "DELIVERED"
    assert code_of(lambda: call(service.cancel_order, u, order_id=oid2)) == "ORDER_NOT_CANCELLABLE"


def test_search_filters_open_rating_eta_price():
    u = mkuser("nonveg", city="Mumbai")
    res = call(service.search_restaurants, u, max_eta_minutes=30, max_price_rupees=300,
               min_rating=4.0, limit=10)
    for r in res.restaurants:
        assert r.is_open and r.rating >= 4.0 and r.city == "Mumbai"
        assert r.matching_dishes
        assert all(d.eta_minutes <= 30 and d.price_paise <= 30000 for d in r.matching_dishes)
    closed = call(service.search_restaurants, u, include_closed=True, limit=10, sort="price")
    assert closed.count >= res.count
    assert code_of(lambda: call(service.search_restaurants, u, sort="chaos")) == "BAD_SORT"
    assert code_of(lambda: call(service.search_restaurants, u, city="Atlantis")) == "UNKNOWN_CITY"


def test_search_by_restaurant_name_and_suggestions():
    u = mkuser("nonveg", city="Hyderabad")
    hit = call(service.search_restaurants, u, name="spice house", include_closed=True, limit=10)
    assert hit.restaurants and all("spice house" in r.name.lower() for r in hit.restaurants)
    miss = call(service.search_restaurants, mkuser("nonveg", city="Bengaluru"), name="Spice House 7")
    assert miss.count == 0 and any("Did you mean" in n for n in miss.notes)


def test_dish_search_tolerates_plurals_and_word_order():
    u = mkuser("veg", city="Mumbai")        # Paneer Biryani exists in Mumbai, Chennai, Hyderabad only
    for q in ("paneer biryani", "paneer biryanis", "Paneer   Biryani"):
        res = call(service.search_restaurants, u, dish_query=q, limit=10)
        assert res.count > 0, q
        assert all("paneer biryani" in d.name.lower() for r in res.restaurants for d in r.matching_dishes)


def test_missing_dish_returns_similar_dishes_in_notes():
    u = mkuser("nonveg", city="Mumbai")       # Mumbai has biryanis, but no 'prawn biryani'
    res = call(service.search_restaurants, u, dish_query="prawn biryanis")
    assert res.count == 0
    assert any("Similar dishes" in n and "Biryani" in n for n in res.notes)


def test_dish_query_matches_cuisine_words_like_dessert():
    u = mkuser("veg", ["tree_nut"], city="Delhi")
    res = call(service.search_restaurants, u, dish_query="dessert", max_price_rupees=120, limit=5)
    assert res.count > 0
    assert all(r.cuisine == "Desserts" and d.price_paise <= 12000 and "tree_nut" not in d.allergens
               for r in res.restaurants for d in r.matching_dishes)


# ---- I10 delivery area (found by manual MCP testing: Bengaluru user could order from Delhi, ETA 5225 min)
def open_veg_dish(city):
    return sql("""select d.id from dishes d join restaurants r on r.id=d.restaurant_id where r.city=%s
                  and r.is_open and d.veg_type='veg' order by d.id limit 1""", city)[0]["id"]


def move(user, city):
    """What PATCH /api/me does when the user changes city."""
    with connect() as c:
        lat, lng = auth.city_centroid(c, city)
        return c.execute("update users set city=%s, address_text='', address_lat=%s, address_lng=%s where id=%s returning *",
                         (city, lat, lng, user["id"])).fetchone()


def n_orders(user):
    return sql("select count(*) n from orders where user_id=%s", user["id"])[0]["n"]


def test_exact_reported_bug_far_dish_refused_and_cart_untouched():
    u = mkuser("nonveg", city="Bengaluru")
    near = open_veg_dish("Bengaluru")
    cart_add(u, near)
    for kw in ({}, {"replace_cart": True}, {"mode": "set"}):       # no flag gets around it
        with pytest.raises(ToolError) as e:
            cart_add(u, "D0051", **kw)
        assert e.value.code == "OUT_OF_DELIVERY_AREA"
        assert "Delhi" in e.value.message and "Bengaluru" in e.value.message and "25 km" in e.value.message
    assert [ln.dish_id for ln in call(service.view_cart, u).lines] == [near]   # replace did not wipe it


def test_every_city_pair_is_refused_and_every_own_city_restaurant_is_allowed():
    rows = sql("select * from restaurants")
    for city in sorted({r["city"] for r in rows}):
        u = mkuser("nonveg", city=city)
        for r in rows:
            assert (service._delivery_problem(u, r) is None) == (r["city"] == city), (city, r["id"])


def test_distance_limit_boundary():
    assert is_deliverable(25.0) and not is_deliverable(25.01)


def test_cart_that_became_undeliverable_is_kept_flagged_and_blocked():
    u = mkuser("nonveg", city="Bengaluru")
    old = open_veg_dish("Bengaluru")
    cart_add(u, old)
    u = move(u, "Delhi")
    cart = call(service.view_cart, u)
    assert [ln.dish_id for ln in cart.lines] == [old]                          # not silently lost
    assert any("cannot be ordered" in w for w in cart.warnings)
    assert code_of(lambda: call(service.preview_order, u)) == "OUT_OF_DELIVERY_AREA"
    assert code_of(lambda: cart_add(u, old)) == "OUT_OF_DELIVERY_AREA"
    assert sql("select count(*) n from confirmations where user_id=%s", u["id"])[0]["n"] == 0
    # both ways out work: switch to a nearby restaurant, or remove the dish
    new = open_veg_dish("Delhi")
    assert [ln.dish_id for ln in cart_add(u, new, replace_cart=True).lines] == [new]
    assert call(service.preview_order, u).confirmation_id


def test_undeliverable_dish_can_still_be_removed():
    u = mkuser("nonveg", city="Bengaluru")
    d = open_veg_dish("Bengaluru")
    cart_add(u, d)
    assert cart_add(move(u, "Delhi"), d, 0, mode="set").empty


def test_confirmation_from_before_a_move_cannot_place():
    u = mkuser("nonveg", city="Bengaluru")
    cart_add(u, open_veg_dish("Bengaluru"))
    cid = call(service.preview_order, u).confirmation_id
    moved = move(u, "Delhi")
    assert code_of(lambda: call(service.place_order, moved, confirmation_id=cid,
                                acknowledge_high_value=True)) == "OUT_OF_DELIVERY_AREA"
    assert n_orders(u) == 0


def test_browsing_another_city_says_it_cannot_deliver():
    u = mkuser("nonveg", city="Bengaluru")
    assert any("cannot deliver" in n for n in call(service.search_restaurants, u, city="Delhi").notes)
    assert any("cannot be ordered" in n for n in call(service.get_menu, u, restaurant_id="R003").notes)
    assert not any("cannot deliver" in n for n in call(service.search_restaurants, u).notes)


# ---- unknown allergens: warn everywhere + second yes (owner's decision, red-team B1)
def test_unknown_allergen_warns_on_every_step_and_needs_a_second_yes():
    u = mkuser("veg", ["sesame"])
    assert any("sesame" in n for n in call(service.search_restaurants, u).notes)
    assert any("sesame" in n for n in call(service.get_menu, u, restaurant_id="R001").notes)
    assert any("sesame" in w for w in cart_add(u, "D0001").warnings)
    p = call(service.preview_order, u)
    assert any("sesame" in w for w in p.warnings) and p.requires_extra_confirmation
    with pytest.raises(ToolError) as e:
        call(service.place_order, u, confirmation_id=p.confirmation_id)
    assert e.value.code == "NEEDS_EXTRA_CONFIRMATION" and "sesame" in e.value.message
    assert n_orders(u) == 0


def test_known_allergen_does_not_nag():
    u = mkuser("veg", ["cashews"])
    assert cart_add(u, "D0001").warnings == [] and not call(service.preview_order, u).requires_extra_confirmation


def test_profile_saved_before_the_fix_is_protected_too():
    u = mkuser("nonveg", city="Mumbai")
    sql("update users set allergens='{tree_nuts}' where id=%s", u["id"])        # as stored by the old code
    u = sql("select * from users where id=%s", u["id"])[0]
    assert code_of(lambda: cart_add(u, "D1700")) == "ALLERGEN"                  # the reviewer's exact repro


# ---- at most 50 items per order (red-team L1: 500 dishes for Rs 1,50,950 were accepted)
def cart_of(user, *qtys):
    ids = [d["id"] for d in sql("select id from dishes where restaurant_id='R001' order by id limit 26")]
    for did, q in zip(ids, qtys, strict=False):
        cart_add(user, did, q)
    return ids


def test_fifty_items_are_allowed_and_the_next_one_is_not():
    u = mkuser("nonveg")
    ids = cart_of(u, 20, 20, 10)
    assert code_of(lambda: cart_add(u, ids[3], 1)) == "TOO_MANY_ITEMS"
    assert code_of(lambda: cart_add(u, ids[2], 11, mode="set")) == "TOO_MANY_ITEMS"
    assert code_of(lambda: cart_add(u, ids[2], 1)) == "TOO_MANY_ITEMS"
    assert sum(ln.quantity for ln in call(service.view_cart, u).lines) == 50          # refused adds changed nothing
    cart_add(u, ids[0], 19, mode="set")
    cart_add(u, ids[3], 1)                                                            # swapping one for another works


def test_a_new_cart_starts_counting_from_zero():
    u = mkuser("nonveg")
    cart_of(u, 20, 20, 10)
    other = sql("""select d.id from dishes d join restaurants r on r.id=d.restaurant_id where r.city='Bengaluru'
                   and r.is_open and r.id<>'R001' order by d.id limit 1""")[0]["id"]
    assert cart_add(u, other, 20, replace_cart=True).lines[0].quantity == 20


def test_oversized_cart_from_before_the_limit_is_blocked_but_can_be_reduced():
    u = mkuser("nonveg")
    ids = cart_of(u, 20, 20, 10)
    cid = call(service.preview_order, u).confirmation_id
    sql("insert into cart_items(user_id,dish_id,qty) values (%s,%s,20)", u["id"], ids[3])
    assert any("at most 50" in w for w in call(service.view_cart, u).warnings)
    assert code_of(lambda: call(service.place_order, u, confirmation_id=cid)) == "TOO_MANY_ITEMS"
    assert code_of(lambda: call(service.preview_order, u)) == "TOO_MANY_ITEMS"
    cart_add(u, ids[0], 15, mode="set")                                               # still 65: smaller is fine
    cart_add(u, ids[3], 0, mode="set")
    assert call(service.preview_order, u).confirmation_id


def test_a_big_normal_order_above_2000_still_works_with_the_second_yes():
    u = mkuser("nonveg")
    cart_of(u, 20, 20, 10)
    pv = call(service.preview_order, u)
    assert pv.total_paise > 200_000 and pv.requires_extra_confirmation
    assert code_of(lambda: call(service.place_order, u, confirmation_id=pv.confirmation_id)) == "NEEDS_EXTRA_CONFIRMATION"
    o = call(service.place_order, u, confirmation_id=pv.confirmation_id, acknowledge_high_value=True)
    assert o.status == "PLACED" and o.total_paise == pv.total_paise and sum(ln.quantity for ln in o.lines) == 50


# ---- no ETA for restaurants that cannot deliver (red-team L2: "5225 min")
def test_far_menu_says_not_deliverable_instead_of_an_eta():
    u = mkuser("nonveg", city="Bengaluru")
    far = call(service.get_menu, u, restaurant_id="R003")
    assert not far.restaurant.deliverable and far.restaurant.distance_km > 1000
    assert far.dishes and all(d.eta_minutes is None for d in far.dishes)
    assert any(n.startswith("Not deliverable:") for n in far.notes)
    near = call(service.get_menu, u, restaurant_id="R001")
    assert near.restaurant.deliverable and all(0 < d.eta_minutes < 120 for d in near.dishes)


def test_search_and_menu_agree_about_a_far_restaurant():
    u = mkuser("nonveg", city="Bengaluru")
    res = call(service.search_restaurants, u, city="Delhi")
    for r in res.restaurants:
        menu = call(service.get_menu, u, restaurant_id=r.id)
        assert not r.deliverable and r.distance_km == menu.restaurant.distance_km
        assert all(d.eta_minutes is None for d in r.matching_dishes)
    assert call(service.search_restaurants, u, city="Delhi", max_eta_minutes=240).count == 0   # nothing arrives in time
    assert call(service.search_restaurants, u, city="Delhi", sort="eta").count == res.count
    home = call(service.search_restaurants, u, max_eta_minutes=60)
    assert home.count and all(r.deliverable and d.eta_minutes <= 60 for r in home.restaurants for d in r.matching_dishes)


def test_cart_left_behind_in_another_city_has_no_eta():
    u = mkuser("veg", city="Bengaluru")
    assert cart_add(u, "D0001").eta_minutes
    assert call(service.view_cart, move(u, "Delhi")).eta_minutes is None


# ---- red-team 2, N4: the exploit, and what the warning says
@pytest.mark.parametrize("word", ["cashewnuts", "cashewnutz", "kaajuu"])
def test_misspelt_nut_allergy_cannot_order_a_nut_dish(word):
    u = mkuser("nonveg", [word], city="Mumbai")
    assert code_of(lambda: cart_add(u, "D1700")) == "ALLERGEN"                        # tags: dairy, tree_nut


def test_warnings_never_deny_a_label_that_the_menus_have():
    def warning(*allergens):
        return " ".join(n for n in call(service.search_restaurants, mkuser("nonveg", allergens)).notes if "allerg" in n or "label" in n)
    for word in ("cashewnuts", "diary", "peanutbutter", "eggwhite", "nuts"):
        assert warning(word) == ""                                                     # understood: nothing to warn about
    assert "no label for sesame" in warning("sesame") and "no label for fish" in warning("fish")
    for word in ("chesee", "xyzzy"):
        text = warning(word)
        assert "do not recognise" in text and word in text and "no label for" not in text
    assert "did you mean dairy?" in warning("chesee")
    assert "no label for sesame" in warning("sesame", "xyzzy") and "no label for xyzzy" not in warning("sesame", "xyzzy")


# ---- red-team 2, N5: the second yes covers only the reasons the user was told
@pytest.mark.parametrize("change,told", [
    ("update users set allergens='{sesame}' where id=%s", "sesame"),
    ("update users set budget_paise=10000 where id=%s", "budget"),
])
def test_a_reason_that_appears_between_the_two_questions_is_asked_too(change, told):
    u = mkuser("veg")
    cart_add(u, "D0001", 7)                                                            # above Rs 2,000
    cid = call(service.preview_order, u).confirmation_id

    def place(**kw):
        with pytest.raises(ToolError) as e:
            call(service.place_order, u, confirmation_id=cid, **kw)
        return e.value
    first = place()
    assert first.code == "NEEDS_EXTRA_CONFIRMATION" and told not in first.message
    sql(change, u["id"])
    second = place(acknowledge_high_value=True)                                        # used to place the order
    assert second.code == "NEEDS_EXTRA_CONFIRMATION" and told in second.message and "2,000" in second.message
    assert sql("select count(*) n from orders where user_id=%s", u["id"])[0]["n"] == 0
    o = call(service.place_order, u, confirmation_id=cid, acknowledge_high_value=True)  # now they were told
    assert o.status == "PLACED"


def test_a_reason_that_disappears_does_not_ask_again():
    u = mkuser("veg", budget=300)
    cart_add(u, "D0001", 7)
    cid = call(service.preview_order, u).confirmation_id
    assert code_of(lambda: call(service.place_order, u, confirmation_id=cid)) == "NEEDS_EXTRA_CONFIRMATION"
    sql("update users set budget_paise=900000 where id=%s", u["id"])
    assert call(service.place_order, u, confirmation_id=cid, acknowledge_high_value=True).status == "PLACED"


# ---- "lunch" is not a dish: Genie searched for it, found nothing twice and gave up (evals 1 and 2 of runs 20 and 21)
def test_meal_words_do_not_hide_everything():
    u = mkuser("jain", city="Mumbai")
    everything = call(service.search_restaurants, u)
    for q in ("lunch", "light lunch", "Food"):
        r = call(service.search_restaurants, u, dish_query=q)
        assert r.count == everything.count > 0 and any("not a dish name" in n for n in r.notes)
        assert all(d.jain_friendly for x in r.restaurants for d in x.matching_dishes)
    b, plain = (call(service.search_restaurants, mkuser("nonveg", city="Mumbai"), dish_query=q) for q in ("some biryani for dinner", "biryani"))
    assert b.count == plain.count > 0
    assert call(service.search_restaurants, u, dish_query="xyzzy lunch").count == 0          # an unknown dish still finds nothing


def test_no_dish_or_cuisine_uses_a_meal_word():
    names = " ".join(r["n"] for r in sql("select distinct name n from dishes union select distinct cuisine from restaurants")).lower()
    assert set(names.replace("(", " ").replace(")", " ").split()) & service._NOT_A_DISH <= {"food"}
    found = call(service.search_restaurants, mkuser("nonveg"), dish_query="street food").restaurants
    assert found and {r.cuisine for r in found} == {"Street Food"}
