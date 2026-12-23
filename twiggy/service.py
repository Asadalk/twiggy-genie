"""Commerce service: the ONE choke point for catalogue, cart and order operations.

The REST API, the MCP tools and the Genie agent all call these functions with an authenticated
`user` row, so every safety rule here holds no matter which client (or how fooled an LLM) is on
the other side. Rules enforced here: I1 confirmation, I2 allergens, I3 diet, I4 closed restaurants,
I5 per-user isolation, I6 >Rs2000 extra confirm, I8 idempotent/cancel rules, I9 integer money,
I10 delivery area (max distance).
"""
import hashlib
import json
import math
import re
import secrets
import uuid

from twiggy.address import address_problem, delivery_address
from twiggy.allergens import suggestion, unrecognised, unverifiable
from twiggy.auth import canonical_city, profile_of
from twiggy.config import settings
from twiggy.domain import Dish
from twiggy.errors import ToolError
from twiggy.lifecycle import can_cancel, derive_status
from twiggy.money import fmt
from twiggy.pricing import (
    MAX_DELIVERY_KM,
    compute_totals,
    eta_minutes,
    haversine_km,
    is_deliverable,
    is_high_value,
    travel_minutes,
)
from twiggy.rules import check_dish, dish_allergens, effective_veg_type
from twiggy.schemas import (
    CartLine,
    CartView,
    DishOut,
    MenuResult,
    OrderOut,
    PreviewResult,
    RestaurantOut,
    SearchResult,
    TrackResult,
)

MAX_QTY_PER_DISH = 20
MAX_ITEMS_PER_ORDER = 50        # all dishes together


# ---------------------------------------------------------------- helpers
def _dish(row: dict) -> Dish:
    return Dish(row["id"], row["restaurant_id"], row["name"], row["veg_type"], row["jain_friendly"],
                row["spice_level"], tuple(row["allergens"]), row["price_paise"],
                row["prep_minutes"], float(row["rating"]), row["name_raw"] or "")


def _dish_out(d: Dish, km: float) -> DishOut:
    return DishOut(id=d.id, name=d.name, veg_type=effective_veg_type(d),
                   jain_friendly=d.jain_friendly, spice_level=d.spice_level,
                   allergens=list(d.allergens), price_paise=d.price_paise, price=fmt(d.price_paise),
                   prep_minutes=d.prep_minutes, eta_minutes=_eta(d.prep_minutes, km),
                   rating=d.rating)


def _km(user_or_loc, r: dict) -> float:
    lat, lng = user_or_loc
    return haversine_km(lat, lng, r["lat"], r["lng"])


def _eta(prep_minutes: int, km: float) -> int | None:
    """No ETA for a place we do not deliver from (it used to say 5225 minutes)."""
    return eta_minutes(prep_minutes, km) if is_deliverable(km) else None


def _user_loc(user: dict) -> tuple[float, float]:
    return user["address_lat"], user["address_lng"]


def _delivery_problem(user: dict, r: dict) -> str | None:
    """I10: why this restaurant cannot deliver to the user's address, or None if it can."""
    km = _km(_user_loc(user), r)
    if is_deliverable(km):
        return None
    return (f"Not deliverable: {r['name']} is in {r['city']}, {km:.0f} km from the user's address in {user['city']}; "
            f"the delivery limit is {MAX_DELIVERY_KM} km, so it cannot be ordered.")


def _check_delivery_area(user: dict, r: dict, hint: str) -> None:
    problem = _delivery_problem(user, r)
    if problem:
        raise ToolError("OUT_OF_DELIVERY_AREA", f"{problem} {hint}", restaurant_id=r["id"])


def _allergy_warning(user: dict) -> str | None:
    allergens = profile_of(user).allergens
    unclear = unrecognised(allergens)
    no_label = [u.replace("_", " ") for u in unverifiable(allergens) if u not in unclear]
    out = []
    if no_label:
        out.append(f"Our menus have no label for {', '.join(no_label)}, so only dish names are checked and we cannot verify that "
                   "any dish is free of it. Tell the user this before they order.")
    for word in unclear:
        meant = suggestion(word)
        out.append(f"We do not recognise the allergy '{word.replace('_', ' ')}'{f' (did you mean {meant}?)' if meant else ''}. To be safe, "
                   "every dish with any allergen label is blocked, and we cannot verify the others. Ask the user what it is "
                   "(and to correct it in their profile, if it is there).")
    return " ".join(out) or None


