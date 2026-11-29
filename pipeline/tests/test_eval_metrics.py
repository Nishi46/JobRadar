"""Extraction metrics on hand-built (prediction, label) pairs. Every expected number is
worked out in a comment next to the assertion. All postings and values are synthetic."""

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import pytest

from jobradar.evals.metrics import (
    COMPONENTS,
    FIELD_COMPONENTS,
    METRIC_NAMES,
    aggregate,
    compare,
    match_ranges,
    score_item,
    statistic_for,
)
from jobradar.evals.schema import AutoLabel, EvalReport, GoldSalaryRange, PostingLabel
from jobradar.facts import PostingFacts, SalaryRange
from jobradar.validate import pay_tolerance

HASH = "h1"
SF = "San Francisco, CA"
NY = "New York, NY"


def facts(**fields: Any) -> PostingFacts:
    """A model answer that agrees with `label()` unless overridden. Values are raw, e.g.
    seniority="mid"; evidence is filler because metrics never look at it."""
    data: dict[str, Any] = {
        "track": ["platform"],
        "seniority": "senior",
        "years_min": 5,
        "salary": [(SF, 180_000, 220_000, "USD", "annual_base")],
        "locations": [SF],
        "remote_policy": "hybrid",
        "visa_sponsorship": "yes",
        "required_skills": ["PY", "RAG"],
        "preferred_skills": ["EVALS"],
    }
    data.update(fields)
    return PostingFacts.model_validate(
        {
            "track": {"value": data["track"], "evidence": [1]},
            "seniority": {"value": data["seniority"], "evidence": [1]},
            "years_min": {"value": data["years_min"], "evidence": [2]},
            "salary": {
                "ranges": [
                    {"location": loc, "min": lo, "max": hi, "currency": cur, "pay_type": pt}
                    for loc, lo, hi, cur, pt in data["salary"]
                ],
                "evidence": 3 if data["salary"] else None,
            },
            "locations": {"value": data["locations"], "evidence": [0]},
            "remote_policy": {"value": data["remote_policy"], "evidence": [0]},
            "visa_sponsorship": {"value": data["visa_sponsorship"], "evidence": [4]},
            "required_skills": [{"code": c, "evidence": 2} for c in data["required_skills"]],
            "preferred_skills": [{"code": c, "evidence": 2} for c in data["preferred_skills"]],
        }
    )


def gold_range(
    location: str, lo: int, hi: int, currency: str = "USD", pay_type: str = "annual_base"
) -> GoldSalaryRange:
    return GoldSalaryRange.model_validate(
        {"location": location, "min": lo, "max": hi, "currency": currency, "pay_type": pay_type}
    )


def pred_range(
    location: str, lo: int, hi: int, currency: str = "USD", pay_type: str = "annual_base"
) -> SalaryRange:
    return SalaryRange.model_validate(
        {"location": location, "min": lo, "max": hi, "currency": currency, "pay_type": pay_type}
    )


def label(key: str = "greenhouse:acme:1", **fields: Any) -> PostingLabel:
    data: dict[str, Any] = {
        "key": key,
        "content_hash": HASH,
        "track": ["platform"],
        "seniority": "senior",
        "years_min": 5,
        "salary_ranges": [gold_range(SF, 180_000, 220_000)],
        "locations": [SF],
        "remote_policy": "hybrid",
        "visa_sponsorship": "yes",
        "required_skills": ["PY", "RAG"],
        "preferred_skills": ["EVALS"],
        "labeled_at": datetime(2026, 11, 29, tzinfo=UTC),
    }
    data.update(fields)
    return PostingLabel.model_validate(data)


def score(pred: PostingFacts | None, gold: PostingLabel, auto: AutoLabel | None = None) -> Any:
    return score_item(pred, gold, auto=auto)


# --- score_item: the all-correct baseline ------------------------------------------------


