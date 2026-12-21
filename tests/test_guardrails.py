"""I2/I3/I5: allergen + diet blocks on every path, isolation between users."""
import pytest

from tests.helpers import call, cart_add, mkuser, sql
from twiggy import service
from twiggy.errors import ToolError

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
    rid = sql("""select r.id from restaurants r where r.is_open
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
    egg = dishes("veg_type='egg' and restaurant_id in (select id from restaurants where is_open) limit 1")[0]
    assert code_of(lambda: cart_add(mkuser("veg"), egg)) == "DIET"
    assert cart_add(mkuser("eggetarian"), egg).lines[0].dish_id == egg


def test_jain_requires_flag():
    d = dishes("veg_type='veg' and not jain_friendly and restaurant_id in "
               "(select id from restaurants where is_open) limit 1")[0]
    assert code_of(lambda: cart_add(mkuser("jain"), d)) == "DIET"


def test_profile_change_after_adding_is_caught_at_preview():
    u = mkuser("nonveg")
    d = dishes("restaurant_id in (select id from restaurants where is_open) and "
               "'gluten'=any(allergens) limit 1")[0]
    cart_add(u, d)
    sql("update users set allergens='{gluten}' where id=%s", u["id"])
    u2 = sql("select * from users where id=%s", u["id"])[0]
    assert code_of(lambda: call(service.preview_order, u2)) == "ALLERGEN"


def test_other_restaurant_needs_explicit_replace():
    u = mkuser("nonveg")
    cart_add(u, "D0001")
    other = dishes("restaurant_id='R002' and veg_type='veg' limit 1")[0]
    assert code_of(lambda: cart_add(u, other)) == "CART_OTHER_RESTAURANT"
    assert cart_add(u, other, replace_cart=True).restaurant_id == "R002"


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
