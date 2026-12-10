"""User feedback on matches and postings: an append-only log that becomes eval data.

Four kinds (PLAN M4): `good_match`, `not_relevant`, `applied` and `wrong_field`. The
first three are *relevance* judgments of a (profile, posting) pair; `wrong_field` says
an extracted field was wrong, optionally with the right value. Rows are never updated:
changing your mind adds a row, and the current opinion is the latest relevance row
(`current_relevance`). Migration 0005 explains why a log beats a mutable row.

How it maps to eval labels (the reason this module exists):

- Relevance kinds map onto the 0-3 grade scale of `evals.matching.RelevanceLabel`
  through `RELEVANCE_GRADE`: not_relevant -> 0, good_match -> 2 (would open), applied
  -> 3 (would apply). Nothing maps to 1 ("maybe"): a one-click button can't express
  it, and a missing 1 only costs NDCG some partial credit, while inventing one would
  put words in the user's mouth.
- `wrong_field` rows map onto the golden-set label fields (`FactField` is
  `evals.schema.LabelField`, checked by a test). A row with a corrected value is a
  candidate label for that field of that posting text (`facts_content_hash`); a row
  without one is a flag for error analysis.

Caveats a future exporter has to respect, stored so it *can*: feedback is not blind
(the user saw the rank and the why-note, so `good_match` is biased toward what was
ranked high), and it is about the text and prompts of the moment (`facts_content_hash`,
the prompt versions), so a label is valid only while those still match.

What the server records versus what it trusts from the client: the client says what
was clicked (posting, run, kind, field, correction). Provenance (prompt versions,
models, the shown value) is looked up here from the database at the time of the
click, never accepted from the client, so a buggy or hostile client can't make a
label claim it was about a prompt version it wasn't.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, get_args
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, model_validator

from jobradar.facts import RemotePolicy, SalaryRange, Seniority, Track, Visa
from jobradar.taxonomy import SKILL_CODES

FeedbackKind = Literal["good_match", "not_relevant", "applied", "wrong_field"]
FeedbackSource = Literal["card", "email", "posting_page"]
# Same names and order as evals.schema.LabelField (and migration 0005's CHECK). Not
# imported from there: production code shouldn't depend on the eval package, so a test
# pins the three lists together instead.
FactField = Literal[
    "track",
    "seniority",
    "years_min",
    "salary",
    "locations",
    "remote_policy",
    "visa_sponsorship",
    "required_skills",
    "preferred_skills",
]

# Relevance kinds -> evals.matching grade (0 not relevant, 1 maybe, 2 would open,
# 3 would apply). `applied` is a behavior, not an opinion, which is why it gets the
# top grade: the user acted on the match.
RELEVANCE_GRADE: dict[FeedbackKind, int] = {"not_relevant": 0, "good_match": 2, "applied": 3}
RELEVANCE_KINDS: tuple[FeedbackKind, ...] = tuple(RELEVANCE_GRADE)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# The shape a correction must have, per field: the value part of the PostingFacts field
# (what the card shows), so a correction can be compared with an extraction or a golden
# label value by value. Salary is a list of ranges (D-003).
_CORRECTION: dict[str, TypeAdapter[Any]] = {
    "track": TypeAdapter(list[Track]),
    "seniority": TypeAdapter(Seniority),
    "years_min": TypeAdapter(int | None),
    "salary": TypeAdapter(list[SalaryRange]),
    "locations": TypeAdapter(list[str]),
    "remote_policy": TypeAdapter(RemotePolicy),
    "visa_sponsorship": TypeAdapter(Visa),
    "required_skills": TypeAdapter(list[str]),
    "preferred_skills": TypeAdapter(list[str]),
}


def _check_correction(field: str, value: Any) -> JsonValue:
    """Validate a corrected value against its field's shape; return it as plain JSON.
    Raises ValueError (pydantic turns that into a 422 at the API)."""
    parsed = _CORRECTION[field].validate_python(value)
    if field in ("required_skills", "preferred_skills"):
        # Same rule as profiles._check_skills: reject, don't silently clean, so the user
        # sees their typo instead of a label that quietly lost a skill.
        unknown = sorted(set(parsed) - SKILL_CODES)
        if unknown:
            raise ValueError(f"not in the skill taxonomy: {', '.join(unknown)}")
    if field == "years_min" and parsed is not None and parsed < 0:
        raise ValueError("years_min can't be negative")
    if field == "track" and not parsed:
        raise ValueError("track needs at least one value (use 'unknown')")
    dumped: JsonValue = _CORRECTION[field].dump_python(parsed, mode="json")
    return dumped


class FeedbackIn(_Strict):
    """What a client sends. `corrected_value` is optional *and* nullable, and the two
    differ: leaving it out means "this field is wrong, I don't know the right value";
    sending `null` means "the right value is null" (e.g. years not stated)."""

    client_event_id: UUID = Field(
        description="Made once per click (or derived for an email link); a retry with "
        "the same id returns the first row instead of adding a vote."
    )
    posting_id: int
    match_run_id: int | None = None
    kind: FeedbackKind
    source: FeedbackSource
    field: FactField | None = None
    corrected_value: JsonValue = None

    @property
    def has_correction(self) -> bool:
        return "corrected_value" in self.model_fields_set

    @model_validator(mode="after")
    def _consistent(self) -> "FeedbackIn":
        # The same rules as migration 0005's CHECKs, checked here first so the client
        # gets a readable 422 instead of a constraint name.
        if (self.kind == "wrong_field") != (self.field is not None):
            raise ValueError("`field` is required for wrong_field and not allowed otherwise")
        if self.has_correction:
            if self.field is None:
                raise ValueError("`corrected_value` is only allowed with wrong_field")
            # Assigning keeps "corrected_value" in model_fields_set, so has_correction
            # still holds after normalizing.
            self.corrected_value = _check_correction(self.field, self.corrected_value)
        if self.source == "card" and self.match_run_id is None:
            raise ValueError("feedback from a card needs its match_run_id")
        return self


class PromptRef(_Strict):
    """Which prompt version and model produced something the user saw."""

    prompt_name: str
    prompt_version: int
    model: str | None


class FeedbackOut(_Strict):
    id: int
    client_event_id: UUID
    posting_id: int
    match_run_id: int | None
    kind: FeedbackKind
    source: FeedbackSource
    field: FactField | None
    shown_value: JsonValue
    has_correction: bool
    corrected_value: JsonValue
    extraction: PromptRef | None
    rerank: PromptRef | None
    created_at: datetime


class FeedbackError(Exception):
    """Base class; the API maps each subclass to a status code."""


class FeedbackNotFoundError(FeedbackError):
    """The posting, or the feed item (run + posting) for this profile, doesn't exist."""


