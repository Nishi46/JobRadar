"""Anchoring check (D-042): is v1 more accurate on prefilled labels than on blind ones?

The worry: 140 dev labels started from a model's draft. If I accepted drafts without
really checking, those labels lean toward what a model would say, and *any* model
(including the extractor) agrees with them more. That shows up as a higher score on
prefilled postings than on the 20 blind ones.

How to read the output: each row is prefilled minus blind with a 95% interval.
- Interval clearly above 0 on several fields: anchoring is likely; re-check those
  fields on a sample of prefilled labels (D-042's revisit condition).
- Interval spans 0: no evidence either way. With only 20 blind postings this is the
  expected outcome unless the effect is large, so "spans 0" is *not* "no anchoring".
- Clearly below 0: prefilled postings are harder, or the blind 20 are unusual.

The groups hold different postings, so the difference is unpaired (bootstrap.py
explains why that is wider than the paired comparison `make eval` uses). 0/1 metrics
use Newcombe's score interval instead, which stays honest when a group is all correct.

    uv run python -m jobradar.evals.anchoring [--prompt-version N]
"""

import argparse
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from jobradar.evals.bootstrap import DEFAULT_N_BOOT, newcombe_diff_ci, unpaired_diff_ci
from jobradar.evals.io import read_labels
from jobradar.evals.metrics import METRICS, Metric, Row, aggregate
from jobradar.evals.report import read_report, report_path
from jobradar.evals.schema import MetricValue

PROMPT_NAME = "extract_posting"

# ATS metrics score against the job board's own fields, and extraction failures against
# nothing: neither depends on how a human label was made.
COMPARED_METRICS: tuple[str, ...] = tuple(
    m.name for m in METRICS if not m.name.startswith("ats_") and m.name != "extraction_failed_rate"
)


@dataclass(frozen=True)
class Split:
    blind: dict[str, Row]
    prefilled: dict[str, Row]
    unlabeled: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class GroupComparison:
    metric: str
    blind: MetricValue
    prefilled: MetricValue
    diff: MetricValue  # prefilled - blind


def split_by_prefill(per_item: Mapping[str, Row], prefill: Mapping[str, str | None]) -> Split:
    """Report rows grouped by how their label was made. Keys the report scored but
    that have no label (shouldn't happen for dev) are listed, not guessed."""
    blind: dict[str, Row] = {}
    prefilled: dict[str, Row] = {}
    unlabeled: list[str] = []
    for key in sorted(per_item):
        if key not in prefill:
            unlabeled.append(key)
        elif prefill[key] is None:
            blind[key] = per_item[key]
        else:
            prefilled[key] = per_item[key]
    return Split(blind=blind, prefilled=prefilled, unlabeled=unlabeled)


def _outcome(row: Row, name: str) -> float:
    value = row.get(name)
    if value is None:  # contributes() already dropped unscored rows
        raise KeyError(name)
    return value


def _diff(metric: Metric, split: Split, *, n_boot: int, seed: int) -> MetricValue:
    a = [r for r in split.blind.values() if metric.contributes(r)]
    b = [r for r in split.prefilled.values() if metric.contributes(r)]
    if metric.kind == "proportion":  # 0/1 per posting: the bootstrap collapses at 0/n, n/n
        name = metric.components[0]
        return newcombe_diff_ci([_outcome(r, name) for r in a], [_outcome(r, name) for r in b])
    return unpaired_diff_ci(a, b, metric.statistic, n_boot=n_boot, seed=seed)


def compare_groups(
    split: Split, *, n_boot: int = DEFAULT_N_BOOT, seed: int = 0
) -> list[GroupComparison]:
    blind = aggregate(split.blind, n_boot=n_boot, seed=seed)
    prefilled = aggregate(split.prefilled, n_boot=n_boot, seed=seed)
    by_name = {m.name: m for m in METRICS}
    return [
        GroupComparison(
            metric=name,
            blind=blind[name],
            prefilled=prefilled[name],
            diff=_diff(by_name[name], split, n_boot=n_boot, seed=seed),
        )
        for name in COMPARED_METRICS
    ]


def _fmt(mv: MetricValue, *, signed: bool = False) -> str:
    if mv.value is None:
        return "n/a"
    num = f"{mv.value:+.3f}" if signed else f"{mv.value:.3f}"
    if mv.ci_low is None or mv.ci_high is None:
        return num
    return (
        f"{num} [{mv.ci_low:+.3f}, {mv.ci_high:+.3f}]"
        if signed
        else f"{num} [{mv.ci_low:.3f}, {mv.ci_high:.3f}]"
    )


def _reading(diff: MetricValue) -> str:
    if diff.ci_low is None or diff.ci_high is None:
        return ""
    if diff.ci_low > 0:
        return "prefilled higher"
    if diff.ci_high < 0:
        return "prefilled lower"
    return "spans 0"


def render(split: Split, rows: Sequence[GroupComparison], *, report_name: str) -> str:
    lines = [
        f"Anchoring check on {report_name}: "
        f"blind n={len(split.blind)}, prefilled n={len(split.prefilled)}",
        "Per metric, n = postings that metric scores in each group.",
        "diff = prefilled - blind, with a 95% CI.",
        "",
        f"{'metric':<28} {'blind':<24} {'n':>3}  {'prefilled':<24} {'n':>3}  {'diff':<27} reading",
    ]
    for r in rows:
        lines.append(
            f"{r.metric:<28} {_fmt(r.blind):<24} {r.blind.n:>3}  "
            f"{_fmt(r.prefilled):<24} {r.prefilled.n:>3}  "
            f"{_fmt(r.diff, signed=True):<27} {_reading(r.diff)}"
        )
    if split.unlabeled:
        lines += ["", f"Scored but unlabeled (left out): {', '.join(split.unlabeled)}"]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--prompt-version", type=int, default=1)
    args = parser.parse_args(argv)
    path = report_path("dev", PROMPT_NAME, args.prompt_version)
    report = read_report(path)
    if report is None:
        print(f"No report at {path}; run `make eval` first.", file=sys.stderr)
        return 1
    labels = read_labels("dev")
    split = split_by_prefill(report.per_item, {k: lab.prefill for k, lab in labels.items()})
    print(render(split, compare_groups(split), report_name=path.name))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
