"""Ranking metrics for matching, checked against hand-computed values.

Profiles and postings are synthetic (CLAUDE.md: no real profiles in tests).
log2(3) = 1.5849625, so a grade at rank 2 contributes grade / 1.5849625.
"""

import math
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from pydantic import ValidationError

from extract_fakes import make_board, make_posting
from jobradar.evals.matching import (
    RankedMatch,
    RelevanceLabel,
    aggregate,
    coverage_at_k,
    dcg,
    evaluate,
    format_report,
    ndcg_at_k,
    ndcg_condensed_at_k,
    ordered_grades,
    posting_key,
    precision_at_k,
    relevance_key,
    score_run,
)

LOG2_3 = math.log2(3)
NOW = datetime(2026, 11, 29, tzinfo=UTC)


def label(profile: str, pkey: str, grade: int, run_id: int = 1) -> RelevanceLabel:
    return RelevanceLabel(
        key=relevance_key(profile, pkey),
        profile=profile,
        posting_key=pkey,
        match_run_id=run_id,
        grade=grade,  # type: ignore[arg-type]
        labeled_at=NOW,
    )


def labels_of(*items: RelevanceLabel) -> dict[str, RelevanceLabel]:
    return {i.key: i for i in items}


# --- labels ----------------------------------------------------------------------------


def test_relevance_label_key_must_match_its_parts() -> None:
    with pytest.raises(ValidationError, match="key"):
        RelevanceLabel(
            key="someone-else:ashby:acme:1",
            profile="synthetic",
            posting_key="ashby:acme:1",
            match_run_id=1,
            grade=2,
            labeled_at=NOW,
        )


def test_relevance_grade_is_0_to_3() -> None:
    with pytest.raises(ValidationError):
        label("synthetic", "ashby:acme:1", 4)


def test_posting_key_matches_golden_item_shape() -> None:
    assert posting_key("lever", "acme", "abc-123") == "lever:acme:abc-123"


# --- DCG / NDCG ------------------------------------------------------------------------


def test_dcg_discounts_by_log2_of_rank_plus_one() -> None:
    # 3/log2(2) + 2/log2(3) + 1/log2(4) = 3 + 1.26186 + 0.5
    assert dcg([3, 2, 1]) == pytest.approx(3 + 2 / LOG2_3 + 0.5)


def test_ndcg_of_the_ideal_order_is_one() -> None:
    assert ndcg_at_k([3, 2, 0]) == pytest.approx(1.0)


def test_ndcg_of_a_reversed_list() -> None:
    # DCG = 0 + 2/log2(3) + 3/2 = 2.76186; ideal = 3 + 2/log2(3) = 4.26186
    expected = (2 / LOG2_3 + 1.5) / (3 + 2 / LOG2_3)
    assert ndcg_at_k([0, 2, 3]) == pytest.approx(expected)
    assert expected == pytest.approx(0.64804, abs=1e-5)


def test_ndcg_unlabeled_counts_as_zero() -> None:
    # [None, 3] -> gains [0, 3]: DCG = 3/log2(3) = 1.89279, ideal = 3 -> 0.63093
    assert ndcg_at_k([None, 3]) == pytest.approx(1 / LOG2_3)


def test_ndcg_condensed_drops_unlabeled_postings() -> None:
    assert ndcg_condensed_at_k([None, 3]) == pytest.approx(1.0)


def test_ndcg_ideal_includes_relevant_postings_ranked_below_k() -> None:
    # The only relevant posting sits at rank 3; with k = 2 the system got nothing, but
    # the ideal top 2 has it: NDCG@2 = 0, not undefined.
    assert ndcg_at_k([0, 0, 3], k=2) == 0.0


def test_ndcg_cuts_at_k() -> None:
    # k = 1: only rank 1 counts; ideal top 1 is the 3.
    assert ndcg_at_k([2, 3], k=1) == pytest.approx(2 / 3)


def test_ndcg_is_undefined_without_any_positive_grade() -> None:
    assert ndcg_at_k([0, None, 0]) is None
    assert ndcg_at_k([]) is None


# --- precision@5 and coverage ----------------------------------------------------------


