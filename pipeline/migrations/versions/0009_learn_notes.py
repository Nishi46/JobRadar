""" "What would I need to learn for this role?" notes, cached per profile and posting (M4).

`learn_notes` caches the streamed answer after its first generation (PLAN M4). The cache
key is everything the answer depends on: the profile (`profile_id`), `facts_hash` (a
sha256 over both the profile's facts and the posting's extracted facts, so editing skills
or a re-extraction invalidates it; learn.py), the posting text (`content_hash`) and the
prompt version. A changed key means a new row; old rows are kept until a retention job
exists, and the newest row for a key wins.

The note is derived from a real profile, so it is personal data: `profile_id` CASCADEs
like match runs (0003) and feedback (0005). `posting_id` RESTRICTs like everything that
points at postings. `llm_runs` gets the `learn` purpose so this spend shows separately
in `make cost`; the call is sensitive (no text stored there).

Revision ID: 0009
Revises: 0008
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PURPOSES_0007 = (
    "'extract_posting', 'extract_profile', 'rerank', 'eval_extract', 'judge', 'prelabel', 'plant'"
)


def upgrade() -> None:
    op.execute("ALTER TABLE llm_runs DROP CONSTRAINT llm_runs_purpose_check")
    op.execute(
        "ALTER TABLE llm_runs ADD CONSTRAINT llm_runs_purpose_check CHECK (purpose IN "
        f"({_PURPOSES_0007}, 'learn'))"
    )
    op.execute("""
        CREATE TABLE learn_notes (
            id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            profile_id     bigint NOT NULL REFERENCES profiles (id) ON DELETE CASCADE,
            posting_id     bigint NOT NULL REFERENCES postings (id) ON DELETE RESTRICT,
            content_hash   text NOT NULL,
            facts_hash     text NOT NULL,
            prompt_name    text NOT NULL,
            prompt_version integer NOT NULL CHECK (prompt_version >= 1),
            body           text NOT NULL CHECK (length(btrim(body)) > 0),
            llm_run_id     bigint REFERENCES llm_runs (id) ON DELETE SET NULL,
            created_at     timestamptz NOT NULL DEFAULT now(),
            UNIQUE (profile_id, posting_id, content_hash, facts_hash, prompt_name, prompt_version)
        )
    """)
    op.execute("CREATE INDEX learn_notes_posting_idx ON learn_notes (posting_id)")


def downgrade() -> None:
    op.execute("DROP TABLE learn_notes")
    op.execute("ALTER TABLE llm_runs DROP CONSTRAINT llm_runs_purpose_check")
    op.execute(
        "ALTER TABLE llm_runs ADD CONSTRAINT llm_runs_purpose_check CHECK (purpose IN "
        f"({_PURPOSES_0007}))"
    )
