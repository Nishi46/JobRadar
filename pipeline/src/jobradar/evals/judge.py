"""LLM-as-judge for the re-ranker's "why it matches" notes, and its calibration.

`python -m jobradar.evals.judge run [--run-id N ...] [--labeled] [--limit N] [--force]`
(`make judge`) asks a judge model whether each note is *faithful to the posting*: every
claim it makes about the job is supported by the posting header or the paragraphs the
note cites. `python -m jobradar.evals.judge calibrate` (`make judge-calibrate`) measures
how often the judge agrees with my hand labels (Cohen's kappa), because an unchecked
judge is one more model nobody has measured (PLAN M3). DESIGN §6: the judge may gate
anything only once kappa >= 0.6.

Design choices:

- **Different model family, stronger than the extractor.** The re-ranker is an OpenAI
  model, so a Claude judge doesn't share its blind spots (a model tends to approve its
  own phrasing), and Sonnet is stronger than the Haiku extractor whose facts feed the
  notes. The model lives in prompts/judge_why.vN.md, so changing it bumps the version.
  **Not true since v3 (D-061):** on a $0 budget the same model writes and judges notes,
  so expect scores to run high. v3 must be calibrated again before it is trusted.
- **Judged against the cited paragraphs only**, plus the header (company, title,
  locations, departments, ATS fields, the pay the card shows: everything the re-ranker
  was given as a fact rather than as a paragraph). A claim that is true somewhere else in
  the posting but not in what the note cites is unsupported. That is the grounding rule
  of D-021 (a citation must support the claim), checked semantically instead of by id.
- **Claims about the user are out of scope.** The judge never sees the profile: the
  question is faithfulness to the posting, and keeping the profile out also keeps
  personal data out of one more prompt. The note itself mentions the user, so the call
  is still `sensitive` (D-020): no input or output text in traces or llm_runs.
- **Notes whose posting changed after the match run are skipped**
  (`postings.content_changed_at > match_runs.created_at`): the note was written about
  text that no longer exists, so judging it against the new text would blame the
  re-ranker for an employer's edit.
- **Output validated in code** (`validate_judge_output`): `faithful` must agree with
  `unsupported_claims` (true exactly when the list is empty) and `reason` must be
  non-blank. An inconsistent answer is not a verdict; it is recorded in llm_runs as
  `invalid` and no verdict is stored. Re-running `judge run` retries only the missing
  ones, so there is no repair-retry loop here.
- **Verdicts are keyed by judge prompt version** (`judge_why.v1:<run>:<posting>`):
  after a prompt change, calibration compares the new version's verdicts with the same
  hand labels instead of mixing versions.

Everything here is private (evals/private/): notes, labels and verdicts are derived
from real profiles.
"""

import argparse
import logging
import re
import statistics
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, field_validator

from jobradar.evals import paths
from jobradar.evals.bootstrap import bootstrap_ci
from jobradar.evals.io import read_jsonl, upsert_jsonl
from jobradar.evals.schema import MetricValue
from jobradar.llm.base import LLMCall, Provider
from jobradar.llm_runs import annotate_run, record_run
from jobradar.prompts import Prompt, load_prompt
from jobradar.render import ats_hints_from_raw, header_paragraph
from jobradar.tracing import llm_span

log = logging.getLogger(__name__)

PROMPT_NAME = "judge_why"
JUDGE_LABELS_PATH = paths.PRIVATE / "judge_labels.jsonl"
VERDICTS_PATH = paths.PRIVATE / "judge_verdicts.jsonl"
# DESIGN §6: below this the judge is too unreliable to gate releases.
KAPPA_TARGET = 0.6


# --- keys and records ------------------------------------------------------------------