def _extra_reasons(user: dict, total_paise: int) -> list[str]:
    """I6: why this order needs a second explicit yes (empty = it does not)."""
    reasons = []
    if is_high_value(total_paise):
        reasons.append("the total is above Rs 2,000")
    if user["budget_paise"] and total_paise > user["budget_paise"]:
        reasons.append(f"the total is above the user's budget of {fmt(user['budget_paise'])}")
    unknown = unverifiable(profile_of(user).allergens)
    if unknown:
        reasons.append(f"we cannot verify that it is free of {', '.join(u.replace('_', ' ') for u in unknown)}")
    return reasons


def _restaurant_out(r: dict, km: float, dishes: list[DishOut] | None = None) -> RestaurantOut:
    return RestaurantOut(id=r["id"], name=r["name"], city=r["city"], cuisine=r["cuisine"],
                         rating=float(r["rating"]), price_band=r["price_band"], is_open=r["is_open"],
                         description=r["description"], distance_km=round(km, 1), deliverable=is_deliverable(km),
                         matching_dishes=dishes or [])


def _get_restaurant(conn, restaurant_id: str) -> dict:
    r = conn.execute("SELECT * FROM restaurants WHERE id=%s", (restaurant_id,)).fetchone()
    if not r:
        raise ToolError("RESTAURANT_NOT_FOUND",
                        f"No restaurant with id '{restaurant_id}'. Ids look like 'R001'; "
                        "use search_restaurants to find valid ids.")
    return r


def _now(conn):
    return conn.execute("SELECT now() AS n").fetchone()["n"]


def _tok_in(tok: str, name: str) -> bool:
    """Substring match that tolerates simple plurals ('biryanis' finds 'Biryani')."""
    if tok in name:
        return True
    for suffix in ("es", "s"):
        if tok.endswith(suffix) and len(tok) > len(suffix) + 2 and tok[: -len(suffix)] in name:
            return True
    return False


# Words for an occasion or mood. No dish or cuisine is called that, so as a search word they only hid everything.
_NOT_A_DISH = frozenset(["for", "a", "an", "some", "the", "lunch", "dinner", "breakfast", "brunch", "supper", "meal", "meals", "food", "foods", "dish", "dishes", "something", "anything", "light", "tasty", "nice", "good"])


def _dish_words(query: str | None) -> str | None:
    """'light lunch' -> None (no filter), 'biryani for dinner' keeps biryani. Diet words stay: they are not ignored silently."""
    ws = (query or "").split()
    street = "street" in (query or "").lower()                 # 'Street Food' is a real cuisine
    return " ".join(w for w in ws if w.lower() not in _NOT_A_DISH or (street and w.lower() == "food")) or None


def _dish_matches(d: Dish, *, veg_only, query, max_price, min_spice, max_spice, cuisine="") -> bool:
    if veg_only and effective_veg_type(d) != "veg":
        return False
    # every query word must appear in the dish name OR the restaurant's cuisine, so both
    # 'paneer biryani' and 'dessert' / 'chinese' work (cuisine words are not in dish names)
    hay = f"{d.name} {cuisine}".lower()
    if query and not all(_tok_in(tok, hay) for tok in query.lower().split()):
        return False
    if max_price is not None and d.price_paise > max_price * 100:
        return False
    if min_spice is not None and d.spice_level < min_spice:
        return False
    return not (max_spice is not None and d.spice_level > max_spice)


def _hidden_note(profile, dishes: list[Dish], query: str | None) -> str | None:
    """Every dish of this name breaks the user's food rules: say so, or a client reports 'not found' and keeps searching."""
    named = [d for d in dishes if query and all(_tok_in(w, d.name.lower()) for w in query.lower().split())]
    if not named or any(check_dish(profile, d) is None for d in named):
        return None
    allergens = sorted({a for d in named for a in dish_allergens(d, profile.allergens)})
    why = (f"it contains or may contain {', '.join(a.replace('_', ' ') for a in allergens)}, which this user must avoid" if allergens
           else "it has an allergen label and we do not recognise one of the user's allergies"
           if any(check_dish(profile, d).code == "ALLERGEN" for d in named)
           else f"it does not fit the user's diet ({profile.diet})")
    return (f"'{query}' cannot be ordered by this user: {why}. Tell them so. Searching again, also in another city, will not help; "
            "offer something else.")


