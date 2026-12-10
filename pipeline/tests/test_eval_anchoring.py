"""Anchoring check: blind vs prefilled labels, scored against one eval report."""

import pytest

from jobradar.evals.anchoring import COMPARED_METRICS, compare_groups, render, split_by_prefill

SOURCE = "claude-code-agents/prelabel.v1"


def row(seniority: float, req_tp: float = 1, req_fp: float = 0) -> dict[str, float | None]:
    return {"seniority_correct": seniority, "req_tp": req_tp, "req_fp": req_fp, "req_fn": 0}


def test_split_uses_prefill_and_skips_unlabeled_keys() -> None:
    per_item = {"a": row(1), "b": row(0), "c": row(1)}
    prefill = {"a": None, "b": SOURCE, "only_label": None}  # "c" has no label
    split = split_by_prefill(per_item, prefill)
    assert set(split.blind) == {"a"}
    assert set(split.prefilled) == {"b"}
    assert split.unlabeled == ["c"]


def test_compare_reports_prefilled_minus_blind() -> None:
    per_item = {f"b{i}": row(1) for i in range(4)} | {f"p{i}": row(0) for i in range(6)}
    prefill = {k: (None if k.startswith("b") else SOURCE) for k in per_item}
    by_metric = {c.metric: c for c in compare_groups(split_by_prefill(per_item, prefill))}
    sen = by_metric["seniority_accuracy"]
    assert (sen.blind.value, sen.blind.n) == (1.0, 4)
    assert (sen.prefilled.value, sen.prefilled.n) == (0.0, 6)
    assert sen.diff.value == pytest.approx(-1.0)


def test_skill_precision_pools_counts_within_each_group() -> None:
    # Prefilled: 1 tp/0 fp and 1 tp/3 fp -> pooled 2/5 = 0.4, not the mean of ratios (0.625).
    per_item = {"b": row(1, req_tp=1), "p1": row(1, req_tp=1), "p2": row(1, req_tp=1, req_fp=3)}
    prefill = {"b": None, "p1": SOURCE, "p2": SOURCE}
    by_metric = {c.metric: c for c in compare_groups(split_by_prefill(per_item, prefill))}
    assert by_metric["required_skill_precision"].prefilled.value == pytest.approx(0.4)


def test_ats_and_failure_metrics_are_not_compared() -> None:
    # They score the model against ATS fields or its own failures, not against a human label.
    assert not any(m.startswith("ats_") for m in COMPARED_METRICS)
    assert "extraction_failed_rate" not in COMPARED_METRICS


def test_render_shows_both_groups_and_the_difference() -> None:
    per_item = {"b": row(1), "p": row(0)}
    split = split_by_prefill(per_item, {"b": None, "p": SOURCE})
    text = render(split, compare_groups(split), report_name="r.json")
    assert "seniority_accuracy" in text
    assert "blind n=1" in text and "prefilled n=1" in text


def test_all_correct_group_does_not_produce_a_false_difference() -> None:
    per_item = {f"b{i}": row(1) for i in range(18)}
    per_item |= {f"p{i}": row(1 if i < 134 else 0) for i in range(140)}
    prefill = {k: (None if k.startswith("b") else SOURCE) for k in per_item}
    by_metric = {c.metric: c for c in compare_groups(split_by_prefill(per_item, prefill))}
    diff = by_metric["seniority_accuracy"].diff
    assert diff.ci_low is not None and diff.ci_high is not None
    assert diff.ci_low < 0 < diff.ci_high
