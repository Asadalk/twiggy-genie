"""REST API: accounts, profile, the evaluation token endpoint, and the commerce routes."""
import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import time
from datetime import timedelta
from typing import Annotated, Literal

import anyio
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, EmailStr, Field, StringConstraints

from twiggy import agent, auth, demo, lifecycle, limits, suggestions, tools, usual
from twiggy.address import address_problem, default_address
from twiggy.allergens import normalize_allergens
from twiggy.config import settings
from twiggy.db import connect
from twiggy.errors import ToolError, internal_error
from twiggy.llm import GroqLLM, LLMError
from twiggy.schemas import CartView, MenuResult, OrderOut, PreviewResult, SearchResult, TrackResult
from twiggy.trace import event

router = APIRouter(prefix="/api")
log = logging.getLogger("twiggy.chat")

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
PLAIN = r"^[^\x00-\x1f\x7f]*$"               # no control characters: Postgres rejects NUL
Allergen = Annotated[str, StringConstraints(min_length=1, max_length=30, pattern=PLAIN)]
City = Annotated[str, StringConstraints(min_length=2, max_length=40, pattern=PLAIN)]
Name = Annotated[str, StringConstraints(max_length=80, pattern=PLAIN)]
Address = Annotated[str, StringConstraints(max_length=200, pattern=PLAIN)]
# generous on purpose: automated judges may create many users quickly from one address
EVAL_PER_IP_PER_HOUR = 600
EVAL_GLOBAL_PER_HOUR = 10_000
# order tracking: how often a stream looks at the order, and how long one may stay open (Vercel stops a function at 300 s)
STREAM_CHECK_SECONDS = 3.0
STREAM_SECONDS = 240.0


class EvalTokenIn(BaseModel):
    diet: Diet
    allergens: list[Allergen] = Field(default_factory=list, max_length=12)
    city: City
    budget: int | None = Field(default=None, ge=1, le=100_000)


class SignupIn(EvalTokenIn):
    email: EmailStr
    password: Annotated[str, StringConstraints(min_length=8, max_length=128)]
    name: Name = ""
    address: Address = ""


class LoginIn(BaseModel):
    email: EmailStr
    password: Annotated[str, StringConstraints(max_length=128)]


class ProfilePatch(BaseModel):
    name: Name | None = None
    diet: Diet | None = None
    allergens: list[Allergen] | None = Field(default=None, max_length=12)
    city: City | None = None
    address: Address | None = None
    budget: int | None = Field(default=None, ge=1, le=100_000)


def _err(e: ToolError, status=400):
    return HTTPException(status, e.as_dict())


def current_user(authorization: str | None = Header(default=None)) -> dict:
    token = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else ""
    with connect() as conn:
        user = auth.user_for_token(conn, token) if token else None
    if not user:
        raise HTTPException(401, {"error": "unauthorized", "message": "Missing or invalid bearer token."},
                            headers={"WWW-Authenticate": 'Bearer realm="twiggy"'})
    return user


CurrentUser = Annotated[dict, Depends(current_user)]


def _public(user: dict) -> dict:
    return {"id": str(user["id"]), "email": user["email"], "name": user["name"], "diet": user["diet"],
            "allergens": sorted(auth.profile_of(user).allergens), "city": user["city"], "address": user["address_text"],
            "budget": user["budget_paise"] // 100 if user["budget_paise"] else None,
            "demo": user["name"] == demo.NAME and user["is_eval"], "shared": demo.is_public_email(user["email"])}