def test_perfect_answer_scores_perfectly_and_has_every_component() -> None:
    row = score(facts(), label())
    assert set(row) == set(COMPONENTS)
    assert row["track_jaccard"] == 1.0
    for c in ("seniority_correct", "years_min_correct", "remote_correct", "visa_correct"):
        assert row[c] == 1.0
    # Gold is known everywhere, and the model did not abstain.
    assert row["seniority_unknown"] == row["remote_unknown"] == row["track_unknown"] == 0.0
    assert (row["loc_tp"], row["loc_fp"], row["loc_fn"]) == (1.0, 0.0, 0.0)
    assert (row["req_tp"], row["req_fp"], row["req_fn"]) == (2.0, 0.0, 0.0)
    assert (row["pref_tp"], row["pref_fp"], row["pref_fn"]) == (1.0, 0.0, 0.0)
    assert row["salary_pred_matched"] == row["salary_pred_total"] == 1.0
    assert row["salary_gold_matched"] == row["salary_gold_total"] == 1.0
    assert row["invented_salary"] is None  # gold states pay: invention is impossible
    assert row["extraction_failed"] == 0.0
    # No auto label given: no ATS truth.
    assert row["ats_salary_matched"] is row["ats_salary_total"] is row["ats_remote_correct"]


# --- track -------------------------------------------------------------------------------


def test_track_jaccard_partial_credit() -> None:
    # pred {platform}, gold {platform, product}: 1 shared / 2 in the union = 0.5
    assert score(facts(), label(track=["platform", "product"]))["track_jaccard"] == 0.5
    # pred {platform, research}, gold {platform, product}: 1 / 3
    row = score(facts(track=["platform", "research"]), label(track=["platform", "product"]))
    assert row["track_jaccard"] == pytest.approx(1 / 3)
    assert score(facts(track=["other"]), label())["track_jaccard"] == 0.0


def test_track_unknown_rate_only_counts_when_gold_is_known() -> None:
    row = score(facts(track=["unknown"]), label())
    assert row["track_unknown"] == 1.0
    assert row["track_jaccard"] == 0.0
    # Gold unknown: abstaining is right, so it is not an "unknown where known".
    row = score(facts(track=["unknown"]), label(track=["unknown"]))
    assert row["track_unknown"] is None
    assert row["track_jaccard"] == 1.0
    # An empty predicted list passes filters exactly like "unknown".
    assert score(facts(track=[]), label())["track_unknown"] == 1.0


# --- exact-match fields ------------------------------------------------------------------


def test_exact_fields_wrong_and_unknown() -> None:
    row = score(
        facts(seniority="mid", remote_policy="unknown", visa_sponsorship="unstated"),
        label(),
    )
    assert row["seniority_correct"] == 0.0
    assert row["seniority_unknown"] == 0.0  # wrong, but not an abstention
    assert row["remote_correct"] == 0.0
    assert row["remote_unknown"] == 1.0
    assert row["visa_correct"] == 0.0


def test_gold_unknown_and_pred_unknown_is_correct_and_not_an_unknown_error() -> None:
    row = score(facts(seniority="unknown"), label(seniority="unknown"))
    assert row["seniority_correct"] == 1.0
    assert row["seniority_unknown"] is None


def test_years_min_none_matches_none() -> None:
    assert score(facts(years_min=None), label(years_min=None))["years_min_correct"] == 1.0
    assert score(facts(years_min=None), label(years_min=3))["years_min_correct"] == 0.0
    assert score(facts(years_min=3), label(years_min=None))["years_min_correct"] == 0.0


# --- extraction failed -------------------------------------------------------------------


def test_failed_extraction_is_wrong_where_a_value_was_required() -> None:
    row = score(None, label())
    assert row["extraction_failed"] == 1.0
    assert row["track_jaccard"] == 0.0
    assert row["seniority_correct"] == row["remote_correct"] == row["visa_correct"] == 0.0
    assert row["years_min_correct"] == 0.0
    # Nothing predicted: no false positives, every gold item missed.
    assert (row["loc_tp"], row["loc_fp"], row["loc_fn"]) == (0.0, 0.0, 1.0)
    assert (row["req_tp"], row["req_fp"], row["req_fn"]) == (0.0, 0.0, 2.0)
    assert row["salary_pred_total"] == 0.0
    assert (row["salary_gold_matched"], row["salary_gold_total"]) == (0.0, 1.0)
    # Counted once, in extraction_failed_rate, not again as an abstention.
    assert row["seniority_unknown"] is row["remote_unknown"] is row["track_unknown"] is None


def test_failed_extraction_is_not_scored_where_no_value_was_required() -> None:
    row = score(
        None,
        label(
            track=["unknown"],
            seniority="unknown",
            years_min=None,
            remote_policy="unknown",
            visa_sponsorship="unstated",
            salary_ranges=[],
        ),
    )
    for c in (
        "track_jaccard",
        "seniority_correct",
        "years_min_correct",
        "remote_correct",
        "visa_correct",
        "invented_salary",  # a failure invented nothing
    ):
        assert row[c] is None, c
    assert row["extraction_failed"] == 1.0


