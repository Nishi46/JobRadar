"""Feedback: every reaction a user gives to a match or a posting (M4).

One table, `feedback`, and it is an **append-only log**: a row is never updated or
deleted by the app. A user who changes their mind ("good match", later "not relevant")
adds a second row, and "what the user thinks now" is the latest row of the relevant
kinds (jobradar/feedback.py). Why a log rather than one mutable row per
(profile, posting): this table becomes eval data (PLAN M4), and a log keeps what a
mutable row destroys: when the opinion changed, what the user had seen at the time
(which prompt versions produced it), and how often first impressions get reversed.
Latest-wins is a *query* over the log, so it can be changed later; a log can't be
recovered from a row that was overwritten.

Provenance is copied onto the row, not only joined: the extraction prompt/model/
content hash and the re-rank prompt/model that produced what the user saw. The
sources they come from are overwritten (posting_facts is replaced on re-extraction)
or may be trimmed (llm_runs, D-009 retention), but a feedback row has to keep saying
"this judgment was about extract_posting v3 on this text" for as long as it is used
as a label. For `wrong_field` the value the user saw is copied too (`shown_value`).

Idempotency: the client sends a `client_event_id` (a UUID made once per click, or
derived deterministically for an email link), unique per profile. A double click or a
retried request hits the unique index and returns the first row instead of adding a
second vote (jobradar/feedback.py).

Foreign keys, and why:
- `profile_id` CASCADE: feedback from a real profile is personal data (CLAUDE.md), so
  deleting a profile takes it along, exactly like its match runs (0003).
- `posting_id` RESTRICT, like everything that points at postings (0003).
- `(match_run_id, posting_id)` references `matches`, so a card's feedback can only name
  a posting that was really in that run. NO ACTION rather than RESTRICT: NO ACTION is
  checked at the end of the statement, so deleting a profile (which cascades to its
  runs, their matches *and* its feedback in one statement) works, while deleting a
  match run that has feedback on it, on its own, fails. A future retention job must
  therefore decide what to do with feedback first, instead of silently orphaning the
  labels' context.

Plain SQL and CHECK constraints, not ENUMs, as in 0002-0004.

Revision ID: 0005
Revises: 0004
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The fields a `wrong_field` report can name: the PostingFacts fields a user sees, with
# the same names as evals.schema.LabelField, so a correction lines up with a golden
# label field for field. tests/test_feedback.py checks the two lists stay equal.
_FIELDS = (
    "'track', 'seniority', 'years_min', 'salary', 'locations', 'remote_policy', "
    "'visa_sponsorship', 'required_skills', 'preferred_skills'"
)


def upgrade() -> None:
    op.execute(f"""
        CREATE TABLE feedback (
            id                        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            -- Idempotency key from the client, unique per profile (index below).
            client_event_id           uuid NOT NULL,
            profile_id                bigint NOT NULL REFERENCES profiles (id) ON DELETE CASCADE,
            posting_id                bigint NOT NULL REFERENCES postings (id) ON DELETE RESTRICT,
            -- The feed the reaction came from. NULL only when there was none (a posting
            -- page opened directly); a card always has one (CHECK below).
            match_run_id              bigint,
            kind                      text NOT NULL
                                      CHECK (kind IN ('good_match', 'not_relevant', 'applied',
                                                      'wrong_field')),
            source                    text NOT NULL
                                      CHECK (source IN ('card', 'email', 'posting_page')),
            -- wrong_field only: which field, what the user saw, and (optionally) the
            -- right value. corrected_value SQL NULL = "it's wrong, I don't know the
            -- answer"; JSON null = "the right answer is null" (e.g. years not stated).
            field                     text CHECK (field IN ({_FIELDS})),
            shown_value               jsonb,
            corrected_value           jsonb,
            -- What produced the extracted fields the user saw (posting_facts at the time).
            -- NULL when the posting had no ok facts then (nothing was shown).
            extraction_prompt_name    text,
            extraction_prompt_version integer,
            extraction_model          text,
            facts_content_hash        text,
            -- What produced the rank and the "why it matches" note (the run's re-rank
            -- llm_runs row). NULL when there was no run, or the run fell back to stage-1
            -- order: then no model ranked or explained anything.
            rerank_prompt_name        text,
            rerank_prompt_version     integer,
            rerank_model              text,
            created_at                timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (match_run_id, posting_id) REFERENCES matches (match_run_id, posting_id),
            -- A field is named exactly when the kind is wrong_field ...
            CHECK ((kind = 'wrong_field') = (field IS NOT NULL)),
            -- ... the values only make sense for it ...
            CHECK (kind = 'wrong_field' OR (shown_value IS NULL AND corrected_value IS NULL)),
            -- ... and a field can only be wrong if extracted fields were shown at all.
            CHECK (kind <> 'wrong_field' OR extraction_prompt_version IS NOT NULL),
            CHECK (source <> 'card' OR match_run_id IS NOT NULL),
            -- Provenance comes in complete groups or not at all.
            CHECK ((extraction_prompt_name IS NULL) = (extraction_prompt_version IS NULL)),
            CHECK ((rerank_prompt_name IS NULL) = (rerank_prompt_version IS NULL)),
            CHECK (rerank_prompt_version IS NULL OR match_run_id IS NOT NULL)
        )
    """)
    # The idempotency key. Per profile, so one user's ids can never collide with (or
    # probe for) another user's.
    op.execute(
        "CREATE UNIQUE INDEX feedback_profile_event_idx ON feedback (profile_id, client_event_id)"
    )
    # Serves "latest reaction per (profile, posting)": the feed's button state and the
    # relevance-label export both read it newest first.
    op.execute(
        "CREATE INDEX feedback_profile_posting_time_idx"
        " ON feedback (profile_id, posting_id, created_at)"
    )
    # "Which postings have reported field errors" for extraction error analysis.
    op.execute(
        "CREATE INDEX feedback_wrong_field_idx ON feedback (posting_id) WHERE kind = 'wrong_field'"
    )
    # Backs the composite FK: without it, deleting from matches scans feedback.
    op.execute("CREATE INDEX feedback_match_idx ON feedback (match_run_id, posting_id)")


def downgrade() -> None:
    # Feedback is user-provided eval data that nothing can regenerate, so the downgrade
    # refuses to drop a table that has rows, the same honest failure as 0004's: export
    # or delete them deliberately first.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM feedback) THEN
                RAISE EXCEPTION 'feedback has rows; export or delete them before downgrading';
            END IF;
        END
        $$
    """)
    op.execute("DROP TABLE feedback")