def judge_key(match_run_id: int, posting_id: int, plant: int | None = None) -> str:
    """Identity of one note: a (match run, posting) pair, plus `:pN` for the N-th planted
    copy of that note (evals/plant.py). Database ids, which is fine here: notes only
    exist in this database (unlike the golden set, nothing about them needs to survive a
    re-ingest)."""
    base = f"{match_run_id}:{posting_id}"
    return base if plant is None else f"{base}:p{plant}"


_JUDGE_KEY = re.compile(r"^(?P<run>[0-9]+):(?P<posting>[0-9]+)(?::p(?P<plant>[1-9][0-9]*))?$")


def parse_judge_key(key: str) -> tuple[int, int, int | None]:
    """(match_run_id, posting_id, plant or None)."""
    m = _JUDGE_KEY.match(key)
    if m is None:
        raise ValueError(f"judge key {key!r} is not '<match_run_id>:<posting_id>[:p<N>]'")
    plant = m["plant"]
    return int(m["run"]), int(m["posting"]), None if plant is None else int(plant)


def verdict_key(
    prompt_name: str,
    prompt_version: int,
    match_run_id: int,
    posting_id: int,
    plant: int | None = None,
) -> str:
    return f"{prompt_name}.v{prompt_version}:{judge_key(match_run_id, posting_id, plant)}"


class JudgeLabel(BaseModel):
    """My hand label for one note: is it faithful to the posting? (docs/LABELING.md)"""

    model_config = ConfigDict(extra="forbid")

    key: str  # judge_key(match_run_id, posting_id)
    faithful: bool
    reason: str = ""
    labeled_at: datetime

    @field_validator("key")
    @classmethod
    def _key_shape(cls, key: str) -> str:
        parse_judge_key(key)
        return key


class JudgeOutput(BaseModel):
    """The schema the judge model must return (enforced by structured outputs)."""

    faithful: bool
    unsupported_claims: list[str]
    reason: str


class JudgeVerdict(BaseModel):
    """One stored verdict. `content_hash` pins the posting text it was judged against."""

    model_config = ConfigDict(extra="forbid")

    key: str  # verdict_key(...)
    match_run_id: int
    posting_id: int
    plant: int | None = None  # set when the note judged was a planted copy
    prompt_name: str
    prompt_version: int
    model: str
    content_hash: str
    faithful: bool
    unsupported_claims: list[str]
    reason: str
    llm_run_id: int | None  # None when run without a database to record into
    judged_at: datetime

    @property
    def note_key(self) -> str:
        return judge_key(self.match_run_id, self.posting_id, self.plant)


def read_judge_labels(path: Path = JUDGE_LABELS_PATH) -> dict[str, JudgeLabel]:
    return read_jsonl(path, JudgeLabel)


def read_verdicts(path: Path = VERDICTS_PATH) -> dict[str, JudgeVerdict]:
    return read_jsonl(path, JudgeVerdict)


# --- the judge input -------------------------------------------------------------------


@dataclass(frozen=True)
class NoteToJudge:
    """One re-rank note with the posting fields the judge (and the labeler) sees."""

    match_run_id: int
    posting_id: int
    content_hash: str
    company: str
    title: str
    ats: str
    locations: list[str]
    departments: list[str]
    ats_raw: Mapping[str, Any]
    display_salary: list[dict[str, Any]]  # posting_facts.display_salary
    paragraphs: list[dict[str, Any]]  # postings.paragraphs
    why: str
    why_evidence: list[int]
    # Set on a planted copy (evals/plant.py): same posting and citations, `why` edited.
    plant: int | None = None

    @property
    def key(self) -> str:
        return judge_key(self.match_run_id, self.posting_id, self.plant)


def _format_pay(ranges: Sequence[Mapping[str, Any]]) -> str:
    if not ranges:
        return "not published"
    parts = []
    for r in ranges:
        where = f" ({r['location']})" if r.get("location") else ""
        parts.append(f"{r['currency']} {r['min']:,}-{r['max']:,} {r['pay_type']}{where}")
    return "; ".join(parts)


