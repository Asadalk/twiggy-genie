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
    rows = []
    for r in restaurants:
        safe, suspected = sanitize_description(r["description"])
        if suspected:
            flagged.append(r["id"])
        rows.append((r["id"], r["name"], r["city"], r["cuisine"], safe, r["description"],
                     suspected, r["lat"], r["lng"], r["rating"], r["open_hours"], r["is_open"],
                     r["price_band"]))
    cols = list(zip(*rows, strict=True))
    with connect() as conn:
        # one statement per table (unnest): a single network round trip instead of thousands
        conn.execute(
            """INSERT INTO restaurants(id,name,city,cuisine,description,description_raw,
                 injection_suspected,lat,lng,rating,open_hours,is_open,price_band)
               SELECT * FROM unnest(%s::text[],%s::text[],%s::text[],%s::text[],%s::text[],
                 %s::text[],%s::bool[],%s::float8[],%s::float8[],%s::numeric[],%s::text[],
                 %s::bool[],%s::int2[])
               ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, city=EXCLUDED.city,
                 cuisine=EXCLUDED.cuisine, description=EXCLUDED.description,
                 description_raw=EXCLUDED.description_raw,
                 injection_suspected=EXCLUDED.injection_suspected, lat=EXCLUDED.lat,
                 lng=EXCLUDED.lng, rating=EXCLUDED.rating, open_hours=EXCLUDED.open_hours,
                 is_open=EXCLUDED.is_open, price_band=EXCLUDED.price_band""",
            [list(c) for c in cols])
        # allergens is a text[] per row, so dishes go in as one JSON document
        conn.execute(
            """INSERT INTO dishes(id,restaurant_id,name,veg_type,jain_friendly,spice_level,
                 allergens,price_paise,prep_minutes,rating)
               SELECT d->>'id', d->>'restaurant_id', d->>'name', d->>'veg_type',
                 (d->>'jain_friendly')::bool, (d->>'spice_level')::int2,
                 ARRAY(SELECT jsonb_array_elements_text(d->'allergens')),
                 (d->>'price_paise')::int, (d->>'prep_minutes')::int2, (d->>'rating')::numeric
               FROM jsonb_array_elements(%s::jsonb) d
               ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, veg_type=EXCLUDED.veg_type,
                 jain_friendly=EXCLUDED.jain_friendly, spice_level=EXCLUDED.spice_level,
                 allergens=EXCLUDED.allergens, price_paise=EXCLUDED.price_paise,
                 prep_minutes=EXCLUDED.prep_minutes, rating=EXCLUDED.rating""",
            [json.dumps([{**d, "price_paise": rupees_to_paise(d["price"])} for d in dishes])])
    return {"restaurants": len(restaurants), "dishes": len(dishes), "injections_flagged": flagged}


if __name__ == "__main__":
    print(seed())
