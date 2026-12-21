"""Apply sql/*.sql in order, once each. Usage: uv run python -m twiggy.migrate"""
from pathlib import Path

from twiggy.db import connect

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def migrate() -> list[str]:
    applied: list[str] = []
    with connect() as conn:
        # Qualify with the CURRENT schema so a throwaway test schema never reuses the real
        # schema's bookkeeping table through the search_path.
        sm = f'"{conn.execute("SELECT current_schema() s").fetchone()["s"]}".schema_migrations'
        conn.execute(f"CREATE TABLE IF NOT EXISTS {sm}(name text PRIMARY KEY)")
        done = {r["name"] for r in conn.execute(f"SELECT name FROM {sm}")}
        for f in sorted(SQL_DIR.glob("*.sql")):
            if f.name in done:
                continue
            conn.execute(f.read_text(encoding="utf8"))
            conn.execute(f"INSERT INTO {sm}(name) VALUES (%s)", (f.name,))
            applied.append(f.name)
    return applied


if __name__ == "__main__":
    print("applied:", migrate() or "nothing to do")
