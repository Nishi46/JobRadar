"""Ranking eval for matching: NDCG@10 and precision@5 from hand relevance labels.

`python -m jobradar.evals.matching [--profile NAME] [--run-id N]` (`make eval-match`).

What is measured. For each labeled profile we take its latest `ok` match run (or the
run given by `--run-id`) and score two orderings of the *same* candidates:

- `final`: `matches.final_rank`, the order the feed shows (after the re-rank).
- `stage1`: `matches.stage1_rank`, the code-only order (D-022) the re-ranker received.

Both orderings rank the same 20 postings, so the paired difference final - stage1 is the
re-ranker's contribution, with candidate generation held fixed. That is the number that
says whether the (paid) re-rank call is worth it.

Labels (`RelevanceLabel`, in evals/private/relevance.jsonl: derived from a real
profile, so personal data, never committed) grade a posting for a profile 0-3:
0 not relevant, 1 maybe, 2 would open, 3 would apply. A label is keyed by profile and
the posting's *stable* key (ats:board_token:external_id), not by match run, so a grade
carries over to later runs: re-running matching with a new re-rank prompt can be scored
against the labels you already have, and only newly surfaced postings need labeling.

Metric definitions (per profile, then averaged over profiles):

- `ndcg@10`: DCG of the top 10 / DCG of the ideal order. Gain = grade (linear),
  discount = 1/log2(rank + 1), ideal = the run's labeled postings sorted by grade,
  unlabeled = grade 0. Rewards putting the best postings first, with partial credit
  for "maybe".
- `ndcg@10_condensed`: the same after removing unlabeled postings from the list
  (Sakai's condensed list). Brackets the effect of missing labels: when coverage < 1
  the truth lies between this and `ndcg@10`.
- `precision@5`: share of the top 5 with grade >= 2 (would open), unlabeled = not
  relevant. DESIGN §6 target >= 0.6: at least 3 of the top 5 are worth opening.
- `coverage@10`: share of the top 10 that has a label. If this is low, the metrics
  above are guesses; read it first.

Choices worth knowing:

- Linear gain (grade), not exponential (2^grade - 1): with only four grades the
  exponential form makes one "would apply" worth seven "maybe"s, which overweights my
  noisiest distinction. Linear is also what sklearn's ndcg_score uses.
- The ideal ranking is built from the labeled postings *of this run* (its up-to-20
  matches), so NDCG measures ordering within the candidate set, not recall of postings
  the run never surfaced. A run whose labeled postings are all grade 0 has no ideal
  DCG: its NDCG is undefined (None) and the profile is left out of that average.
- precision@5 divides by min(5, number of matches): a feed with 3 matches is not
  penalized for two postings that don't exist.
- Profiles are the unit of n. With 1-10 labeled profiles the bootstrap intervals are
  very wide (and with 1 profile there is no interval at all); treat the numbers as a
  baseline to beat, not as a measured rate.

Holdout: this eval reads no golden-set data, so the holdout rule does not apply here.
"""

import argparse
import math
import statistics
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import psycopg
from pydantic import BaseModel, ConfigDict, Field, model_validator

from jobradar.evals import paths
from jobradar.evals.bootstrap import bootstrap_ci, paired_diff_ci
from jobradar.evals.io import atomic_write_text, read_jsonl
from jobradar.evals.schema import MetricValue

RELEVANCE_PATH = paths.PRIVATE / "relevance.jsonl"
REPORT_PATH = paths.PRIVATE / "matching_report.json"

NDCG_K = 10
PRECISION_K = 5
# DESIGN §6: precision@5 counts a posting as relevant when I would at least open it.
RELEVANT_MIN_GRADE = 2
# Matching keeps the top 20 (match.run_match top_k); labels cover that many per run.
LABEL_DEPTH = 20

Grade = Literal[0, 1, 2, 3]
Ordering = Literal["final", "stage1"]
ORDERINGS: tuple[Ordering, ...] = ("final", "stage1")
METRICS = ("ndcg@10", "ndcg@10_condensed", "precision@5")


# --- labels ----------------------------------------------------------------------------


def relevance_key(profile: str, posting_key: str) -> str:
    return f"{profile}:{posting_key}"


def posting_key(ats: str, board_token: str, external_id: str) -> str:
    """Same shape as GoldenItem.key: stable across a fresh database + re-ingest."""
    return f"{ats}:{board_token}:{external_id}"