def render_judge_posting(note: NoteToJudge) -> str:
    """The `<posting>` block: header as [0], then the cited paragraphs in id order.

    Pay is put in the header because the re-ranker got it as a fact (from the job board
    or the extraction), not necessarily as a paragraph it could cite. A cited id that is
    not in the posting is shown as missing, so the judge flags the claim rather than us
    silently dropping the citation.
    """
    hints = ats_hints_from_raw(note.ats, note.ats_raw)
    hints["pay shown to the user"] = _format_pay(note.display_salary)
    header = header_paragraph(
        company=note.company,
        title=note.title,
        locations=note.locations,
        departments=note.departments,
        ats_hints=hints,
    )
    by_id = {int(p["id"]): str(p["text"]) for p in note.paragraphs}
    lines = [f"[{header['id']}] {header['text']}"]
    for pid in sorted(set(note.why_evidence) - {int(header["id"])}):
        text = by_id.get(pid)
        lines.append(f"[{pid}] {text}" if text is not None else f"[{pid}] (no such paragraph)")
    return "\n".join(lines)


def render_judge_input(note: NoteToJudge) -> dict[str, str]:
    """The prompt's template values: exactly what the judge sees (and what the labeling
    tool should show, so the hand label and the verdict judge the same input)."""
    return {"posting": render_judge_posting(note), "note": note.why.strip()}


def build_call(prompt: Prompt, note: NoteToJudge) -> LLMCall:
    system, user = prompt.render(**render_judge_input(note))
    return LLMCall(
        purpose="judge",
        prompt_name=prompt.name,
        prompt_version=prompt.version,
        provider=prompt.provider,  # type: ignore[arg-type]  # prompts.py validates it
        model=prompt.model,
        system=system,
        user=user,
        max_tokens=prompt.max_tokens,
        effort=prompt.effort,
        sensitive=True,  # the note talks about the user (D-020)
    )


def validate_judge_output(out: JudgeOutput) -> tuple[JudgeOutput | None, str | None]:
    """(cleaned output, None) or (None, problem). Problems never quote the output, so
    they are safe to store for a sensitive call."""
    claims = list(dict.fromkeys(c.strip() for c in out.unsupported_claims if c.strip()))
    if not out.reason.strip():
        return None, "empty reason"
    if out.faithful and claims:
        return None, f"faithful=true but {len(claims)} unsupported claim(s) listed"
    if not out.faithful and not claims:
        return None, "faithful=false but no unsupported claim listed"
    return out.model_copy(update={"unsupported_claims": claims, "reason": out.reason.strip()}), None


# --- running the judge -----------------------------------------------------------------


@dataclass
class JudgeOutcome:
    verdict: JudgeVerdict | None
    outcome: str  # llm outcome, or "invalid" when our validation rejected it
    cost_usd: float | None
    problem: str | None = None


def judge_note(
    provider: Provider,
    prompt: Prompt,
    note: NoteToJudge,
    *,
    conn: psycopg.Connection[Any] | None = None,
) -> JudgeOutcome:
    """Judge one note. With `conn`, the call is recorded in llm_runs (purpose `judge`)
    right after it returns, before validation, and our verdict is annotated onto the row
    if validation rejects it (same order as extraction, D-009)."""
    call = build_call(prompt, note)
    with llm_span(call) as span:
        result = provider.complete(call, JudgeOutput)
        span.set_result(result)
    run_id: int | None = None
    if conn is not None:
        run_id = record_run(
            conn,
            call,
            result,
            posting_id=note.posting_id,
            match_run_id=note.match_run_id,
            trace_id=span.trace_id,
        )
    if result.outcome != "ok" or result.parsed is None:
        return JudgeOutcome(None, result.outcome, result.cost_usd, result.error)

    cleaned, problem = validate_judge_output(result.parsed)
    if cleaned is None:
        if conn is not None and run_id is not None:
            annotate_run(conn, run_id, outcome="invalid", error=problem or "invalid")
        return JudgeOutcome(None, "invalid", result.cost_usd, problem)
    verdict = JudgeVerdict(
        key=verdict_key(
            prompt.name, prompt.version, note.match_run_id, note.posting_id, note.plant
        ),
        match_run_id=note.match_run_id,
        posting_id=note.posting_id,
        plant=note.plant,
        prompt_name=prompt.name,
        prompt_version=prompt.version,
        model=result.model,
        content_hash=note.content_hash,
        faithful=cleaned.faithful,
        unsupported_claims=cleaned.unsupported_claims,
        reason=cleaned.reason,
        llm_run_id=run_id,
        judged_at=datetime.now(UTC),
    )
    return JudgeOutcome(verdict, "ok", result.cost_usd)