# ---------------------------------------------------------------- catalogue
def search_restaurants(conn, user, *, city=None, name=None, cuisine=None, veg_only=False, dish_query=None,
                       max_price_rupees=None, min_rating=None, max_eta_minutes=None,
                       min_spice=None, max_spice=None, include_closed=False, sort="rating",
                       limit=5) -> SearchResult:
    profile = profile_of(user)
    limit = max(1, min(int(limit), 10))
    try:
        city = canonical_city(conn, city or user["city"])
    except ToolError as e:
        raise ToolError(e.code, f"{e.message} The user's city is {user['city']}: search again without `city`.") from None
    loc = _user_loc(user)
    rows = conn.execute("SELECT * FROM restaurants WHERE city=%s", (city,)).fetchall()
    notes: list[str] = []
    if dish_query and (words := _dish_words(dish_query)) != dish_query:
        if not words:
            notes.append(f"'{dish_query}' is not a dish name, so it was ignored: these are the dishes that match the other filters.")
        dish_query = words
    if rows[0]["city"].lower() != user["city"].lower():
        notes.append(f"Searching {rows[0]['city']}, not the user's city. The user's city is {user['city']}: to find food they can order, "
                     "search again without `city`.")
        if any(_delivery_problem(user, r) for r in rows):
            notes.append(f"Browsing only, not deliverable: restaurants more than {MAX_DELIVERY_KM} km from the user's address in "
                         f"{user['city']} cannot deliver to them, and add_to_cart will refuse their dishes.")
    if name:
        wanted = name.strip().lower()
        matched = [r for r in rows if wanted in r["name"].lower()]
        if not matched:
            import difflib
            everyone = conn.execute("SELECT id, name, city FROM restaurants").fetchall()
            close = difflib.get_close_matches(name, [r["name"] for r in everyone], n=3, cutoff=0.6)
            sugg = [f"{r['name']} ({r['id']}, {r['city']})" for r in everyone if r["name"] in close]
            notes.append(f"No restaurant named like '{name}' in {rows[0]['city']}."
                         + (f" Did you mean: {'; '.join(sugg)}? Ask the user which one." if sugg else ""))
        rows = matched
    if cuisine:
        rows = [r for r in rows if cuisine.lower() in r["cuisine"].lower()]
    if min_rating is not None:
        rows = [r for r in rows if float(r["rating"]) >= min_rating]
    if not include_closed:
        if name and rows and not any(r["is_open"] for r in rows):
            notes.append(f"{', '.join(r['name'] for r in rows[:3])}: closed right now and cannot take orders.")
        rows = [r for r in rows if r["is_open"]]
    dish_rows = conn.execute("SELECT * FROM dishes WHERE restaurant_id = ANY(%s)",
                             ([r["id"] for r in rows],)).fetchall()
    by_rest: dict[str, list[Dish]] = {}
    for dr in dish_rows:
        by_rest.setdefault(dr["restaurant_id"], []).append(_dish(dr))
    found = []
    for r in rows:
        km = _km(loc, r)
        ok = [d for d in by_rest.get(r["id"], [])
              if check_dish(profile, d) is None
              and _dish_matches(d, veg_only=veg_only, query=dish_query, max_price=max_price_rupees,
                                min_spice=min_spice, max_spice=max_spice, cuisine=r["cuisine"])
              and (max_eta_minutes is None or (_eta(d.prep_minutes, km) or math.inf) <= max_eta_minutes)]
        if ok:
            ok.sort(key=lambda d: (-d.rating, d.price_paise))
            found.append((r, km, ok))
    keyf = {"rating": lambda t: (-float(t[0]["rating"]), t[1]),
            "eta": lambda t: min(d.prep_minutes for d in t[2]) + travel_minutes(t[1]),
            "price": lambda t: min(d.price_paise for d in t[2])}.get(sort, None)
    if keyf is None:
        raise ToolError("BAD_SORT", "sort must be one of: rating, eta, price.")
    found.sort(key=keyf)
    out = [_restaurant_out(r, km, [_dish_out(d, km) for d in ok[:5]]) for r, km, ok in found[:limit]]
    if warning := _allergy_warning(user):
        notes.append(warning)
    if not out:
        hidden = _hidden_note(profile, [d for ds in by_rest.values() for d in ds], dish_query)
        notes.append(hidden or "No restaurant matched every filter and the user's diet/allergens. "
                     "Relax one filter (price, ETA, spice, cuisine) and retry.")
        if dish_query:   # actionable fallback: similar dishes (last word of the query, e.g. 'biryani')
            head = dish_query.lower().split()[-1]
            pool = [(d, r) for r in rows for d in by_rest.get(r["id"], [])
                    if check_dish(profile, d) is None and _tok_in(head, f"{d.name} {r['cuisine']}".lower())
                    and _dish_matches(d, veg_only=veg_only, query=None, max_price=max_price_rupees,
                                      min_spice=min_spice, max_spice=max_spice)]
            pool.sort(key=lambda t: -t[0].rating)
            seen, sugg = set(), []
            for d, r in pool:
                base = re.sub(r" \((Regular|Large|Combo|Special)\)$", "", d.name)
                if base not in seen:
                    seen.add(base)
                    sugg.append(f"{base} at {r['name']} ({r['id']})")
            if sugg:
                notes.append(f"No dish matching '{dish_query}' here. Similar dishes you can offer or "
                             f"substitute: {'; '.join(sugg[:4])}.")
    return SearchResult(count=len(found), restaurants=out, notes=notes)


