"""Extraction metrics: score one posting, aggregate postings, compare two runs.

Two layers, so intervals come out right:

1. `score_item` turns one (model answer, gold label) pair into raw *components*: 0/1
   outcomes, a Jaccard score, or counts such as `req_tp`, `req_fp`, `req_fn`. None means
   "not scored for this posting" (the labeler marked the field unsure, or there is nothing
   to score).
2. `aggregate` and `compare` turn components into metrics. Micro-averaged metrics
   (precision, recall, F1) are recomputed from summed counts inside *every* bootstrap
   resample. Averaging per-posting precisions instead would weigh a posting with one
   skill the same as one with twelve, and storing only the final ratio would make the
   resampled interval wrong.

Metric names are a public contract: `evals/thresholds.toml` and the CI gate refer to
them. Add new ones freely; never rename one.

Metrics (definition; unit of n; why):

    track_jaccard               mean |P & G| / |P or G| of the track sets; postings.
                                Track is a list: [platform] vs [platform, product]
                                deserves partial credit.
    seniority_accuracy          pred == gold (gold may be unknown); postings. DESIGN §6
                                target >= 0.85.
    years_min_accuracy          pred == gold, None == None counts; postings.
    remote_accuracy             pred == gold; postings. DESIGN §6 target >= 0.95.
    visa_accuracy               pred == gold; postings. A wrong "yes" misleads anyone
                                who needs sponsorship.
    locations_f1                micro F1 over normalized location strings; postings
                                with a pred or gold location. Pay and filters hang off
                                locations.
    salary_range_precision      matched pred ranges / pred ranges; postings with a pred
                                range. Per range, so a wrong city can't hide (D-003).
    salary_range_recall         matched gold ranges / gold ranges; postings with a gold
                                range. Missing ranges count.
    invented_salary_rate        pred states pay where gold has none; postings whose gold
                                has no pay. DESIGN §6: 0 observed, ci_high = the exact
                                95% upper bound.
    required_skill_precision,   micro over taxonomy codes; postings with a pred (resp.
    required_skill_recall       gold) code. Precision matters more: a false "requires X"
                                misleads the gap analysis.
    preferred_skill_precision,  same for the preferred list.
    preferred_skill_recall
    unknown_rate_seniority,     pred is unknown where gold is known; postings with a
    unknown_rate_remote,        known gold value and a pred. Unknown passes the filters,
    unknown_rate_track          so abstaining must not look safe.
    extraction_failed_rate      no valid PostingFacts came back; all postings.
    ats_salary_range_recall     ATS ranges matched by the model's own ranges on
                                currency, pay_type and min/max only, location IGNORED
                                (unlike the hand-labeled salary metrics): Ashby tier
                                titles like "L5 • Senior" or "Zone A" are not places.
                                Postings with an ATS pay auto label. A much bigger pay
                                check than the hand labels.
    ats_remote_accuracy         pred == ATS workplace type; postings with an ATS remote
                                auto label.

Unit of n: for 0/1 and mean metrics it is the postings scored; for ratio metrics it is
the postings that add to the denominator (a posting with no predicted range says
nothing about range precision). The bootstrap resamples those postings, never single
ranges or skills, because a posting's ranges are correlated.

Intervals: 0/1 metrics (accuracies, rates) use the exact Clopper-Pearson interval,
because the percentile bootstrap collapses to [p, p] at 0% or 100% observed, exactly
where the gate's claims live ("0 invented salaries"). Everything else uses the
percentile bootstrap. `compare` uses the paired bootstrap for all metrics.

Scoring rules worth knowing:

- Unsure: a field in `gold.unsure` gives None for all its components, so it is out of
  every metric for that posting. ATS metrics ignore `unsure`: their truth is the ATS.
- Extraction failed (pred is None): wrong wherever the gold required a value (seniority
  known, years stated, pay stated, ...): accuracy 0, recall counts the gold items as
  missed. Where the right answer was "unknown"/"unstated"/none, nothing is scored (a
  failure neither abstained correctly nor invented anything). Unknown-rates skip it too:
  failures are counted once, in extraction_failed_rate, not again as "abstained".
- Salary ranges match when currency and pay_type agree, min and max are each within the
  tolerance, and the normalized locations agree. A gold range with location "" (the
  posting ties the range to no place) matches predicted ranges at any location, all of
  them: the prompt repeats such a range once per location, and that is correct, not
  three extra ranges. Ranges with a location are matched one-to-one (maximum matching).
- Hourly pay: the $5,000 tolerance is an annual amount. Applied to hourly figures it would
  accept $50/hr vs $4,000/hr, so hourly ranges use 5,000 / 2,080 hours (~$2.40/hr).
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from jobradar.evals.bootstrap import DEFAULT_N_BOOT, bootstrap_ci, paired_diff_ci, proportion_ci
from jobradar.evals.schema import (
    AutoLabel,
    EvalReport,
    GoldSalaryRange,
    LabelField,
    MetricValue,
    PostingLabel,
)
from jobradar.facts import PostingFacts, SalaryRange
from jobradar.validate import pay_tolerance

Component = float | None
Row = Mapping[str, Component]

# pay_tolerance lives in validate.py so the pipeline's ATS cross-check and the eval
# metrics share one definition of "the same pay" (hourly vs yearly tolerance).


def norm_location(location: str) -> str:
    # Same rule as validate._norm_location (private there): case- and space-insensitive.
    return " ".join(location.split()).casefold()


# --- metric definitions --------------------------------------------------------------------

Kind = Literal["mean", "proportion", "ratio"]


@dataclass(frozen=True)
class Metric:
    """How one metric is computed from per-item components.

    mean / proportion: the average of `components[0]` over postings where it is set
    (proportion = the component is 0/1, so it gets an exact interval). ratio: the sum of
    the `num` components over the sum of the `den` components, across postings; F1 is
    the ratio (tp + tp) / (tp + tp + fp + fn).
    """

    name: str
    kind: Kind
    components: tuple[str, ...]
    num: tuple[str, ...] = ()
    den: tuple[str, ...] = ()

    def scored(self, row: Row) -> bool:
        return all(row.get(c) is not None for c in self.components)

    def contributes(self, row: Row) -> bool:
        if not self.scored(row):
            return False
        return self.kind != "ratio" or _sum(row, self.den) > 0

    def statistic(self, rows: Sequence[Row]) -> float | None:
        kept = [r for r in rows if self.contributes(r)]
        if not kept:
            return None
        if self.kind == "ratio":
            den = sum(_sum(r, self.den) for r in kept)
            return sum(_sum(r, self.num) for r in kept) / den if den else None
        return sum(_get(r, self.components[0]) for r in kept) / len(kept)


def _get(row: Row, name: str) -> float:
    value = row.get(name)
    if value is None:  # callers filter with Metric.scored first
        raise KeyError(name)
    return value


def _sum(row: Row, names: Iterable[str]) -> float:
    return sum(_get(row, n) for n in names)


def _mean(name: str, component: str) -> Metric:
    return Metric(name, "mean", (component,))


def _prop(name: str, component: str) -> Metric:
    return Metric(name, "proportion", (component,))


def _precision(name: str, prefix: str) -> Metric:
    tp, fp, fn = f"{prefix}_tp", f"{prefix}_fp", f"{prefix}_fn"
    return Metric(name, "ratio", (tp, fp, fn), num=(tp,), den=(tp, fp))


def _recall(name: str, prefix: str) -> Metric:
    tp, fp, fn = f"{prefix}_tp", f"{prefix}_fp", f"{prefix}_fn"
    return Metric(name, "ratio", (tp, fp, fn), num=(tp,), den=(tp, fn))


def _f1(name: str, prefix: str) -> Metric:
    tp, fp, fn = f"{prefix}_tp", f"{prefix}_fp", f"{prefix}_fn"
    return Metric(name, "ratio", (tp, fp, fn), num=(tp, tp), den=(tp, tp, fp, fn))


def _ratio(name: str, num: str, den: str) -> Metric:
    return Metric(name, "ratio", (num, den), num=(num,), den=(den,))


METRICS: tuple[Metric, ...] = (
    _mean("track_jaccard", "track_jaccard"),
    _prop("seniority_accuracy", "seniority_correct"),
    _prop("years_min_accuracy", "years_min_correct"),
    _prop("remote_accuracy", "remote_correct"),
    _prop("visa_accuracy", "visa_correct"),
    _f1("locations_f1", "loc"),
    _ratio("salary_range_precision", "salary_pred_matched", "salary_pred_total"),
    _ratio("salary_range_recall", "salary_gold_matched", "salary_gold_total"),
    _prop("invented_salary_rate", "invented_salary"),
    _precision("required_skill_precision", "req"),
    _recall("required_skill_recall", "req"),
    _precision("preferred_skill_precision", "pref"),
    _recall("preferred_skill_recall", "pref"),
    _prop("unknown_rate_seniority", "seniority_unknown"),
    _prop("unknown_rate_remote", "remote_unknown"),
    _prop("unknown_rate_track", "track_unknown"),
    _prop("extraction_failed_rate", "extraction_failed"),
    _ratio("ats_salary_range_recall", "ats_salary_matched", "ats_salary_total"),
    _prop("ats_remote_accuracy", "ats_remote_correct"),
)
METRIC_NAMES: tuple[str, ...] = tuple(m.name for m in METRICS)

# Which components each unsure-able label field owns.
FIELD_COMPONENTS: dict[LabelField, tuple[str, ...]] = {
    "track": ("track_jaccard", "track_unknown"),
    "seniority": ("seniority_correct", "seniority_unknown"),
    "years_min": ("years_min_correct",),
    "salary": (
        "salary_pred_matched",
        "salary_pred_total",
        "salary_gold_matched",
        "salary_gold_total",
        "invented_salary",
    ),
    "locations": ("loc_tp", "loc_fp", "loc_fn"),
    "remote_policy": ("remote_correct", "remote_unknown"),
    "visa_sponsorship": ("visa_correct",),
    "required_skills": ("req_tp", "req_fp", "req_fn"),
    "preferred_skills": ("pref_tp", "pref_fp", "pref_fn"),
}
ATS_COMPONENTS = ("ats_salary_matched", "ats_salary_total", "ats_remote_correct")
COMPONENTS: tuple[str, ...] = (
    *(c for cs in FIELD_COMPONENTS.values() for c in cs),
    "extraction_failed",
    *ATS_COMPONENTS,
)


# --- per-item scoring ----------------------------------------------------------------------


def _b(flag: bool) -> float:
    return 1.0 if flag else 0.0


def _exact(pred: object | None, gold: object, no_value: object) -> Component:
    """1/0 for an exact-match field; a failed extraction is wrong only if gold has a value."""
    if pred is None:
        return None if gold == no_value else 0.0
    return _b(pred == gold)


def _unknown(pred: object | None, gold: object, no_value: object) -> Component:
    """1 if the model abstained where the gold is known; None where gold is unknown."""
    if pred is None or gold == no_value:
        return None
    return _b(pred == no_value)


def _set_counts(pred: Iterable[str] | None, gold: Iterable[str]) -> tuple[float, float, float]:
    p, g = set(pred or ()), set(gold)
    return float(len(p & g)), float(len(p - g)), float(len(g - p))


def _counts(prefix: str, pred: Iterable[str] | None, gold: Iterable[str]) -> dict[str, Component]:
    tp, fp, fn = _set_counts(pred, gold)
    return {f"{prefix}_tp": tp, f"{prefix}_fp": fp, f"{prefix}_fn": fn}


def _track(pred: PostingFacts | None, gold: list[str]) -> dict[str, Component]:
    g = set(gold)
    gold_known = bool(g) and "unknown" not in g
    if not g:  # an empty gold track is a labeling error, not a score
        return {"track_jaccard": None, "track_unknown": None}
    if pred is None:
        return {"track_jaccard": 0.0 if gold_known else None, "track_unknown": None}
    p = set(pred.track.value)
    # An empty predicted list passes the track filter just like "unknown" does.
    pred_unknown = not p or "unknown" in p
    return {
        "track_jaccard": len(p & g) / len(p | g),
        "track_unknown": _b(pred_unknown) if gold_known else None,
    }


def _amounts_agree(pred: SalaryRange | GoldSalaryRange, gold: GoldSalaryRange) -> bool:
    tol = pay_tolerance(gold.pay_type)
    return (
        pred.currency.upper() == gold.currency.upper()
        and pred.pay_type == gold.pay_type
        and abs(pred.min - gold.min) <= tol
        and abs(pred.max - gold.max) <= tol
    )


def _range_matches(pred: SalaryRange, gold: GoldSalaryRange) -> bool:
    return norm_location(pred.location) == norm_location(gold.location) and _amounts_agree(
        pred, gold
    )


def _max_matching(edges: list[list[int]], n_right: int) -> set[int]:
    """Left nodes used by a maximum one-to-one matching (Kuhn's augmenting paths).

    Greedy matching can undercount: if pred A fits gold 1 or 2 and pred B fits only
    gold 1, greedy may give A gold 1 and leave B unmatched. Lists are a few ranges long,
    so the worst case (quadratic in edges) does not matter."""
    owner: list[int | None] = [None] * n_right

    def augment(left: int, seen: set[int]) -> bool:
        for right in edges[left]:
            if right in seen:
                continue
            seen.add(right)
            current = owner[right]
            if current is None or augment(current, seen):
                owner[right] = left
                return True
        return False

    for left in range(len(edges)):
        augment(left, set())
    return {o for o in owner if o is not None}


@dataclass(frozen=True)
class RangeMatch:
    pred_matched: int
    pred_total: int
    gold_matched: int
    gold_total: int


def match_ranges(pred: Sequence[SalaryRange], gold: Sequence[GoldSalaryRange]) -> RangeMatch:
    """Count predicted ranges that match some gold range, and gold ranges matched.

    Gold ranges with a location are matched one-to-one first, so a city-specific range
    is never "used up" by the place-less rule. Then every leftover predicted range that
    agrees with a place-less gold range (location "") counts as matched, and a place-less
    gold range is matched when any predicted range agrees with it.
    """
    placed = [g for g in gold if norm_location(g.location)]
    placeless = [g for g in gold if not norm_location(g.location)]
    edges = [[j for j, g in enumerate(placed) if _range_matches(p, g)] for p in pred]
    matched_pred = _max_matching(edges, len(placed))
    owner_count = len(matched_pred)
    extra = sum(
        1
        for i, p in enumerate(pred)
        if i not in matched_pred and any(_amounts_agree(p, g) for g in placeless)
    )
    placeless_hit = sum(1 for g in placeless if any(_amounts_agree(p, g) for p in pred))
    return RangeMatch(
        pred_matched=owner_count + extra,
        pred_total=len(pred),
        gold_matched=owner_count + placeless_hit,
        gold_total=len(gold),
    )


def _salary(pred: PostingFacts | None, gold: list[GoldSalaryRange]) -> dict[str, Component]:
    pred_ranges = pred.salary.ranges if pred is not None else []
    m = match_ranges(pred_ranges, gold)
    if gold:
        invented: Component = None  # pay was stated; wrong numbers are a precision error
    elif pred is None:
        invented = None  # a failure invented nothing; counted in extraction_failed_rate
    else:
        invented = _b(bool(pred_ranges))
    return {
        "salary_pred_matched": float(m.pred_matched),
        "salary_pred_total": float(m.pred_total),
        "salary_gold_matched": float(m.gold_matched),
        "salary_gold_total": float(m.gold_total),
        "invented_salary": invented,
    }


def _ats(
    pred: PostingFacts | None, auto: AutoLabel | None, gold: PostingLabel
) -> dict[str, Component]:
    out: dict[str, Component] = dict.fromkeys(ATS_COMPONENTS)
    # A stale auto label describes other text: no ground truth rather than wrong truth.
    if auto is None or auto.content_hash != gold.content_hash:
        return out
    if auto.salary_ranges is not None:
        # Ashby keeps the tier title as `location`, and tiers are often levels or zones
        # ("L5 • Senior", "Zone A"), not places, so a location mismatch there is not an
        # extraction error. Like validate.decide_pay, ignore location: blanking it makes
        # every ATS range place-less, matched on currency, pay_type and amounts only.
        ats_ranges = [r.model_copy(update={"location": ""}) for r in auto.salary_ranges]
        m = match_ranges(pred.salary.ranges if pred is not None else [], ats_ranges)
        out["ats_salary_matched"] = float(m.gold_matched)
        out["ats_salary_total"] = float(m.gold_total)
    if auto.remote_policy is not None:
        out["ats_remote_correct"] = (
            0.0 if pred is None else _b(pred.remote_policy.value == auto.remote_policy)
        )
    return out


def score_item(
    pred: PostingFacts | None, gold: PostingLabel, *, auto: AutoLabel | None
) -> dict[str, float | None]:
    """Per-posting components (see the module docstring). Every name in COMPONENTS is
    present, so reports have a stable shape; None = not scored for this posting."""
    p = pred
    seniority = None if p is None else p.seniority.value
    remote = None if p is None else p.remote_policy.value
    visa = None if p is None else p.visa_sponsorship.value
    req = None if p is None else [s.code for s in p.required_skills]
    pref = None if p is None else [s.code for s in p.preferred_skills]
    locs = None if p is None else [norm_location(x) for x in p.locations.value]
    row: dict[str, Component] = {
        **_track(p, list(gold.track)),
        "seniority_correct": _exact(seniority, gold.seniority, "unknown"),
        "seniority_unknown": _unknown(seniority, gold.seniority, "unknown"),
        "years_min_correct": _years(p, gold.years_min),
        "remote_correct": _exact(remote, gold.remote_policy, "unknown"),
        "remote_unknown": _unknown(remote, gold.remote_policy, "unknown"),
        "visa_correct": _exact(visa, gold.visa_sponsorship, "unstated"),
        **_counts("loc", locs, (norm_location(x) for x in gold.locations)),
        **_salary(p, list(gold.salary_ranges)),
        **_counts("req", req, gold.required_skills),
        **_counts("pref", pref, gold.preferred_skills),
        "extraction_failed": _b(p is None),
        **_ats(p, auto, gold),
    }
    for field in gold.unsure:
        for component in FIELD_COMPONENTS[field]:
            row[component] = None
    return row


def _years(pred: PostingFacts | None, gold: int | None) -> Component:
    # Not `_exact`: pred.years_min.value is legitimately None, so None can't mean "failed".
    if pred is None:
        return None if gold is None else 0.0
    return _b(pred.years_min.value == gold)


# --- aggregation ---------------------------------------------------------------------------


def _one(metric: Metric, rows: Sequence[Row], *, n_boot: int, seed: int) -> MetricValue:
    kept = [r for r in rows if metric.contributes(r)]
    if metric.kind == "proportion":
        return proportion_ci([_get(r, metric.components[0]) for r in kept])
    return bootstrap_ci(kept, metric.statistic, n_boot=n_boot, seed=seed)


def aggregate(
    per_item: Mapping[str, Mapping[str, float | None]],
    *,
    n_boot: int = DEFAULT_N_BOOT,
    seed: int = 0,
) -> dict[str, MetricValue]:
    """Every metric in METRICS, with its 95% interval. A metric with nothing to score
    (e.g. ATS metrics without auto labels) is present with value None and n 0, so the
    report always has the same keys."""
    rows = [per_item[k] for k in sorted(per_item)]  # key order fixes the bootstrap draws
    return {m.name: _one(m, rows, n_boot=n_boot, seed=seed) for m in METRICS}


def compare(
    base: EvalReport,
    cand: EvalReport,
    *,
    n_boot: int = DEFAULT_N_BOOT,
    seed: int = 0,
) -> dict[str, MetricValue]:
    """cand - base for every metric, paired over the postings both reports scored.

    Per CLAUDE.md, only call a change an improvement (or a regression) when the whole
    interval is on one side of 0. Comparing different splits is refused: dev and holdout
    are different postings, so "paired" would be meaningless.
    """
    if base.split != cand.split:
        raise ValueError(f"cannot compare a {base.split} report with a {cand.split} report")
    return {
        m.name: paired_diff_ci(base.per_item, cand.per_item, m.statistic, n_boot=n_boot, seed=seed)
        for m in METRICS
    }


MetricStatistic = Callable[[Sequence[Row]], float | None]


def statistic_for(name: str) -> MetricStatistic:
    """The statistic behind a metric name, for callers that bootstrap their own subsets."""
    for m in METRICS:
        if m.name == name:
            return m.statistic
    raise KeyError(name)