@dataclass
class RunSummary:
    judged: int = 0
    already: int = 0
    failed: dict[str, int] = field(default_factory=dict)  # outcome -> count
    cost_usd: float = 0.0
    unpriced: int = 0


def run_judge(
    provider: Provider,
    prompt: Prompt,
    notes: Sequence[NoteToJudge],
    *,
    conn: psycopg.Connection[Any] | None = None,
    verdicts_path: Path = VERDICTS_PATH,
    force: bool = False,
    limit: int | None = None,
) -> RunSummary:
    """Judge every note that has no verdict for this prompt version yet (all of them with
    `force`), at most `limit` calls. Each verdict is written as soon as it exists, so an
    interrupted run keeps what it paid for."""
    existing = read_verdicts(verdicts_path)
    summary = RunSummary()
    for note in notes:
        key = verdict_key(
            prompt.name, prompt.version, note.match_run_id, note.posting_id, note.plant
        )
        if key in existing and not force:
            summary.already += 1
            continue
        if limit is not None and summary.judged + sum(summary.failed.values()) >= limit:
            break
        out = judge_note(provider, prompt, note, conn=conn)
        if out.cost_usd is None:
            summary.unpriced += 1
        else:
            summary.cost_usd += out.cost_usd
        if out.verdict is None:
            summary.failed[out.outcome] = summary.failed.get(out.outcome, 0) + 1
            log.warning("note %s: no verdict (%s)", note.key, out.outcome)
            continue
        upsert_jsonl(verdicts_path, JudgeVerdict, out.verdict)
        summary.judged += 1
    return summary


# --- loading notes from the database ---------------------------------------------------

_LATEST_OK_RUNS = """
    SELECT DISTINCT ON (profile_id) id FROM match_runs
    WHERE status = 'ok'
    ORDER BY profile_id, created_at DESC, id DESC
"""

_NOTES = """
    SELECT m.match_run_id, m.posting_id, m.why, m.why_evidence,
           p.content_hash, p.title, p.locations_raw, p.departments, p.paragraphs,
           p.ats_raw, b.ats, b.company,
           coalesce(f.display_salary, '[]'::jsonb) AS display_salary,
           p.content_changed_at > mr.created_at  AS changed_since_run
    FROM matches m
    JOIN match_runs mr        ON mr.id = m.match_run_id
    JOIN postings p           ON p.id = m.posting_id
    JOIN boards b             ON b.id = p.board_id
    LEFT JOIN posting_facts f ON f.posting_id = p.id
    WHERE m.match_run_id = ANY(%s) AND m.why IS NOT NULL
    ORDER BY m.match_run_id, m.final_rank NULLS LAST, m.stage1_rank
"""


def latest_ok_runs(conn: psycopg.Connection[Any]) -> list[int]:
    return sorted(int(r[0]) for r in conn.execute(_LATEST_OK_RUNS))


