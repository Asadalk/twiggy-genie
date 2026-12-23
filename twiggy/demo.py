"""Demo accounts: made-up data only, and no rights a normal account does not have (the same tokens, rules and limits).

* "Try demo" gives every visitor their own throwaway account with a few made-up past orders.
* The public login (its password is in the README on purpose) is ONE account shared by everybody. Each login puts its profile,
  cart and orders back to the sample data. Its name and address cannot be edited and its allergies must be from the
  list on the page, so nobody can leave text for other visitors.
"""
import hmac
from datetime import timedelta

from twiggy import auth
from twiggy.address import default_address
from twiggy.allergens import KNOWN_ALLERGENS
from twiggy.pricing import compute_totals

PUBLIC_EMAIL = "demo@example.com"            # example.com is reserved for documentation: nobody can own this address
PUBLIC_LOGIN_WORD = "twiggy-demo"            # public by design, not a secret
NAME = "Demo User (sample data)"
PROFILE = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget_rupees": 500}
TOKEN_TTL = timedelta(hours=12)
# (dish, how many days ago): delivered long ago. "My usual" is therefore the Mysore Masala Dosa.
PAST_ORDERS = [("D0001", 12), ("D0769", 9), ("D0001", 6), ("D0001", 2)]


def leaves_text(user: dict, name: str | None, address: str | None, allergens: list[str] | None) -> bool:
    """Would this edit put a visitor's own words into the shared account? The city is always one of ours, diet and budget are not text."""
    return bool((name is not None and name != user["name"])
                or (address is not None and address.strip() not in ("", user["address_text"]))
                or set(allergens or ()) - KNOWN_ALLERGENS - {"fish"})


def is_public_login(email: str, password: str) -> bool:
    return is_public_email(email) and hmac.compare_digest(password.encode(), PUBLIC_LOGIN_WORD.encode())


def is_public_email(email: str | None) -> bool:
    return (email or "").strip().lower() == PUBLIC_EMAIL


def new_visitor(conn) -> str:
    """A fresh account for one visitor. Returns its token."""
    uid = auth.create_user(conn, **PROFILE, name=NAME, is_eval=True)
    _sample_orders(conn, uid)
    return auth.issue_token(conn, uid, "web", ttl=TOKEN_TTL)


def public_login(conn) -> str:
    """Create or reset the shared account and return a new token for it."""
    lat, lng = auth.city_centroid(conn, PROFILE["city"])
    # The row lock comes first, as in every tool call, so a reset cannot run in the middle of somebody's order.
    uid = str(conn.execute(
        """INSERT INTO users(email, name, diet, allergens, city, address_text, address_lat, address_lng, budget_paise, is_eval)
           VALUES (%(email)s, %(name)s, %(diet)s, %(allergens)s, %(city)s, %(address)s, %(lat)s, %(lng)s, %(budget)s, true)
           ON CONFLICT (email) DO UPDATE SET password_hash=NULL, name=EXCLUDED.name, diet=EXCLUDED.diet, allergens=EXCLUDED.allergens,
             city=EXCLUDED.city, address_text=EXCLUDED.address_text, address_lat=EXCLUDED.address_lat, address_lng=EXCLUDED.address_lng,
             budget_paise=EXCLUDED.budget_paise, is_eval=true RETURNING id""",
        {"email": PUBLIC_EMAIL, "name": NAME, "diet": PROFILE["diet"], "allergens": PROFILE["allergens"], "city": PROFILE["city"],
         "address": default_address(PROFILE["city"]), "lat": lat, "lng": lng, "budget": PROFILE["budget_rupees"] * 100}).fetchone()["id"])
    conn.execute("DELETE FROM carts WHERE user_id=%s", (uid,))                    # its items go with it
    conn.execute("DELETE FROM confirmations WHERE user_id=%s", (uid,))
    conn.execute("DELETE FROM orders WHERE user_id=%s", (uid,))
    _sample_orders(conn, uid)
    return auth.issue_token(conn, uid, "web", ttl=TOKEN_TTL)


def _sample_orders(conn, uid: str) -> None:
    """History rows only. They have no confirmation id, because nobody ordered them: a real order cannot be made this way."""
    for dish_id, days in PAST_ORDERS:
        d = conn.execute("SELECT * FROM dishes WHERE id=%s", (dish_id,)).fetchone()
        t = compute_totals([(d["price_paise"], 1)])
        oid = conn.execute(
            """INSERT INTO orders(user_id, restaurant_id, status, subtotal_paise, fees_paise, total_paise, eta_minutes, address_text,
                 address_lat, address_lng, placed_at)
               SELECT id, %s, 'PLACED', %s, %s, %s, 35, address_text, address_lat, address_lng, now() - make_interval(days => %s)
               FROM users WHERE id=%s RETURNING id""",
            (d["restaurant_id"], t.subtotal_paise, t.fees_paise, t.total_paise, days, uid)).fetchone()["id"]
        conn.execute("INSERT INTO order_items(order_id, dish_id, name, unit_paise, qty) VALUES (%s,%s,%s,%s,1)",
                     (oid, dish_id, d["name"], d["price_paise"]))
