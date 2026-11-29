"""What an extraction eval report means: thresholds, regressions, and the Markdown summary.

The runner writes reports and the CI gate checks them; both read the rules from here, so
"does this report pass" has exactly one answer. Everything in this module is pure (no
network, no database, no model calls) apart from the small read/write helpers at the end.

Two kinds of rule, both from `evals/thresholds.toml`:

- **Absolute** (`[extraction.min]` / `[extraction.max]`): the targets in DESIGN.md §6. A
  metric passes when its *point value* meets the target. The 95% interval is shown next
  to it but does not decide: DESIGN states the targets as plain numbers, and judging on
  the interval's lower bound would be a stricter rule than the one the user set.
- **Regression** (`[regression]`): against the baseline prompt's report on the same
  split, using the *paired* bootstrap difference (candidate - baseline, over the
  postings both runs scored). A metric fails only on a *clear* drop: the whole interval
  is on the bad side of 0 AND the drop is at least the metric's minimum drop size. A
  drop whose interval overlaps 0 is reported as "no clear change", never as a failure,
  and (CLAUDE.md) a rise whose interval overlaps 0 is never called an improvement.
"""

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from jobradar.evals import paths
from jobradar.evals.io import atomic_write_text
from jobradar.evals.schema import EvalReport, MetricValue, Split

# Which way is good, per metric. Explicit on purpose: guessing from the name (say,
# "ends in _rate") would silently invert the regression check for a new metric. A
# metric in neither set is still reported, but never regression-checked, and the
# comparison says so.
HIGHER_IS_BETTER = frozenset(
    {
        "track_jaccard",
        "seniority_accuracy",
        "years_min_accuracy",
        "remote_accuracy",
        "visa_accuracy",
        "locations_f1",
        "salary_range_precision",
        "salary_range_recall",
        "required_skill_precision",
        "required_skill_recall",
        "preferred_skill_precision",
        "preferred_skill_recall",
        "ats_salary_range_recall",
        "ats_remote_accuracy",
    }
)
LOWER_IS_BETTER = frozenset(
    {
        "invented_salary_rate",
        "unknown_rate_seniority",
        "unknown_rate_remote",
        "unknown_rate_track",
        "extraction_failed_rate",
    }
)

Direction = Literal["higher", "lower"]


def direction(metric: str) -> Direction | None:
    if metric in HIGHER_IS_BETTER:
        return "higher"
    if metric in LOWER_IS_BETTER:
        return "lower"
    return None


# --- thresholds.toml -------------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExtractionThresholds(_Strict):
    baseline: str  # "<prompt name>.v<N>", e.g. "extract_posting.v1"
    min: dict[str, float] = Field(default_factory=dict)
    max: dict[str, float] = Field(default_factory=dict)


class RegressionRules(_Strict):
    default_min_drop: float
    min_drop: dict[str, float] = Field(default_factory=dict)

    def min_drop_for(self, metric: str) -> float:
        return self.min_drop.get(metric, self.default_min_drop)


class Thresholds(_Strict):
    """thresholds.toml, validated. extra="forbid" so a typo'd section or key fails
    loudly instead of silently disabling a check."""

    extraction: ExtractionThresholds
    regression: RegressionRules

    def baseline_ref(self) -> tuple[str, int]:
        """("extract_posting", 1) from "extract_posting.v1"."""
        name, sep, version = self.extraction.baseline.rpartition(".v")
        if not sep or not name or not version.isdigit():
            raise ValueError(
                f"thresholds baseline {self.extraction.baseline!r} must look like <name>.v<N>"
            )
        return name, int(version)


def parse_thresholds(text: str) -> Thresholds:
    return Thresholds.model_validate(tomllib.loads(text))


def load_thresholds(path: Path | None = None) -> Thresholds:
    path = path or paths.THRESHOLDS
    return parse_thresholds(path.read_text(encoding="utf-8"))


# --- absolute checks --------------------------------------------------------------------


