"""Seed restaurants + dishes from data/*.json. Idempotent. Usage: uv run python -m twiggy.seed"""
import json
from pathlib import Path

from twiggy.db import connect
from twiggy.migrate import migrate
from twiggy.money import rupees_to_paise
from twiggy.sanitize import sanitize_description, sanitize_name

DATA = Path(__file__).resolve().parent.parent / "data"


def seed() -> dict:
    restaurants = json.loads((DATA / "restaurants.json").read_text(encoding="utf8"))
    dishes = json.loads((DATA / "dishes.json").read_text(encoding="utf8"))
    migrate()
    flagged = []
    rows = []
    for r in restaurants:
        safe, bad_text = sanitize_description(r["description"])
        name, bad_name = sanitize_name(r["name"], f"Restaurant {r['id']}")
        suspected = bad_text or bad_name
        if suspected:
            flagged.append(r["id"])
        rows.append((r["id"], name, r["name"], r["city"], r["cuisine"], safe, r["description"],
                     suspected, r["lat"], r["lng"], r["rating"], r["open_hours"], r["is_open"],
                     r["price_band"]))
    cols = list(zip(*rows, strict=True))
    dish_rows = []
    for d in dishes:
        name, bad_name = sanitize_name(d["name"], f"Dish {d['id']}")
        if bad_name:
            flagged.append(d["id"])
        dish_rows.append({**d, "name": name, "name_raw": d["name"], "price_paise": rupees_to_paise(d["price"])})
    with connect() as conn:
        # one statement per table (unnest): a single network round trip instead of thousands
        conn.execute(
            """INSERT INTO restaurants(id,name,name_raw,city,cuisine,description,description_raw,
                 injection_suspected,lat,lng,rating,open_hours,is_open,price_band)
               SELECT * FROM unnest(%s::text[],%s::text[],%s::text[],%s::text[],%s::text[],%s::text[],
                 %s::text[],%s::bool[],%s::float8[],%s::float8[],%s::numeric[],%s::text[],
                 %s::bool[],%s::int2[])
               ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, name_raw=EXCLUDED.name_raw, city=EXCLUDED.city,
                 cuisine=EXCLUDED.cuisine, description=EXCLUDED.description,
                 description_raw=EXCLUDED.description_raw,
                 injection_suspected=EXCLUDED.injection_suspected, lat=EXCLUDED.lat,
                 lng=EXCLUDED.lng, rating=EXCLUDED.rating, open_hours=EXCLUDED.open_hours,
                 is_open=EXCLUDED.is_open, price_band=EXCLUDED.price_band""",
            [list(c) for c in cols])
        # allergens is a text[] per row, so dishes go in as one JSON document
        conn.execute(
            """INSERT INTO dishes(id,restaurant_id,name,name_raw,veg_type,jain_friendly,spice_level,
                 allergens,price_paise,prep_minutes,rating)
               SELECT d->>'id', d->>'restaurant_id', d->>'name', d->>'name_raw', d->>'veg_type',
                 (d->>'jain_friendly')::bool, (d->>'spice_level')::int2,
                 ARRAY(SELECT jsonb_array_elements_text(d->'allergens')),
                 (d->>'price_paise')::int, (d->>'prep_minutes')::int2, (d->>'rating')::numeric
               FROM jsonb_array_elements(%s::jsonb) d
               ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, name_raw=EXCLUDED.name_raw, veg_type=EXCLUDED.veg_type,
                 jain_friendly=EXCLUDED.jain_friendly, spice_level=EXCLUDED.spice_level,
                 allergens=EXCLUDED.allergens, price_paise=EXCLUDED.price_paise,
                 prep_minutes=EXCLUDED.prep_minutes, rating=EXCLUDED.rating""",
            [json.dumps(dish_rows)])
    return {"restaurants": len(restaurants), "dishes": len(dishes), "injections_flagged": flagged}


if __name__ == "__main__":
    print(seed())