def load_notes(
    conn: psycopg.Connection[Any], run_ids: Sequence[int]
) -> tuple[list[NoteToJudge], list[str]]:
    """The notes of these runs, and the keys skipped because the posting changed."""
    notes: list[NoteToJudge] = []
    skipped: list[str] = []
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(_NOTES, (list(run_ids),)).fetchall()
    for r in rows:
        if r["changed_since_run"]:
            skipped.append(judge_key(r["match_run_id"], r["posting_id"]))
            continue
        notes.append(
            NoteToJudge(
                match_run_id=r["match_run_id"],
                posting_id=r["posting_id"],
                content_hash=r["content_hash"],
                company=r["company"],
                title=r["title"],
                ats=r["ats"],
                locations=list(r["locations_raw"]),
                departments=list(r["departments"]),
                ats_raw=r["ats_raw"],
                display_salary=list(r["display_salary"]),
                paragraphs=list(r["paragraphs"]),
                why=r["why"],
                why_evidence=list(r["why_evidence"]),
            )
        )
    return notes, skipped


# --- calibration -----------------------------------------------------------------------

# A pair is (human says faithful, judge says faithful).
Pair = tuple[bool, bool]


def agreement(pairs: Sequence[Pair]) -> float | None:
    return statistics.fmean(h == j for h, j in pairs) if pairs else None


def cohens_kappa(pairs: Sequence[Pair]) -> float | None:
    """(p_o - p_e) / (1 - p_e) for two raters and two classes.

    p_o is raw agreement; p_e is the agreement two raters with these same yes-rates
    would reach by chance. Kappa matters here because most notes are probably faithful:
    a judge that always says "faithful" would agree 90% of the time and have kappa 0.
    None when p_e == 1 (both raters gave one and the same class to every note), where
    kappa is 0/0: there is no disagreement to measure, and no evidence either way.
    """
    if not pairs:
        return None
    n = len(pairs)
    p_o = sum(h == j for h, j in pairs) / n
    human_yes = sum(h for h, _ in pairs) / n
    judge_yes = sum(j for _, j in pairs) / n
    p_e = human_yes * judge_yes + (1 - human_yes) * (1 - judge_yes)
    if p_e == 1:
        return None
    return (p_o - p_e) / (1 - p_e)


def confusion(pairs: Sequence[Pair]) -> dict[str, int]:
    """Counts keyed "human_<label>/judge_<label>"."""

    def name(v: bool) -> str:
        return "faithful" if v else "unfaithful"

    counts = {f"human_{name(h)}/judge_{name(j)}": 0 for h in (True, False) for j in (True, False)}
    for h, j in pairs:
        counts[f"human_{name(h)}/judge_{name(j)}"] += 1
    return counts


def unfaithful_recall(pairs: Sequence[Pair]) -> float | None:
    """Of the notes I marked unfaithful, the share the judge also caught: the judge's
    actual job. Reported because kappa alone hides which way the errors go."""
    caught = [not j for h, j in pairs if not h]
    return statistics.fmean(caught) if caught else None


def unfaithful_precision(pairs: Sequence[Pair]) -> float | None:
    """Of the notes the judge flagged, the share I also marked unfaithful."""
    right = [not h for h, j in pairs if not j]
    return statistics.fmean(right) if right else None


class PlantCheck(BaseModel):
    """Planted notes (evals/plant.py) among the labeled pairs. Each plant was meant to be
    unfaithful; these counts show whether the edits landed (you flagged them) and
    whether the judge caught them."""

    model_config = ConfigDict(extra="forbid")

    labeled: int
    human_unfaithful: int
    judge_unfaithful: int


class Calibration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt_name: str
    prompt_version: int
    n_labels: int
    n_pairs: int  # labels that have a verdict from this prompt version
    missing_verdicts: list[str]  # labeled note keys with no verdict yet
    kappa: MetricValue
    agreement: MetricValue
    unfaithful_recall: float | None
    unfaithful_precision: float | None
    confusion: dict[str, int]
    meets_target: bool | None  # kappa point estimate >= KAPPA_TARGET; None if undefined
    # Plants are one clean edit each, an easier case than real mistakes (D-052), so
    # kappa on the real notes alone is reported too.
    real_kappa: MetricValue
    plants: PlantCheck


