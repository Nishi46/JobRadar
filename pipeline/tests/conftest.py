from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from jobradar.db import connect


@pytest.fixture
def db() -> Iterator[psycopg.Connection[Any]]:
    """A connection whose work is rolled back after the test.

    Requires a migrated database (`make dev`); skips the test if none is reachable.
    Code under test that opens `conn.transaction()` gets a savepoint inside this
    outer transaction, so nothing it commits outlives the test.
    """
    try:
        conn = connect()
    except (RuntimeError, psycopg.OperationalError) as e:
        pytest.skip(f"no database: {e}")
    try:
        conn.execute("SELECT 1")  # opens the outer transaction (autocommit is off)
        yield conn
    finally:
        conn.rollback()
        conn.close()


# Children before parents: every table here is referenced by the ones before it with
# ON DELETE RESTRICT, so deleting a parent first fails once the dev database holds
# real data. M2 tables (matches, posting_facts, llm_runs, profiles) come first because
# they reference postings and jobs. feedback (M4) references matches, postings and
# profiles, so it goes first of all.
INGESTION_TABLES = (
    "feedback",
    "matches",
    "match_runs",
    "llm_runs",
    "posting_facts",
    "profiles",
    "raw_fetches",
    "jobs",
    "postings",
    "boards",
)


@pytest.fixture
def empty_tables(db: psycopg.Connection[Any]) -> None:
    """Start the test from empty ingestion tables; the db fixture rolls this back."""
    for table in INGESTION_TABLES:
        db.execute(f"DELETE FROM {table}")
