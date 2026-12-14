"""Magic-link sign-in: profiles.email, auth_tokens and sessions (M4).

- `profiles.email`: nullable, because profiles made with the CLI have none; unique
  (a plain unique index, so any number of NULLs), because one person = one profile
  (D-054). Stored normalized (trimmed, lowercase), which a CHECK pins so a stray
  mixed-case insert can't create a second profile for one address.
- `auth_tokens`: one row per emailed sign-in link. Not linked to a profile: a link can
  be for an address that has no profile yet (the first sign-in creates it).
- `sessions`: one row per signed-in browser.

Both token tables store only the sha256 of the token (hex), never the token. The
tokens are 256 random bits, so a plain fast hash is enough: there is nothing to
brute-force, and the point is that a database dump or a log of a query hands nobody a
usable link or session.

`sessions.profile_id` CASCADEs like everything personal that hangs off a profile
(0003, 0005): deleting a profile signs it out everywhere. `auth_tokens` holds an email
address (personal data) and is not tied to a profile, so it needs its own retention:
rows are useless 15 minutes after creation and can be deleted by a cleanup job (M5).

Plain SQL, as in 0002-0007.

Revision ID: 0008
Revises: 0007
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE profiles
            ADD COLUMN email text
            CONSTRAINT profiles_email_normalized CHECK (email = lower(btrim(email)))
    """)
    op.execute("CREATE UNIQUE INDEX profiles_email_idx ON profiles (email)")

    op.execute("""
        CREATE TABLE auth_tokens (
            id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            email      text NOT NULL CHECK (email = lower(btrim(email))),
            -- sha256 hex of the emailed token; the token itself is never stored.
            token_hash text NOT NULL UNIQUE,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            -- Set once, on sign-in (or when another link for the address is used).
            used_at    timestamptz
        )
    """)
    # The rate limit counts recent links per address.
    op.execute("CREATE INDEX auth_tokens_email_expires_idx ON auth_tokens (email, expires_at)")

    op.execute("""
        CREATE TABLE sessions (
            id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            profile_id bigint NOT NULL REFERENCES profiles (id) ON DELETE CASCADE,
            -- sha256 hex of the bearer token; the token itself is never stored.
            token_hash text NOT NULL UNIQUE,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz
        )
    """)
    # Backs the FK: without it, deleting a profile scans sessions.
    op.execute("CREATE INDEX sessions_profile_idx ON sessions (profile_id)")


def downgrade() -> None:
    # Dropping tokens and sessions only signs everyone out. Dropping profiles.email is
    # worse: profiles created by sign-in would lose the only link to their owner. So the
    # downgrade refuses while any profile has an email, like 0005's honest failure.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM profiles WHERE email IS NOT NULL) THEN
                RAISE EXCEPTION 'profiles have emails (sign-in accounts); '
                    'export or delete them before downgrading';
            END IF;
        END
        $$
    """)
    op.execute("DROP TABLE sessions")
    op.execute("DROP TABLE auth_tokens")
    op.execute("DROP INDEX profiles_email_idx")
    op.execute("ALTER TABLE profiles DROP COLUMN email")
