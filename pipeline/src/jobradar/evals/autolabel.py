"""Labels taken from structured ATS fields instead of a person (PLAN M3, DESIGN §5).

Why bother when people label the golden set anyway: ATS pay is structured data the
employer typed in, and the extraction model never sees it (render.ats_hints_from_raw
leaves compensation out on purpose), so it is an *independent* answer for the pay
field on thousands of postings, not just the ~200 a person labels. That turns "is
pay extraction right?" from a 200-item question into a several-thousand-item one.

The rule for every mapping below: label only what the ATS states unambiguously, and
when in doubt return None ("no ATS ground truth"). A wrong auto label is worse than
none, because it quietly scores the model against a wrong answer.

Source mappings
---------------

| Field         | ATS    | Source                                                 | Label     |
|---------------|--------|--------------------------------------------------------|-----------|
| salary_ranges | ashby  | compensation.compensationTiers[*].components[*] with   | one range |
|               |        | compensationType "Salary" (via validate.ats_salary_    | per tier  |
|               |        | ranges); tier title becomes `location` ("" if none)    |           |
| salary_ranges | lever  | salaryRange {min, max, currency, interval}             | location ""|
| remote_policy | ashby  | workplaceType "Remote" (and isRemote not false)        | remote    |
|               |        | workplaceType "Hybrid", no location mentions remote    | hybrid    |
| remote_policy | lever  | workplaceType "remote"                                 | remote    |
|               |        | workplaceType "hybrid", no location mentions remote    | hybrid    |

Cases deliberately NOT auto-labeled (each returns None for that field)
---------------------------------------------------------------------

- Greenhouse: its public API has no structured pay or workplace field.
- No ATS pay is never "the posting has no pay". Ashby sends an empty compensation
  object when pay is hidden, and the text may still state pay (459 Ashby postings in
  the dev DB have pay only in text), so absence is "unknown", not "none".
- An Ashby posting where any Salary component can't be converted (monthly or one-time
  interval, missing min/max): the remaining ranges would be an incomplete answer, and
  a recall metric over them would look better than it is.
- Non-salary components (equity, bonus, commission): PayType has no slot for them and
  validate.ats_salary_ranges already ignores them, the same way the product does.
- ATS "OnSite"/"onsite": measured on the dev DB, employers pick it for hybrid offices
  too (e.g. "in office Monday to Thursday" under OnSite; 33 of 141 Lever onsite
  postings say hybrid in the text). The labeling rule says the description wins, so
  this field is not ground truth for onsite.
- "Hybrid" when any location string mentions remote ("United States - 100% Remote"):
  the labeling rule takes the most flexible option offered, which may be remote.
- Ashby "Remote" with isRemote = false: the payload contradicts itself.
- Any other or missing workplaceType value.

Known limitation: unlike pay, the workplace field IS shown to the model as a hint
(paragraph 0), so remote auto labels measure "follows the hint where the hint is
right" more than independent accuracy. The human golden labels are the real check.
"""

import argparse
import sys
from collections.abc import Mapping, Sequence
from typing import Any

import psycopg

from jobradar.db import connect
from jobradar.evals import paths
from jobradar.evals.io import write_jsonl
from jobradar.evals.schema import AutoLabel, GoldSalaryRange, Snapshot
from jobradar.facts import RemotePolicy
from jobradar.validate import ats_salary_ranges

AUTO_LABELS_ALL_NAME = "auto_labels_all.jsonl"

_ASHBY_REMOTE: dict[str, RemotePolicy] = {"Remote": "remote", "Hybrid": "hybrid"}
_LEVER_REMOTE: dict[str, RemotePolicy] = {"remote": "remote", "hybrid": "hybrid"}


def _ashby_salary_components(comp: Mapping[str, Any]) -> int:
    """How many Salary components the payload has, counted where ats_salary_ranges
    reads them (tiers if any, else the summary), so the two counts are comparable."""
    tiers = comp.get("compensationTiers")
    if isinstance(tiers, list) and tiers:
        components = [c for t in tiers if isinstance(t, dict) for c in (t.get("components") or [])]
    else:
        summary = comp.get("summaryComponents")
        components = summary if isinstance(summary, list) else []
    return sum(
        1 for c in components if isinstance(c, dict) and c.get("compensationType") == "Salary"
    )


def ats_pay_label(ats: str, ats_compensation: object) -> tuple[list[GoldSalaryRange], str] | None:
    """(ranges, source) when the ATS publishes complete, usable pay; else None."""
    if not isinstance(ats_compensation, dict):
        return None
    ranges = ats_salary_ranges(ats, ats_compensation)
    if not ranges:
        return None
    if ats == "ashby" and len(ranges) != _ashby_salary_components(ats_compensation):
        return None  # some Salary component was unusable: the label would be incomplete
    gold = [GoldSalaryRange.model_validate(r.model_dump()) for r in ranges]
    source = "ashby.compensation" if ats == "ashby" else "lever.salaryRange"
    return gold, source


