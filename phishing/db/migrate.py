"""Applies db/schema.sql to the database in DATABASE_URL.

The schema is idempotent, so running this twice is harmless. An advisory lock makes two runs at the same time wait for each other instead of colliding.

DATABASE_URL carries the password, so it comes from the environment (a Kubernetes Secret in the cluster), never from a file in git:
    postgresql://phishing:<password>@127.0.0.1:5432/phishing

Usage (from the phishing/ folder):
    DATABASE_URL=postgresql://... python -m db.migrate
"""

from __future__ import annotations

import os
from pathlib import Path

import psycopg

SCHEMA_FILE = Path(__file__).with_name("schema.sql")
LOCK_ID = 4242  # any constant shared by every migration run


def database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("set DATABASE_URL, e.g. postgresql://phishing:<password>@host:5432/phishing")
    return url


def migrate(conn: psycopg.Connection) -> None:
    """Applies the schema in one transaction."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_ID,))
        conn.execute(SCHEMA_FILE.read_text())


def tables(conn: psycopg.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = current_schema() ORDER BY table_name"
    ).fetchall()
    return [row[0] for row in rows]


def main() -> None:
    with psycopg.connect(database_url()) as conn:
        migrate(conn)
        print(f"schema applied; tables and views: {', '.join(tables(conn))}")


if __name__ == "__main__":
    main()
