"""The eval data contract (M3): what a golden-set item, a label and a report look like.

Every eval module reads and writes these models, so they are the one place where the
shape of eval data is decided. Field types reuse the extraction schema's literals
(facts.py), so a label and a model answer are always comparable value by value.

What is committed and what is not (CLAUDE.md: posting text belongs to the employer,
profiles are personal data):

- committed: the manifest (ids and hashes, no text), labels, reports (numbers only)
- gitignored: posting snapshots (the text), the model-output cache, anything derived
  from a real profile (relevance labels, judge labels), error-analysis dumps
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from jobradar.facts import PayType, RemotePolicy, Seniority, Track, Visa

Split = Literal["dev", "holdout"]

# The label fields a person can mark "unsure". An unsure field is left out of every
# metric for that posting, which beats a guessed label quietly counting as truth.
LabelField = Literal[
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


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GoldenItem(_Strict):
    """One sampled posting in the manifest. Identity is stable across databases, so the
    golden set survives a fresh `make dev` + re-ingest: (ats, board_token, external_id).
    `content_hash` pins the exact text that was labeled."""

    key: str  # f"{ats}:{board_token}:{external_id}"
    ats: str
    board_token: str
    external_id: str
    company: str
    stage: str | None  # funding stage from seed/companies.csv ("A", "B", ...)
    content_hash: str
    split: Split
    stratum: str  # why it was sampled, e.g. "ai_track", "other_track", "random"


class Manifest(_Strict):
    seed: int  # the sampler's RNG seed, so the sample can be redrawn exactly
    created_at: datetime
    items: list[GoldenItem]


class Snapshot(_Strict):
    """The text of one golden posting as it was labeled. Gitignored. Holds exactly what
    extraction renders, so evals run without the database and without network."""

    key: str
    content_hash: str
    company: str
    ats: str
    title: str
    url: str
    locations: list[str]
    departments: list[str]
    paragraphs: list[dict[str, object]]  # [{"id": 1, "text": ...}, ...] as in postings
    ats_compensation: dict[str, object] | list[object] | None
    ats_raw: dict[str, object]


class GoldSalaryRange(_Strict):
    location: str  # "" when the posting gives one range with no location
    min: int
    max: int
    currency: str
    pay_type: PayType


class PostingLabel(_Strict):
    """A person's blind answer for one posting, following docs/LABELING.md."""

    key: str
    content_hash: str  # must equal the manifest's; a mismatch means the text changed
    track: list[Track]
    seniority: Seniority
    years_min: int | None
    salary_ranges: list[GoldSalaryRange]  # [] = the posting states no (two-sided) pay
    locations: list[str]
    remote_policy: RemotePolicy
    visa_sponsorship: Visa
    required_skills: list[str]  # taxonomy codes
    preferred_skills: list[str]
    unsure: list[LabelField] = []
    notes: str = ""
    labeler: str = "me"
    labeled_at: datetime
    # Where the form's starting values came from: None = labeled blind, otherwise the
    # Suggestion.source the person confirmed or corrected. Kept so blind and prefilled
    # labels can be compared later (does the prefill pull answers toward the model?).
    prefill: str | None = None


class Suggestion(_Strict):
    """A model's proposed label for one posting, offered to the labeler as a starting
    point (`make prelabel`). Gitignored like the cache: it is derived from posting text.
    Never a label itself and never scored: only what a person saves is gold."""

    key: str
    content_hash: str  # the text it was made from; a mismatch means it is stale
    source: str  # f"{prompt name}.v{version}/{model}", copied onto PostingLabel.prefill
    track: list[Track]
    seniority: Seniority
    years_min: int | None
    salary_ranges: list[GoldSalaryRange]
    locations: list[str]
    remote_policy: RemotePolicy
    visa_sponsorship: Visa
    required_skills: list[str]
    preferred_skills: list[str]
    created_at: datetime


class AutoLabel(_Strict):
    """A label taken from structured ATS fields instead of a person (PLAN M3). Only the
    fields the ATS actually published are set; None means "no ATS ground truth"."""

    key: str
    content_hash: str
    source: str  # e.g. "ashby.compensation", "lever.salaryRange"
    salary_ranges: list[GoldSalaryRange] | None = None
    remote_policy: RemotePolicy | None = None


class MetricValue(_Strict):
    """One metric with its 95% bootstrap interval. `n` is the number of postings (or
    ranges, or profiles) the metric was computed over."""

    value: float | None  # None when n == 0
    ci_low: float | None
    ci_high: float | None
    n: int


class EvalReport(_Strict):
    """What `make eval` writes to evals/reports/. Numbers only, safe to commit. The CI
    gate trusts it only if its stamps still match the files on disk."""

    suite: Literal["extraction"]
    split: Split
    prompt_name: str
    prompt_version: int
    prompt_sha256: str  # of the prompt file's bytes
    model: str
    manifest_sha256: str  # of evals/data/manifest.json
    labels_sha256: str  # of the split's labels file
    created_at: datetime
    n_items: int
    cost_usd: float
    metrics: dict[str, MetricValue]
    # Per-item scores (keys and numbers, no text) so two reports can be compared with a
    # paired bootstrap instead of two independent intervals.
    per_item: dict[str, dict[str, float | None]] = Field(default_factory=dict)