@dataclass(frozen=True)
class ThresholdCheck:
    metric: str
    bound: Literal["min", "max"]
    threshold: float
    value: float | None
    passed: bool
    message: str


def check_thresholds(metrics: Mapping[str, MetricValue], th: Thresholds) -> list[ThresholdCheck]:
    """One check per configured threshold, in a stable order (min first, then max).

    A metric that is missing or has no value (n = 0) fails: a gate that passes because
    nothing was measured is worse than no gate.
    """
    checks: list[ThresholdCheck] = []
    bounds: list[tuple[Literal["min", "max"], dict[str, float]]] = [
        ("min", th.extraction.min),
        ("max", th.extraction.max),
    ]
    for bound, table in bounds:
        for metric in sorted(table):
            threshold = table[metric]
            mv = metrics.get(metric)
            value = mv.value if mv is not None else None
            if value is None:
                why = "missing from the report" if mv is None else "has no value (n = 0)"
                checks.append(
                    ThresholdCheck(metric, bound, threshold, None, False, f"{metric} {why}")
                )
                continue
            passed = value >= threshold if bound == "min" else value <= threshold
            sign = ">=" if bound == "min" else "<="
            verdict = "ok" if passed else "FAIL"
            message = f"{metric} = {value:.3f}, needs {sign} {threshold:g}: {verdict}"
            checks.append(ThresholdCheck(metric, bound, threshold, value, passed, message))
    return checks


def threshold_label(metric: str, th: Thresholds) -> str:
    if metric in th.extraction.min:
        return f">= {th.extraction.min[metric]:g}"
    if metric in th.extraction.max:
        return f"<= {th.extraction.max[metric]:g}"
    return "-"  # DESIGN marks it TBD: reported, not gated


# --- regressions ----------------------------------------------------------------------

Verdict = Literal["better", "worse", "no clear change", "not comparable", "no direction"]


def diff_verdict(metric: str, diff: MetricValue) -> Verdict:
    """How to describe candidate - baseline. "better"/"worse" only when the whole
    interval is on one side of 0; anything touching 0 is "no clear change"."""
    d = direction(metric)
    if d is None:
        return "no direction"
    if diff.value is None or diff.ci_low is None or diff.ci_high is None:
        return "not comparable"
    if diff.ci_low > 0:
        return "better" if d == "higher" else "worse"
    if diff.ci_high < 0:
        return "worse" if d == "higher" else "better"
    return "no clear change"


@dataclass(frozen=True)
class RegressionCheck:
    metric: str
    diff: MetricValue  # candidate - baseline, paired
    verdict: Verdict
    min_drop: float
    failed: bool
    message: str


def check_regressions(diffs: Mapping[str, MetricValue], th: Thresholds) -> list[RegressionCheck]:
    """A metric fails when it is clearly worse AND by at least its minimum drop.

    The minimum drop exists because a large golden set can make a trivially small drop
    "clear"; the interval rule alone would then block harmless changes.
    """
    checks: list[RegressionCheck] = []
    for metric in sorted(diffs):
        diff = diffs[metric]
        verdict = diff_verdict(metric, diff)
        min_drop = th.regression.min_drop_for(metric)
        size = abs(diff.value) if diff.value is not None else 0.0
        failed = verdict == "worse" and size >= min_drop
        message = f"{metric}: {_signed(diff.value)} {_ci(diff)} (n={diff.n}): {verdict}"
        if verdict == "worse" and not failed:
            message += f", but smaller than the minimum drop {min_drop:g}"
        elif failed:
            message += f" by >= {min_drop:g}: FAIL"
        checks.append(RegressionCheck(metric, diff, verdict, min_drop, failed, message))
    return checks


# --- formatting -------------------------------------------------------------------------


def _num(v: float | None) -> str:
    return "-" if v is None else f"{v:.3f}"


def _signed(v: float | None) -> str:
    return "-" if v is None else f"{v:+.3f}"


