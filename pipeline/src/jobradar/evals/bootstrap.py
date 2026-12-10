"""Confidence intervals for eval metrics, using only the standard library.

Why intervals at all: with ~160 dev postings, a metric moving from 0.86 to 0.89 can be
pure sampling noise. CLAUDE.md forbids calling a change an improvement when its interval
overlaps zero, so every number the harness reports carries one.

Three tools, each for the case where it is honest:

- `bootstrap_ci`: percentile bootstrap. Resample the *postings* with replacement, recompute
  the statistic, take the alpha/2 and 1 - alpha/2 quantiles. Resampling postings (not
  ranges or skills) matters: the ranges or skills of one posting are correlated, so
  treating them as independent would make intervals look narrower than they are.
- `paired_diff_ci`: the same, but for "candidate minus baseline" on the postings both runs
  scored. Each resample draws the same postings for both runs, so the posting-to-posting
  variation (some postings are just hard) cancels out and only the effect of the change
  remains. That is why it is much tighter than comparing two separate intervals.
- `unpaired_diff_ci`: "group B minus group A" when the groups are *different* postings
  (e.g. blind vs prefilled labels). Each group is resampled on its own, so nothing
  cancels; expect it to be much wider than a paired interval on the same amount of data.
- `newcombe_diff_ci`: the same "B minus A" for 0/1 outcomes. Use it instead of the
  bootstrap there: when one group is all 0 or all 1 the bootstrap collapses that group
  to a point and the difference looks far more certain than it is.
- `clopper_pearson` / `proportion_ci` / `rule_of_three_upper`: for a 0/1 outcome per
  posting (accuracy, "invented a salary", "extraction failed"). When nothing (or
  everything) is observed, every bootstrap resample is identical and the percentile
  interval collapses to [0, 0], which falsely claims certainty. The exact Clopper-Pearson
  interval stays honest there: 0 failures in 100 postings still allows a true rate up to
  ~3.6%.

Every random draw comes from `random.Random(seed)`, so a report is reproducible bit for
bit: rerunning `make eval` on the same outputs gives the same intervals.
"""

import math
import random
from collections.abc import Callable, Mapping, Sequence

from jobradar.evals.schema import MetricValue

DEFAULT_N_BOOT = 2000
DEFAULT_ALPHA = 0.05


def _check_args(n_boot: int, alpha: float) -> None:
    if n_boot < 1:
        raise ValueError(f"n_boot must be >= 1, got {n_boot}")
    if not 0.0 < alpha < 1.0:
        raise ValueError(f"alpha must be in (0, 1), got {alpha}")