class RelevanceLabel(BaseModel):
    """One graded (profile, posting) pair. `match_run_id` is the run it was labeled
    from (for traceability); the grade itself applies to any run of that profile."""

    model_config = ConfigDict(extra="forbid")

    key: str  # relevance_key(profile, posting_key)
    profile: str
    posting_key: str  # posting_key(ats, board_token, external_id)
    match_run_id: int
    grade: Grade = Field(description="0 not relevant, 1 maybe, 2 would open, 3 would apply")
    labeled_at: datetime

    @model_validator(mode="after")
    def _key_matches_parts(self) -> "RelevanceLabel":
        # The key is derived; a mismatch means two writers disagree on identity, and
        # upserts would then silently keep both answers for one pair.
        expected = relevance_key(self.profile, self.posting_key)
        if self.key != expected:
            raise ValueError(f"key {self.key!r} != {expected!r}")
        return self


def read_relevance(path: Path = RELEVANCE_PATH) -> dict[str, RelevanceLabel]:
    return read_jsonl(path, RelevanceLabel)


# --- pure metrics ----------------------------------------------------------------------


def dcg(gains: Sequence[float]) -> float:
    """Sum of gain / log2(rank + 1), rank 1-based (rank 1 is undiscounted)."""
    return sum(g / math.log2(rank + 1) for rank, g in enumerate(gains, start=1))


def ndcg_at_k(ranked: Sequence[int | None], k: int = NDCG_K) -> float | None:
    """NDCG@k of one ranked list of grades (None = unlabeled, counted as 0).

    The ideal is the labeled grades of the *whole* list sorted descending, cut at k: a
    relevant posting ranked 15th still belongs in the ideal top 10. None when the list
    has no positive grade (the ideal DCG is 0, so the ratio is undefined).
    """
    gains = [g or 0 for g in ranked]
    ideal = dcg(sorted(gains, reverse=True)[:k])
    if ideal == 0:
        return None
    return dcg(gains[:k]) / ideal


def ndcg_condensed_at_k(ranked: Sequence[int | None], k: int = NDCG_K) -> float | None:
    """NDCG@k after dropping unlabeled postings: the optimistic bracket."""
    return ndcg_at_k([g for g in ranked if g is not None], k)


def precision_at_k(
    ranked: Sequence[int | None], k: int = PRECISION_K, relevant_min: int = RELEVANT_MIN_GRADE
) -> float | None:
    """Share of the top min(k, len) with grade >= relevant_min; unlabeled = not relevant.
    None for an empty list."""
    top = ranked[:k]
    if not top:
        return None
    return sum(1 for g in top if g is not None and g >= relevant_min) / len(top)


def coverage_at_k(ranked: Sequence[int | None], k: int = NDCG_K) -> float | None:
    top = ranked[:k]
    if not top:
        return None
    return sum(1 for g in top if g is not None) / len(top)


def ranking_metrics(ranked: Sequence[int | None]) -> dict[str, float | None]:
    return {
        "ndcg@10": ndcg_at_k(ranked),
        "ndcg@10_condensed": ndcg_condensed_at_k(ranked),
        "precision@5": precision_at_k(ranked),
        "coverage@10": coverage_at_k(ranked),
    }


def mean_or_none(values: Sequence[float | None]) -> float | None:
    """Mean over the defined values; the bootstrap statistic for every metric here."""
    present = [v for v in values if v is not None]
    return statistics.fmean(present) if present else None


# --- one profile's run -----------------------------------------------------------------


@dataclass(frozen=True)
class RankedMatch:
    posting_key: str
    stage1_rank: int
    final_rank: int | None  # NULL only for runs written before final ranks existed


def ordered_grades(
    matches: Sequence[RankedMatch],
    labels: Mapping[str, RelevanceLabel],
    profile: str,
    ordering: Ordering,
) -> list[int | None]:
    """The run's grades in the given order, None where the pair is unlabeled."""
    if ordering == "final":
        # Same tie-break as match.feed: final rank, NULLs last, then stage-1 rank.
        ordered = sorted(
            matches, key=lambda m: (m.final_rank is None, m.final_rank or 0, m.stage1_rank)
        )
    else:
        ordered = sorted(matches, key=lambda m: m.stage1_rank)
    grades: list[int | None] = []
    for m in ordered:
        label = labels.get(relevance_key(profile, m.posting_key))
        grades.append(None if label is None else label.grade)
    return grades


class ProfileResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: str
    match_run_id: int
    n_matches: int
    n_labeled: int  # of this run's matches
    coverage_at_10: float | None  # same for both orderings: the same postings
    final: dict[str, float | None]
    stage1: dict[str, float | None]


