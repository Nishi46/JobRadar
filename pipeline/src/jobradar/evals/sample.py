"""Draw the golden set: `python -m jobradar.evals.sample` (make golden-sample).

What this writes
----------------
- evals/data/manifest.json (committed): which postings are in the golden set, by
  stable identity (ats, board_token, external_id) plus the content_hash that was
  labeled. No text.
- evals/snapshots/postings.jsonl (gitignored): the text of each posting as sampled,
  so labeling and evals run without the DB and keep working after the posting changes.
- evals/data/auto_labels.jsonl (committed): ATS pay / remote labels (autolabel.py).

`--snapshot-only` rebuilds the snapshots for an existing manifest (a new machine, a
fresh DB) without resampling.

How the sample is drawn
-----------------------
Candidates: open postings whose stored facts are `ok` and fresh (facts.content_hash =
postings.content_hash), so every item has a model answer for exactly this text.

Strata (shares of n), on the model's *predicted* track. That is a known bias: a
posting the model wrongly calls `other` lands in the `other` stratum, so per-stratum
numbers partly reflect the model's own mistakes. The uniform `random` stratum guards
against that: it is drawn without looking at the prediction, so it alone gives an
unbiased estimate of overall accuracy.

| stratum          | share | what                                                   |
|------------------|-------|--------------------------------------------------------|
| ai_track         | 55%   | only AI tracks (platform/product/forward_deployed/      |
|                  |       | research), balanced across the four                    |
| other_track      | 20%   | exactly [other]                                        |
| unknown_or_mixed | 10%   | [unknown], or `other` mixed with an AI track: the       |
|                  |       | ambiguous cases where track labels are hardest         |
| random           | 15%   | uniform over everything not already picked             |

Within the first three strata a greedy balancer picks, one at a time, the candidate
whose ATS, stage, pay_source, company and tracks are least represented so far (ties
broken by a seeded shuffle). The real data is ~72% Ashby, ~65% `other` and has a few
very large boards, so plain random sampling would give a handful of Lever postings,
almost no `research` and one company's boilerplate repeated (the 7AI lesson). Pay
source is balanced on purpose: pay is the field users check first, and ATS pay /
pay in text / no pay fail in different ways. A hard cap (`--max-per-company`) applies
across all strata. A stratum that can't fill its quota passes the shortfall to random.

Holdout split
-------------
A posting's split is a fixed function of its key (salted sha256 < holdout_frac), not
of the seed or of what else got sampled, so re-running never moves an item between
dev and holdout, and a holdout item can't leak into dev through a redraw. Stratified
anyway: each stratum draws round(quota * frac) items from holdout-keyed candidates and
the rest from dev-keyed ones, so the holdout mirrors dev stratum by stratum.
"""

import argparse
import hashlib
import random
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg

from jobradar.db import connect
from jobradar.evals import paths
from jobradar.evals.autolabel import auto_label
from jobradar.evals.io import read_manifest, read_snapshots, write_jsonl, write_manifest
from jobradar.evals.schema import GoldenItem, Manifest, Snapshot, Split
from jobradar.roles import is_internship
from jobradar.seed import SEED_CSV, parse_seed_csv

AI_TRACKS = frozenset({"platform", "product", "forward_deployed", "research"})

# Order matters: random is drawn last, from whatever the other strata left.
STRATUM_SHARES: dict[str, float] = {
    "ai_track": 0.55,
    "other_track": 0.20,
    "unknown_or_mixed": 0.10,
    "random": 0.15,
}

# Changing the salt reshuffles every split, which would mix labeled holdout items into
# dev. It is a constant, deliberately not the seed.
_SPLIT_SALT = "jobradar-golden-split-v1"

StageMap = Mapping[tuple[str, str], str | None]


@dataclass(frozen=True)
class Candidate:
    key: str
    ats: str
    board_token: str
    external_id: str
    company: str
    stage: str | None
    content_hash: str
    tracks: tuple[str, ...]  # the model's predicted tracks
    pay_source: str  # ats | text | none


@dataclass
class SampleResult:
    items: list[GoldenItem]
    # (stratum, split, wanted, got) for strata that couldn't fill their quota
    shortfalls: list[tuple[str, Split, int, int]] = field(default_factory=list)


# --- pure sampling logic -------------------------------------------------------------


def stratum_of(tracks: Sequence[str]) -> str:
    """The stratum a posting belongs to, from the model's predicted tracks."""
    ts = set(tracks)
    if "unknown" in ts or ("other" in ts and ts & AI_TRACKS):
        return "unknown_or_mixed"
    if ts and ts <= AI_TRACKS:
        return "ai_track"
    return "other_track"


