"""Every decision the labeling tool makes, kept out of the Streamlit file so it is tested.

label_app.py only draws widgets and calls these functions. Three groups:

- **Posting labels.** Which item comes next, what the labeler is shown, and how raw form
  values become a validated `PostingLabel`. The view is built from the snapshot's text
  and ATS *hints* only: never the extractor's output, never ATS pay, never auto labels.
  Otherwise the gold label drifts toward whatever the model or the ATS said, and the
  eval ends up measuring agreement with itself. The one exception is `initial_form`: a
  dev item may start from a pre-label suggestion (a different prompt and model than the
  extractor) once BLIND_MINIMUM dev labels were made blind, and the label records that
  it was prefilled.
- **Relevance labels** (matching eval): read-only queries against a match run, plus a
  blind display order. Judge labels reuse judge.load_notes / judge.render_judge_input
  (agent D's), so the person and the judge read exactly the same input.
- Formatting helpers shared by the views.

Validation splits problems into *errors* (the label would be wrong or unscoreable, so
saving is blocked) and *warnings* (probably a slip, e.g. "SF" instead of
"San Francisco, CA", shown but never blocking). Labels follow docs/LABELING.md.
"""

import hashlib
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, get_args

import psycopg
from pydantic import BaseModel, ConfigDict

from jobradar.evals.schema import (
    GoldenItem,
    GoldSalaryRange,
    LabelField,
    PostingLabel,
    Snapshot,
    Split,
    Suggestion,
)
from jobradar.facts import PayType, RemotePolicy, Seniority, Track, Visa
from jobradar.render import ats_hints_from_raw, header_paragraph
from jobradar.taxonomy import SKILL_CODES, SKILLS

TRACKS: tuple[str, ...] = get_args(Track)
SENIORITIES: tuple[str, ...] = get_args(Seniority)
REMOTE_POLICIES: tuple[str, ...] = get_args(RemotePolicy)
VISAS: tuple[str, ...] = get_args(Visa)
PAY_TYPES: tuple[str, ...] = get_args(PayType)
LABEL_FIELDS: tuple[str, ...] = get_args(LabelField)
SALARY_COLUMNS: tuple[str, ...] = ("location", "min", "max", "currency", "pay_type")

GRADES: dict[int, str] = {0: "not relevant", 1: "maybe", 2: "would open", 3: "would apply"}

# Pay sanity bounds for warnings only. An hourly rate above this was probably typed as
# an annual figure; an annual figure below the other was probably typed in thousands.
_MAX_PLAUSIBLE_HOURLY = 1_000
_MIN_PLAUSIBLE_ANNUAL = 10_000
_CURRENCY = re.compile(r"[A-Z]{3}")
# LABELING.md location formats: "City, ST" / "City, Country", or "Remote" / "Remote - X".
_LOCATION = re.compile(r"[^,]+, [^,]+|Remote( - .+)?")

# Dev labels made blind before any suggestion is shown. They are the baseline for
# checking whether suggestions bias the labels (the extractor's accuracy on blind vs
# prefilled items).
BLIND_MINIMUM = 20


# --- order and navigation ------------------------------------------------------------


def labeling_order(items: Iterable[GoldenItem], split: str) -> list[str]:
    """The split's keys in a fixed order that doesn't depend on the manifest's order.

    Sorted by a hash of the key rather than the key itself: keys start with
    ats:board_token, so key order would walk one company's postings back to back, and
    labeling fatigue (or drift in how a rule is applied) would land on whole companies.
    The hash order mixes companies and strata but is the same on every run.
    """
    keys = [i.key for i in items if i.split == split]
    return sorted(keys, key=lambda k: hashlib.sha256(k.encode()).hexdigest())


def next_key(
    order: Sequence[str], *, done: set[str], skipped: set[str], after: str | None
) -> str | None:
    """The next unlabeled key after `after` (wrapping around), or None when all are done.

    Skipped items come back only once nothing else is left: Skip means "later", not
    "never", so a hard posting can't silently drop out of the golden set.
    """
    start = order.index(after) + 1 if after in order else 0
    rotated = [*order[start:], *order[:start]]
    todo = [k for k in rotated if k not in done]
    fresh = [k for k in todo if k not in skipped]
    if fresh:
        return fresh[0]
    return todo[0] if todo else None


def progress(order: Sequence[str], done: set[str]) -> tuple[int, int]:
    """(labeled, total) for one split; labels for keys no longer in the manifest don't count."""
    return sum(1 for k in order if k in done), len(order)


