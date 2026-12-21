"""Thin Postgres access (psycopg3, plain SQL on purpose: easy to read and defend)."""
import psycopg
from psycopg.rows import dict_row

from twiggy.config import settings


def connect() -> psycopg.Connection:
    """New connection per unit of work. Neon's pooled endpoint does the real pooling."""
    conn = psycopg.connect(settings.database_url, row_factory=dict_row, connect_timeout=10)
    if settings.db_schema:  # tests only: isolated throwaway schema (pooler rejects startup options)
        conn.execute(f"SET search_path TO {settings.db_schema}, public")
        conn.commit()
    return conn