def quotas(n: int) -> dict[str, int]:
    """Items per stratum, by largest remainder so the quotas always sum to n."""
    raw = {s: share * n for s, share in STRATUM_SHARES.items()}
    out = {s: int(v) for s, v in raw.items()}
    leftover = n - sum(out.values())
    for s in sorted(raw, key=lambda s: raw[s] - out[s], reverse=True)[:leftover]:
        out[s] += 1
    return out


def split_of(key: str, holdout_frac: float) -> Split:
    digest = hashlib.sha256(f"{_SPLIT_SALT}:{key}".encode()).digest()
    u = int.from_bytes(digest[:8], "big") / 2**64  # uniform in [0, 1)
    return "holdout" if u < holdout_frac else "dev"


def _split_quotas(quota: int, holdout_frac: float) -> dict[Split, int]:
    # Holdout first (dict order is iteration order): it is the smaller draw, so the
    # shared company cap can't be used up by dev before the holdout gets its share.
    holdout = round(quota * holdout_frac)
    return {"holdout": holdout, "dev": quota - holdout}


# Each dimension maps a candidate to the values it adds to; tracks is multi-valued.
_Dim = Callable[[Candidate], Iterable[str]]
_BALANCE_DIMS: dict[str, _Dim] = {
    "ats": lambda c: (c.ats,),
    "stage": lambda c: (c.stage or "unknown",),
    "pay_source": lambda c: (c.pay_source,),
    "company": lambda c: (c.company,),
    "tracks": lambda c: c.tracks,
}


def _select_balanced(
    pool: list[Candidate], k: int, company_counts: Counter[str], max_per_company: int
) -> list[Candidate]:
    """Greedy: repeatedly take the candidate whose values are least represented.

    The score sums, per dimension, the smallest count among the candidate's values
    (so a [platform, research] posting counts as filling the rarer of the two).
    `pool` arrives in seeded-shuffle order, and the first minimum wins, so ties are
    broken randomly but reproducibly. O(k * |pool|), fine for k ~ 100, pool ~ 5000.
    """
    counts: dict[str, Counter[str]] = {d: Counter() for d in _BALANCE_DIMS}
    remaining = list(pool)
    picked: list[Candidate] = []
    while len(picked) < k:
        best_i, best_score = -1, 0
        for i, c in enumerate(remaining):
            if company_counts[c.company] >= max_per_company:
                continue
            score = sum(min(counts[d][v] for v in f(c)) for d, f in _BALANCE_DIMS.items())
            if best_i < 0 or score < best_score:
                best_i, best_score = i, score
        if best_i < 0:
            break
        c = remaining.pop(best_i)
        picked.append(c)
        company_counts[c.company] += 1
        for d, f in _BALANCE_DIMS.items():
            counts[d].update(f(c))
    return picked


def _select_random(
    pool: list[Candidate], k: int, company_counts: Counter[str], max_per_company: int
) -> list[Candidate]:
    # The pool is already shuffled; walking it in order is a uniform draw. Only the
    # company cap applies, so this stratum stays an unbiased view of the data.
    picked: list[Candidate] = []
    for c in pool:
        if len(picked) == k:
            break
        if company_counts[c.company] < max_per_company:
            picked.append(c)
            company_counts[c.company] += 1
    return picked


def _item(c: Candidate, split: Split, stratum: str) -> GoldenItem:
    return GoldenItem(
        key=c.key,
        ats=c.ats,
        board_token=c.board_token,
        external_id=c.external_id,
        company=c.company,
        stage=c.stage,
        content_hash=c.content_hash,
        split=split,
        stratum=stratum,
    )


def draw_sample(
    candidates: Iterable[Candidate],
    *,
    n: int,
    holdout_frac: float,
    seed: int,
    max_per_company: int,
) -> SampleResult:
    """The golden set: deterministic for a given candidate set and seed, whatever
    order the candidates arrive in (sorted by key before the seeded shuffle)."""
    pool = sorted(candidates, key=lambda c: c.key)
    random.Random(seed).shuffle(pool)
    split = {c.key: split_of(c.key, holdout_frac) for c in pool}

    result = SampleResult(items=[])
    company_counts: Counter[str] = Counter()
    taken: set[str] = set()
    carry: Counter[Split] = Counter()  # shortfalls handed on to the random stratum

    for stratum, quota in quotas(n).items():
        for s, k in _split_quotas(quota, holdout_frac).items():
            want = k + carry[s] if stratum == "random" else k
            eligible = [
                c
                for c in pool
                if c.key not in taken
                and split[c.key] == s
                and (stratum == "random" or stratum_of(c.tracks) == stratum)
            ]
            select = _select_random if stratum == "random" else _select_balanced
            got = select(eligible, want, company_counts, max_per_company)
            if len(got) < want:
                result.shortfalls.append((stratum, s, want, len(got)))
                if stratum != "random":
                    carry[s] += want - len(got)
            taken.update(c.key for c in got)
            result.items += [_item(c, s, stratum) for c in got]
    return result