# --- the blind posting view ----------------------------------------------------------


@dataclass(frozen=True)
class PostingView:
    title: str
    company: str
    url: str
    header: str  # paragraph 0, exactly as the extraction prompt sees it
    paragraphs: list[tuple[int, str]]


def posting_view(snapshot: Snapshot) -> PostingView:
    """What the labeler sees: the same paragraph 0 and ids the model sees, nothing more.

    Using render.header_paragraph keeps the labeler's view and the model's input in
    step (same ids, same ATS hints), so a label can be compared field by field with an
    extraction. ats_hints_from_raw never includes compensation (see its docstring), and
    `ats_compensation` is not read here at all.
    """
    header = header_paragraph(
        company=snapshot.company,
        title=snapshot.title,
        locations=snapshot.locations,
        departments=snapshot.departments,
        ats_hints=ats_hints_from_raw(snapshot.ats, snapshot.ats_raw),
    )
    return PostingView(
        title=snapshot.title,
        company=snapshot.company,
        url=snapshot.url,
        header=str(header["text"]),
        paragraphs=_paragraph_pairs(snapshot.paragraphs),
    )


def snapshot_problem(item: GoldenItem, snapshot: Snapshot | None) -> str | None:
    """Why this item can't be labeled right now, or None.

    A label pins the manifest's content_hash. If the snapshot holds different text, a
    label typed while reading it would describe text the manifest doesn't point at, and
    the runner would refuse it later anyway; better to stop before the work is done.
    """
    if snapshot is None:
        return "no snapshot for this item: run `make golden-snapshot`"
    if snapshot.content_hash != item.content_hash:
        return (
            f"snapshot text ({snapshot.content_hash[:12]}) differs from the manifest "
            f"({item.content_hash[:12]}): the posting changed after sampling"
        )
    return None


# --- form values -> PostingLabel -----------------------------------------------------


class FormValues(BaseModel):
    """The raw widget values for one posting, before validation.

    Choices are plain `str | None` (not the Literals) on purpose: None is "not chosen
    yet", and an invalid value should become a readable error from build_label, not a
    Pydantic exception in the UI.
    """

    model_config = ConfigDict(extra="forbid")

    track: list[str] = []
    seniority: str | None = None
    years_min: int | None = None
    salary_rows: list[dict[str, Any]] = []
    locations_text: str = ""
    remote_policy: str | None = None
    visa_sponsorship: str | None = None
    required_skills: list[str] = []
    preferred_skills: list[str] = []
    unsure: list[str] = []
    notes: str = ""


@dataclass(frozen=True)
class LabelResult:
    label: PostingLabel | None  # None when there are errors
    errors: list[str]
    warnings: list[str]


def blank_form() -> FormValues:
    """Nothing preselected: a default answer is one the labeler can accept without reading."""
    return FormValues()


def form_from_label(label: PostingLabel) -> FormValues:
    """Prefill the form with a saved label, so going Back edits it instead of retyping it."""
    return FormValues(
        track=list(label.track),
        seniority=label.seniority,
        years_min=label.years_min,
        salary_rows=[r.model_dump() for r in label.salary_ranges],
        locations_text="\n".join(label.locations),
        remote_policy=label.remote_policy,
        visa_sponsorship=label.visa_sponsorship,
        required_skills=list(label.required_skills),
        preferred_skills=list(label.preferred_skills),
        unsure=list(label.unsure),
        notes=label.notes,
    )


@dataclass(frozen=True)
class FormStart:
    values: FormValues
    prefill: str | None  # pass to build_label: where these values came from


def blind_count(labels: Mapping[str, PostingLabel]) -> int:
    return sum(1 for label in labels.values() if label.prefill is None)


def initial_form(
    item: GoldenItem,
    split: Split,
    *,
    existing: PostingLabel | None,
    suggestion: Suggestion | None,
    blind_labeled: int,
) -> FormStart:
    """What the form starts from: a saved label as it was saved (keeping its own
    prefill, so editing never changes whether it was blind), else a matching dev
    suggestion once enough dev labels are blind, else a blank form. The holdout is
    always blind: it is the final check, so it gets the least biased labels."""
    if existing is not None:
        return FormStart(values=form_from_label(existing), prefill=existing.prefill)
    usable = (
        split == "dev"
        and suggestion is not None
        and blind_labeled >= BLIND_MINIMUM
        and (suggestion.key, suggestion.content_hash) == (item.key, item.content_hash)
    )
    if not usable or suggestion is None:
        return FormStart(values=blank_form(), prefill=None)
    return FormStart(values=form_from_suggestion(suggestion), prefill=suggestion.source)