def score_run(
    profile: str,
    match_run_id: int,
    matches: Sequence[RankedMatch],
    labels: Mapping[str, RelevanceLabel],
) -> ProfileResult:
    final = ranking_metrics(ordered_grades(matches, labels, profile, "final"))
    stage1 = ranking_metrics(ordered_grades(matches, labels, profile, "stage1"))
    coverage = final.pop("coverage@10")
    stage1.pop("coverage@10")
    n_labeled = sum(1 for m in matches if relevance_key(profile, m.posting_key) in labels)
    return ProfileResult(
        profile=profile,
        match_run_id=match_run_id,
        n_matches=len(matches),
        n_labeled=n_labeled,
        coverage_at_10=coverage,
        final=final,
        stage1=stage1,
    )


# --- aggregate over profiles -----------------------------------------------------------


def aggregate(
    results: Sequence[ProfileResult], *, n_boot: int = 2000, seed: int = 0
) -> dict[str, MetricValue]:
    """Mean over profiles with a percentile-bootstrap CI (profiles resampled), for each
    metric and ordering, plus the paired difference final - stage1 per metric.

    A profile whose metric is undefined (None) is left out of that metric, so `n` can
    differ between metrics; it is reported per metric for that reason.
    """
    out: dict[str, MetricValue] = {}
    for metric in METRICS:
        for ordering in ORDERINGS:
            values = [getattr(r, ordering)[metric] for r in results]
            out[f"{ordering}.{metric}"] = _no_ci_below_two(
                bootstrap_ci(
                    [v for v in values if v is not None], mean_or_none, n_boot=n_boot, seed=seed
                )
            )
        # Paired over profiles where both orderings are defined; a profile with no
        # relevant labels has neither, so the pairing loses nothing real.
        base = {r.profile: r.stage1[metric] for r in results if r.stage1[metric] is not None}
        cand = {r.profile: r.final[metric] for r in results if r.final[metric] is not None}
        out[f"diff.{metric}"] = _no_ci_below_two(
            paired_diff_ci(base, cand, mean_or_none, n_boot=n_boot, seed=seed)
        )
    out["coverage@10"] = _no_ci_below_two(
        bootstrap_ci(
            [r.coverage_at_10 for r in results if r.coverage_at_10 is not None],
            mean_or_none,
            n_boot=n_boot,
            seed=seed,
        )
    )
    return out


def _no_ci_below_two(m: MetricValue) -> MetricValue:
    """Drop the interval when it rests on one profile: every resample of a single item
    is that item, so the bootstrap returns [v, v], which reads as perfect certainty."""
    if m.n >= 2:
        return m
    return m.model_copy(update={"ci_low": None, "ci_high": None})


class MatchingReport(BaseModel):
    """What `make eval-match` writes. Private: profile names and per-profile numbers
    come from real people's labels."""

    model_config = ConfigDict(extra="forbid")

    suite: Literal["matching"] = "matching"
    created_at: datetime
    ndcg_k: int = NDCG_K
    precision_k: int = PRECISION_K
    relevant_min_grade: int = RELEVANT_MIN_GRADE
    profiles: list[ProfileResult]
    metrics: dict[str, MetricValue]
    skipped: dict[str, str] = Field(default_factory=dict)  # profile -> why


# --- database --------------------------------------------------------------------------

_LATEST_OK_RUN = """
    SELECT mr.id FROM match_runs mr JOIN profiles p ON p.id = mr.profile_id
    WHERE p.name = %s AND mr.status = 'ok'
    ORDER BY mr.created_at DESC, mr.id DESC
    LIMIT 1
"""

_RUN_PROFILE = """
    SELECT p.name, mr.status FROM match_runs mr JOIN profiles p ON p.id = mr.profile_id
    WHERE mr.id = %s
"""

_RUN_MATCHES = """
    SELECT b.ats, b.board_token, p.external_id, m.stage1_rank, m.final_rank
    FROM matches m
    JOIN postings p ON p.id = m.posting_id
    JOIN boards b   ON b.id = p.board_id
    WHERE m.match_run_id = %s
"""


def latest_ok_run(conn: psycopg.Connection[Any], profile: str) -> int | None:
    row = conn.execute(_LATEST_OK_RUN, (profile,)).fetchone()
    return None if row is None else int(row[0])


def run_profile(conn: psycopg.Connection[Any], run_id: int) -> tuple[str, str] | None:
    """(profile name, run status) of a match run, or None if it doesn't exist."""
    row = conn.execute(_RUN_PROFILE, (run_id,)).fetchone()
    return None if row is None else (str(row[0]), str(row[1]))


def load_run_matches(conn: psycopg.Connection[Any], run_id: int) -> list[RankedMatch]:
    return [
        RankedMatch(posting_key=posting_key(ats, token, ext), stage1_rank=s1, final_rank=final)
        for ats, token, ext, s1, final in conn.execute(_RUN_MATCHES, (run_id,))
    ]