# --- database ------------------------------------------------------------------------


def _key(ats: str, board_token: str, external_id: str) -> str:
    return f"{ats}:{board_token}:{external_id}"


def load_stages(path: Path = SEED_CSV) -> dict[tuple[str, str], str | None]:
    """Funding stage per (ats, board_token) from the seed CSV, which owns it (D16)."""
    return {(b.ats, b.board_token): b.stage for b in parse_seed_csv(path)}


_CANDIDATES_SQL = """
    SELECT b.ats, b.board_token, p.external_id, b.company, b.stage, p.content_hash,
           f.facts -> 'track' -> 'value', f.pay_source, p.title
    FROM postings p
    JOIN boards b ON b.id = p.board_id
    JOIN posting_facts f ON f.posting_id = p.id
    WHERE p.status = 'open' AND f.status = 'ok' AND f.content_hash = p.content_hash
"""


def load_candidates(conn: psycopg.Connection[Any], stages: StageMap) -> list[Candidate]:
    out: list[Candidate] = []
    rows = conn.execute(_CANDIDATES_SQL)
    for ats, token, ext, company, board_stage, chash, tracks, pay, title in rows:
        # Internships are not in the golden set at all (roles.py, LABELING decision 2).
        if is_internship(title):
            continue
        out.append(
            Candidate(
                key=_key(ats, token, ext),
                ats=ats,
                board_token=token,
                external_id=ext,
                company=company,
                # boards.stage is a copy of the CSV; it covers boards a test (or an
                # edited CSV) doesn't list.
                stage=stages.get((ats, token), board_stage),
                content_hash=chash,
                tracks=tuple(tracks) if isinstance(tracks, list) else (),
                pay_source=pay,
            )
        )
    return out


_SNAPSHOT_SQL = """
    SELECT b.ats, b.board_token, p.external_id, p.content_hash, b.company, p.title, p.url,
           p.locations_raw, p.departments, p.paragraphs, p.ats_compensation, p.ats_raw
    FROM postings p
    JOIN boards b ON b.id = p.board_id
    JOIN unnest(%s::text[], %s::text[], %s::text[]) AS k(ats, board_token, external_id)
      ON k.ats = b.ats AND k.board_token = b.board_token AND k.external_id = p.external_id
"""


def load_snapshots(
    conn: psycopg.Connection[Any], items: Sequence[GoldenItem]
) -> dict[str, Snapshot]:
    """Current DB text for each item, whatever the posting's status (a closed posting
    keeps its text and stays a valid golden item). Missing keys are simply absent."""
    params = (
        [i.ats for i in items],
        [i.board_token for i in items],
        [i.external_id for i in items],
    )
    out: dict[str, Snapshot] = {}
    for row in conn.execute(_SNAPSHOT_SQL, params):
        ats, token, ext, chash, company, title, url, locs, depts, paras, comp, raw = row
        key = _key(ats, token, ext)
        out[key] = Snapshot(
            key=key,
            content_hash=chash,
            company=company,
            ats=ats,
            title=title,
            url=url,
            locations=list(locs or []),
            departments=list(depts or []),
            paragraphs=paras,
            ats_compensation=comp,
            ats_raw=raw,
        )
    return out


# --- commands ------------------------------------------------------------------------


def _warn(message: str) -> None:
    print(f"WARNING: {message}", file=sys.stderr)


def summary_table(items: Sequence[GoldenItem], candidates: Mapping[str, Candidate]) -> str:
    """Counts per stratum, split, ATS, stage and pay_source, by split."""
    dims: dict[str, Callable[[GoldenItem], str]] = {
        "stratum": lambda i: i.stratum,
        "split": lambda i: i.split,
        "ats": lambda i: i.ats,
        "stage": lambda i: i.stage or "unknown",
        "pay_source": lambda i: candidates[i.key].pay_source if i.key in candidates else "?",
    }
    lines = [f"{'':<28}{'dev':>6}{'holdout':>9}{'total':>7}"]
    for name, f in dims.items():
        lines.append(name)
        by_value: dict[str, Counter[str]] = {}
        for i in items:
            by_value.setdefault(f(i), Counter())[i.split] += 1
        for value in sorted(by_value):
            c = by_value[value]
            lines.append(f"  {value:<26}{c['dev']:>6}{c['holdout']:>9}{c.total():>7}")
    split = Counter(i.split for i in items)
    lines.append(f"{'total':<28}{split['dev']:>6}{split['holdout']:>9}{len(items):>7}")
    return "\n".join(lines)


