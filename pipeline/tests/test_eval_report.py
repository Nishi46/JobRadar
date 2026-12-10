"""evals.report: thresholds.toml parsing, absolute checks, regression verdicts, Markdown.

All numbers here are made up; nothing reads the real golden set.
"""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from jobradar.evals import paths
from jobradar.evals.report import (
    HIGHER_IS_BETTER,
    LOWER_IS_BETTER,
    check_regressions,
    check_thresholds,
    diff_verdict,
    load_thresholds,
    parse_thresholds,
    render_markdown,
)
from jobradar.evals.schema import EvalReport, MetricValue

TOML = """
[extraction]
baseline = "extract_posting.v1"
[extraction.min]
seniority_accuracy = 0.85
[extraction.max]
invented_salary_rate = 0.0
[regression]
default_min_drop = 0.02
[regression.min_drop]
remote_accuracy = 0.05
"""

# The metric names C1's metrics.py promises (M3 spec); the gate depends on each having
# a known direction, or its regressions would go unchecked.
SPEC_METRICS = {
    "track_jaccard",
    "seniority_accuracy",
    "years_min_accuracy",
    "remote_accuracy",
    "visa_accuracy",
    "locations_f1",
    "salary_range_precision",
    "salary_range_recall",
    "invented_salary_rate",
    "required_skill_precision",
    "required_skill_recall",
    "preferred_skill_precision",
    "preferred_skill_recall",
    "unknown_rate_seniority",
    "unknown_rate_remote",
    "unknown_rate_track",
    "extraction_failed_rate",
    "ats_salary_range_recall",
    "ats_remote_accuracy",
}


def mv(value: float | None, low: float | None = None, high: float | None = None) -> MetricValue:
    if value is not None and low is None:
        low = high = value
    return MetricValue(value=value, ci_low=low, ci_high=high, n=10)


def report(metrics: dict[str, MetricValue]) -> EvalReport:
    return EvalReport(
        suite="extraction",
        split="dev",
        prompt_name="extract_posting",
        prompt_version=2,
        prompt_sha256="a" * 64,
        model="fake-model",
        manifest_sha256="b" * 64,
        labels_sha256="c" * 64,
        created_at=datetime(2026, 11, 29, tzinfo=UTC),
        n_items=10,
        cost_usd=0.0123,
        metrics=metrics,
    )


def test_every_spec_metric_has_exactly_one_direction() -> None:
    assert SPEC_METRICS <= HIGHER_IS_BETTER | LOWER_IS_BETTER
    assert not HIGHER_IS_BETTER & LOWER_IS_BETTER


def test_the_committed_thresholds_file_parses_and_names_known_metrics() -> None:
    th = load_thresholds(paths.THRESHOLDS)
    assert th.baseline_ref() == ("extract_posting", 4)  # D-046
    named = set(th.extraction.min) | set(th.extraction.max) | set(th.regression.min_drop)
    assert named <= SPEC_METRICS
    # The DESIGN §6 targets, so an accidental edit of the file shows up here too.
    assert th.extraction.min == {
        "seniority_accuracy": 0.85,
        "remote_accuracy": 0.95,
        "salary_range_precision": 0.95,
        "salary_range_recall": 0.95,
        "required_skill_precision": 0.85,
        "required_skill_recall": 0.75,
    }
    assert th.extraction.max == {"invented_salary_rate": 0.0}


def test_a_typo_in_thresholds_fails_instead_of_disabling_a_check() -> None:
    with pytest.raises(ValidationError):
        parse_thresholds(TOML.replace("[extraction.max]", "[extraction.maxx]"))


def test_baseline_must_name_a_version() -> None:
    th = parse_thresholds(TOML.replace('"extract_posting.v1"', '"extract_posting"'))
    with pytest.raises(ValueError, match=r"<name>\.v<N>"):
        th.baseline_ref()