def evaluate(
    conn: psycopg.Connection[Any],
    labels: Mapping[str, RelevanceLabel],
    *,
    profile: str | None = None,
    run_id: int | None = None,
    n_boot: int = 2000,
    seed: int = 0,
) -> MatchingReport:
    """Score each labeled profile's latest ok run (or just `run_id`, or just `profile`)."""
    skipped: dict[str, str] = {}
    targets: list[tuple[str, int]] = []
    if run_id is not None:
        found = run_profile(conn, run_id)
        if found is None:
            raise ValueError(f"match run {run_id} does not exist")
        targets.append((found[0], run_id))
    else:
        names = sorted({lab.profile for lab in labels.values()})
        if profile is not None:
            names = [profile] if profile in names else []
            if not names:
                skipped[profile] = "no relevance labels for this profile"
        for name in names:
            latest = latest_ok_run(conn, name)
            if latest is None:
                skipped[name] = "no ok match run (deleted profile, or only rerank_failed runs)"
            else:
                targets.append((name, latest))

    results: list[ProfileResult] = []
    for name, rid in targets:
        matches = load_run_matches(conn, rid)
        if not matches:
            skipped[name] = f"match run {rid} has no matches"
            continue
        results.append(score_run(name, rid, matches, labels))
    return MatchingReport(
        created_at=datetime.now(UTC),
        profiles=results,
        metrics=aggregate(results, n_boot=n_boot, seed=seed),
        skipped=skipped,
    )


# --- output ----------------------------------------------------------------------------


def _fmt(v: float | None) -> str:
    return "-" if v is None else f"{v:.3f}"


def _fmt_ci(m: MetricValue) -> str:
    if m.ci_low is None or m.ci_high is None:
        return "-"
    return f"[{m.ci_low:.3f}, {m.ci_high:.3f}]"


def format_report(report: MatchingReport) -> str:
    lines = ["Per profile (coverage first: low coverage means the metrics are guesses)"]
    lines.append(
        f"{'profile':<16} {'run':>5} {'labeled':>9} {'cov@10':>7}  "
        + "  ".join(f"{o}.{m}" for o in ORDERINGS for m in ("ndcg@10", "p@5"))
    )
    for r in report.profiles:
        cells = [_fmt(getattr(r, o)[m]) for o in ORDERINGS for m in ("ndcg@10", "precision@5")]
        lines.append(
            f"{r.profile:<16} {r.match_run_id:>5} {r.n_labeled:>4}/{r.n_matches:<4} "
            f"{_fmt(r.coverage_at_10):>7}  " + "  ".join(f"{c:>13}" for c in cells)
        )
    for name, why in report.skipped.items():
        lines.append(f"{name:<16} skipped: {why}")

    lines += ["", f"{'metric (mean over profiles)':<32} {'value':>7}  {'95% CI':<18} n"]
    for name, m in report.metrics.items():
        lines.append(f"{name:<32} {_fmt(m.value):>7}  {_fmt_ci(m):<18} {m.n}")
    n_profiles = len(report.profiles)
    lines += [
        "",
        f"Profiles are the unit of n ({n_profiles} here). With 1-10 profiles the intervals "
        "are very wide; a diff whose CI includes 0 is not evidence that the re-rank helps "
        "or hurts.",
        "Unlabeled postings count as grade 0 (pessimistic); ndcg@10_condensed drops them "
        "(optimistic). The truth is between the two when coverage@10 < 1.",
    ]
    p5 = report.metrics.get("final.precision@5")
    if p5 is not None and p5.value is not None:
        verdict = "meets" if p5.value >= 0.6 else "misses"
        lines.append(f"final precision@5 {p5.value:.3f} {verdict} the DESIGN §6 target (>= 0.6).")
    return "\n".join(lines)


def write_report(report: MatchingReport, path: Path = REPORT_PATH) -> None:
    atomic_write_text(path, report.model_dump_json(indent=2) + "\n")


def main(argv: Sequence[str] | None = None) -> None:
    from jobradar.db import connect

    p = argparse.ArgumentParser(prog="python -m jobradar.evals.matching")
    p.add_argument("--profile", help="only this profile")
    p.add_argument("--run-id", type=int, help="score this match run instead of the latest")
    p.add_argument("--seed", type=int, default=0)
    args = p.parse_args(argv)

    labels = read_relevance()
    if not labels:
        sys.exit(f"no relevance labels at {RELEVANCE_PATH}; label some with `make label`")
    with connect() as conn:
        try:
            report = evaluate(
                conn, labels, profile=args.profile, run_id=args.run_id, seed=args.seed
            )
        except ValueError as e:
            sys.exit(f"error: {e}")
    write_report(report)
    print(format_report(report))
    print(f"\nwrote {REPORT_PATH}", file=sys.stderr)


if __name__ == "__main__":
    main()
