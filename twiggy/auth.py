"""Users, passwords, bearer tokens (D4).

* Passwords: salted scrypt (stdlib). * Tokens: 256-bit random; only HMAC-SHA256(pepper, token)
is stored, so a DB leak does not leak usable tokens. * One token system for web + MCP + eval.
"""
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from twiggy.address import address_problem, city_name, default_address
from twiggy.allergens import normalize_allergens
from twiggy.config import settings
from twiggy.domain import DIETS, Profile
from twiggy.errors import ToolError


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${h.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt, h = stored.split("$")
        calc = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1,
                              dklen=32)
        return hmac.compare_digest(calc.hex(), h)
    except ValueError:  # malformed stored hash or salt
        return False


def _token_hash(token: str) -> str:
    return hmac.new(settings.token_hash_pepper.encode(), token.encode(), hashlib.sha256).hexdigest()


def city_centroid(conn, city: str) -> tuple[float, float]:
    row = conn.execute(
        "SELECT avg(lat) lat, avg(lng) lng, count(*) n FROM restaurants WHERE lower(city)=lower(%s)",
        (city,)).fetchone()
    if not row["n"]:
        cities = [r["city"] for r in conn.execute("SELECT DISTINCT city FROM restaurants ORDER BY 1")]
        raise ToolError("UNKNOWN_CITY", f"No restaurants in '{city}'. Supported cities: {cities}.")
    return float(row["lat"]), float(row["lng"])


def canonical_city(conn, city: str) -> str:
    """The one place where a city written by a client becomes a city of ours: any letter case, old names too."""
    city = city_name(city)
    row = conn.execute("SELECT city FROM restaurants WHERE lower(city)=lower(%s) LIMIT 1",
                       (city,)).fetchone()
    if not row:
        city_centroid(conn, city)  # raises UNKNOWN_CITY with the list
    return row["city"]


def create_user(conn, *, diet: str, allergens: list[str], city: str, budget_rupees: int | None,
                email: str | None = None, password: str | None = None, name: str = "",
                address_text: str = "", is_eval: bool = False) -> str:
    if diet not in DIETS:
        raise ToolError("BAD_DIET", f"diet must be one of {list(DIETS)}")
    city = canonical_city(conn, city)
    address_text = address_text.strip() or default_address(city)
    if problem := address_problem(address_text, city):
        raise ToolError("ADDRESS_CITY_MISMATCH", problem)
    lat, lng = city_centroid(conn, city)
    row = conn.execute(
        """INSERT INTO users(email,password_hash,name,diet,allergens,city,address_text,address_lat,
             address_lng,budget_paise,is_eval) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (email, hash_password(password) if password else None, name, diet,
         sorted(normalize_allergens(allergens)), city, address_text, lat, lng,
         budget_rupees * 100 if budget_rupees else None, is_eval)).fetchone()
    return str(row["id"])


def issue_token(conn, user_id: str, kind: str, ttl: timedelta | None = None) -> str:
    token = secrets.token_urlsafe(32)
    exp = datetime.now(UTC) + ttl if ttl else None
    conn.execute("INSERT INTO api_tokens(token_hash,user_id,kind,expires_at) VALUES (%s,%s,%s,%s)",
                 (_token_hash(token), user_id, kind, exp))
    return token


def user_for_token(conn, token: str) -> dict | None:
    """The ONLY way a request becomes a user. Unknown/expired/revoked -> None."""
    if not token or len(token) > 200:
        return None
    return conn.execute(
        """SELECT u.* FROM api_tokens t JOIN users u ON u.id=t.user_id
           WHERE t.token_hash=%s AND t.revoked_at IS NULL AND (t.expires_at IS NULL OR t.expires_at>now())""",
        (_token_hash(token),)).fetchone()


def profile_of(user: dict) -> Profile:
    # normalise again on read: rows saved before the vocabulary grew hold words like 'tree_nuts'
    return Profile(user["diet"], normalize_allergens(user["allergens"]))