def test_precision_at_5_counts_grade_two_and_up() -> None:
    # Top 5 = 3, 2, 1, 0, None -> 2 relevant; the 3 at rank 6 is outside the cut.
    assert precision_at_k([3, 2, 1, 0, None, 3]) == pytest.approx(2 / 5)


def test_precision_on_a_short_feed_divides_by_its_length() -> None:
    assert precision_at_k([2, None, 1]) == pytest.approx(1 / 3)


def test_precision_and_coverage_of_an_empty_list_are_undefined() -> None:
    assert precision_at_k([]) is None
    assert coverage_at_k([]) is None


def test_coverage_is_the_labeled_share_of_the_top_k() -> None:
    assert coverage_at_k([1, None, None, 2]) == pytest.approx(0.5)


# --- orderings -------------------------------------------------------------------------


def test_final_order_puts_null_final_ranks_last_and_breaks_ties_by_stage1() -> None:
    matches = [
        RankedMatch("a", stage1_rank=1, final_rank=None),
        RankedMatch("b", stage1_rank=2, final_rank=2),
        RankedMatch("c", stage1_rank=3, final_rank=1),
    ]
    labels = labels_of(label("p", "a", 0), label("p", "b", 2), label("p", "c", 3))
    assert ordered_grades(matches, labels, "p", "final") == [3, 2, 0]
    assert ordered_grades(matches, labels, "p", "stage1") == [0, 2, 3]


def test_labels_of_another_profile_do_not_count() -> None:
    matches = [RankedMatch("a", stage1_rank=1, final_rank=1)]
    labels = labels_of(label("other", "a", 3))
    assert ordered_grades(matches, labels, "p", "final") == [None]


def test_score_run_measures_both_orderings_of_the_same_postings() -> None:
    # The re-rank reversed stage 1 and got it right.
    matches = [
        RankedMatch("a", stage1_rank=1, final_rank=3),
        RankedMatch("b", stage1_rank=2, final_rank=2),
        RankedMatch("c", stage1_rank=3, final_rank=1),
        RankedMatch("d", stage1_rank=4, final_rank=4),  # unlabeled
    ]
    labels = labels_of(label("p", "a", 0), label("p", "b", 2), label("p", "c", 3))
    result = score_run("p", 7, matches, labels)
    assert result.n_matches == 4
    assert result.n_labeled == 3
    assert result.coverage_at_10 == pytest.approx(0.75)
    assert result.final["ndcg@10"] == pytest.approx(1.0)
    assert result.stage1["ndcg@10"] == pytest.approx((2 / LOG2_3 + 1.5) / (3 + 2 / LOG2_3))
    # 2 of 4 relevant in both orders: precision@5 can't see order within the top 5.
    assert result.final["precision@5"] == pytest.approx(0.5)
    assert result.stage1["precision@5"] == pytest.approx(0.5)


# --- aggregate -------------------------------------------------------------------------


def _two_profile_results() -> list[Any]:
    m = [
        RankedMatch("a", stage1_rank=1, final_rank=2),
        RankedMatch("b", stage1_rank=2, final_rank=1),
    ]
    # Profile x: the re-rank fixed the order (stage1 [0, 3] -> final [3, 0]).
    x = score_run("x", 1, m, labels_of(label("x", "a", 0), label("x", "b", 3)))
    # Profile y: the re-rank broke it (stage1 [3, 0] -> final [0, 3]).
    y = score_run("y", 2, m, labels_of(label("y", "a", 3), label("y", "b", 0)))
    return [x, y]


def test_aggregate_means_over_profiles_with_a_paired_diff() -> None:
    out = aggregate(_two_profile_results(), n_boot=200, seed=1)
    worse = 1 / LOG2_3  # [0, 3] -> 0.63093
    assert out["final.ndcg@10"].value == pytest.approx((1 + worse) / 2)
    assert out["stage1.ndcg@10"].value == pytest.approx((1 + worse) / 2)
    assert out["diff.ndcg@10"].value == pytest.approx(0.0)
    assert out["diff.ndcg@10"].n == 2
    diff = out["diff.ndcg@10"]
    assert diff.ci_low is not None and diff.ci_high is not None
    assert diff.ci_low < 0 < diff.ci_high
    assert out["coverage@10"].value == pytest.approx(1.0)