def _mentions_remote(locations: Sequence[str]) -> bool:
    return any("remote" in loc.casefold() for loc in locations)


def ats_remote_label(
    ats: str, ats_raw: Mapping[str, Any], locations: Sequence[str]
) -> tuple[RemotePolicy, str] | None:
    """(policy, source) when the ATS workplace field is unambiguous; else None."""
    workplace = ats_raw.get("workplaceType")
    if not isinstance(workplace, str):
        return None
    if ats == "ashby":
        policy = _ASHBY_REMOTE.get(workplace)
        if policy == "remote" and ats_raw.get("isRemote") is False:
            return None
    elif ats == "lever":
        policy = _LEVER_REMOTE.get(workplace)
    else:
        return None
    if policy is None or (policy == "hybrid" and _mentions_remote(locations)):
        return None
    return policy, f"{ats}.workplaceType"


def auto_label_fields(
    *,
    key: str,
    content_hash: str,
    ats: str,
    ats_compensation: object,
    ats_raw: Mapping[str, Any],
    locations: Sequence[str],
) -> AutoLabel | None:
    """The AutoLabel for one posting, or None when the ATS gives no ground truth.

    Takes plain fields (not a Snapshot) so `--all` can label every posting straight
    from the database without building snapshots it doesn't need.
    """
    pay = ats_pay_label(ats, ats_compensation)
    remote = ats_remote_label(ats, ats_raw, locations)
    if pay is None and remote is None:
        return None
    # One `source` field on AutoLabel, so several sources are joined with "+".
    sources = [s for s in (pay and pay[1], remote and remote[1]) if s]
    return AutoLabel(
        key=key,
        content_hash=content_hash,
        source="+".join(sources),
        salary_ranges=pay[0] if pay else None,
        remote_policy=remote[0] if remote else None,
    )


def auto_label(snapshot: Snapshot) -> AutoLabel | None:
    return auto_label_fields(
        key=snapshot.key,
        content_hash=snapshot.content_hash,
        ats=snapshot.ats,
        ats_compensation=snapshot.ats_compensation,
        ats_raw=snapshot.ats_raw,
        locations=snapshot.locations,
    )


# Every posting whose stored facts are ok and fresh (extracted from the current text),
# open or closed: closed postings still have valid facts to score, and more items is
# the whole point of this set. Greenhouse is skipped in SQL since it never has labels.
_ALL_SQL = """
    SELECT b.ats || ':' || b.board_token || ':' || p.external_id,
           p.content_hash, b.ats, p.ats_compensation, p.ats_raw, p.locations_raw
    FROM postings p
    JOIN boards b ON b.id = p.board_id
    JOIN posting_facts f ON f.posting_id = p.id
    WHERE f.status = 'ok' AND f.content_hash = p.content_hash AND b.ats <> 'greenhouse'
    ORDER BY 1
"""


def load_all_auto_labels(conn: psycopg.Connection[Any]) -> list[AutoLabel]:
    labels: list[AutoLabel] = []
    for key, content_hash, ats, comp, raw, locations in conn.execute(_ALL_SQL):
        lab = auto_label_fields(
            key=key,
            content_hash=content_hash,
            ats=ats,
            ats_compensation=comp,
            ats_raw=raw if isinstance(raw, dict) else {},
            locations=locations or [],
        )
        if lab is not None:
            labels.append(lab)
    return labels


def write_all_auto_labels(conn: psycopg.Connection[Any]) -> int:
    """Write evals/private/auto_labels_all.jsonl. Private (gitignored) not because it
    holds text (it doesn't) but because it isn't the golden set: keeping it out of
    evals/data/ means nothing mistakes it for the committed, versioned eval data."""
    labels = load_all_auto_labels(conn)
    write_jsonl(paths.PRIVATE / AUTO_LABELS_ALL_NAME, labels)
    return len(labels)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m jobradar.evals.autolabel",
        description="Write ATS auto labels for every ok posting (a large pay eval set).",
    )
    parser.add_argument("--all", action="store_true", required=True, help="label all postings")
    parser.parse_args(argv)
    with connect() as conn:
        labels = load_all_auto_labels(conn)
    write_jsonl(paths.PRIVATE / AUTO_LABELS_ALL_NAME, labels)
    pay = sum(1 for lab in labels if lab.salary_ranges is not None)
    remote = sum(1 for lab in labels if lab.remote_policy is not None)
    print(
        f"wrote {len(labels)} auto labels ({pay} with pay, {remote} with remote policy) "
        f"to {paths.PRIVATE / AUTO_LABELS_ALL_NAME}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