# --- unsure ------------------------------------------------------------------------------


def test_unsure_fields_are_not_scored_at_all() -> None:
    gold = label(unsure=["seniority", "salary", "required_skills"])
    row = score(facts(seniority="mid", salary=[]), gold)
    for field in ("seniority", "salary", "required_skills"):
        for c in FIELD_COMPONENTS[field]:
            assert row[c] is None, c
    assert row["remote_correct"] == 1.0  # other fields still scored
    assert row["extraction_failed"] == 0.0  # never unsure-able


def test_every_label_field_owns_components() -> None:
    # A new LabelField without components would make "unsure" silently do nothing.
    from typing import get_args

    from jobradar.evals.schema import LabelField

    assert set(FIELD_COMPONENTS) == set(get_args(LabelField))


# --- skills and locations ----------------------------------------------------------------


def test_skill_counts_and_empty_lists() -> None:
    # pred {PY, AGENTS}, gold {PY, RAG}: tp PY, fp AGENTS, fn RAG
    row = score(facts(required_skills=["PY", "AGENTS"]), label())
    assert (row["req_tp"], row["req_fp"], row["req_fn"]) == (1.0, 1.0, 1.0)
    # Both empty: all zeros (contributes nothing; precision stays undefined, not 0 or 1).
    row = score(facts(preferred_skills=[]), label(preferred_skills=[]))
    assert (row["pref_tp"], row["pref_fp"], row["pref_fn"]) == (0.0, 0.0, 0.0)
    # Duplicate codes count once.
    row = score(facts(required_skills=["PY", "PY", "RAG"]), label())
    assert (row["req_tp"], row["req_fp"]) == (2.0, 0.0)


def test_required_and_preferred_are_scored_separately() -> None:
    # RAG predicted as preferred when it is required: a miss in one list and an extra in
    # the other, because "requires X" vs "nice to have X" is the distinction that matters.
    row = score(facts(required_skills=["PY"], preferred_skills=["EVALS", "RAG"]), label())
    assert (row["req_tp"], row["req_fp"], row["req_fn"]) == (1.0, 0.0, 1.0)
    assert (row["pref_tp"], row["pref_fp"], row["pref_fn"]) == (1.0, 1.0, 0.0)


def test_locations_are_normalized() -> None:
    row = score(facts(locations=["san francisco,  ca", "Remote - US"]), label())
    assert (row["loc_tp"], row["loc_fp"], row["loc_fn"]) == (1.0, 1.0, 0.0)


# --- salary ------------------------------------------------------------------------------


def test_salary_within_tolerance_matches_and_beyond_does_not() -> None:
    # min off by exactly 5,000: still a match (the bar is "within $5K", inclusive)
    m = match_ranges([pred_range(SF, 175_000, 220_000)], [gold_range(SF, 180_000, 220_000)])
    assert (m.pred_matched, m.gold_matched) == (1, 1)
    # max off by 5,001: no match
    m = match_ranges([pred_range(SF, 180_000, 225_001)], [gold_range(SF, 180_000, 220_000)])
    assert (m.pred_matched, m.pred_total, m.gold_matched, m.gold_total) == (0, 1, 0, 1)


def test_salary_needs_currency_pay_type_and_location() -> None:
    gold = [gold_range(SF, 180_000, 220_000)]
    for pred in (
        pred_range(SF, 180_000, 220_000, currency="EUR"),
        pred_range(SF, 180_000, 220_000, pay_type="ote"),
        pred_range(NY, 180_000, 220_000),
        pred_range("", 180_000, 220_000),  # lost the city: wrong for a city-specific gold
    ):
        assert match_ranges([pred], gold).pred_matched == 0, pred
    # Location match is case- and space-insensitive; currency case-insensitive.
    m = match_ranges([pred_range("san  francisco, ca", 180_000, 220_000, "usd")], gold)
    assert m.pred_matched == 1


