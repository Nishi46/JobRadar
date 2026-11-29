"""Group the eval's failures so a person can read them and name the error types.

`python -m jobradar.evals.error_analysis [--prompt-version N]` (`make error-analysis`).

Reads the cached outcomes of the latest `make eval` for the prompt version (the same
cache key the runner uses, so it's exactly what was scored), compares each with its
label field by field, and writes `evals/private/error_analysis.<prompt>.v<N>.md`:

- a count table per (field, error kind), biggest first: the group to fix first;
- then every wrong field, grouped the same way, with gold vs pred and the text of the
  paragraphs the model cited, so the reason is visible without opening the posting.

The file holds posting text, so it goes to gitignored `evals/private/`. Only the dev split
is offered: reading holdout failures while iterating on a prompt is exactly how a holdout
stops being one (CLAUDE.md).

Error kinds mirror the metrics (metrics.py), so a group's size tracks the metric it
hurts: fields marked unsure are skipped, salary ranges match by the same rule, and
locations compare normalized.
"""

import argparse
import sys
from collections import Counter
from dataclasses import dataclass
from typing import Any, Literal

from jobradar.evals import io, paths
from jobradar.evals.metrics import match_ranges, norm_location
from jobradar.evals.runner import CachedOutcome, prompt_sha256, read_cached
from jobradar.evals.schema import GoldSalaryRange, PostingLabel, Snapshot
from jobradar.extract import PROMPT_NAME
from jobradar.facts import PostingFacts, SalaryRange
from jobradar.prompts import load_prompt
from jobradar.render import ats_hints_from_raw, header_paragraph

ErrorKind = Literal[
    "extraction failed",
    "wrong value",
    "unknown when known",
    "missed skill",
    "extra skill",
    "wrong range",
    "invented pay",
]

# Long paragraphs are cut: the point is to see why, not to reread the whole posting.
MAX_PARAGRAPH_CHARS = 400


@dataclass(frozen=True)
class FieldError:
    key: str
    field: str  # a PostingLabel field name, or "extraction"
    kind: ErrorKind
    gold: str
    pred: str
    evidence: tuple[int, ...]  # paragraph ids the model cited for this field


def _fmt(value: Any) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(sorted(str(v) for v in value)) + "]" if value else "[]"
    return "null" if value is None else str(value)


def _range(r: SalaryRange | GoldSalaryRange) -> str:
    return f"{r.min}-{r.max} {r.currency} {r.pay_type} @ '{r.location}'"


def _scalar(
    key: str, field: str, gold: object, pred: object, unknown: object, evidence: list[int]
) -> list[FieldError]:
    if pred == gold:
        return []
    kind: ErrorKind = "unknown when known" if pred == unknown else "wrong value"
    return [FieldError(key, field, kind, _fmt(gold), _fmt(pred), tuple(evidence))]


def _skills(
    key: str, field: str, gold: list[str], cites: list[tuple[str, int]]
) -> list[FieldError]:
    pred = {code for code, _ in cites}
    errors = []
    missed = sorted(set(gold) - pred)
    extra = sorted(pred - set(gold))
    if missed:
        errors.append(FieldError(key, field, "missed skill", _fmt(missed), _fmt(sorted(pred)), ()))
    if extra:
        cited = tuple(sorted({ev for code, ev in cites if code in extra}))
        errors.append(FieldError(key, field, "extra skill", _fmt(gold), _fmt(extra), cited))
    return errors


def _salary(key: str, gold: list[GoldSalaryRange], pred: PostingFacts) -> list[FieldError]:
    ranges = pred.salary.ranges
    evidence = (pred.salary.evidence,) if pred.salary.evidence is not None else ()
    gold_text = "; ".join(_range(r) for r in gold) or "no pay stated"
    pred_text = "; ".join(_range(r) for r in ranges) or "no ranges"
    if not gold:
        if ranges:
            return [
                FieldError(key, "salary_ranges", "invented pay", gold_text, pred_text, evidence)
            ]
        return []
    m = match_ranges(ranges, gold)
    if m.pred_matched < m.pred_total or m.gold_matched < m.gold_total:
        return [FieldError(key, "salary_ranges", "wrong range", gold_text, pred_text, evidence)]
    return []