def _ci(mv: MetricValue) -> str:
    if mv.ci_low is None or mv.ci_high is None:
        return "[-]"
    return f"[{mv.ci_low:.3f}, {mv.ci_high:.3f}]"


def render_markdown(report: EvalReport, th: Thresholds) -> str:
    """The human-readable summary committed next to the report JSON. Numbers only."""
    passed = {c.metric: c.passed for c in check_thresholds(report.metrics, th)}
    lines = [
        f"# Extraction eval: {report.prompt_name} v{report.prompt_version} ({report.split})",
        "",
        f"- model: `{report.model}`",
        f"- items: {report.n_items}",
        f"- cost of the outputs scored: ${report.cost_usd:.4f}",
        f"- created: {report.created_at:%Y-%m-%d %H:%M} UTC",
        f"- prompt sha256: `{report.prompt_sha256[:12]}`, manifest sha256: "
        f"`{report.manifest_sha256[:12]}`, labels sha256: `{report.labels_sha256[:12]}`",
        "",
        "Thresholds are DESIGN.md §6 targets on the point value; `-` means the target is",
        "TBD and the metric is reported only. CIs are 95% bootstrap intervals over postings.",
        "",
        "| metric | value | 95% CI | n | threshold | pass/fail |",
        "|---|---|---|---|---|---|",
    ]
    for metric in sorted(report.metrics):
        mv = report.metrics[metric]
        status = "-" if metric not in passed else ("pass" if passed[metric] else "**FAIL**")
        lines.append(
            f"| {metric} | {_num(mv.value)} | {_ci(mv)} | {mv.n} | "
            f"{threshold_label(metric, th)} | {status} |"
        )
    missing = sorted(set(passed) - set(report.metrics))
    for metric in missing:
        lines.append(f"| {metric} | - | [-] | 0 | {threshold_label(metric, th)} | **FAIL** |")
    return "\n".join(lines) + "\n"


def format_comparison(base: EvalReport, cand: EvalReport, checks: list[RegressionCheck]) -> str:
    """The paired comparison as a plain-text table, for the terminal."""
    header = (
        f"{cand.prompt_name} v{cand.prompt_version} vs baseline "
        f"{base.prompt_name} v{base.prompt_version} ({cand.split}, paired over shared postings)"
    )
    rows = [("metric", "base", "cand", "diff", "95% CI", "n", "verdict")]
    for c in checks:
        b = base.metrics.get(c.metric)
        k = cand.metrics.get(c.metric)
        verdict = "REGRESSION" if c.failed else c.verdict
        rows.append(
            (
                c.metric,
                _num(b.value if b else None),
                _num(k.value if k else None),
                _signed(c.diff.value),
                _ci(c.diff),
                str(c.diff.n),
                verdict,
            )
        )
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    table = ["  ".join(cell.ljust(w) for cell, w in zip(r, widths, strict=True)) for r in rows]
    rule = (
        "A change counts as better or worse only when its whole interval is on one "
        "side of 0; otherwise it is 'no clear change', whatever the point value says."
    )
    return "\n".join([header, *table, rule])


# --- files ----------------------------------------------------------------------------


def report_path(split: Split, prompt_name: str, prompt_version: int) -> Path:
    return paths.REPORTS / f"extraction.{split}.{prompt_name}.v{prompt_version}.json"


def read_report(path: Path) -> EvalReport | None:
    if not path.exists():
        return None
    return EvalReport.model_validate_json(path.read_text(encoding="utf-8"))


def write_report(report: EvalReport, th: Thresholds) -> tuple[Path, Path]:
    """Write the JSON report and its Markdown summary next to it. Returns both paths."""
    json_path = report_path(report.split, report.prompt_name, report.prompt_version)
    md_path = json_path.with_suffix(".md")
    atomic_write_text(json_path, report.model_dump_json(indent=2) + "\n")
    atomic_write_text(md_path, render_markdown(report, th))
    return json_path, md_path