def test_multi_range_posting_scores_each_range() -> None:
    # Gold: SF 180-220K, NY 170-210K. Pred: SF right, NY wrong by 20K, plus an extra
    # Remote range. Precision 1/3 ranges, recall 1/2 ranges.
    gold = label(
        locations=[SF, NY],
        salary_ranges=[gold_range(SF, 180_000, 220_000), gold_range(NY, 170_000, 210_000)],
    )
    pred = facts(
        locations=[SF, NY, "Remote - US"],
        salary=[
            (SF, 180_000, 220_000, "USD", "annual_base"),
            (NY, 190_000, 230_000, "USD", "annual_base"),
            ("Remote - US", 160_000, 200_000, "USD", "annual_base"),
        ],
    )
    row = score(pred, gold)
    assert (row["salary_pred_matched"], row["salary_pred_total"]) == (1.0, 3.0)
    assert (row["salary_gold_matched"], row["salary_gold_total"]) == (1.0, 2.0)


def test_place_less_gold_range_matches_every_repeat() -> None:
    # The posting states one range for all its offices; the prompt repeats it once per
    # location. All three repeats are right, and the one gold range is recalled.
    gold = [gold_range("", 150_000, 190_000)]
    pred = [pred_range(loc, 150_000, 190_000) for loc in (SF, NY, "Remote - US")]
    m = match_ranges(pred, gold)
    assert (m.pred_matched, m.pred_total, m.gold_matched, m.gold_total) == (3, 3, 1, 1)
    # A repeat with the wrong amount is still wrong.
    m = match_ranges([*pred, pred_range("Austin, TX", 100_000, 120_000)], gold)
    assert (m.pred_matched, m.pred_total) == (3, 4)


def test_placed_ranges_match_one_to_one_with_a_maximum_matching() -> None:
    # Two gold SF ranges (annual base for two levels, 5K apart) and two pred SF ranges.
    # pred A (182K-222K) fits both golds; pred B (177K-217K) fits only gold 1 (180-220K).
    # Greedy could give A gold 1 and strand B; the maximum matching pairs B-1 and A-2.
    gold = [gold_range(SF, 180_000, 220_000), gold_range(SF, 186_000, 226_000)]
    pred = [pred_range(SF, 182_000, 222_000), pred_range(SF, 177_000, 217_000)]
    m = match_ranges(pred, gold)
    assert (m.pred_matched, m.gold_matched) == (2, 2)
    # Two identical preds cannot both claim one placed gold range.
    m = match_ranges([pred_range(SF, 180_000, 220_000)] * 2, [gold_range(SF, 180_000, 220_000)])
    assert (m.pred_matched, m.pred_total, m.gold_matched) == (1, 2, 1)


def test_hourly_tolerance_is_scaled_to_hours() -> None:
    # $5,000 a year over 2,080 hours ~= $2.40 an hour.
    assert pay_tolerance("hourly") == pytest.approx(2.4038, abs=1e-3)
    assert pay_tolerance("annual_base") == pay_tolerance("ote") == 5000
    gold = [gold_range(SF, 50, 70, pay_type="hourly")]
    assert match_ranges([pred_range(SF, 52, 72, pay_type="hourly")], gold).pred_matched == 1
    assert match_ranges([pred_range(SF, 50, 80, pay_type="hourly")], gold).pred_matched == 0


def test_invented_salary() -> None:
    no_pay = label(salary_ranges=[])
    assert score(facts(), no_pay)["invented_salary"] == 1.0
    assert score(facts(salary=[]), no_pay)["invented_salary"] == 0.0
    # Neither gold nor pred has pay: nothing to match, nothing invented.
    row = score(facts(salary=[]), no_pay)
    assert row["salary_pred_total"] == row["salary_gold_total"] == 0.0


# --- ATS auto labels ---------------------------------------------------------------------


def auto(**fields: Any) -> AutoLabel:
    return AutoLabel.model_validate(
        {"key": "greenhouse:acme:1", "content_hash": HASH, "source": "test", **fields}
    )


def test_ats_labels_score_independently_of_unsure() -> None:
    a = auto(salary_ranges=[gold_range("", 180_000, 220_000)], remote_policy="remote")
    row = score(facts(), label(unsure=["salary", "remote_policy"]), a)
    assert (row["ats_salary_matched"], row["ats_salary_total"]) == (1.0, 1.0)
    assert row["ats_remote_correct"] == 0.0  # pred hybrid, ATS remote


