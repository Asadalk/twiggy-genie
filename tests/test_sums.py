"""Genie never states a wrong sum: totals and "fits your limit" come from code (found live after v1.0:
"₹272, which fits your ₹300 total limit (including the ₹30 delivery fee)")."""
import pytest

from tests.helpers import cart_add, mkuser
from tests.test_agent import call, orders, say, turn

DOSA = {"id": "D1", "name": "Mysore Masala Dosa (Regular)", "price_paise": 27200}
BIG = {"id": "D2", "name": "Mysore Masala Dosa (Large)", "price_paise": 34300}
IDLI = {"id": "D3", "name": "Idli (Regular)", "price_paise": 9000}


def money(limit=300, budget=None, cart=None):
    from twiggy.sums import Money
    m = Money(limit, budget, dishes={"D1": (DOSA, "Sweet Corner 85"), "D2": (BIG, "Chaat Hub 1"), "D3": (IDLI, "Sweet Corner 85")})
    m.add_payload({"dishes": [DOSA, BIG, IDLI]})
    if cart:
        m.add_payload(cart, "view_cart")
    return m


CART = {"lines": [{"name": DOSA["name"], "unit_price_paise": 27200, "line_total_paise": 27200}], "subtotal_paise": 27200, "fees_paise": 3000,
        "total_paise": 30200}
LINE = "Mysore Masala Dosa (Regular) from Sweet Corner 85: ₹272 + ₹30 delivery = ₹302, ₹2 above your ₹300 limit."


@pytest.mark.parametrize("sentence", [
    "The regular Mysore Masala Dosa from Sweet Corner 85 is ₹272, which fits your ₹300 total limit (including the ₹30 delivery fee). ",
    "Mysore Masala Dosa (Regular) is ₹272, within your budget. ", "Mysore Masala Dosa at Rs. 272 is under Rs. 300. ", "The Mysore Masala Dosa for ₹272 including delivery! ",
    "Mysore Masala Dosa (Regular): ₹272 + ₹30 = ₹300. ", "The regular Mysore Masala Dosa leaves you ₹28 to spare. ", "Mysore Masala Dosa (Regular) is 272 rupees, so 295 rupees with delivery. ",
    "The regular Mysore Masala Dosa from Sweet Corner 85 fits your limit. ", "- Mysore Masala Dosa (Regular) – ₹272 (₹302 with delivery)\n"])
def test_claims_about_a_dish_are_replaced_by_the_calculated_line(sentence):
    assert LINE in money().checked(sentence)


@pytest.mark.parametrize("sentence", ["The total is ₹290. ", "That comes to ₹295 with delivery. ", "It fits your budget! ", "You have ₹28 left. ", "Your total: 299. ",
                                      "Altogether you pay ₹272. "])
def test_claims_about_the_cart_are_replaced_by_the_real_total(sentence):
    assert money(cart=CART).checked(sentence) == "Your cart: ₹272 + ₹30 delivery = ₹302, ₹2 above your ₹300 limit. "
    assert money().checked(sentence) == ""                                             # nothing to calculate: left out


@pytest.mark.parametrize("sentence", [
    "The Mysore Masala Dosa (Regular) from Sweet Corner 85 is ₹272. ", "Idli is ₹90 and Mysore Masala Dosa is ₹272. ", "Delivery is ₹30. ", "I couldn't find a biryani under ₹300. ",
    "Shall I look for something above ₹300? ", "There aren’t any desserts under ₹300. ", "Sorry, no vegetarian dessert fits your ₹300 limit. ", "What is your budget? ", "It arrives in under 30 minutes. ", "It is within 3 km. ", "Orders above ₹2,000 need a second yes. ",
    "Here is your order! ", "Would you like it over rice? ", "It has a 4.5 rating. "])
def test_true_and_harmless_sentences_stay(sentence):
    assert money().checked(sentence) == sentence


def test_right_totals_stay_and_wrong_dish_prices_do_not():
    assert money(cart=CART).checked("Your cart total is ₹302. ") == "Your cart total is ₹302. "
    assert money().checked("Idli costs ₹272. ") == "Idli (Regular) from Sweet Corner 85: ₹90 + ₹30 delivery = ₹120, within your ₹300 limit. "


def test_verdict_at_the_exact_limit_and_with_a_budget():
    assert money(302).dish_line(DOSA, "X").endswith("₹302, within your ₹302 limit.")
    assert money(301).dish_line(DOSA, "X").endswith("₹1 above your ₹301 limit.")
    assert money(None, 30000).dish_line(DOSA, "X").endswith("₹2 above your ₹300 budget.")
    assert money(None).dish_line(DOSA, "X").endswith("= ₹302.")


def test_nothing_is_repeated_beside_the_preview_card():
    m = money(cart=CART)
    m.card_shown = True
    assert m.checked("Your dosa is ready for ₹290 in total! ") == ""


@pytest.mark.usefixtures("isolated_schema")
@pytest.mark.parametrize("claim", ["fits your ₹360 total limit (including the ₹30 delivery fee)", "is Rs. 355 with delivery"])
async def test_the_live_failure_word_by_word(claim):
    """D0001 is ₹343, so ₹373 with delivery. Streamed in small pieces, like a real model does."""
    u = mkuser("veg")
    text = f"I can add a Mysore Masala Dosa for you. The Mysore Masala Dosa (Regular) from Chaat Hub 1 is ₹343, which {claim}. Shall I add it to your cart?"
    ev, _ = await turn(u, [{"role": "user", "content": "mysore masala dosa under 360"}],
                       [[call("get_menu", restaurant_id="R001")], [say(w) for w in text.replace(" ", " |").split("|")]])
    shown = "".join(e["text"] for e in ev if e["type"] == "token")
    assert shown == ev[-1]["text"] and claim not in shown and "355" not in shown
    assert "₹343 + ₹30 delivery = ₹373, ₹13 above your ₹360 limit." in shown and shown.endswith("Shall I add it to your cart?")


@pytest.mark.usefixtures("isolated_schema")
async def test_a_reply_that_was_only_a_wrong_sum_is_not_left_empty():
    u = mkuser("veg")
    ev, _ = await turn(u, [{"role": "user", "content": "so how much is it"}], [[say("The total is ₹99.")]])
    assert "99" not in ev[-1]["text"] and len(ev[-1]["text"]) > 40
    cart_add(u, "D0001")
    ev, _ = await turn(u, [{"role": "user", "content": "so how much is it"}], [[say("The total is ₹99.")]])
    assert ev[-1]["text"].strip() == "Your cart: ₹343 + ₹30 delivery = ₹373." and orders(u) == 0


@pytest.mark.usefixtures("isolated_schema")
async def test_nothing_found_is_said_plainly_even_if_the_ai_wraps_it_in_a_sum():
    """Eval 20 in run 20: the only sentence was a claim about the limit, and the user got a remark about totals."""
    u = mkuser("veg")
    ev, _ = await turn(u, [{"role": "user", "content": "a dessert under 150"}],
                       [[call("search_restaurants", dish_query="xyzzy")], [say("All desserts here exceed your ₹150 total limit.")]])
    assert "couldn't find" in ev[-1]["text"] and "₹150 or less including delivery" in ev[-1]["text"]