def percentile(sorted_values: Sequence[float], q: float) -> float:
    """The q-quantile (0 <= q <= 1) of already-sorted values, interpolating linearly
    between neighbours (the same rule as numpy's default "linear" method), so results
    can be cross-checked against numpy without depending on it."""
    if not sorted_values:
        raise ValueError("percentile of an empty sequence")
    if not 0.0 <= q <= 1.0:
        raise ValueError(f"q must be in [0, 1], got {q}")
    pos = q * (len(sorted_values) - 1)
    lo = math.floor(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = pos - lo
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac


def _interval(stats: list[float], alpha: float) -> tuple[float | None, float | None]:
    if not stats:
        return None, None
    stats.sort()
    return percentile(stats, alpha / 2), percentile(stats, 1 - alpha / 2)


def bootstrap_ci[T](
    items: Sequence[T],
    statistic: Callable[[Sequence[T]], float | None],
    *,
    n_boot: int = DEFAULT_N_BOOT,
    seed: int = 0,
    alpha: float = DEFAULT_ALPHA,
) -> MetricValue:
    """Percentile-bootstrap interval for `statistic(items)`.

    `statistic` may return None (e.g. precision when nothing was predicted). The point
    value is then None; resamples where it is None are dropped rather than counted as
    0, because "undefined" is not "zero". `n` is len(items), the resampling unit.
    """
    _check_args(n_boot, alpha)
    n = len(items)
    value = statistic(items) if n else None
    if value is None:
        return MetricValue(value=None, ci_low=None, ci_high=None, n=n)
    rng = random.Random(seed)
    stats: list[float] = []
    for _ in range(n_boot):
        s = statistic(rng.choices(items, k=n))
        if s is not None:
            stats.append(s)
    low, high = _interval(stats, alpha)
    return MetricValue(value=value, ci_low=low, ci_high=high, n=n)


def paired_diff_ci[T](
    base: Mapping[str, T],
    cand: Mapping[str, T],
    statistic: Callable[[Sequence[T]], float | None],
    *,
    n_boot: int = DEFAULT_N_BOOT,
    seed: int = 0,
    alpha: float = DEFAULT_ALPHA,
) -> MetricValue:
    """Interval for statistic(cand) - statistic(base) over the keys both runs scored.

    Keys only one run has are ignored: a posting added to the golden set (or labeled
    since the baseline) says nothing about whether the *change* helped. Keys are sorted
    so the result does not depend on dict insertion order. `n` = number of shared keys.
    """
    _check_args(n_boot, alpha)
    keys = sorted(base.keys() & cand.keys())
    n = len(keys)
    base_items = [base[k] for k in keys]
    cand_items = [cand[k] for k in keys]

    def diff(idx: Sequence[int]) -> float | None:
        c = statistic([cand_items[i] for i in idx])
        b = statistic([base_items[i] for i in idx])
        return None if c is None or b is None else c - b

    value = diff(range(n)) if n else None
    if value is None:
        return MetricValue(value=None, ci_low=None, ci_high=None, n=n)
    rng = random.Random(seed)
    stats: list[float] = []
    indices = range(n)
    for _ in range(n_boot):
        d = diff(rng.choices(indices, k=n))  # same postings for both runs: the pairing
        if d is not None:
            stats.append(d)
    low, high = _interval(stats, alpha)
    return MetricValue(value=value, ci_low=low, ci_high=high, n=n)


def unpaired_diff_ci[T](
    a: Sequence[T],
    b: Sequence[T],
    statistic: Callable[[Sequence[T]], float | None],
    *,
    n_boot: int = DEFAULT_N_BOOT,
    seed: int = 0,
    alpha: float = DEFAULT_ALPHA,
) -> MetricValue:
    """Interval for statistic(b) - statistic(a), resampling each group independently.

    Use only when a and b hold different items; for two runs over the same items,
    `paired_diff_ci` is the honest (and much tighter) choice. `n` = len(a) + len(b).
    """
    _check_args(n_boot, alpha)
    n = len(a) + len(b)

    def diff(xs: Sequence[T], ys: Sequence[T]) -> float | None:
        sa = statistic(xs) if xs else None
        sb = statistic(ys) if ys else None
        return None if sa is None or sb is None else sb - sa

    value = diff(a, b)
    if value is None:
        return MetricValue(value=None, ci_low=None, ci_high=None, n=n)
    rng = random.Random(seed)
    stats: list[float] = []
    for _ in range(n_boot):
        d = diff(rng.choices(a, k=len(a)), rng.choices(b, k=len(b)))
        if d is not None:
            stats.append(d)
    low, high = _interval(stats, alpha)
    return MetricValue(value=value, ci_low=low, ci_high=high, n=n)


_Z95 = 1.959963984540054


def _wilson(successes: float, n: int, z: float) -> tuple[float, float]:
    p = successes / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z / denom * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return center - half, center + half


def newcombe_diff_ci(a: Sequence[float], b: Sequence[float]) -> MetricValue:
    """95% interval for mean(b) - mean(a), both 0/1 outcomes, by Newcombe's hybrid
    score method (Newcombe 1998, method 10): combine each group's Wilson interval.
    Unlike the bootstrap it stays honest when a group is all 0 or all 1."""
    n = len(a) + len(b)
    if not a or not b:
        return MetricValue(value=None, ci_low=None, ci_high=None, n=n)
    pa, pb = sum(a) / len(a), sum(b) / len(b)
    la, ua = _wilson(sum(a), len(a), _Z95)
    lb, ub = _wilson(sum(b), len(b), _Z95)
    d = pb - pa
    low = d - math.sqrt((pb - lb) ** 2 + (ua - pa) ** 2)
    high = d + math.sqrt((ub - pb) ** 2 + (pa - la) ** 2)
    return MetricValue(value=d, ci_low=low, ci_high=high, n=n)


# --- exact intervals for 0/1 outcomes ------------------------------------------------------


def _log_binom_pmf(k: int, n: int, p: float) -> float:
    # Log space: for n in the thousands, p**k underflows to 0.0 long before the sum does.
    return (
        math.lgamma(n + 1)
        - math.lgamma(k + 1)
        - math.lgamma(n - k + 1)
        + k * math.log(p)
        + (n - k) * math.log1p(-p)
    )


def _binom_cdf(x: int, n: int, p: float) -> float:
    """P(X <= x) for X ~ Binomial(n, p), 0 < p < 1."""
    logs = [_log_binom_pmf(k, n, p) for k in range(x + 1)]
    top = max(logs)
    return min(1.0, math.exp(top) * math.fsum(math.exp(lp - top) for lp in logs))


def _solve_decreasing(f: Callable[[float], float], target: float) -> float:
    """p in (0, 1) with f(p) = target, for f decreasing in p. Bisection: 100 halvings
    reach float precision, and it cannot fail to converge the way Newton steps can."""
    lo, hi = 0.0, 1.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if f(mid) > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def clopper_pearson(successes: int, n: int, *, alpha: float = DEFAULT_ALPHA) -> tuple[float, float]:
    """Exact two-sided (1 - alpha) interval for a binomial proportion.

    Conservative by construction: coverage is at least 1 - alpha for every true rate,
    which is what we want when the claim is "the model (almost) never invents pay". Each
    tail gets alpha/2, so for 0 of n the upper bound is 1 - (alpha/2)**(1/n), e.g. 3.6%
    for n = 100 (a bit above the rule of three's 3%, which is one-sided).
    """
    if n < 0 or not 0 <= successes <= n:
        raise ValueError(f"need 0 <= successes <= n, got {successes} of {n}")
    if not 0.0 < alpha < 1.0:
        raise ValueError(f"alpha must be in (0, 1), got {alpha}")
    if n == 0:
        return 0.0, 1.0  # no data: every rate is possible
    tail = alpha / 2
    if successes == 0:
        low = 0.0
        high = 1.0 - tail ** (1.0 / n)  # closed form of the general case below
    elif successes == n:
        low = tail ** (1.0 / n)
        high = 1.0
    else:
        # Upper: the largest p for which seeing <= successes is still plausible.
        high = _solve_decreasing(lambda p: _binom_cdf(successes, n, p), tail)
        # Lower: the smallest p for which seeing >= successes is still plausible;
        # P(X >= s) = 1 - cdf(s - 1) is increasing in p, so solve cdf(s - 1) = 1 - tail.
        low = _solve_decreasing(lambda p: _binom_cdf(successes - 1, n, p), 1 - tail)
    return low, high


def proportion_ci(outcomes: Sequence[float], *, alpha: float = DEFAULT_ALPHA) -> MetricValue:
    """Mean of 0/1 outcomes with its Clopper-Pearson interval. `n` = len(outcomes)."""
    n = len(outcomes)
    if n == 0:
        return MetricValue(value=None, ci_low=None, ci_high=None, n=0)
    if any(o not in (0.0, 1.0) for o in outcomes):
        raise ValueError("proportion_ci needs 0/1 outcomes; use bootstrap_ci otherwise")
    successes = int(sum(outcomes))
    low, high = clopper_pearson(successes, n, alpha=alpha)
    return MetricValue(value=successes / n, ci_low=low, ci_high=high, n=n)


def rule_of_three_upper(n: int) -> float:
    """Quick one-sided 95% upper bound on a rate when 0 of n were observed: 3 / n.

    It comes from solving (1 - p)**n = 0.05, since -ln(0.05) ~= 3. It is the number to
    quote in prose ("0 in 100 means the true rate is probably under 3%"); reports use
    `clopper_pearson`, which is exact and two-sided. With n = 0 nothing is known: 1.0.
    """
    if n < 0:
        raise ValueError(f"n must be >= 0, got {n}")
    return 1.0 if n == 0 else min(1.0, 3.0 / n)