def test_ats_salary_ignores_location_unlike_hand_labels() -> None:
    # Ashby tier titles are levels/zones, not places: amounts alone decide the match.
    # Pred has SF 180-220K. ATS tiers: "L5 • Senior" 180-220K (match despite the "location"),
    # "Zone B" 100-120K (wrong amounts: miss). Recall 1 of 2.
    a = auto(
        salary_ranges=[
            gold_range("L5 • Senior", 180_000, 220_000),
            gold_range("Zone B", 100_000, 120_000),
        ]
    )
    row = score(facts(), label(), a)
    assert (row["ats_salary_matched"], row["ats_salary_total"]) == (1.0, 2.0)
    # Currency and pay_type still have to agree.
    row = score(facts(), label(), auto(salary_ranges=[gold_range("NYC", 180_000, 220_000, "EUR")]))
    assert row["ats_salary_matched"] == 0.0
    # The same ranges as a hand label would need the location to match: 0 of 2.
    row = score(facts(), label(salary_ranges=a.salary_ranges))
    assert row["salary_gold_matched"] == 0.0


def test_ats_partial_and_failed_and_stale() -> None:
    a = auto(remote_policy="hybrid")
    row = score(facts(), label(), a)
    assert row["ats_remote_correct"] == 1.0
    assert row["ats_salary_total"] is None  # ATS published no pay: no ATS pay truth
    row = score(None, label(), auto(salary_ranges=[gold_range("", 1, 2)], remote_policy="onsite"))
    assert (row["ats_salary_matched"], row["ats_salary_total"], row["ats_remote_correct"]) == (
        0.0,
        1.0,
        0.0,
    )
    stale = AutoLabel.model_validate(
        {"key": "k", "content_hash": "old", "source": "t", "remote_policy": "hybrid"}
    )
    assert score(facts(), label(), stale)["ats_remote_correct"] is None


# --- aggregate ---------------------------------------------------------------------------


def three_postings() -> dict[str, dict[str, float | None]]:
    """p1 perfect. p2: seniority wrong, required skills {PY} vs gold {PY, RAG, AGENTS},
    no pay in gold or pred. p3: extraction failed, gold has pay and 1 required skill."""
    return {
        "p1": score(facts(), label("p1")),
        "p2": score(
            facts(seniority="mid", required_skills=["PY"], salary=[]),
            label("p2", required_skills=["PY", "RAG", "AGENTS"], salary_ranges=[]),
        ),
        "p3": score(None, label("p3", required_skills=["PY"])),
    }


def test_aggregate_hand_computed_values() -> None:
    m = aggregate(three_postings(), n_boot=200)
    assert set(m) == set(METRIC_NAMES)
    # seniority: p1 right, p2 wrong, p3 failed (gold senior) -> 1/3 over 3 postings
    assert m["seniority_accuracy"].value == pytest.approx(1 / 3)
    assert m["seniority_accuracy"].n == 3
    # required skills micro: tp 2+1+0 = 3, fp 0, fn 0+2+1 = 3.
    # precision = 3 / 3 over postings with a prediction (p1, p2): n = 2
    # recall = 3 / 6 = 0.5 over postings with gold skills (p1, p2, p3): n = 3
    assert m["required_skill_precision"].value == 1.0
    assert m["required_skill_precision"].n == 2
    assert m["required_skill_recall"].value == 0.5
    assert m["required_skill_recall"].n == 3
    # salary: p1 1/1 matched; p2 has none either side; p3 failed with 1 gold range.
    # precision = 1/1 (n = 1, only p1 predicted a range); recall = 1/2 (p1, p3)
    assert (m["salary_range_precision"].value, m["salary_range_precision"].n) == (1.0, 1)
    assert (m["salary_range_recall"].value, m["salary_range_recall"].n) == (0.5, 2)
    # invented: only p2 has a no-pay gold, and pred stated none -> 0 of 1
    assert (m["invented_salary_rate"].value, m["invented_salary_rate"].n) == (0.0, 1)
    assert m["invented_salary_rate"].ci_high == pytest.approx(0.975)  # 1 - 0.025**(1/1)
    # failures: 1 of 3
    assert m["extraction_failed_rate"].value == pytest.approx(1 / 3)
    # unknown rates: p3 is excluded (failed), p1 and p2 did not abstain -> 0 of 2
    assert (m["unknown_rate_seniority"].value, m["unknown_rate_seniority"].n) == (0.0, 2)
    # track: p1 1, p2 1, p3 0 -> mean 2/3
    assert m["track_jaccard"].value == pytest.approx(2 / 3)
    # No auto labels anywhere: present but empty.
    assert m["ats_remote_accuracy"].value is None
    assert m["ats_remote_accuracy"].n == 0


