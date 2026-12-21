"""Integration tests run against a throwaway schema inside the configured Postgres."""
import secrets

import pytest

from twiggy.config import settings


@pytest.fixture(scope="session")
def isolated_schema():
    if not settings.database_url:
        pytest.skip("DATABASE_URL not set")
    import psycopg

    schema = "t_" + secrets.token_hex(5)
    with psycopg.connect(settings.database_url, autocommit=True) as c:
        c.execute(f"CREATE SCHEMA {schema}")
    settings.db_schema = schema
    from twiggy.seed import seed
    seed()
    yield schema
    settings.db_schema = ""
    with psycopg.connect(settings.database_url, autocommit=True) as c:
        c.execute(f"DROP SCHEMA {schema} CASCADE")