def form_from_suggestion(s: Suggestion) -> FormValues:
    # `unsure` stays empty: whether a field is unclear is the labeler's own call.
    return FormValues(
        track=list(s.track),
        seniority=s.seniority,
        years_min=s.years_min,
        salary_rows=[r.model_dump() for r in s.salary_ranges],
        locations_text="\n".join(s.locations),
        remote_policy=s.remote_policy,
        visa_sponsorship=s.visa_sponsorship,
        required_skills=list(s.required_skills),
        preferred_skills=list(s.preferred_skills),
    )


def parse_locations(text: str) -> list[str]:
    """One location per line; whitespace collapsed, blanks dropped, duplicates removed."""
    cleaned = (" ".join(line.split()) for line in text.splitlines())
    return list(dict.fromkeys(loc for loc in cleaned if loc))


def build_label(
    *,
    item: GoldenItem,
    values: FormValues,
    labeler: str,
    now: datetime,
    prefill: str | None = None,
) -> LabelResult:
    """Validate the form and build the label. Collects every error at once, so the
    labeler fixes them in one pass instead of one per Save click."""
    errors: list[str] = []
    warnings: list[str] = []
    unsure = set(values.unsure)
    errors += [f"unsure: {f!r} is not a label field" for f in sorted(unsure - set(LABEL_FIELDS))]

    track = _track(values.track, "track" in unsure, errors)
    seniority = _choice(values.seniority, SENIORITIES, "seniority", "unknown", unsure, errors)
    remote = _choice(
        values.remote_policy, REMOTE_POLICIES, "remote_policy", "unknown", unsure, errors
    )
    visa = _choice(values.visa_sponsorship, VISAS, "visa_sponsorship", "unstated", unsure, errors)
    if values.years_min is not None and values.years_min < 0:
        errors.append("years_min: must be 0 or more (leave empty when none is stated)")
    locations = parse_locations(values.locations_text)
    salary = _salary(values.salary_rows, locations, errors, warnings)
    required, preferred = _skills(values.required_skills, values.preferred_skills, errors)
    warnings += _consistency_warnings(seniority, values.years_min, remote, locations)
    warnings += [
        f"location {loc!r} doesn't follow the format in LABELING.md "
        "('City, ST', 'City, Country', 'Remote' or 'Remote - Region')"
        for loc in locations
        if not _LOCATION.fullmatch(loc)
    ]
    if errors:
        return LabelResult(label=None, errors=errors, warnings=warnings)
    label = PostingLabel.model_validate(
        {
            "key": item.key,
            "content_hash": item.content_hash,
            "track": track,
            "seniority": seniority,
            "years_min": values.years_min,
            "salary_ranges": salary,
            "locations": locations,
            "remote_policy": remote,
            "visa_sponsorship": visa,
            "required_skills": required,
            "preferred_skills": preferred,
            "unsure": [f for f in LABEL_FIELDS if f in unsure],  # stable order for diffs
            "notes": values.notes.strip(),
            "labeler": labeler.strip() or "me",
            "labeled_at": now,
            "prefill": prefill,
        }
    )
    return LabelResult(label=label, errors=[], warnings=warnings)


def _track(values: list[str], unsure: bool, errors: list[str]) -> list[str]:
    tracks = list(dict.fromkeys(values))
    if not tracks:
        if unsure:
            return ["unknown"]  # unsure + blank: scored nowhere, so the neutral value
        errors.append("track: choose at least one (use 'unknown' if the posting can't tell)")
    if bad := [t for t in tracks if t not in TRACKS]:
        errors.append(f"track: not a track: {bad}")
    if "unknown" in tracks and len(tracks) > 1:
        errors.append("track: 'unknown' can't be combined with another track")
    return tracks


def _choice(
    value: str | None,
    allowed: tuple[str, ...],
    field: str,
    neutral: str,
    unsure: set[str],
    errors: list[str],
) -> str:
    if value is None:
        if field in unsure:
            return neutral
        errors.append(f"{field}: choose a value (or mark it unsure)")
        return neutral
    if value not in allowed:
        errors.append(f"{field}: {value!r} is not one of {list(allowed)}")
    return value