def get_menu(conn, user, *, restaurant_id, veg_only=False, query=None, max_price_rupees=None,
             min_spice=None, max_spice=None) -> MenuResult:
    r = _get_restaurant(conn, restaurant_id)
    profile = profile_of(user)
    query = _dish_words(query)
    km = _km(_user_loc(user), r)
    dishes = [_dish(x) for x in conn.execute(
        "SELECT * FROM dishes WHERE restaurant_id=%s ORDER BY id", (restaurant_id,))]
    safe = [d for d in dishes if check_dish(profile, d) is None]
    shown = [d for d in safe if _dish_matches(d, veg_only=veg_only, query=query,
                                              max_price=max_price_rupees, min_spice=min_spice,
                                              max_spice=max_spice, cuisine=r["cuisine"])]
    notes = []
    if not r["is_open"]:
        notes.append("This restaurant is closed right now and cannot take orders.")
    far = _delivery_problem(user, r)
    if far:
        notes.append(far)
    if warning := _allergy_warning(user):
        notes.append(warning)
    if len(safe) < len(dishes):
        notes.append(f"{len(dishes) - len(safe)} dishes are hidden because they conflict with the "
                     "user's diet or allergens; they are not available to this user.")
    if not shown and (hidden := _hidden_note(profile, dishes, query)):
        notes.append(hidden)
    return MenuResult(restaurant=_restaurant_out(r, km), dishes=[_dish_out(d, km) for d in shown],
                      hidden_unsafe_count=len(dishes) - len(safe), notes=notes)


# ---------------------------------------------------------------- cart
def _load_cart(conn, user_id, lock=False):
    cart = conn.execute(f"SELECT * FROM carts WHERE user_id=%s{' FOR UPDATE' if lock else ''}",
                        (user_id,)).fetchone()
    if not cart:
        return None, []
    items = conn.execute(
        """SELECT d.*, ci.qty FROM cart_items ci JOIN dishes d ON d.id=ci.dish_id
           WHERE ci.user_id=%s ORDER BY d.id""", (user_id,)).fetchall()
    return cart, items


def _lines(items, profile=None) -> list[CartLine]:
    out = []
    for it in items:
        d = _dish(it)
        v = check_dish(profile, d) if profile else None
        out.append(CartLine(dish_id=d.id, name=d.name, quantity=it["qty"],
                            unit_price_paise=d.price_paise,
                            line_total_paise=d.price_paise * it["qty"],
                            blocked_reason=v.message if v else None))
    return out


def view_cart(conn, user) -> CartView:
    cart, items = _load_cart(conn, user["id"])
    if not cart or not items:
        return CartView(empty=True, version=cart["version"] if cart else 0)
    r = _get_restaurant(conn, cart["restaurant_id"])
    lines = _lines(items, profile_of(user))
    t = compute_totals([(ln.unit_price_paise, ln.quantity) for ln in lines])
    km = _km(_user_loc(user), r)
    warnings = []
    if not r["is_open"]:
        warnings.append(f"{r['name']} is closed; this cart cannot be ordered.")
    far = _delivery_problem(user, r)
    if far:
        warnings.append(f"{far} Remove these dishes, or add one from a nearby restaurant with replace_cart=true.")
    if warning := _allergy_warning(user):
        warnings.append(warning)
    if (n := sum(ln.quantity for ln in lines)) > MAX_ITEMS_PER_ORDER:
        warnings.append(f"{n} items in the cart; an order can have at most {MAX_ITEMS_PER_ORDER}.")
    for ln in lines:
        if ln.blocked_reason:
            warnings.append(f"{ln.name}: {ln.blocked_reason} Remove it (add_to_cart quantity 0, mode 'set').")
    if user["budget_paise"] and t.total_paise > user["budget_paise"]:
        warnings.append(f"Total {fmt(t.total_paise)} is above the user's budget {fmt(user['budget_paise'])}.")
    if is_high_value(t.total_paise):
        warnings.append("Total is above Rs 2,000: placing it needs an extra explicit confirmation.")
    return CartView(empty=False, restaurant_id=r["id"], restaurant_name=r["name"],
                    is_open=r["is_open"], lines=lines, subtotal_paise=t.subtotal_paise,
                    fees_paise=t.fees_paise, total_paise=t.total_paise, total=fmt(t.total_paise),
                    eta_minutes=_eta(max(i["prep_minutes"] for i in items), km),
                    version=cart["version"], warnings=warnings)


