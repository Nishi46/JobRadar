"""Weekly email digest of new matches (M4).

- `profiles.digest_enabled`: the user's opt-out (every digest email carries a one-click
  unsubscribe). Default on: signing in with an email is asking for matches by email.
- `digest_sends`: which postings were emailed to which profile, so a posting is
  emailed at most once per profile ("new matches" means not emailed before). One row
  per (profile, posting); `match_run_id` records the run that surfaced it.
- `digests`: one row per email attempt, with the provider's message id, for support
  and for counting failures. Rows are written only after the send succeeds, together
  with their `digest_sends`, so a failed send is retried next time.

Personal data: both tables CASCADE on profile delete, like 0003 and 0005; postings
RESTRICT as everywhere.

Revision ID: 0010
Revises: 0009
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE profiles ADD COLUMN digest_enabled boolean NOT NULL DEFAULT true")
    op.execute("""
        CREATE TABLE digests (
            id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            profile_id          bigint NOT NULL REFERENCES profiles (id) ON DELETE CASCADE,
            match_run_id        bigint REFERENCES match_runs (id) ON DELETE SET NULL,
            posting_count       integer NOT NULL CHECK (posting_count >= 1),
            provider_message_id text,
            sent_at             timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX digests_profile_idx ON digests (profile_id, sent_at DESC)")
    op.execute("""
        CREATE TABLE digest_sends (
            profile_id   bigint NOT NULL REFERENCES profiles (id) ON DELETE CASCADE,
            posting_id   bigint NOT NULL REFERENCES postings (id) ON DELETE RESTRICT,
            digest_id    bigint NOT NULL REFERENCES digests (id) ON DELETE CASCADE,
            match_run_id bigint REFERENCES match_runs (id) ON DELETE SET NULL,
            sent_at      timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (profile_id, posting_id)
        )
    """)
    op.execute("CREATE INDEX digest_sends_posting_idx ON digest_sends (posting_id)")


def downgrade() -> None:
    op.execute("DROP TABLE digest_sends")
    op.execute("DROP TABLE digests")
    op.execute("ALTER TABLE profiles DROP COLUMN digest_enabled")