def calibrate(
    labels: Mapping[str, JudgeLabel],
    verdicts: Mapping[str, JudgeVerdict],
    *,
    prompt_name: str,
    prompt_version: int,
    n_boot: int = 2000,
    seed: int = 0,
) -> Calibration:
    """Pair each hand label with this prompt version's verdict for the same note."""
    by_note = {
        v.note_key: v
        for v in verdicts.values()
        if v.prompt_name == prompt_name and v.prompt_version == prompt_version
    }
    pairs: list[Pair] = []
    real: list[Pair] = []
    planted: list[Pair] = []
    missing: list[str] = []
    for key in sorted(labels):
        verdict = by_note.get(key)
        if verdict is None:
            missing.append(key)
            continue
        pair = (labels[key].faithful, verdict.faithful)
        pairs.append(pair)
        (real if verdict.plant is None else planted).append(pair)
    kappa = bootstrap_ci(pairs, cohens_kappa, n_boot=n_boot, seed=seed)
    return Calibration(
        prompt_name=prompt_name,
        prompt_version=prompt_version,
        n_labels=len(labels),
        n_pairs=len(pairs),
        missing_verdicts=missing,
        kappa=kappa,
        agreement=bootstrap_ci(pairs, agreement, n_boot=n_boot, seed=seed),
        unfaithful_recall=unfaithful_recall(pairs),
        unfaithful_precision=unfaithful_precision(pairs),
        confusion=confusion(pairs),
        meets_target=None if kappa.value is None else kappa.value >= KAPPA_TARGET,
        real_kappa=bootstrap_ci(real, cohens_kappa, n_boot=n_boot, seed=seed),
        plants=PlantCheck(
            labeled=len(planted),
            human_unfaithful=sum(not h for h, _ in planted),
            judge_unfaithful=sum(not j for _, j in planted),
        ),
    )


def _fmt(v: float | None) -> str:
    return "-" if v is None else f"{v:.3f}"


def _fmt_metric(m: MetricValue) -> str:
    ci = "" if m.ci_low is None else f"  95% CI [{m.ci_low:.3f}, {m.ci_high:.3f}]"
    return f"{_fmt(m.value)}{ci}  (n={m.n})"


def format_calibration(c: Calibration) -> str:
    lines = [
        f"Judge {c.prompt_name} v{c.prompt_version}: {c.n_pairs} of {c.n_labels} hand labels "
        "have a verdict",
        f"Cohen's kappa   {_fmt_metric(c.kappa)}",
        f"Raw agreement   {_fmt_metric(c.agreement)}",
        f"Judge catches   {_fmt(c.unfaithful_recall)} of the notes I marked unfaithful",
        f"Judge flags     {_fmt(c.unfaithful_precision)} correct (of the notes it flagged)",
        "",
        f"{'':<22}{'judge faithful':>16}{'judge unfaithful':>18}",
    ]
    for human in ("faithful", "unfaithful"):
        row = [c.confusion[f"human_{human}/judge_{j}"] for j in ("faithful", "unfaithful")]
        lines.append(f"{'human ' + human:<22}{row[0]:>16}{row[1]:>18}")
    lines.append("")
    if c.plants.labeled:
        p = c.plants
        lines += [
            f"planted notes: {p.labeled} labeled; you marked {p.human_unfaithful} unfaithful, "
            f"the judge flagged {p.judge_unfaithful}",
            f"kappa on real notes only  {_fmt_metric(c.real_kappa)}",
            "",
        ]
    if c.missing_verdicts:
        lines.append(
            f"{len(c.missing_verdicts)} labeled note(s) have no verdict yet: "
            "run `make judge ARGS=--labeled`"
        )
    if c.meets_target is None:
        lines.append(
            "kappa is undefined (no labels, or every label and verdict is the same class): "
            "label some unfaithful notes before trusting or rejecting the judge."
        )
    else:
        verdict = "MEETS" if c.meets_target else "DOES NOT MEET"
        lines.append(
            f"kappa {c.kappa.value:.3f} {verdict} the DESIGN §6 bar ({KAPPA_TARGET}): the judge "
            + ("may" if c.meets_target else "may not")
            + " gate anything."
        )
        if c.meets_target and c.kappa.ci_low is not None and c.kappa.ci_low < KAPPA_TARGET:
            lines.append(
                f"Caution: the interval goes down to {c.kappa.ci_low:.3f}, below the bar. "
                "More labels (especially unfaithful ones) would narrow it."
            )
    return "\n".join(lines)