def _skills(
    required: list[str], preferred: list[str], errors: list[str]
) -> tuple[list[str], list[str]]:
    req = list(dict.fromkeys(required))
    pref = list(dict.fromkeys(preferred))
    if bad := sorted(set(req + pref) - SKILL_CODES):
        errors.append(f"skills: not taxonomy codes: {bad}")
    # The extraction rule: a code appears once; asked for as both, it is required. A
    # code in both lists here is almost always a click in the wrong box, so ask.
    if both := sorted(set(req) & set(pref)):
        errors.append(f"skills: {both} in both lists (a skill asked for as both is required)")
    return req, pref


def _salary(
    rows: list[dict[str, Any]], locations: list[str], errors: list[str], warnings: list[str]
) -> list[dict[str, Any]]:
    ranges: list[dict[str, Any]] = []
    for n, row in enumerate(rows, 1):
        where = f"salary row {n}"
        parsed = _salary_row(row, locations, where, errors)
        if parsed is None:
            continue
        if parsed in ranges:
            errors.append(f"{where}: duplicate of an earlier row")
            continue
        ranges.append(parsed)
        if parsed["pay_type"] == "hourly" and parsed["max"] > _MAX_PLAUSIBLE_HOURLY:
            warnings.append(f"{where}: {parsed['max']:,} is a lot for an hourly rate")
        if parsed["pay_type"] != "hourly" and parsed["min"] < _MIN_PLAUSIBLE_ANNUAL:
            warnings.append(
                f"{where}: {parsed['min']:,} is low for annual pay (typed in thousands? "
                "'$180K' is 180000)"
            )
    return ranges


def _salary_row(
    row: Mapping[str, Any], locations: list[str], where: str, errors: list[str]
) -> dict[str, Any] | None:
    before = len(errors)
    location = " ".join(str(row.get("location") or "").split())
    if location and location not in locations:
        errors.append(
            f"{where}: location {location!r} is not one of the locations "
            "(leave it empty for a range not tied to a place)"
        )
    low = _whole_number(row.get("min"), f"{where}: min", errors)
    high = _whole_number(row.get("max"), f"{where}: max", errors)
    if low is not None and high is not None and low > high:
        errors.append(f"{where}: min {low:,} is above max {high:,}")
    currency = str(row.get("currency") or "").strip().upper()
    if not _CURRENCY.fullmatch(currency):
        errors.append(f"{where}: currency {currency!r} is not an ISO 4217 code like USD")
    pay_type = row.get("pay_type")
    if pay_type not in PAY_TYPES:
        errors.append(f"{where}: pay_type {pay_type!r} is not one of {list(PAY_TYPES)}")
    if len(errors) > before:
        return None
    return GoldSalaryRange.model_validate(
        {"location": location, "min": low, "max": high, "currency": currency, "pay_type": pay_type}
    ).model_dump()