def add_to_cart(conn, user, *, dish_id, quantity=1, mode="add", replace_cart=False) -> CartView:
    if mode not in ("add", "set"):
        raise ToolError("BAD_MODE", "mode must be 'add' (increase quantity) or 'set' (exact quantity).")
    if not isinstance(quantity, int) or quantity < 0 or quantity > MAX_QTY_PER_DISH:
        raise ToolError("BAD_QUANTITY", f"quantity must be an integer 0..{MAX_QTY_PER_DISH}.")
    if quantity == 0 and mode == "add":
        raise ToolError("BAD_QUANTITY", "quantity 0 only makes sense with mode 'set' (removes the dish).")
    uid = user["id"]
    conn.execute("INSERT INTO carts(user_id) VALUES (%s) ON CONFLICT DO NOTHING", (uid,))
    cart, items = _load_cart(conn, uid, lock=True)
    existing = {i["id"]: i["qty"] for i in items}
    if quantity == 0:  # removal is always safe
        if dish_id not in existing:
            raise ToolError("DISH_NOT_IN_CART", f"{dish_id} is not in the cart; view_cart shows what is.")
        conn.execute("DELETE FROM cart_items WHERE user_id=%s AND dish_id=%s", (uid, dish_id))
    else:
        row = conn.execute("SELECT * FROM dishes WHERE id=%s", (dish_id,)).fetchone()
        if not row:
            raise ToolError("DISH_NOT_FOUND", f"No dish '{dish_id}'. Ids look like 'D0001'; "
                            "get a valid id from get_menu or search_restaurants.")
        dish = _dish(row)
        v = check_dish(profile_of(user), dish)          # I2 + I3: blocked before touching the cart
        if v:
            raise ToolError(v.code, v.message, dish_id=dish_id)
        r = _get_restaurant(conn, dish.restaurant_id)
        _check_delivery_area(user, r, f"Pick a dish from a restaurant in {user['city']} "
                             "(search_restaurants searches there by default).")     # I10 at add time
        if not r["is_open"]:                              # I4 at add time
            raise ToolError("RESTAURANT_CLOSED", f"{r['name']} is closed and cannot take orders. "
                            "Pick a dish from an open restaurant.")
        if items and cart["restaurant_id"] != dish.restaurant_id:
            if not replace_cart:
                raise ToolError("CART_OTHER_RESTAURANT",
                                "The cart has dishes from another restaurant (one restaurant per "
                                "order). Ask the user; if they want to switch, call add_to_cart "
                                "again with replace_cart=true.")
            conn.execute("DELETE FROM cart_items WHERE user_id=%s", (uid,))
            existing = {}
        new_qty = existing.get(dish_id, 0) + quantity if mode == "add" else quantity
        if new_qty > MAX_QTY_PER_DISH:
            raise ToolError("BAD_QUANTITY", f"At most {MAX_QTY_PER_DISH} of one dish per order "
                            f"(would be {new_qty}).")
        before = existing.get(dish_id, 0)
        total = sum(existing.values()) - before + new_qty
        if total > MAX_ITEMS_PER_ORDER and new_qty > before:      # making an oversized cart smaller is always fine
            raise ToolError("TOO_MANY_ITEMS", f"At most {MAX_ITEMS_PER_ORDER} items per order (would be {total}). "
                            "Nothing was added. Lower the quantity or remove other dishes first.")
        conn.execute(
            """INSERT INTO cart_items(user_id,dish_id,qty) VALUES (%s,%s,%s)
               ON CONFLICT (user_id,dish_id) DO UPDATE SET qty=EXCLUDED.qty""", (uid, dish_id, new_qty))
        conn.execute("UPDATE carts SET restaurant_id=%s WHERE user_id=%s", (dish.restaurant_id, uid))
    left = conn.execute("SELECT count(*) n FROM cart_items WHERE user_id=%s", (uid,)).fetchone()["n"]
    conn.execute("UPDATE carts SET version=version+1, updated_at=now(),"
                 " restaurant_id=CASE WHEN %s=0 THEN NULL ELSE restaurant_id END WHERE user_id=%s",
                 (left, uid))
    return view_cart(conn, user)