def test_thresholds_judge_the_point_value_inclusively() -> None:
    th = parse_thresholds(TOML)
    checks = check_thresholds(
        {"seniority_accuracy": mv(0.85, 0.7, 0.95), "invented_salary_rate": mv(0.0, 0.0, 0.03)},
        th,
    )
    assert [(c.metric, c.passed) for c in checks] == [
        ("seniority_accuracy", True),  # exactly at the target passes; the CI doesn't decide
        ("invented_salary_rate", True),  # 0 observed passes even though ci_high > 0
    ]


def test_below_min_above_max_missing_and_empty_metrics_all_fail() -> None:
    th = parse_thresholds(TOML)
    low = check_thresholds({"seniority_accuracy": mv(0.849), "invented_salary_rate": mv(0.01)}, th)
    assert [c.passed for c in low] == [False, False]
    assert "needs >= 0.85" in low[0].message
    missing = check_thresholds({"invented_salary_rate": mv(None)}, th)
    assert [c.passed for c in missing] == [False, False]
    assert "missing from the report" in missing[0].message
    assert "n = 0" in missing[1].message


@pytest.mark.parametrize(
    ("metric", "diff", "verdict"),
    [
        ("seniority_accuracy", mv(0.05, 0.01, 0.09), "better"),
        ("seniority_accuracy", mv(-0.05, -0.09, -0.01), "worse"),
        ("seniority_accuracy", mv(0.05, -0.01, 0.09), "no clear change"),
        ("seniority_accuracy", mv(0.0, 0.0, 0.0), "no clear change"),
        # Lower is better: a clear rise in invented salaries is worse.
        ("invented_salary_rate", mv(0.02, 0.01, 0.04), "worse"),
        ("invented_salary_rate", mv(-0.02, -0.04, -0.01), "better"),
        ("seniority_accuracy", mv(None), "not comparable"),
        ("some_new_metric", mv(0.05, 0.01, 0.09), "no direction"),
    ],
)
def test_diff_verdict_needs_the_whole_interval_on_one_side(
    metric: str, diff: MetricValue, verdict: str
) -> None:
    assert diff_verdict(metric, diff) == verdict


def test_regression_fails_only_on_a_clear_drop_at_least_the_minimum_size() -> None:
    th = parse_thresholds(TOML)
    checks = check_regressions(
        {
            "seniority_accuracy": mv(-0.03, -0.05, -0.01),  # clear, >= 0.02: fail
            "required_skill_recall": mv(-0.01, -0.015, -0.005),  # clear but < 0.02: pass
            "remote_accuracy": mv(-0.04, -0.06, -0.02),  # clear but < its own 0.05: pass
            "visa_accuracy": mv(-0.10, -0.20, 0.01),  # big but overlaps 0: pass
            "extraction_failed_rate": mv(0.05, 0.02, 0.08),  # lower is better, clear rise: fail
        },
        th,
    )
    failed = {c.metric for c in checks if c.failed}
    assert failed == {"seniority_accuracy", "extraction_failed_rate"}
    by_metric = {c.metric: c for c in checks}
    assert "smaller than the minimum drop" in by_metric["required_skill_recall"].message
    assert by_metric["visa_accuracy"].verdict == "no clear change"


def test_markdown_has_one_row_per_metric_with_threshold_and_status() -> None:
    th = parse_thresholds(TOML)
    md = render_markdown(
        report({"seniority_accuracy": mv(0.8, 0.7, 0.9), "track_jaccard": mv(0.9, 0.85, 0.95)}),
        th,
    )
    assert "| metric | value | 95% CI | n | threshold | pass/fail |" in md
    assert "| seniority_accuracy | 0.800 | [0.700, 0.900] | 10 | >= 0.85 | **FAIL** |" in md
    # TBD in DESIGN: reported, no threshold, no verdict.
    assert "| track_jaccard | 0.900 | [0.850, 0.950] | 10 | - | - |" in md
    # A thresholded metric the report lacks is shown as a failure, not left out.
    assert "| invented_salary_rate | - | [-] | 0 | <= 0 | **FAIL** |" in md
    assert "$0.0123" in md