class FeedbackConflictError(FeedbackError):
    """The client_event_id was already used for a *different* payload."""


class FeedbackInvalidError(FeedbackError):
    """Well-formed, but not possible for this posting (e.g. wrong_field with no facts)."""


# --- SQL -----------------------------------------------------------------------------

_SELECT_COLUMNS = """
    id, client_event_id, posting_id, match_run_id, kind, source, field, shown_value,
    corrected_value IS NOT NULL AS has_correction, corrected_value,
    extraction_prompt_name, extraction_prompt_version, extraction_model,
    rerank_prompt_name, rerank_prompt_version, rerank_model, created_at
"""

_BY_EVENT = f"""
    SELECT {_SELECT_COLUMNS} FROM feedback WHERE profile_id = %s AND client_event_id = %s
"""

# The run must belong to this profile *and* contain the posting. Both failures return
# no row, so the API answers 404 either way: a profile can't learn whether another
# profile's run id exists.
_FEED_ITEM = """
    SELECT r.status
    FROM match_runs r
    JOIN matches m ON m.match_run_id = r.id
    WHERE r.id = %(run_id)s AND r.profile_id = %(profile_id)s AND m.posting_id = %(posting_id)s
"""

# Only `ok` facts were shown to the user; failed facts render as "not extracted".
_FACTS = """
    SELECT f.facts, f.display_salary, f.prompt_name, f.prompt_version, f.model, f.content_hash
    FROM postings p
    LEFT JOIN posting_facts f ON f.posting_id = p.id AND f.status = 'ok'
    WHERE p.id = %s
"""

# The re-rank call that ordered this run. A run that fell back to stage-1 order may
# still have a failed llm_runs row; only an `ok` one produced what the user saw.
_RERANK = """
    SELECT prompt_name, prompt_version, model
    FROM llm_runs
    WHERE match_run_id = %s AND purpose = 'rerank' AND outcome = 'ok'
    ORDER BY id DESC
    LIMIT 1
"""