# --- CLI -------------------------------------------------------------------------------


def _cmd_run(args: argparse.Namespace) -> None:
    from jobradar.db import connect
    from jobradar.evals.plant import read_planted, with_plants
    from jobradar.llm.registry import get_provider
    from jobradar.tracing import init_tracing

    prompt = load_prompt(PROMPT_NAME, args.prompt_version)
    init_tracing()
    with connect(autocommit=True) as conn:
        if args.labeled:
            labels = read_judge_labels()
            wanted = set(labels)
            run_ids = sorted({parse_judge_key(k)[0] for k in wanted})
        else:
            wanted = None
            run_ids = args.run_id or latest_ok_runs(conn)
        notes, changed = load_notes(conn, run_ids)
        notes = with_plants(notes, read_planted())
        if wanted is not None:
            notes = [n for n in notes if n.key in wanted]
        for key in changed:
            log.warning("note %s skipped: posting text changed after the match run", key)
        print(
            f"judging up to {len(notes)} note(s) from run(s) {run_ids} with "
            f"{prompt.name} v{prompt.version} ({prompt.model})",
            file=sys.stderr,
        )
        summary = run_judge(
            get_provider(prompt.provider),
            prompt,
            notes,
            conn=conn,
            force=args.force,
            limit=args.limit,
        )
    unpriced = f" (+{summary.unpriced} unpriced)" if summary.unpriced else ""
    print(
        f"judged {summary.judged}, already had {summary.already}, "
        f"failed {summary.failed or 0}, cost ${summary.cost_usd:.4f}{unpriced}"
    )
    print(f"verdicts: {VERDICTS_PATH}")


def _cmd_calibrate(args: argparse.Namespace) -> None:
    prompt = load_prompt(PROMPT_NAME, args.prompt_version)
    labels = read_judge_labels()
    if not labels:
        sys.exit(f"no judge labels at {JUDGE_LABELS_PATH}; label notes with `make label`")
    result = calibrate(
        labels,
        read_verdicts(),
        prompt_name=prompt.name,
        prompt_version=prompt.version,
        seed=args.seed,
    )
    print(format_calibration(result))


def main(argv: Sequence[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="python -m jobradar.evals.judge")
    sub = p.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="judge re-rank notes (paid API calls)")
    run.add_argument(
        "--run-id",
        type=int,
        action="append",
        help="match run to judge (repeatable); default: each profile's latest ok run",
    )
    run.add_argument(
        "--labeled", action="store_true", help="judge exactly the notes that have hand labels"
    )
    run.add_argument("--limit", type=int, help="at most this many calls")
    run.add_argument("--force", action="store_true", help="re-judge notes that have a verdict")
    run.add_argument("--prompt-version", type=int, help="judge prompt version (default latest)")
    run.set_defaults(func=_cmd_run)

    cal = sub.add_parser("calibrate", help="Cohen's kappa of the judge vs my hand labels")
    cal.add_argument("--prompt-version", type=int, help="judge prompt version (default latest)")
    cal.add_argument("--seed", type=int, default=0)
    cal.set_defaults(func=_cmd_calibrate)

    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
