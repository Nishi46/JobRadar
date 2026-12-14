"""Request and response models of the API: the contract the web app is written against.

Field types reuse the pipeline's own models (ProfileFacts, MatchFilters, PostingFacts,
SalaryRange, the feedback literals), so "one schema across the stack" (PLAN M4) holds:
the shape stored in Postgres, validated in Python and rendered in the UI is the same
one. docs/API.md describes them for the web side.

What is deliberately *not* here: posting descriptions. The feed carries extracted
fields and a link to the original; the posting page adds only the paragraphs the
extraction (and the why-note) cite, so the user can check a field against its source
without us republishing the employer's text (CLAUDE.md, DESIGN §7).
"""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from jobradar.facts import PaySource, PostingFacts, SalaryRange
from jobradar.feedback import FeedbackKind, PromptRef
from jobradar.profiles import MatchFilters, ProfileFacts


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- profile -------------------------------------------------------------------------


class ProfileOut(_Strict):
    id: int
    name: str
    facts: ProfileFacts
    filters: MatchFilters
    # Whether resume text is stored (so the UI can offer "forget my resume"). The text
    # itself is never returned: it is personal data and the UI has no need for it.
    has_resume: bool
    # The weekly digest opt-in (D-058); unsubscribe links turn it off, PATCH turns it back on.
    digest_enabled: bool
    created_at: datetime
    updated_at: datetime


class ProfileUpdate(_Strict):
    """Replace the facts, the filters, or both. Each is replaced whole, like the CLI's
    set-skills / set-filters: the UI edits a full copy, so partial merges would only
    add ways to disagree about what a missing key means."""

    facts: ProfileFacts | None = None
    filters: MatchFilters | None = None
    digest_enabled: bool | None = None

    @model_validator(mode="after")
    def _something(self) -> "ProfileUpdate":
        if self.facts is None and self.filters is None and self.digest_enabled is None:
            raise ValueError("send at least one of `facts`, `filters`, `digest_enabled`")
        return self


# Far above any real resume (a long one is ~15k characters) and low enough that one
# upload can't turn into an expensive prompt.
MAX_RESUME_CHARS = 50_000


class ResumeUpload(_Strict):
    """A pasted resume. The facts it yields replace the stored ones whole."""

    resume_text: Annotated[str, Field(max_length=MAX_RESUME_CHARS)]

    @field_validator("resume_text")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("resume_text is blank")
        return v


# --- feed ----------------------------------------------------------------------------


class MatchRunOut(_Strict):
    id: int
    created_at: datetime
    # `rerank_failed`: the feed is in stage-1 (code) order and has no why-notes.
    status: str
    candidates: int
    passed_filters: int
    reranked: int
    rerank: PromptRef | None  # the prompt that ordered it; None for stage-1 order


class FeedItem(_Strict):
    rank: int
    posting_id: int
    company: str
    title: str
    url: str  # the original posting: the card links out, it doesn't republish
    posting_status: str  # "closed" postings stay in an old run; the card can grey them
    # Extracted fields. None when the posting has no ok facts (extraction failed).
    track: list[str] | None
    seniority: str | None
    remote_policy: str | None
    locations: list[str] | None
    display_salary: list[SalaryRange]
    pay_source: PaySource | None
    why: str | None  # None when the run fell back to stage-1 or the model skipped it
    why_evidence: list[int]
    skills_to_learn: list[str]
    extraction: PromptRef | None
    # False when the posting was edited after extraction (facts describe older text).
    facts_fresh: bool
    # This profile's latest good_match / not_relevant / applied on the posting, for
    # button state. Latest wins (jobradar/feedback.py).
    my_feedback: FeedbackKind | None


class FeedOut(_Strict):
    match_run: MatchRunOut | None  # None: matching has never run for this profile
    items: list[FeedItem]


# --- posting -------------------------------------------------------------------------


class Paragraph(_Strict):
    id: int  # 0 is the derived header (company, title, locations; D-016)
    text: str


class MatchContext(_Strict):
    """How this posting appeared in one of the caller's feeds (`?match_run_id=`)."""

    match_run_id: int
    rank: int
    why: str | None
    why_evidence: list[int]
    skills_to_learn: list[str]


class PostingDetail(_Strict):
    id: int
    company: str
    title: str
    url: str
    status: str
    first_seen: datetime
    closed_at: datetime | None
    # The full validated facts, evidence ids included, so the UI can highlight the
    # paragraph behind each field. None when there are no ok facts.
    facts: PostingFacts | None
    facts_fresh: bool
    display_salary: list[SalaryRange]
    pay_source: PaySource | None
    extraction: PromptRef | None
    # Only the paragraphs the facts (and, with a match, the why-note) cite, in id
    # order. Empty when facts are missing or stale: stale citations point into text
    # that has since changed, so highlighting them would show the wrong sentences.
    evidence_paragraphs: list[Paragraph]
    match: MatchContext | None
    my_feedback: FeedbackKind | None


# --- market --------------------------------------------------------------------------


class SkillCount(_Strict):
    code: str  # a taxonomy code (docs/SKILLS.md)
    name: str  # the taxonomy's description of the code, e.g. "Python"
    # Postings citing the code in that list. A posting citing it in both lists counts
    # once in each, so required + preferred can exceed total_postings.
    required: int
    preferred: int


class MarketSkillsOut(_Strict):
    total_postings: int  # open postings with ok extracted facts
    skills: list[SkillCount]  # by required + preferred, descending, then code


class Health(_Strict):
    status: str
