"""Bootstrap and exact-proportion intervals. Expected values are worked out by hand
(or from closed forms) in the comments, so a failure points at the formula, not at
whatever the code happened to print last time."""

import math
from collections.abc import Sequence

import pytest

from jobradar.evals.bootstrap import (
    bootstrap_ci,
    clopper_pearson,
    newcombe_diff_ci,
    paired_diff_ci,
    percentile,
    proportion_ci,
    rule_of_three_upper,
    unpaired_diff_ci,
)
from jobradar.evals.schema import MetricValue


def mean(xs: Sequence[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


# --- percentile --------------------------------------------------------------------------


def test_percentile_interpolates_linearly() -> None:
    # 5 values: position = q * 4. q=0.5 -> index 2 -> 3. q=0.25 -> index 1 -> 2.
    # q=0.1 -> position 0.4 -> 1 + 0.4 * (2 - 1) = 1.4
    values = [1.0, 2.0, 3.0, 4.0, 5.0]
    assert percentile(values, 0.5) == 3.0
    assert percentile(values, 0.25) == 2.0
    assert percentile(values, 0.1) == pytest.approx(1.4)
    assert percentile(values, 0.0) == 1.0
    assert percentile(values, 1.0) == 5.0
    assert percentile([7.0], 0.975) == 7.0


def test_percentile_rejects_bad_input() -> None:
    with pytest.raises(ValueError):
        percentile([], 0.5)
    with pytest.raises(ValueError):
        percentile([1.0], 1.5)


# --- bootstrap_ci ------------------------------------------------------------------------


def test_bootstrap_empty_items_is_none_with_n_zero() -> None:
    assert bootstrap_ci([], mean) == MetricValue(value=None, ci_low=None, ci_high=None, n=0)


def test_bootstrap_statistic_none_means_metric_undefined() -> None:
    mv = bootstrap_ci([1.0, 2.0], lambda xs: None)
    assert mv == MetricValue(value=None, ci_low=None, ci_high=None, n=2)


def test_bootstrap_constant_items_give_a_zero_width_interval() -> None:
    mv = bootstrap_ci([0.7] * 30, mean)
    assert mv.value == pytest.approx(0.7)
    assert mv.ci_low == pytest.approx(0.7)
    assert mv.ci_high == pytest.approx(0.7)
    assert mv.n == 30


def test_bootstrap_interval_matches_the_normal_approximation() -> None:
    # 100 coin flips with 50 heads: SE = sqrt(0.25 / 100) = 0.05, so the 95% interval
    # is about 0.5 +/- 1.96 * 0.05 = [0.402, 0.598]. The bootstrap should land close.
    items = [0.0, 1.0] * 50
    mv = bootstrap_ci(items, mean, n_boot=4000, seed=1)
    assert mv.value == 0.5
    assert mv.ci_low is not None and mv.ci_high is not None
    assert mv.ci_low == pytest.approx(0.402, abs=0.025)
    assert mv.ci_high == pytest.approx(0.598, abs=0.025)


def test_bootstrap_is_deterministic_by_seed() -> None:
    items = [0.1, 0.5, 0.9, 0.3, 0.8, 0.2, 0.6]
    a = bootstrap_ci(items, mean, n_boot=500, seed=42)
    b = bootstrap_ci(items, mean, n_boot=500, seed=42)
    c = bootstrap_ci(items, mean, n_boot=500, seed=43)
    assert a == b
    assert a.value == c.value  # the point value never depends on the seed
    assert (a.ci_low, a.ci_high) != (c.ci_low, c.ci_high)


def test_bootstrap_drops_undefined_resamples_instead_of_counting_zero() -> None:
    # Statistic undefined when the resample holds no positive item. If those resamples
    # counted as 0, the lower bound would be dragged to 0; dropped, every kept value is 1.
    items = [1.0, -1.0, -1.0]

    def share_of_positives_that_are_one(xs: Sequence[float]) -> float | None:
        pos = [x for x in xs if x > 0]
        return 1.0 if pos else None

    mv = bootstrap_ci(items, share_of_positives_that_are_one, n_boot=300)
    assert (mv.value, mv.ci_low, mv.ci_high) == (1.0, 1.0, 1.0)


def test_bootstrap_rejects_bad_arguments() -> None:
    with pytest.raises(ValueError):
        bootstrap_ci([1.0], mean, n_boot=0)
    with pytest.raises(ValueError):
        bootstrap_ci([1.0], mean, alpha=0.0)


# --- paired_diff_ci ----------------------------------------------------------------------


def test_paired_identical_runs_have_zero_difference() -> None:
    base = {"a": 0.2, "b": 0.9, "c": 0.4}
    mv = paired_diff_ci(base, dict(base), mean)
    assert (mv.value, mv.ci_low, mv.ci_high, mv.n) == (0.0, 0.0, 0.0, 3)


def test_paired_uniform_shift_is_exact_despite_noisy_items() -> None:
    # Items vary a lot (0.0 to 0.9) but the candidate adds exactly 0.1 to each one. Paired
    # resampling cancels the item-to-item variation: every resample's difference is 0.1.
    base = {f"k{i}": i / 10 for i in range(10)}
    cand = {k: v + 0.1 for k, v in base.items()}
    mv = paired_diff_ci(base, cand, mean, n_boot=500)
    assert mv.value == pytest.approx(0.1)
    assert mv.ci_low == pytest.approx(0.1)
    assert mv.ci_high == pytest.approx(0.1)
    # Unpaired, the same data gives a wide interval for each run on its own.
    single = bootstrap_ci(list(base.values()), mean, n_boot=500)
    assert single.ci_high is not None and single.ci_low is not None
    assert single.ci_high - single.ci_low > 0.2


def test_paired_uses_only_shared_keys() -> None:
    # Shared keys a, b: base mean 0.5, cand mean 1.0 -> diff 0.5. "only_base" and
    # "only_cand" would change either mean if they leaked in.
    base = {"a": 0.0, "b": 1.0, "only_base": 100.0}
    cand = {"a": 1.0, "b": 1.0, "only_cand": -100.0}
    mv = paired_diff_ci(base, cand, mean, n_boot=200)
    assert mv.value == pytest.approx(0.5)
    assert mv.n == 2


def test_paired_no_shared_keys() -> None:
    mv = paired_diff_ci({"a": 1.0}, {"b": 1.0}, mean)
    assert mv == MetricValue(value=None, ci_low=None, ci_high=None, n=0)


def test_paired_is_deterministic_and_order_independent() -> None:
    base = {"a": 0.1, "b": 0.7, "c": 0.3, "d": 0.9}
    cand = {"d": 0.8, "c": 0.6, "b": 0.7, "a": 0.4}
    reordered = dict(reversed(list(base.items())))
    assert paired_diff_ci(base, cand, mean, seed=5) == paired_diff_ci(reordered, cand, mean, seed=5)


# --- unpaired difference -----------------------------------------------------------------


def test_unpaired_constant_groups_give_an_exact_difference() -> None:
    mv = unpaired_diff_ci([0.0] * 5, [1.0] * 8, mean, n_boot=200)
    assert (mv.value, mv.ci_low, mv.ci_high, mv.n) == (1.0, 1.0, 1.0, 13)


def test_unpaired_difference_is_b_minus_a() -> None:
    mv = unpaired_diff_ci([0.8, 0.8], [0.2, 0.2], mean, n_boot=50)
    assert mv.value == pytest.approx(-0.6)


def test_unpaired_is_wider_than_paired_on_the_same_shift() -> None:
    # The same data as the paired uniform-shift test: paired gives exactly [0.1, 0.1],
    # unpaired cannot cancel the item-to-item variation, so its interval spans zero.
    a = [i / 10 for i in range(10)]
    b = [v + 0.1 for v in a]
    mv = unpaired_diff_ci(a, b, mean, n_boot=500)
    assert mv.value == pytest.approx(0.1)
    assert mv.ci_low is not None and mv.ci_high is not None
    assert mv.ci_low < 0 < mv.ci_high


def test_unpaired_empty_group_is_undefined() -> None:
    assert unpaired_diff_ci([], [1.0], mean) == MetricValue(
        value=None, ci_low=None, ci_high=None, n=1
    )


def test_unpaired_is_deterministic_by_seed() -> None:
    a, b = [0.1, 0.5, 0.9, 0.3], [0.4, 0.8, 0.6]
    assert unpaired_diff_ci(a, b, mean, seed=3) == unpaired_diff_ci(a, b, mean, seed=3)


def test_newcombe_matches_the_published_example() -> None:
    # Newcombe (1998), method 10: 56/70 vs 48/80 -> difference 0.2, 95% CI [0.0524, 0.3339].
    a = [1.0] * 48 + [0.0] * 32
    b = [1.0] * 56 + [0.0] * 14
    mv = newcombe_diff_ci(a, b)
    assert mv.value == pytest.approx(0.2)
    assert mv.ci_low == pytest.approx(0.0524, abs=1e-4)
    assert mv.ci_high == pytest.approx(0.3339, abs=1e-4)
    assert mv.n == 150


def test_newcombe_stays_honest_when_a_group_is_all_correct() -> None:
    # 18/18 vs 134/140: the bootstrap collapses the all-correct group to a point and
    # claims "b lower"; the score interval knows 18/18 still allows a true rate near 0.82.
    a = [1.0] * 18
    b = [1.0] * 134 + [0.0] * 6
    boot = unpaired_diff_ci(a, b, mean)
    assert boot.ci_high is not None and boot.ci_high < 0
    mv = newcombe_diff_ci(a, b)
    assert mv.ci_low is not None and mv.ci_high is not None
    assert mv.ci_low < 0 < mv.ci_high


def test_newcombe_empty_group_is_undefined() -> None:
    assert newcombe_diff_ci([], [1.0]).value is None


# --- exact proportions -------------------------------------------------------------------


def test_clopper_pearson_zero_observed_closed_form() -> None:
    # 0 of n: upper = 1 - 0.025 ** (1 / n).
    low, high = clopper_pearson(0, 10)
    assert low == 0.0
    assert high == pytest.approx(0.308497, abs=1e-6)
    _, high100 = clopper_pearson(0, 100)
    assert high100 == pytest.approx(0.036217, abs=1e-6)


def test_clopper_pearson_textbook_value() -> None:
    # 5 of 10, 95%: the standard table value is (0.1871, 0.8129); symmetric around 0.5.
    low, high = clopper_pearson(5, 10)
    assert low == pytest.approx(0.187086, abs=1e-5)
    assert high == pytest.approx(0.812914, abs=1e-5)


def test_clopper_pearson_all_observed_mirrors_none_observed() -> None:
    low, high = clopper_pearson(10, 10)
    assert low == pytest.approx(1 - 0.308497, abs=1e-6)
    assert high == 1.0


def test_clopper_pearson_large_n_does_not_underflow() -> None:
    # 3 of 5000 = 0.0006; the interval must bracket it and stay inside [0, 1].
    low, high = clopper_pearson(3, 5000)
    assert 0.0 < low < 0.0006 < high < 0.003


def test_clopper_pearson_no_data_and_bad_input() -> None:
    assert clopper_pearson(0, 0) == (0.0, 1.0)
    with pytest.raises(ValueError):
        clopper_pearson(3, 2)
    with pytest.raises(ValueError):
        clopper_pearson(-1, 2)


def test_proportion_ci_zero_observed_keeps_an_honest_upper_bound() -> None:
    # The bootstrap would say [0, 0] here; the exact interval says "up to 3.6%".
    mv = proportion_ci([0.0] * 100)
    assert mv.value == 0.0
    assert mv.ci_low == 0.0
    assert mv.ci_high == pytest.approx(1 - 0.025 ** (1 / 100))
    assert mv.n == 100


def test_proportion_ci_value_and_validation() -> None:
    mv = proportion_ci([1.0, 1.0, 0.0, 1.0])
    assert mv.value == 0.75
    assert mv.n == 4
    assert proportion_ci([]) == MetricValue(value=None, ci_low=None, ci_high=None, n=0)
    with pytest.raises(ValueError):
        proportion_ci([0.5])


def test_rule_of_three() -> None:
    assert rule_of_three_upper(100) == pytest.approx(0.03)
    assert rule_of_three_upper(0) == 1.0
    assert rule_of_three_upper(2) == 1.0  # 3/2 capped: a rate cannot exceed 1
    # It approximates the exact one-sided bound 1 - 0.05 ** (1/n) for large n.
    assert rule_of_three_upper(300) == pytest.approx(1 - 0.05 ** (1 / 300), rel=0.01)
    assert math.isclose(rule_of_three_upper(1000), 0.003)