# ON CONFLICT DO NOTHING closes the race between the "already recorded?" check and the
# insert (two tabs, a double click): the loser inserts nothing and reads the winner.
_INSERT = f"""
    INSERT INTO feedback (
        client_event_id, profile_id, posting_id, match_run_id, kind, source, field,
        shown_value, corrected_value,
        extraction_prompt_name, extraction_prompt_version, extraction_model,
        facts_content_hash, rerank_prompt_name, rerank_prompt_version, rerank_model
    ) VALUES (
        %(client_event_id)s, %(profile_id)s, %(posting_id)s, %(match_run_id)s, %(kind)s,
        %(source)s, %(field)s, %(shown_value)s, %(corrected_value)s,
        %(extraction_prompt_name)s, %(extraction_prompt_version)s, %(extraction_model)s,
        %(facts_content_hash)s, %(rerank_prompt_name)s, %(rerank_prompt_version)s,
        %(rerank_model)s
    )
    ON CONFLICT (profile_id, client_event_id) DO NOTHING
    RETURNING {_SELECT_COLUMNS}
"""

# Latest relevance row per posting. `id` breaks ties because created_at is the
# transaction time, so two rows written in one transaction share it.
_CURRENT_RELEVANCE = """
    SELECT DISTINCT ON (posting_id) posting_id, kind
    FROM feedback
    WHERE profile_id = %(profile_id)s AND kind = ANY(%(kinds)s)
      AND (%(posting_ids)s::bigint[] IS NULL OR posting_id = ANY(%(posting_ids)s))
    ORDER BY posting_id, created_at DESC, id DESC
"""


# --- logic ---------------------------------------------------------------------------


def shown_value(field: str, facts: dict[str, Any], display_salary: list[Any]) -> JsonValue:
    """The value of `field` the user was looking at. Salary is `display_salary`, not the
    model's ranges: the card shows ATS pay when the job board publishes it (D-018), so
    that is what a "salary is wrong" click is about."""
    if field == "salary":
        return display_salary
    if field in ("required_skills", "preferred_skills"):
        return [s["code"] for s in facts[field]]
    value: JsonValue = facts[field]["value"]
    return value


def _out(row: dict[str, Any]) -> FeedbackOut:
    def ref(prefix: str) -> PromptRef | None:
        if row[f"{prefix}_prompt_name"] is None:
            return None
        return PromptRef(
            prompt_name=row[f"{prefix}_prompt_name"],
            prompt_version=row[f"{prefix}_prompt_version"],
            model=row[f"{prefix}_model"],
        )

    return FeedbackOut(
        id=row["id"],
        client_event_id=row["client_event_id"],
        posting_id=row["posting_id"],
        match_run_id=row["match_run_id"],
        kind=row["kind"],
        source=row["source"],
        field=row["field"],
        shown_value=row["shown_value"],
        has_correction=row["has_correction"],
        corrected_value=row["corrected_value"],
        extraction=ref("extraction"),
        rerank=ref("rerank"),
        created_at=row["created_at"],
    )


def _same_request(existing: FeedbackOut, fb: FeedbackIn) -> bool:
    """Is a replayed client_event_id the same click? Compared on what the client sent,
    not on provenance (that is ours, and may have moved on since the first request)."""
    return (
        existing.posting_id == fb.posting_id
        and existing.match_run_id == fb.match_run_id
        and existing.kind == fb.kind
        and existing.source == fb.source
        and existing.field == fb.field
        and existing.has_correction == fb.has_correction
        and existing.corrected_value == fb.corrected_value
    )


def _replay(existing: FeedbackOut, fb: FeedbackIn) -> FeedbackOut:
    if not _same_request(existing, fb):
        raise FeedbackConflictError(
            f"client_event_id {fb.client_event_id} was already used for different feedback"
        )
    return existing


@dataclass(frozen=True)
class _Provenance:
    facts: dict[str, Any] | None
    display_salary: list[Any]
    extraction: tuple[str, int, str | None, str] | None  # name, version, model, hash
    rerank: tuple[str, int, str | None] | None


