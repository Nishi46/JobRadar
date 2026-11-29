"""Create the test database if it is missing: `python -m jobradar.testdb`.

`make test` runs against its own database (DATABASE_URL pointed at `jobradar_test`) so
tests never touch, or slow down on, the dev data. This step connects to the server's
maintenance database `postgres` with the same credentials and creates the test
database once. It uses only psycopg, so it works the same locally and in CI, where
there is no Docker Compose stack to `exec` into.

When no server is reachable it says so and exits 2, so `make test-db` skips migrations;
the database tests then skip on their own (tests/conftest.py), which is what the CI job
without Postgres relies on.
"""

import sys

import psycopg
from psycopg import sql

from jobradar.db import database_url


def main() -> int:
    target = psycopg.conninfo.conninfo_to_dict(database_url())
    name = str(target.get("dbname") or "")
    if not name:
        print("testdb: DATABASE_URL names no database", file=sys.stderr)
        return 1
    admin = psycopg.conninfo.make_conninfo(database_url(), dbname="postgres")
    try:
        # CREATE DATABASE can't run inside a transaction, hence autocommit.
        with psycopg.connect(admin, autocommit=True, connect_timeout=3) as conn:
            exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,))
            if exists.fetchone() is None:
                conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
                print(f"testdb: created {name}", file=sys.stderr)
    except psycopg.OperationalError as e:
        print(f"testdb: no server reachable, database tests will skip ({e})", file=sys.stderr)
        return 2  # tells make to skip the migration step
    return 0


if __name__ == "__main__":
    sys.exit(main())
