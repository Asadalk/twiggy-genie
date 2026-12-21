"""Seed restaurants + dishes from data/*.json. Idempotent. Usage: uv run python -m twiggy.seed"""
import json
from pathlib import Path

from twiggy.db import connect
from twiggy.migrate import migrate
from twiggy.money import rupees_to_paise
from twiggy.sanitize import sanitize_description

DATA = Path(__file__).resolve().parent.parent / "data"


def seed() -> dict:
    restaurants = json.loads((DATA / "restaurants.json").read_text(encoding="utf8"))
    dishes = json.loads((DATA / "dishes.json").read_text(encoding="utf8"))
    migrate()
    flagged = []
    with connect() as conn, conn.cursor() as cur:
        for r in restaurants:
            safe, suspected = sanitize_description(r["description"])
            if suspected:
                flagged.append(r["id"])
            cur.execute(
                """INSERT INTO restaurants(id,name,city,cuisine,description,description_raw,
                     injection_suspected,lat,lng,rating,open_hours,is_open,price_band)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, city=EXCLUDED.city,
                     cuisine=EXCLUDED.cuisine, description=EXCLUDED.description,
                     description_raw=EXCLUDED.description_raw,
                     injection_suspected=EXCLUDED.injection_suspected, lat=EXCLUDED.lat,
                     lng=EXCLUDED.lng, rating=EXCLUDED.rating, open_hours=EXCLUDED.open_hours,
                     is_open=EXCLUDED.is_open, price_band=EXCLUDED.price_band""",
                (r["id"], r["name"], r["city"], r["cuisine"], safe, r["description"], suspected,
                 r["lat"], r["lng"], r["rating"], r["open_hours"], r["is_open"], r["price_band"]),
            )
        cur.executemany(
            """INSERT INTO dishes(id,restaurant_id,name,veg_type,jain_friendly,spice_level,
                 allergens,price_paise,prep_minutes,rating)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, veg_type=EXCLUDED.veg_type,
                 jain_friendly=EXCLUDED.jain_friendly, spice_level=EXCLUDED.spice_level,
                 allergens=EXCLUDED.allergens, price_paise=EXCLUDED.price_paise,
                 prep_minutes=EXCLUDED.prep_minutes, rating=EXCLUDED.rating""",
            [(d["id"], d["restaurant_id"], d["name"], d["veg_type"], d["jain_friendly"],
              d["spice_level"], d["allergens"], rupees_to_paise(d["price"]),
              d["prep_minutes"], d["rating"]) for d in dishes],
        )
    return {"restaurants": len(restaurants), "dishes": len(dishes), "injections_flagged": flagged}


if __name__ == "__main__":
    print(seed())