def test_aggregate_leaves_undefined_profiles_out_of_the_mean() -> None:
    m = [RankedMatch("a", stage1_rank=1, final_rank=1)]
    good = score_run("x", 1, m, labels_of(label("x", "a", 3)))
    all_zero = score_run("y", 2, m, labels_of(label("y", "a", 0)))
    out = aggregate([good, all_zero], n_boot=50)
    assert out["final.ndcg@10"].value == pytest.approx(1.0)
    assert out["final.ndcg@10"].n == 1
    # precision is defined for both: (1 + 0) / 2
    assert out["final.precision@5"].value == pytest.approx(0.5)


def test_one_profile_reports_no_interval() -> None:
    m = [RankedMatch("a", stage1_rank=1, final_rank=1)]
    out = aggregate([score_run("x", 1, m, labels_of(label("x", "a", 3)))], n_boot=50)
    value = out["final.ndcg@10"]
    assert value.value == pytest.approx(1.0)
    assert value.ci_low is None and value.ci_high is None


def test_aggregate_of_nothing_is_empty_values() -> None:
    out = aggregate([], n_boot=10)
    assert out["final.ndcg@10"].value is None
    assert out["final.ndcg@10"].n == 0


# --- database --------------------------------------------------------------------------

Conn = psycopg.Connection[Any]


def _profile(db: Conn, name: str) -> int:
    row = db.execute(
        "INSERT INTO profiles (name, facts, filters) VALUES (%s, '{}', '{}') RETURNING id",
        (name,),
    ).fetchone()
    assert row is not None
    return int(row[0])


def _run(db: Conn, profile_id: int, status: str, minutes_ago: int) -> int:
    row = db.execute(
        "INSERT INTO match_runs (profile_id, status, created_at) "
        "VALUES (%s, %s, now() - make_interval(mins => %s)) RETURNING id",
        (profile_id, status, minutes_ago),
    ).fetchone()
    assert row is not None
    return int(row[0])


def _match(db: Conn, run_id: int, posting_id: int, stage1: int, final: int) -> None:
    db.execute(
        "INSERT INTO matches (match_run_id, posting_id, stage1_rank, overlap_score, final_rank) "
        "VALUES (%s, %s, %s, 0.5, %s)",
        (run_id, posting_id, stage1, final),
    )


def test_evaluate_uses_each_profiles_latest_ok_run(db: Conn, empty_tables: None) -> None:
    board = make_board(db, ats="ashby", token="synthco")
    p1 = make_posting(db, board, external_id="p1")
    p2 = make_posting(db, board, external_id="p2", content_hash="hash-2")
    prof = _profile(db, "synthetic-a")
    old_ok = _run(db, prof, "ok", minutes_ago=60)
    latest_ok = _run(db, prof, "ok", minutes_ago=30)
    failed = _run(db, prof, "rerank_failed", minutes_ago=1)  # newer, but not ok
    for rid in (old_ok, latest_ok, failed):
        _match(db, rid, p1, stage1=1, final=2)
        _match(db, rid, p2, stage1=2, final=1)

    k1, k2 = posting_key("ashby", "synthco", "p1"), posting_key("ashby", "synthco", "p2")
    labels = labels_of(
        label("synthetic-a", k1, 0, old_ok),
        label("synthetic-a", k2, 3, old_ok),
        label("synthetic-b", k1, 2),  # a profile with labels but no runs
    )
    report = evaluate(db, labels, n_boot=20)

    assert [r.match_run_id for r in report.profiles] == [latest_ok]
    result = report.profiles[0]
    assert result.final["ndcg@10"] == pytest.approx(1.0)
    assert result.stage1["ndcg@10"] == pytest.approx(1 / LOG2_3)
    assert "synthetic-b" in report.skipped
    text = format_report(report)
    assert "synthetic-a" in text and "skipped" in text

    only = evaluate(db, labels, run_id=old_ok, n_boot=20)
    assert [r.match_run_id for r in only.profiles] == [old_ok]


def test_evaluate_unknown_run_is_an_error(db: Conn, empty_tables: None) -> None:
    with pytest.raises(ValueError, match="does not exist"):
        evaluate(db, {}, run_id=999_999)
