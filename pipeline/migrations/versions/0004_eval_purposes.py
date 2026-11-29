"""llm_runs purposes for M3 evals: eval_extract and judge.

Eval runs call the same extraction prompt as the pipeline, but their spend and failures
must not mix with production numbers in `make cost` or the M2 checks, so they get their
own purpose. `judge` is the LLM-as-judge that checks "why it matches" notes.

Only the CHECK constraint changes (CHECK instead of ENUM, see 0002/0003). Downgrade
fails if rows with the new purposes exist, which is the honest outcome: delete or
relabel them first rather than silently losing the history.

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE llm_runs DROP CONSTRAINT llm_runs_purpose_check")
    op.execute(
        "ALTER TABLE llm_runs ADD CONSTRAINT llm_runs_purpose_check CHECK (purpose IN "
        "('extract_posting', 'extract_profile', 'rerank', 'eval_extract', 'judge'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE llm_runs DROP CONSTRAINT llm_runs_purpose_check")
    op.execute(
        "ALTER TABLE llm_runs ADD CONSTRAINT llm_runs_purpose_check CHECK (purpose IN "
        "('extract_posting', 'extract_profile', 'rerank'))"
    )