# ---------------------------------------------------------------- order guard
def _cart_hash(restaurant_id: str, lines: list[CartLine]) -> str:
    payload = json.dumps([restaurant_id, sorted((ln.dish_id, ln.quantity, ln.unit_price_paise)
                                                for ln in lines)])
    return hashlib.sha256(payload.encode()).hexdigest()


def _address_hash(user: dict) -> str:
    payload = json.dumps([delivery_address(user), user["address_lat"], user["address_lng"]])
    return hashlib.sha256(payload.encode()).hexdigest()


def _validate_for_order(conn, user, cart, items):
    """Re-run EVERY safety check on the live cart (called at preview AND at place: I2,I3,I4,I10)."""
    if not cart or not items:
        raise ToolError("CART_EMPTY", "The cart is empty. Add dishes with add_to_cart first.")
    r = _get_restaurant(conn, cart["restaurant_id"])
    _check_delivery_area(user, r, f"Replace the cart: add a dish from a restaurant in {user['city']} "
                         "with replace_cart=true, then preview again.")
    if problem := address_problem(user["address_text"], user["city"]):     # profiles saved before this rule
        raise ToolError("ADDRESS_CITY_MISMATCH", problem)
    if not r["is_open"]:
        raise ToolError("RESTAURANT_CLOSED", f"{r['name']} is closed and cannot take orders.")
    n = sum(it["qty"] for it in items)
    if n > MAX_ITEMS_PER_ORDER:                              # carts filled before this limit existed
        raise ToolError("TOO_MANY_ITEMS", f"The cart has {n} items; an order can have at most {MAX_ITEMS_PER_ORDER}. "
                        "Remove some (add_to_cart mode 'set'), then preview again.")
    profile = profile_of(user)
    for it in items:
        v = check_dish(profile, _dish(it))
        if v:
            raise ToolError(v.code, v.message + " Remove it from the cart "
                            "(add_to_cart quantity 0, mode 'set').", dish_id=it["id"])
    return r


def preview_order(conn, user, *, max_total_rupees=None) -> PreviewResult:
    """Lock order here and in place_order: cart first, then confirmation (no deadlock)."""
    cart, items = _load_cart(conn, user["id"], lock=True)
    # Any preview attempt replaces the older one, also when THIS one is refused: a user who asked for
    # 'under 300' must not be able to say yes to the Rs 373 preview from before.
    conn.execute("UPDATE confirmations SET expires_at=now() WHERE user_id=%s AND used_at IS NULL "
                 "AND expires_at>now()", (user["id"],))
    try:
        return _build_preview(conn, user, cart, items, max_total_rupees)
    except ToolError as e:
        e.keep_writes = True
        raise


def _build_preview(conn, user, cart, items, max_total_rupees) -> PreviewResult:
    r = _validate_for_order(conn, user, cart, items)
    lines = _lines(items)
    t = compute_totals([(ln.unit_price_paise, ln.quantity) for ln in lines])
    if max_total_rupees is not None and t.total_paise > int(max_total_rupees) * 100:
        raise ToolError("OVER_REQUEST_BUDGET",
                        f"Total {fmt(t.total_paise)} (items {fmt(t.subtotal_paise)} + fees "
                        f"{fmt(t.fees_paise)}) exceeds the user's limit of Rs {int(max_total_rupees)}. "
                        "Remove or swap items for cheaper ones, then preview again.",
                        total_paise=t.total_paise)
    reasons = _extra_reasons(user, t.total_paise)
    km = _km(_user_loc(user), r)
    eta = eta_minutes(max(i["prep_minutes"] for i in items), km)
    cid = "cf_" + secrets.token_urlsafe(16)
    ttl = settings.confirmation_ttl_seconds
    row = conn.execute(
        """INSERT INTO confirmations(id,user_id,cart_hash,address_hash,total_paise,requires_extra,expires_at)
           VALUES (%s,%s,%s,%s,%s,%s, now() + make_interval(secs => %s)) RETURNING expires_at""",
        (cid, user["id"], _cart_hash(r["id"], lines), _address_hash(user), t.total_paise, bool(reasons), ttl)).fetchone()
    extra = "; ".join(reasons) or None
    nxt = ("Show this cart, the total and the ETA to the user and ask for an explicit yes. Only after "
           "the user says yes, call place_order with this confirmation_id.")
    if extra:
        nxt += (f" Because {extra}, that first place_order will answer NEEDS_EXTRA_CONFIRMATION and order "
                "nothing: then ask the user a SECOND time and follow the instructions in that answer.")
    return PreviewResult(confirmation_id=cid, expires_at=row["expires_at"], expires_in_seconds=ttl,
                         restaurant_id=r["id"], restaurant_name=r["name"], lines=lines,
                         subtotal_paise=t.subtotal_paise, fees_paise=t.fees_paise,
                         total_paise=t.total_paise, total=fmt(t.total_paise), eta_minutes=eta,
                         delivery_address=delivery_address(user),
                         requires_extra_confirmation=bool(reasons), extra_confirmation_reason=extra,
                         warnings=[w for w in [_allergy_warning(user)] if w],
                         next_step=nxt)


