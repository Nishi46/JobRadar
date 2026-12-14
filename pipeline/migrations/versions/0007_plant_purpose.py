"""llm_runs purpose for planted judge negatives: plant.

`make plant` asks a model to change one claim in a real why-note so the judge's
calibration has known unfaithful notes (evals/plant.py). Its spend must not mix with
production or other eval numbers in `make cost`, so it gets its own purpose. Same
pattern as 0004 and 0006: only the CHECK constraint changes, and the downgrade fails
while plant rows exist rather than silently losing them.

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE llm_runs DROP CONSTRAINT llm_runs_purpose_check")
    op.execute(
        "ALTER TABLE llm_runs ADD CONSTRAINT llm_runs_purpose_check CHECK (purpose IN "
        "('extract_posting', 'extract_profile', 'rerank', 'eval_extract', 'judge', 'prelabel', "
        "'plant'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE llm_runs DROP CONSTRAINT llm_runs_purpose_check")
    op.execute(
        "ALTER TABLE llm_runs ADD CONSTRAINT llm_runs_purpose_check CHECK (purpose IN "
        "('extract_posting', 'extract_profile', 'rerank', 'eval_extract', 'judge', 'prelabel'))"
    )