def _provenance(
    cur: psycopg.Cursor[dict[str, Any]], profile_id: int, fb: FeedbackIn
) -> _Provenance:
    cur.execute(_FACTS, (fb.posting_id,))
    posting = cur.fetchone()
    if posting is None:
        raise FeedbackNotFoundError(f"no posting {fb.posting_id}")

    rerank: tuple[str, int, str | None] | None = None
    if fb.match_run_id is not None:
        cur.execute(
            _FEED_ITEM,
            {"run_id": fb.match_run_id, "profile_id": profile_id, "posting_id": fb.posting_id},
        )
        item = cur.fetchone()
        if item is None:
            raise FeedbackNotFoundError(
                f"no feed item (match run {fb.match_run_id}, posting {fb.posting_id})"
            )
        # A run whose status is not `ok` showed stage-1 order with no why-notes, so no
        # model produced what the user saw, even if a re-rank call was attempted.
        if item["status"] == "ok":
            cur.execute(_RERANK, (fb.match_run_id,))
            rr = cur.fetchone()
            if rr is not None:
                rerank = (rr["prompt_name"], rr["prompt_version"], rr["model"])

    extraction = None
    # Facts without a prompt version predate provenance tracking; without it the row
    # couldn't say what produced the value, so it is treated like "nothing extracted".
    if posting["facts"] is not None and posting["prompt_version"] is not None:
        extraction = (
            posting["prompt_name"],
            posting["prompt_version"],
            posting["model"],
            posting["content_hash"],
        )
    return _Provenance(
        facts=posting["facts"],
        display_salary=posting["display_salary"] or [],
        extraction=extraction,
        rerank=rerank,
    )


def record_feedback(
    conn: psycopg.Connection[Any], profile_id: int, fb: FeedbackIn
) -> tuple[FeedbackOut, bool]:
    """Append one feedback row for `profile_id`. Returns (row, created).

    `created` is False when `client_event_id` was already recorded with the same
    payload (a retry or double click): the first row is returned and nothing is added.
    Raises FeedbackNotFoundError, FeedbackConflictError or FeedbackInvalidError.
    """
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute(_BY_EVENT, (profile_id, fb.client_event_id))
        existing = cur.fetchone()
        if existing is not None:
            return _replay(_out(existing), fb), False

        prov = _provenance(cur, profile_id, fb)
        shown: JsonValue = None
        if fb.kind == "wrong_field":
            if prov.facts is None or prov.extraction is None or fb.field is None:
                # Nothing was extracted, so no field was shown that could be wrong.
                raise FeedbackInvalidError(
                    f"posting {fb.posting_id} has no extracted fields to correct"
                )
            shown = shown_value(fb.field, prov.facts, prov.display_salary)

        ext = prov.extraction
        rr = prov.rerank
        cur.execute(
            _INSERT,
            {
                "client_event_id": fb.client_event_id,
                "profile_id": profile_id,
                "posting_id": fb.posting_id,
                "match_run_id": fb.match_run_id,
                "kind": fb.kind,
                "source": fb.source,
                "field": fb.field,
                # Jsonb(None) would store JSON null, which means "corrected to null";
                # SQL NULL (plain None) means "no value given". Keep them apart.
                "shown_value": Jsonb(shown) if fb.kind == "wrong_field" else None,
                "corrected_value": Jsonb(fb.corrected_value) if fb.has_correction else None,
                "extraction_prompt_name": ext[0] if ext else None,
                "extraction_prompt_version": ext[1] if ext else None,
                "extraction_model": ext[2] if ext else None,
                "facts_content_hash": ext[3] if ext else None,
                "rerank_prompt_name": rr[0] if rr else None,
                "rerank_prompt_version": rr[1] if rr else None,
                "rerank_model": rr[2] if rr else None,
            },
        )
        inserted = cur.fetchone()
        if inserted is not None:
            return _out(inserted), True
        # Lost the race to a concurrent request with the same id: read the winner.
        cur.execute(_BY_EVENT, (profile_id, fb.client_event_id))
        winner = cur.fetchone()
        assert winner is not None  # the conflicting row exists, or the insert would have won
        return _replay(_out(winner), fb), False


def current_relevance(
    conn: psycopg.Connection[Any], profile_id: int, posting_ids: list[int] | None = None
) -> dict[int, FeedbackKind]:
    """The latest relevance kind per posting for one profile (latest wins). Pass
    `posting_ids` to limit it to, e.g., the postings of one feed."""
    rows = conn.execute(
        _CURRENT_RELEVANCE,
        {"profile_id": profile_id, "kinds": list(RELEVANCE_KINDS), "posting_ids": posting_ids},
    ).fetchall()
    return {posting_id: kind for posting_id, kind in rows}


def relevance_grade(kind: FeedbackKind) -> int | None:
    """The evals.matching grade for a relevance kind; None for wrong_field, which says
    nothing about relevance."""
    return RELEVANCE_GRADE.get(kind)


# Exposed for the test that pins these lists to evals.schema.LabelField and 0005.
FACT_FIELDS: tuple[str, ...] = get_args(FactField)
