"""llm_runs purpose for golden-set pre-labeling: prelabel.

`make prelabel` asks a model to draft labels for the labeling tool (evals/prelabel.py).
Its spend must not mix with production or eval-run numbers in `make cost`, so it gets
its own purpose. Same pattern as 0004: only the CHECK constraint changes, and the
downgrade fails while prelabel rows exist rather than silently losing them.

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE llm_runs DROP CONSTRAINT llm_runs_purpose_check")
    op.execute(
        "ALTER TABLE llm_runs ADD CONSTRAINT llm_runs_purpose_check CHECK (purpose IN "
        "('extract_posting', 'extract_profile', 'rerank', 'eval_extract', 'judge', 'prelabel'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE llm_runs DROP CONSTRAINT llm_runs_purpose_check")
    op.execute(
        "ALTER TABLE llm_runs ADD CONSTRAINT llm_runs_purpose_check CHECK (purpose IN "
        "('extract_posting', 'extract_profile', 'rerank', 'eval_extract', 'judge'))"
    )