def place_order(conn, user, *, confirmation_id, acknowledge_high_value=False) -> OrderOut:
    invalid = ToolError("INVALID_CONFIRMATION",
                        "Unknown confirmation_id. Call preview_order, show the user the preview, "
                        "and use the confirmation_id it returns.")
    if not isinstance(confirmation_id, str) or len(confirmation_id) > 100:
        raise invalid
    cart, items = _load_cart(conn, user["id"], lock=True)
    c = conn.execute("SELECT * FROM confirmations WHERE id=%s AND user_id=%s FOR UPDATE",
                     (confirmation_id, user["id"])).fetchone()
    if not c:                                  # also covers another user's id: no existence leak
        raise invalid
    if c["used_at"] is not None:
        raise ToolError("CONFIRMATION_ALREADY_USED",
                        "This confirmation was already used"
                        + (f" and produced order {c['order_id']}" if c["order_id"] else "")
                        + ". No new order was created. Use track_order to see it.",
                        order_id=str(c["order_id"]) if c["order_id"] else None)
    if c["expires_at"] <= _now(conn):
        raise ToolError("CONFIRMATION_EXPIRED", "This confirmation expired (or was replaced by a "
                        "newer preview). Call preview_order again and re-confirm with the user.")
    r = _validate_for_order(conn, user, cart, items)
    lines = _lines(items)
    if _cart_hash(r["id"], lines) != c["cart_hash"]:
        raise ToolError("CART_CHANGED", "The cart changed after it was previewed. Call preview_order "
                        "again, show the user the new total and get a fresh confirmation.")
    if c["address_hash"] != _address_hash(user):
        raise ToolError("ADDRESS_CHANGED", "The delivery address changed after the preview, so nothing was ordered. "
                        "Preview the order again and confirm the new address.")
    t = compute_totals([(ln.unit_price_paise, ln.quantity) for ln in lines])
    if t.total_paise != c["total_paise"]:
        raise ToolError("CART_CHANGED", "Prices changed since the preview. Call preview_order again.")
    # I6, two separate steps: the first call is always refused, whatever flag it carries. now() is the start of
    # this request, so a request sent before (or together with) the question cannot be its answer.
    asked = c["extra_asked_at"] is not None and c["extra_asked_at"] < _now(conn)
    # reasons are worked out again here: the user may have changed the budget or allergies after the preview,
    # or between the two questions. A yes counts only for the reasons they were told.
    reasons = _extra_reasons(user, t.total_paise)
    needs_extra = c["requires_extra"] or bool(reasons)
    new_reason = bool(set(reasons) - set(c["extra_reasons"] or []))
    if needs_extra and (new_reason or not (asked and acknowledge_high_value)):
        if c["extra_asked_at"] is None or new_reason:
            conn.execute("UPDATE confirmations SET extra_asked_at=clock_timestamp(), extra_reasons=%s WHERE id=%s",
                         (reasons, c["id"]))
        raise ToolError("NEEDS_EXTRA_CONFIRMATION",
                        "This order needs a second confirmation because "
                        f"{'; '.join(reasons) or 'it was flagged at preview'}. Ask the "
                        "user to confirm AGAIN explicitly, then call place_order with the same "
                        "confirmation_id and acknowledge_high_value=true. No order was placed.",
                        keep_writes=True)
    km = _km(_user_loc(user), r)
    eta = eta_minutes(max(i["prep_minutes"] for i in items), km)
    oid = conn.execute(
        """INSERT INTO orders(user_id,restaurant_id,status,subtotal_paise,fees_paise,total_paise,
             eta_minutes,address_text,address_lat,address_lng,confirmation_id)
           VALUES (%s,%s,'PLACED',%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (user["id"], r["id"], t.subtotal_paise, t.fees_paise, t.total_paise, eta,
         delivery_address(user), user["address_lat"], user["address_lng"], confirmation_id)
    ).fetchone()["id"]
    for ln in lines:
        conn.execute("INSERT INTO order_items(order_id,dish_id,name,unit_paise,qty) VALUES (%s,%s,%s,%s,%s)",
                     (oid, ln.dish_id, ln.name, ln.unit_price_paise, ln.quantity))
    conn.execute("UPDATE confirmations SET used_at=now(), order_id=%s WHERE id=%s", (oid, confirmation_id))
    conn.execute("DELETE FROM cart_items WHERE user_id=%s", (user["id"],))
    conn.execute("UPDATE carts SET restaurant_id=NULL, version=version+1, updated_at=now() "
                 "WHERE user_id=%s", (user["id"],))
    return _order_out(conn, conn.execute("SELECT * FROM orders WHERE id=%s", (oid,)).fetchone())


# ---------------------------------------------------------------- orders
def _order_out(conn, o: dict) -> OrderOut:
    items = conn.execute(
        """SELECT oi.*, d.prep_minutes FROM order_items oi JOIN dishes d ON d.id=oi.dish_id
           WHERE oi.order_id=%s ORDER BY oi.dish_id""", (o["id"],)).fetchall()
    r = conn.execute("SELECT name FROM restaurants WHERE id=%s", (o["restaurant_id"],)).fetchone()
    now = _now(conn)
    status = derive_status(o["placed_at"], now, o["eta_minutes"], max(i["prep_minutes"] for i in items),
                           o["cancelled_at"] is not None, settings.sim_seconds_per_min)
    elapsed_sim_min = (now - o["placed_at"]).total_seconds() / settings.sim_seconds_per_min
    remaining = 0 if status in ("DELIVERED", "CANCELLED") else max(0, round(o["eta_minutes"] - elapsed_sim_min))
    return OrderOut(
        order_id=str(o["id"]), status=status, restaurant_id=o["restaurant_id"], restaurant_name=r["name"],
        lines=[CartLine(dish_id=i["dish_id"], name=i["name"], quantity=i["qty"],
                        unit_price_paise=i["unit_paise"], line_total_paise=i["unit_paise"] * i["qty"])
               for i in items],
        subtotal_paise=o["subtotal_paise"], fees_paise=o["fees_paise"], total_paise=o["total_paise"],
        total=fmt(o["total_paise"]), eta_minutes=o["eta_minutes"], eta_remaining_minutes=remaining,
        placed_at=o["placed_at"], cancellable=can_cancel(status), delivery_address=o["address_text"])


def _get_order(conn, user, order_id, lock=False):
    try:
        oid = uuid.UUID(str(order_id))
    except ValueError:
        oid = None
    row = conn.execute(f"SELECT * FROM orders WHERE id=%s AND user_id=%s{' FOR UPDATE' if lock else ''}",
                       (oid, user["id"])).fetchone() if oid else None
    if not row:  # same answer for 'does not exist' and 'belongs to someone else' (I5)
        raise ToolError("ORDER_NOT_FOUND", "No such order for this user. Use track_order without an "
                        "order_id to see the latest order.")
    return row


def track_order(conn, user, *, order_id=None) -> TrackResult:
    recent = [str(r["id"]) for r in conn.execute(
        "SELECT id FROM orders WHERE user_id=%s ORDER BY placed_at DESC LIMIT 5", (user["id"],))]
    if order_id is None:
        if not recent:
            raise ToolError("ORDER_NOT_FOUND", "This user has no orders yet.")
        order_id = recent[0]
    return TrackResult(order=_order_out(conn, _get_order(conn, user, order_id)), recent_order_ids=recent)


def cancel_order(conn, user, *, order_id) -> OrderOut:
    o = _get_order(conn, user, order_id, lock=True)
    cur = _order_out(conn, o)
    if cur.status == "CANCELLED":
        return cur                                   # idempotent
    if not cur.cancellable:
        raise ToolError("ORDER_NOT_CANCELLABLE",
                        f"Order is {cur.status}; orders can only be cancelled before they go out for "
                        "delivery (PLACED, ACCEPTED or PREPARING).", status=cur.status)
    conn.execute("UPDATE orders SET cancelled_at=now(), status='CANCELLED' WHERE id=%s", (o["id"],))
    return _order_out(conn, conn.execute("SELECT * FROM orders WHERE id=%s", (o["id"],)).fetchone())


__all__ = [
    "add_to_cart",
    "cancel_order",
    "get_menu",
    "place_order",
    "preview_order",
    "search_restaurants",
    "track_order",
    "view_cart",
]
