"""Thin Postgres access (psycopg3, plain SQL on purpose: easy to read and defend)."""
import psycopg
from psycopg.rows import dict_row

from twiggy.config import settings


def connect() -> psycopg.Connection:
    """New connection per unit of work. Neon's pooled endpoint does the real pooling."""
    return psycopg.connect(settings.database_url, row_factory=dict_row, connect_timeout=10)