def field_errors(
    key: str, pred: PostingFacts | None, gold: PostingLabel, issues: list[str]
) -> list[FieldError]:
    """Every wrong field of one posting. A failed extraction is ONE error (its issues
    are the detail), not one per field: the fix is the same whatever the fields were."""
    if pred is None:
        return [FieldError(key, "extraction", "extraction failed", "-", "; ".join(issues), ())]
    skip = set(gold.unsure)
    errors: list[FieldError] = []
    if "track" not in skip and set(pred.track.value) != set(gold.track):
        unknown = set(pred.track.value) == {"unknown"} and set(gold.track) != {"unknown"}
        kind: ErrorKind = "unknown when known" if unknown else "wrong value"
        errors.append(
            FieldError(
                key,
                "track",
                kind,
                _fmt(gold.track),
                _fmt(pred.track.value),
                tuple(pred.track.evidence),
            )
        )
    if "seniority" not in skip:
        errors += _scalar(
            key,
            "seniority",
            gold.seniority,
            pred.seniority.value,
            "unknown",
            pred.seniority.evidence,
        )
    if "years_min" not in skip:
        errors += _scalar(
            key, "years_min", gold.years_min, pred.years_min.value, None, pred.years_min.evidence
        )
    if "remote_policy" not in skip:
        errors += _scalar(
            key,
            "remote_policy",
            gold.remote_policy,
            pred.remote_policy.value,
            "unknown",
            pred.remote_policy.evidence,
        )
    if "visa_sponsorship" not in skip:
        errors += _scalar(
            key,
            "visa_sponsorship",
            gold.visa_sponsorship,
            pred.visa_sponsorship.value,
            "unstated",
            pred.visa_sponsorship.evidence,
        )
    if "locations" not in skip:
        g = {norm_location(x) for x in gold.locations}
        p = {norm_location(x) for x in pred.locations.value}
        if g != p:
            errors.append(
                FieldError(
                    key,
                    "locations",
                    "wrong value",
                    _fmt(sorted(g)),
                    _fmt(sorted(p)),
                    tuple(pred.locations.evidence),
                )
            )
    if "salary" not in skip:
        errors += _salary(key, list(gold.salary_ranges), pred)
    if "required_skills" not in skip:
        cites = [(s.code, s.evidence) for s in pred.required_skills]
        errors += _skills(key, "required_skills", list(gold.required_skills), cites)
    if "preferred_skills" not in skip:
        cites = [(s.code, s.evidence) for s in pred.preferred_skills]
        errors += _skills(key, "preferred_skills", list(gold.preferred_skills), cites)
    return errors


def _paragraphs(snapshot: Snapshot) -> dict[int, str]:
    """Paragraph id -> text, including the derived header [0] exactly as the model saw it."""
    header = header_paragraph(
        company=snapshot.company,
        title=snapshot.title,
        locations=list(snapshot.locations),
        departments=list(snapshot.departments),
        ats_hints=ats_hints_from_raw(snapshot.ats, snapshot.ats_raw),
    )
    texts = {int(str(p["id"])): str(p["text"]) for p in snapshot.paragraphs}
    texts[0] = str(header["text"])
    return texts


def _cut(text: str) -> str:
    return text if len(text) <= MAX_PARAGRAPH_CHARS else text[:MAX_PARAGRAPH_CHARS] + " ..."


def render(
    title: str,
    errors: list[FieldError],
    snapshots: dict[str, Snapshot],
    *,
    n_items: int,
    not_run: list[str],
) -> str:
    groups = Counter((e.field, e.kind) for e in errors)
    wrong_items = len({e.key for e in errors})
    lines = [
        f"# Error analysis: {title}",
        "",
        f"{n_items} labeled postings scored, {wrong_items} with at least one wrong field, "
        f"{len(errors)} wrong fields. Biggest group first: name the error types, then fix "
        "the biggest group.",
        "",
        "| field | error kind | count |",
        "|---|---|---|",
        *(f"| {f} | {k} | {n} |" for (f, k), n in groups.most_common()),
    ]
    if not_run:
        lines += ["", f"Not in the cache (run `make eval` first): {', '.join(not_run)}"]
    for (field, kind), n in groups.most_common():
        lines += ["", f"## {field}: {kind} ({n})"]
        for e in sorted(
            (e for e in errors if (e.field, e.kind) == (field, kind)), key=lambda e: e.key
        ):
            snap = snapshots[e.key]
            texts = _paragraphs(snap)
            lines += [
                "",
                f"### {e.key} ({snap.company}: {snap.title})",
                f"- gold: {e.gold}",
                f"- pred: {e.pred}",
            ]
            if e.evidence:
                lines.append("- cited:")
                lines += [
                    f"  - [{i}] {_cut(texts.get(i, '(no such paragraph)'))}" for i in e.evidence
                ]
            elif e.kind != "extraction failed":
                lines.append("- cited: nothing")
    return "\n".join(lines) + "\n"


def analyze(prompt_version: int | None = None) -> tuple[str, int]:
    """(path written, number of wrong fields) for the dev split."""
    prompt = load_prompt(PROMPT_NAME, prompt_version, prompts_dir=paths.PROMPTS)
    sha = prompt_sha256(prompt)
    labels = io.read_labels("dev")
    snapshots = io.read_snapshots()
    errors: list[FieldError] = []
    not_run: list[str] = []
    scored = 0
    for key in sorted(labels):
        snap = snapshots.get(key)
        outcome: CachedOutcome | None = read_cached(prompt, sha, snap) if snap else None
        if snap is None or outcome is None or snap.content_hash != labels[key].content_hash:
            not_run.append(key)
            continue
        scored += 1
        issues = [f"{i.field}: {i.message}" for i in outcome.issues]
        pred = outcome.facts if outcome.status == "ok" else None
        errors += field_errors(key, pred, labels[key], issues)
    path = paths.PRIVATE / f"error_analysis.{prompt.name}.v{prompt.version}.md"
    title = f"{prompt.name} v{prompt.version} (dev)"
    io.atomic_write_text(path, render(title, errors, snapshots, n_items=scored, not_run=not_run))
    return str(path), len(errors)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Group the dev eval's wrong fields.")
    # dev only, on purpose: see the module docstring.
    parser.add_argument("--split", choices=["dev"], default="dev")
    parser.add_argument("--prompt-version", type=int, help="default: the latest on disk")
    args = parser.parse_args(argv)
    path, n = analyze(args.prompt_version)
    print(f"wrote {path} ({n} wrong fields)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