def run_sample(
    conn: psycopg.Connection[Any],
    *,
    n: int,
    holdout_frac: float,
    seed: int,
    max_per_company: int,
    force: bool,
    stages: StageMap | None = None,
) -> int:
    if paths.MANIFEST.exists() and not force:
        print(
            f"{paths.MANIFEST} already exists and labels refer to it. Pass --force to "
            "redraw (labels for postings that drop out of the new sample become orphans), "
            "or --snapshot-only to rebuild the snapshots.",
            file=sys.stderr,
        )
        return 1
    if force and paths.MANIFEST.exists():
        _warn(f"overwriting {paths.MANIFEST}; existing labels may no longer match it")

    candidates = load_candidates(conn, load_stages() if stages is None else stages)
    result = draw_sample(
        candidates, n=n, holdout_frac=holdout_frac, seed=seed, max_per_company=max_per_company
    )
    snapshots = load_snapshots(conn, result.items)
    for item in result.items:
        # Same connection, so normally identical; main() also uses REPEATABLE READ so
        # an ingest running meanwhile can't change the text between the two queries.
        snap = snapshots.get(item.key)
        if snap is None or snap.content_hash != item.content_hash:
            raise RuntimeError(f"{item.key}: posting changed while sampling; run again")

    write_manifest(Manifest(seed=seed, created_at=datetime.now(UTC), items=result.items))
    write_jsonl(paths.SNAPSHOTS, snapshots.values())
    autos = [a for s in snapshots.values() if (a := auto_label(s)) is not None]
    write_jsonl(paths.AUTO_LABELS, autos)

    for stratum, split, want, got in result.shortfalls:
        _warn(f"stratum {stratum}/{split}: wanted {want}, found {got}")
    print(f"{len(candidates)} candidates -> {len(result.items)} sampled (seed {seed})")
    print(summary_table(result.items, {c.key: c for c in candidates}))
    print(f"{len(autos)} auto labels; manifest {paths.MANIFEST}")
    return 0


def run_snapshot_only(conn: psycopg.Connection[Any]) -> int:
    """Rebuild snapshots for the existing manifest. Exit 1 if any item ends up with no
    snapshot at all; a changed posting only warns, since its old snapshot is kept."""
    manifest = read_manifest()
    if manifest is None:
        print(f"no manifest at {paths.MANIFEST}; run make golden-sample first", file=sys.stderr)
        return 1
    existing = read_snapshots()
    current = load_snapshots(conn, manifest.items)
    out: dict[str, Snapshot] = {}
    missing: list[str] = []
    changed = 0
    for item in manifest.items:
        old, new = existing.get(item.key), current.get(item.key)
        if new is not None and new.content_hash == item.content_hash:
            out[item.key] = new
            continue
        if new is not None:
            changed += 1
            # The label is for the manifest's text, so the old snapshot is the truth.
            # Without one, the new text is still written under its real hash, so the
            # labeling tool and the runner see the mismatch instead of a silent swap.
            _warn(
                f"{item.key}: content_hash changed since sampling "
                f"(manifest {item.content_hash[:12]}, now {new.content_hash[:12]}); "
                + ("keeping the old snapshot" if old else "NO old snapshot: writing the new text")
            )
            out[item.key] = old or new
        elif old is not None:
            _warn(f"{item.key}: posting not in the database; keeping the old snapshot")
            out[item.key] = old
        else:
            missing.append(item.key)
    write_jsonl(paths.SNAPSHOTS, out.values())
    for key in missing:
        _warn(f"{key}: not in the database and no snapshot; it cannot be labeled or evaluated")
    print(
        f"{len(out)}/{len(manifest.items)} snapshots written to {paths.SNAPSHOTS} "
        f"({changed} changed since sampling, {len(missing)} missing)"
    )
    return 1 if missing else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m jobradar.evals.sample", description="Draw the golden set."
    )
    parser.add_argument("--n", type=int, default=200)
    parser.add_argument("--holdout-frac", type=float, default=0.2)
    parser.add_argument("--seed", type=int, default=20261129)
    parser.add_argument("--max-per-company", type=int, default=4)
    parser.add_argument("--force", action="store_true", help="overwrite an existing manifest")
    parser.add_argument(
        "--snapshot-only", action="store_true", help="rebuild snapshots for the existing manifest"
    )
    args = parser.parse_args(argv)
    if not 0 <= args.holdout_frac < 1:
        parser.error("--holdout-frac must be in [0, 1)")
    with connect() as conn:
        # One consistent view: candidates and their text come from the same snapshot.
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        if args.snapshot_only:
            return run_snapshot_only(conn)
        return run_sample(
            conn,
            n=args.n,
            holdout_frac=args.holdout_frac,
            seed=args.seed,
            max_per_company=args.max_per_company,
            force=args.force,
        )


if __name__ == "__main__":
    sys.exit(main())
