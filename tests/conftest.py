"""Integration tests run on a throwaway Postgres, never on the real database.

* CI: set TEST_DATABASE_URL (a service container).  * Local: `pgserver` starts a bundled Postgres
in a temp dir. Either way the app's settings are pointed at it for the whole test session.
"""
import os
import secrets
import tempfile

import pytest

# a random secret for this run: tests must never use the real one, and a fresh clone has none
os.environ["TOKEN_HASH_PEPPER"] = secrets.token_hex(32)

from twiggy.config import settings


@pytest.fixture(scope="session")
def isolated_schema():
    import psycopg

    server = None
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        import pgserver
        server = pgserver.get_server(tempfile.mkdtemp(prefix="twiggy_pg_"), cleanup_mode="delete")
        url = server.get_uri()
    saved = settings.database_url
    settings.database_url = url
    schema = "t_" + secrets.token_hex(5)
    with psycopg.connect(url, autocommit=True) as c:
        c.execute(f"CREATE SCHEMA {schema}")
    settings.db_schema = schema
    from twiggy.seed import seed
    seed()
    yield schema
    settings.db_schema = ""
    settings.database_url = saved
    with psycopg.connect(url, autocommit=True) as c:
        c.execute(f"DROP SCHEMA {schema} CASCADE")
    if server:
        server.cleanup()