def _ip_hash(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    ip = fwd.split(",")[0].strip() or (request.client.host if request.client else "unknown")
    if ":" in ip:                       # one IPv6 customer owns a whole /64: count it as one address
        try:
            ip = str(ipaddress.ip_network(f"{ip}/64", strict=False))
        except ValueError:
            pass
    return hmac.new(settings.token_hash_pepper.encode(), ip.encode(), hashlib.sha256).hexdigest()[:32]


def _limit(rules: list[limits.Limit], key: str, what: str) -> None:
    try:
        limits.hit(rules, key)
    except limits.RateLimited as e:
        raise HTTPException(429, {"error": "rate_limited", "message": f"Too many {what}. Try again in {e.retry_after} seconds."},
                            headers={"Retry-After": str(e.retry_after)}) from None


@router.post("/eval/token")
def eval_token(body: EvalTokenIn, request: Request) -> dict:
    """Create a FRESH user with this profile and return a bearer token usable on /mcp."""
    ip = _ip_hash(request)
    try:
        with connect() as conn:
            n_ip = conn.execute("SELECT count(*) n FROM eval_token_events WHERE ip_hash=%s AND "
                                "created_at > now() - interval '1 hour'", (ip,)).fetchone()["n"]
            n_all = conn.execute("SELECT count(*) n FROM eval_token_events WHERE "
                                 "created_at > now() - interval '1 hour'").fetchone()["n"]
            if n_ip >= EVAL_PER_IP_PER_HOUR or n_all >= EVAL_GLOBAL_PER_HOUR:
                raise HTTPException(429, {"error": "rate_limited",
                                          "message": "Too many eval tokens requested; retry later."})
            uid = auth.create_user(conn, diet=body.diet, allergens=body.allergens, city=body.city,
                                   budget_rupees=body.budget, is_eval=True)
            token = auth.issue_token(conn, uid, "eval", ttl=timedelta(days=45))
            conn.execute("INSERT INTO eval_token_events(ip_hash) VALUES (%s)", (ip,))
    except ToolError as e:
        raise _err(e, 422) from None
    return {"token": token}


@router.post("/demo")
def try_demo(request: Request) -> dict:
    """One click: a throwaway account of your own with made-up past orders."""
    _demo_limit(request)
    with connect() as conn:
        return {"token": demo.new_visitor(conn)}


def _demo_limit(request: Request) -> None:
    _limit(limits.DEMO_PER_IP, _ip_hash(request), "demo sign-ins from this network")
    _limit(limits.DEMO_ALL, "all", "demo sign-ins")


@router.post("/auth/signup")
def signup(body: SignupIn, request: Request) -> dict:
    if demo.is_public_email(body.email):
        raise HTTPException(409, {"error": "email_taken", "message": "Email already registered."})
    _limit(limits.SIGNUP_PER_IP, _ip_hash(request), "new accounts from this network")
    try:
        with connect() as conn:
            if conn.execute("SELECT 1 FROM users WHERE email=lower(%s)", (body.email,)).fetchone():
                raise HTTPException(409, {"error": "email_taken", "message": "Email already registered."})
            uid = auth.create_user(conn, diet=body.diet, allergens=body.allergens, city=body.city,
                                   budget_rupees=body.budget, email=body.email.lower(),
                                   password=body.password, name=body.name, address_text=body.address)
            token = auth.issue_token(conn, uid, "web", ttl=timedelta(days=30))
    except ToolError as e:
        raise _err(e, 422) from None
    return {"token": token}


@router.post("/auth/login")
def login(body: LoginIn, request: Request) -> dict:
    # Only failures count. The attempt is counted BEFORE the password check (parallel guesses cannot slip past)
    # and given back on success.
    if demo.is_public_login(body.email, body.password):        # no per-account lock here: its password is public anyway
        _demo_limit(request)
        with connect() as conn:
            return {"token": demo.public_login(conn)}
    ip, email = _ip_hash(request), hashlib.sha256(body.email.lower().encode()).hexdigest()[:32]
    _limit(limits.LOGIN_FAILS_PER_IP, ip, "failed logins")
    _limit(limits.LOGIN_FAILS_PER_EMAIL, email, "failed logins")
    with connect() as conn:
        u = conn.execute("SELECT id, password_hash FROM users WHERE email=lower(%s)",
                         (body.email,)).fetchone()
        # verify even when the user is unknown, so response time does not reveal registered emails
        ok = auth.verify_password(body.password, u["password_hash"] if u and u["password_hash"]
                                  else "scrypt$00$00")
        if not (u and ok):
            raise HTTPException(401, {"error": "bad_credentials", "message": "Wrong email or password."})
        token = auth.issue_token(conn, str(u["id"]), "web", ttl=timedelta(days=30))
    limits.refund(limits.LOGIN_FAILS_PER_IP, ip)
    limits.refund(limits.LOGIN_FAILS_PER_EMAIL, email)
    return {"token": token}


@router.get("/me")
def me(user: CurrentUser) -> dict:
    return _public(user)


@router.get("/me/usual")
def my_usual(user: CurrentUser) -> dict:
    """The one suggestion shown when a chat opens. null when there are no past orders or it cannot be ordered right now."""
    with connect() as conn:
        u = usual.find_usual(conn, user)
    return {"usual": None if u is None or u.problem else {"dish": u.dish, "restaurant": u.restaurant, "price_paise": u.price_paise, "times": u.times}}


@router.get("/me/suggestions")
def my_suggestions(user: CurrentUser) -> dict:
    """Dishes for this time of day, shown when a chat opens. Read only; an empty list when nothing passes the ordering checks."""
    with connect() as conn:
        title, dishes = suggestions.suggest(conn, user)
    return {"title": title, "dishes": [{"dish": s.dish, "restaurant": s.restaurant, "price_paise": s.price_paise} for s in dishes]}


@router.patch("/me")
def update_me(patch: ProfilePatch, user: CurrentUser) -> dict:
    if demo.is_public_email(user["email"]) and demo.leaves_text(user, patch.name, patch.address, patch.allergens):
        raise HTTPException(403, {"error": "shared_account", "message": "This demo login is shared by everybody, so its name and address "
                                  "cannot be changed and allergies must be chosen from the list. Use \"Try demo\" to get an account of your own."})
    try:
        with connect() as conn:
            # re-read under a lock, so two edits at the same moment cannot undo each other
            user = conn.execute("SELECT * FROM users WHERE id=%s FOR UPDATE", (user["id"],)).fetchone()
            city = auth.canonical_city(conn, patch.city) if patch.city else user["city"]
            address, lat, lng = user["address_text"], user["address_lat"], user["address_lng"]
            if patch.address is not None:
                address = patch.address.strip() or default_address(city)
            if city != user["city"]:
                lat, lng = auth.city_centroid(conn, city)
                if address == user["address_text"]:       # no new address given: the old one is in the old city
                    address = default_address(city)
            if problem := address_problem(address, city):
                raise ToolError("ADDRESS_CITY_MISMATCH", problem)
            row = conn.execute(
                """UPDATE users SET name=%s, diet=%s, allergens=%s, city=%s, address_text=%s,
                     address_lat=%s, address_lng=%s, budget_paise=%s WHERE id=%s RETURNING *""",
                (patch.name if patch.name is not None else user["name"], patch.diet or user["diet"],
                 sorted(normalize_allergens(patch.allergens)) if patch.allergens is not None else user["allergens"],
                 city, address, lat, lng,
                 patch.budget * 100 if patch.budget else user["budget_paise"], user["id"])).fetchone()
    except ToolError as e:
        raise _err(e, 422) from None
    return _public(row)


# ---- commerce routes: thin wrappers over tools.call_tool, so every rule in service.py applies exactly as on /mcp
Id = Annotated[str, StringConstraints(min_length=1, max_length=60, pattern=r"^[\w-]+$")]
Text = Annotated[str, StringConstraints(max_length=100, pattern=PLAIN)]
Rupees = Annotated[int, Field(ge=1, le=100_000)]
Spice = Annotated[int, Field(ge=0, le=5)]


class MenuQuery(BaseModel):
    veg_only: bool = False
    query: Text | None = None
    max_price_rupees: Rupees | None = None
    min_spice: Spice | None = None
    max_spice: Spice | None = None


class SearchQuery(BaseModel):
    city: Text | None = None
    name: Text | None = None
    cuisine: Text | None = None
    veg_only: bool = False
    dish_query: Text | None = None
    max_price_rupees: Rupees | None = None
    min_rating: Annotated[float, Field(ge=0, le=5)] | None = None
    max_eta_minutes: Annotated[int, Field(ge=1, le=240)] | None = None
    min_spice: Spice | None = None
    max_spice: Spice | None = None
    include_closed: bool = False
    sort: Literal["rating", "eta", "price"] = "rating"
    limit: Annotated[int, Field(ge=1, le=10)] = 5


class CartItemIn(BaseModel):
    dish_id: Id
    quantity: Annotated[int, Field(ge=0, le=20)] = 1
    mode: Literal["add", "set"] = "add"
    replace_cart: bool = False


class PreviewIn(BaseModel):
    max_total_rupees: Rupees | None = None


class PlaceIn(BaseModel):
    confirmation_id: Annotated[str, StringConstraints(max_length=100)]
    acknowledge_high_value: bool = False


def _tool(user: dict, name: str, args: dict, **kw):
    """Run one commerce tool. A rule refusal becomes 404 (no such thing) or 409 (not allowed now)."""
    try:
        return tools.call_tool(user, name, args, **kw)
    except ToolError as e:
        status = {"INTERNAL_ERROR": 500, "INVALID_INPUT": 422, "UNKNOWN_CITY": 404}.get(
            e.code, 404 if e.code.endswith("_NOT_FOUND") else 409)
        raise _err(e, status) from None


@router.get("/restaurants")
def search(q: Annotated[SearchQuery, Query()], user: CurrentUser) -> SearchResult:
    """Search restaurants. Only dishes that are safe for the user's diet and allergens are returned."""
    return _tool(user, "search_restaurants", q.model_dump())


@router.get("/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: Id, q: Annotated[MenuQuery, Query()], user: CurrentUser) -> MenuResult:
    return _tool(user, "get_menu", {"restaurant_id": restaurant_id, **q.model_dump()})


@router.get("/cart")
def cart(user: CurrentUser) -> CartView:
    return _tool(user, "view_cart", {}, audit=False)


@router.post("/cart/items")
def add_item(body: CartItemIn, user: CurrentUser) -> CartView:
    """Add, change (mode 'set') or remove (mode 'set', quantity 0) a dish."""
    return _tool(user, "add_to_cart", body.model_dump())


@router.post("/orders/preview")
def preview(body: PreviewIn, user: CurrentUser) -> PreviewResult:
    """Validate the cart and get a confirmation_id. Orders nothing."""
    return _tool(user, "preview_order", body.model_dump())


@router.post("/orders", status_code=201)
def place(body: PlaceIn, user: CurrentUser) -> OrderOut:
    return _tool(user, "place_order", body.model_dump())


@router.get("/orders/{order_id}")
def order(order_id: Id, user: CurrentUser) -> TrackResult:
    """One order of this user; 'latest' for the newest."""
    return _tool(user, "track_order", {} if order_id == "latest" else {"order_id": order_id}, audit=False)


@router.get("/orders/{order_id}/events")
async def order_events(order_id: Id, user: CurrentUser) -> StreamingResponse:
    """G3: server-sent events, one per status change (the current status first). Ends when the order is final, or after
    STREAM_SECONDS so that no function runs forever; the page then connects again."""
    def look() -> TrackResult:
        return _tool(user, "track_order", {} if order_id == "latest" else {"order_id": order_id}, audit=False)
    first = (await anyio.to_thread.run_sync(look)).order              # an unknown or foreign order is a normal 404, not a stream

    async def events():
        o, last, end = first, None, time.monotonic() + STREAM_SECONDS
        while True:
            if o.status != last:
                last = o.status
                text = lifecycle.status_text(o.status, o.restaurant_name, o.eta_remaining_minutes)
                yield f"data: {json.dumps({'type': 'status', 'text': text, 'order': o.model_dump(mode='json')}, ensure_ascii=False)}\n\n"
            else:
                yield ": still here\n\n"                             # a write is how a closed page is noticed
            if o.status in lifecycle.FINAL or time.monotonic() > end:
                return
            await asyncio.sleep(STREAM_CHECK_SECONDS)
            try:
                o = (await anyio.to_thread.run_sync(lambda: _tool(user, "track_order", {"order_id": first.order_id}, audit=False))).order
            except HTTPException:                                     # database trouble: end the stream, the page reconnects
                return
    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/orders/{order_id}/cancel")
def cancel(order_id: Id, user: CurrentUser) -> OrderOut:
    return _tool(user, "cancel_order", {"order_id": order_id})


class ChatIn(BaseModel):
    messages: list[dict]        # any length: agent.py reads the newest 1000 and shows the LLM the last 30


@router.post("/chat")
def chat(body: ChatIn, request: Request, user: CurrentUser) -> StreamingResponse:
    """Genie: server-sent events. The client sends the plain text history; the server owns the
    cart, the profile and the confirmation state (nothing security-relevant comes from the client)."""
    ip = _ip_hash(request)
    try:
        _limit(limits.CHAT_PER_IP, ip, "chat messages")
        _limit(limits.CHAT_PER_USER, str(user["id"]), "chat messages")
    except HTTPException:
        agent.cancel_pending(user, body.messages)          # a refused "no" is still a no
        raise

    async def events():
        try:
            async for ev in agent.chat_turn(user, body.messages, limits.MeteredLLM(GroqLLM(), ip)):
                if ev["type"] == "done":
                    log.info(event("chat_turn", user=str(user["id"])[:8], tool_calls=ev["tool_calls"], llm_calls=ev["usage"]["llm_calls"],
                                   cost_usd=ev["cost_usd"], ms=ev["latency_ms"], previewed=ev["preview_shown"], ordered=ev["order_placed"]))
                yield f"data: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"
        except LLMError as e:
            yield f"data: {json.dumps({'type': 'error', 'message': str(e)})}\n\n"
        except Exception as e:  # noqa: BLE001 - the stream has started, so no 500 is possible any more
            yield f"data: {json.dumps({'type': 'error', 'message': internal_error('chat', e).message})}\n\n"
    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
