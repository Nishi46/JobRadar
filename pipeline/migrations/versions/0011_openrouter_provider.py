"""llm_runs provider for free open-weight models: openrouter (D-061).

Only the CHECK constraint changes, the same pattern as 0007. The downgrade fails while
openrouter rows exist rather than silently losing them.

Revision ID: 0011
Revises: 0010
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011"
down_revision: str | Sequence[str] | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE llm_runs DROP CONSTRAINT llm_runs_provider_check")
    op.execute(
        "ALTER TABLE llm_runs ADD CONSTRAINT llm_runs_provider_check "
        "CHECK (provider IN ('anthropic', 'openai', 'openrouter'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE llm_runs DROP CONSTRAINT llm_runs_provider_check")
    op.execute(
        "ALTER TABLE llm_runs ADD CONSTRAINT llm_runs_provider_check "
        "CHECK (provider IN ('anthropic', 'openai'))"
    )