def _whole_number(value: Any, where: str, errors: list[str]) -> int | None:
    """The table widget returns floats (180000.0) and None for empty cells."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        errors.append(f"{where}: missing (one-sided pay is not labeled, see LABELING.md)")
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or value != int(value):
        errors.append(f"{where}: {value!r} is not a whole number")
        return None
    if value <= 0:
        errors.append(f"{where}: must be above 0")
        return None
    return int(value)


def _consistency_warnings(
    seniority: str, years_min: int | None, remote: str, locations: list[str]
) -> list[str]:
    warnings: list[str] = []
    if seniority == "unknown" and years_min is not None:
        warnings.append(
            f"seniority is unknown but years_min is {years_min}: when no level is stated, "
            "the years asked for decide it (LABELING.md)"
        )
    if remote == "onsite" and any(loc.startswith("Remote") for loc in locations):
        warnings.append("remote_policy is onsite but a location is Remote")
    return warnings


# --- salary table --------------------------------------------------------------------


def salary_editor_data(
    ranges: Sequence[GoldSalaryRange | Mapping[str, Any]],
) -> dict[str, list[Any]]:
    """Column-oriented data for the editable table. Columns, not rows: the widget infers
    its columns from the data, and an empty list of rows would give it none."""
    rows = [r.model_dump() if isinstance(r, GoldSalaryRange) else dict(r) for r in ranges]
    return {c: [row.get(c) for row in rows] for c in SALARY_COLUMNS}


def salary_rows_from_editor(data: Mapping[str, Sequence[Any]]) -> list[dict[str, Any]]:
    """Back to rows, dropping rows left completely empty (the widget's "add row" makes them)."""
    count = max((len(v) for v in data.values()), default=0)
    rows = [{c: _cell(data, c, i) for c in SALARY_COLUMNS} for i in range(count)]
    return [r for r in rows if any(v not in (None, "") for v in r.values())]


def _cell(data: Mapping[str, Sequence[Any]], column: str, i: int) -> Any:
    values = data.get(column, [])
    value = values[i] if i < len(values) else None
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


# --- display helpers -----------------------------------------------------------------


def skill_option(code: str) -> str:
    return f"{code} — {SKILLS.get(code, '?')}"


def format_pay(ranges: Sequence[Mapping[str, Any]] | None) -> str:
    if not ranges:
        return "pay not published"
    return "; ".join(_format_range(r) for r in ranges)


def _format_range(r: Mapping[str, Any]) -> str:
    span = f"{r['min']:,}" if r["min"] == r["max"] else f"{r['min']:,}-{r['max']:,}"
    unit = {"hourly": "/hr", "ote": " OTE"}.get(str(r["pay_type"]), "")
    where = f" ({r['location']})" if r["location"] else ""
    return f"{r['currency']} {span}{unit}{where}"


def _paragraph_pairs(paragraphs: Iterable[Mapping[str, Any]]) -> list[tuple[int, str]]:
    pairs = [(int(p["id"]), str(p["text"])) for p in paragraphs]
    return sorted(pairs)


# --- relevance and judge -------------------------------------------------------------


def posting_key(ats: str, board_token: str, external_id: str) -> str:
    """The golden-set identity (schema.GoldenItem.key), stable across databases."""
    return f"{ats}:{board_token}:{external_id}"


def relevance_key(profile: str, posting: str) -> str:
    return f"{profile}:{posting}"


def blind_order(keys: Sequence[str], *, salt: str) -> list[str]:
    """A fixed shuffle of a run's matches. Grading them in the ranker's order would
    anchor the grade on the rank (the #1 item "must" be good), which inflates NDCG."""
    return sorted(keys, key=lambda k: hashlib.sha256(f"{salt}:{k}".encode()).hexdigest())


@dataclass(frozen=True)
class RunRow:
    id: int
    created_at: datetime


@dataclass(frozen=True)
class RelevanceItem:
    posting_id: int
    posting_key: str
    company: str
    title: str
    track: list[str]
    pay: str
    url: str


Conn = psycopg.Connection[Any]

# Only runs with status 'ok' are offered: a rerank_failed run's order is stage-1's, and
# the matching eval compares final order against stage-1 order on the same labels.
_PROFILES = """
    SELECT DISTINCT p.name FROM profiles p JOIN match_runs r ON r.profile_id = p.id
    WHERE r.status = 'ok' ORDER BY p.name
"""
_OK_RUNS = """
    SELECT r.id, r.created_at FROM match_runs r JOIN profiles p ON p.id = r.profile_id
    WHERE p.name = %s AND r.status = 'ok' ORDER BY r.created_at DESC, r.id DESC
"""
# Title, company, track, pay and link only. Not the description (CLAUDE.md: link to the
# original) and not the why-note (model output that would bias the grade).
_RELEVANCE = """
    SELECT m.posting_id, b.ats, b.board_token, p.external_id, b.company, p.title, p.url,
           f.facts -> 'track' -> 'value' AS track, f.display_salary
    FROM matches m
    JOIN postings p           ON p.id = m.posting_id
    JOIN boards b             ON b.id = p.board_id
    LEFT JOIN posting_facts f ON f.posting_id = p.id
    WHERE m.match_run_id = %s
    ORDER BY m.final_rank NULLS LAST, m.stage1_rank
    LIMIT %s
"""


def profiles_with_ok_runs(conn: Conn) -> list[str]:
    return [str(r[0]) for r in conn.execute(_PROFILES).fetchall()]


def ok_runs(conn: Conn, profile: str) -> list[RunRow]:
    """Newest first, so the default choice is the latest ok run."""
    return [RunRow(id=r[0], created_at=r[1]) for r in conn.execute(_OK_RUNS, (profile,))]


def relevance_items(conn: Conn, run_id: int, *, top_n: int = 20) -> list[RelevanceItem]:
    """The run's top `top_n` in feed order (the app shows them in blind_order)."""
    return [
        RelevanceItem(
            posting_id=pid,
            posting_key=posting_key(ats, token, ext),
            company=company,
            title=title,
            track=list(track or []),
            pay=format_pay(display),
            url=url,
        )
        for pid, ats, token, ext, company, title, url, track, display in conn.execute(
            _RELEVANCE, (run_id, top_n)
        )
    ]
