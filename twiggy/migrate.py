"""Apply sql/*.sql in order, once each. Usage: uv run python -m twiggy.migrate"""
from pathlib import Path

from twiggy.db import connect

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def migrate() -> list[str]:
    applied: list[str] = []
    with connect() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations(name text PRIMARY KEY)")
        done = {r["name"] for r in conn.execute("SELECT name FROM schema_migrations")}
        for f in sorted(SQL_DIR.glob("*.sql")):
            if f.name in done:
                continue
            conn.execute(f.read_text(encoding="utf8"))
            conn.execute("INSERT INTO schema_migrations(name) VALUES (%s)", (f.name,))
            applied.append(f.name)
    return applied


if __name__ == "__main__":
    print("applied:", migrate() or "nothing to do")