def test_aggregate_locations_f1() -> None:
    # p1: tp 1. p2: pred {SF, NY}, gold {SF}: tp 1, fp 1. Totals tp 2, fp 1, fn 0.
    # F1 = 2*2 / (2*2 + 1 + 0) = 0.8
    rows = {
        "p1": score(facts(), label("p1")),
        "p2": score(facts(locations=[SF, NY], salary=[]), label("p2", salary_ranges=[])),
    }
    assert aggregate(rows, n_boot=100)["locations_f1"].value == pytest.approx(0.8)


def test_aggregate_micro_average_weights_by_counts_not_postings() -> None:
    # Posting A: 1 of 1 skill right. Posting B: 0 of 9 right (9 predicted, all wrong).
    # Micro precision = 1 / 10 = 0.1 (macro would say (1 + 0) / 2 = 0.5).
    rows = {
        "a": {"req_tp": 1.0, "req_fp": 0.0, "req_fn": 0.0},
        "b": {"req_tp": 0.0, "req_fp": 9.0, "req_fn": 0.0},
    }
    m = aggregate(rows, n_boot=100)
    assert m["required_skill_precision"].value == pytest.approx(0.1)


def test_aggregate_zero_observed_rate_has_an_exact_upper_bound() -> None:
    rows = {f"p{i}": score(facts(salary=[]), label(f"p{i}", salary_ranges=[])) for i in range(100)}
    mv = aggregate(rows, n_boot=50)["invented_salary_rate"]
    assert (mv.value, mv.ci_low, mv.n) == (0.0, 0.0, 100)
    assert mv.ci_high == pytest.approx(0.036217, abs=1e-6)


def test_aggregate_empty_and_deterministic() -> None:
    empty = aggregate({}, n_boot=10)
    assert all(v.value is None and v.n == 0 for v in empty.values())
    rows = three_postings()
    assert aggregate(rows, n_boot=300, seed=7) == aggregate(rows, n_boot=300, seed=7)
    # Insertion order of the per-item dict must not change the draws.
    reordered = dict(reversed(list(rows.items())))
    assert aggregate(reordered, n_boot=300, seed=7) == aggregate(rows, n_boot=300, seed=7)


def test_aggregate_ignores_components_missing_from_old_reports() -> None:
    # A report written before a component existed simply has no score for it.
    m = aggregate({"p": {"seniority_correct": 1.0}}, n_boot=10)
    assert m["seniority_accuracy"].value == 1.0
    assert m["remote_accuracy"].n == 0


# --- compare -----------------------------------------------------------------------------


def report(per_item: Mapping[str, Mapping[str, float | None]], split: str = "dev") -> EvalReport:
    return EvalReport.model_validate(
        {
            "suite": "extraction",
            "split": split,
            "prompt_name": "extract_posting",
            "prompt_version": 1,
            "prompt_sha256": "x",
            "model": "m",
            "manifest_sha256": "x",
            "labels_sha256": "x",
            "created_at": datetime(2026, 11, 29, tzinfo=UTC),
            "n_items": len(per_item),
            "cost_usd": 0.0,
            "metrics": {},
            "per_item": per_item,
        }
    )


def test_compare_paired_difference() -> None:
    # 20 postings. Base gets seniority right on 10; candidate fixes 5 more and breaks
    # none: diff = 15/20 - 10/20 = +0.25. Every resample's diff is >= 0 (only fixes).
    base = {f"p{i}": {"seniority_correct": 1.0 if i < 10 else 0.0} for i in range(20)}
    cand = {f"p{i}": {"seniority_correct": 1.0 if i < 15 else 0.0} for i in range(20)}
    diff = compare(report(base), report(cand), n_boot=500)
    sen = diff["seniority_accuracy"]
    assert sen.value == pytest.approx(0.25)
    assert sen.n == 20
    assert sen.ci_low is not None and sen.ci_low > 0.0  # a clear improvement
    assert set(diff) == set(METRIC_NAMES)


def test_compare_refuses_different_splits() -> None:
    with pytest.raises(ValueError, match="holdout"):
        compare(report({}), report({}, split="holdout"))


def test_statistic_for() -> None:
    stat = statistic_for("required_skill_recall")
    assert stat([{"req_tp": 1.0, "req_fp": 5.0, "req_fn": 3.0}]) == pytest.approx(0.25)
    assert stat([]) is None
    with pytest.raises(KeyError):
        statistic_for("no_such_metric")
