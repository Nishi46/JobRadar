"""The extraction eval: run the production extraction on the golden set and score it.

`python -m jobradar.evals.runner --split dev|holdout [--no-cache] [--limit N]
[--prompt-version N]` (`make eval`, `make eval-holdout`).

For each labeled posting of the split it runs `extract.extract_core` (the exact code the
worker runs, minus the database) on the gitignored snapshot of the labeled text, scores
the answer against the label with `metrics.score_item`, and writes an `EvalReport` (JSON,
numbers only) plus a Markdown summary to `evals/reports/`, then prints the paired
comparison against the baseline prompt from `thresholds.toml`.

Caching. Model calls cost money and a prompt is re-evaluated many times while labels
grow, so each posting's final outcome is cached in
`evals/cache/<prompt>.v<N>/<sha>.json`, keyed by (prompt file sha256, model, posting key,
content hash). That key is everything the outcome depends on: editing the prompt file (even
without a version bump), switching the model, or a posting's text changing all miss the
cache. Labels are NOT in the key, so relabeling or adding labels re-scores for free.
`--no-cache` ignores cached outcomes and overwrites them with fresh ones (to measure
run-to-run variance, say). An outage (api_error) is never cached and stops the run: a
partial report would quietly score a different set of postings, and everything already
cached makes the rerun cheap.

Recording. Every call goes to `llm_runs` with purpose `eval_extract` when the database
is reachable, so `make cost` shows eval spend separately from production; without a
database the run still works and says it skipped recording. Tracing works as usual.

Guards. The run refuses to start when a label's content_hash differs from its snapshot
or manifest item (the label describes text the model would not see). `--limit` is for
smoke runs: it prints the table but does not write the committed report, which must
cover every label for the CI gate to trust it.
"""

import argparse
import hashlib
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import psycopg
from pydantic import BaseModel, ConfigDict

from jobradar.evals import io, metrics, paths
from jobradar.evals.report import (
    Thresholds,
    check_regressions,
    format_comparison,
    load_thresholds,
    read_report,
    render_markdown,
    report_path,
    write_report,
)
from jobradar.evals.schema import EvalReport, GoldenItem, PostingLabel, Snapshot, Split
from jobradar.extract import (
    PROMPT_NAME,
    CallHooks,
    CallUnavailable,
    CoreOutcome,
    NoHooks,
    PostingInput,
    RunRecorder,
    extract_core,
)
from jobradar.facts import PaySource, PostingFacts, SalaryRange
from jobradar.llm.base import Provider
from jobradar.prompts import Prompt, load_prompt

# Fixed so a report is reproducible: same outputs + same labels = same intervals.
N_BOOT = 2000
SEED = 0

ProviderFactory = Callable[[str], Provider]


class CachedIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: str
    message: str


class CachedOutcome(BaseModel):
    """One posting's final extraction outcome, as cached. Posting-derived text (the
    facts, the issues) is why the cache directory is gitignored."""

    model_config = ConfigDict(extra="forbid")

    key: str
    content_hash: str
    prompt_name: str
    prompt_version: int
    prompt_sha256: str
    model: str
    status: Literal["ok", "failed"]
    facts: PostingFacts | None
    issues: list[CachedIssue]
    pay_source: PaySource | None  # None when the extraction failed
    display_salary: list[SalaryRange]
    pay_disagreement: bool
    attempts: int
    retry_reason: Literal["validation", "pay_disagreement"] | None
    cost_usd: float
    latency_ms: int
    created_at: datetime


class StaleLabelsError(Exception):
    """Labels that no longer describe the text the model would be shown."""


@dataclass(frozen=True)
class RunResult:
    report: EvalReport
    outcomes: dict[str, CachedOutcome]
    spent_usd: float  # paid in THIS run (cache misses only)
    cache_hits: int
    limited: bool  # --limit: a smoke run, not a report the gate can use


# --- helpers shared with the gate and error analysis ---------------------------------


def prompt_file(name: str, version: int) -> Path:
    return paths.PROMPTS / f"{name}.v{version}.md"


def prompt_sha256(prompt: Prompt) -> str:
    return io.sha256_file(prompt_file(prompt.name, prompt.version))


def cache_key(prompt_sha: str, model: str, key: str, content_hash: str) -> str:
    # The posting key is in there too, beyond (prompt, model, hash): the rendered header
    # also carries the company and departments, which the content hash doesn't cover
    # (D-016), so two postings with equal hashes can still see different prompts.
    # JSON, not string concatenation, so no two different tuples share a key.
    raw = json.dumps([prompt_sha, model, key, content_hash], separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def cache_path(prompt: Prompt, prompt_sha: str, snapshot: Snapshot) -> Path:
    name = cache_key(prompt_sha, prompt.model, snapshot.key, snapshot.content_hash)
    return paths.CACHE / f"{prompt.name}.v{prompt.version}" / f"{name}.json"


def read_cached(prompt: Prompt, prompt_sha: str, snapshot: Snapshot) -> CachedOutcome | None:
    path = cache_path(prompt, prompt_sha, snapshot)
    if not path.exists():
        return None
    return CachedOutcome.model_validate_json(path.read_text(encoding="utf-8"))


def snapshot_input(snapshot: Snapshot) -> PostingInput:
    """A Snapshot holds exactly what extract._LOAD_POSTING reads, so this is a rename."""
    return PostingInput(
        company=snapshot.company,
        ats=snapshot.ats,
        title=snapshot.title,
        locations=list(snapshot.locations),
        departments=list(snapshot.departments),
        paragraphs=[dict(p) for p in snapshot.paragraphs],
        ats_compensation=snapshot.ats_compensation,
        ats_raw=snapshot.ats_raw,
    )


def check_fresh(
    items: dict[str, GoldenItem], snapshots: dict[str, Snapshot], labels: dict[str, PostingLabel]
) -> list[str]:
    """Every reason a label can't be evaluated as is; [] when all are usable."""
    problems: list[str] = []
    for key in sorted(labels):
        label = labels[key]
        item = items.get(key)
        snap = snapshots.get(key)
        if item is None:
            problems.append(f"{key}: labeled but not in the manifest")
        elif label.content_hash != item.content_hash:
            problems.append(f"{key}: label hash {label.content_hash[:12]} != manifest's")
        if snap is None:
            problems.append(f"{key}: no snapshot (run `make golden-snapshot`)")
        elif snap.content_hash != label.content_hash:
            problems.append(f"{key}: snapshot hash {snap.content_hash[:12]} != label's")
    return problems


# --- running ---------------------------------------------------------------------------


def _to_cached(
    key: str, snapshot: Snapshot, prompt: Prompt, prompt_sha: str, core: CoreOutcome
) -> CachedOutcome:
    return CachedOutcome(
        key=key,
        content_hash=snapshot.content_hash,
        prompt_name=prompt.name,
        prompt_version=prompt.version,
        prompt_sha256=prompt_sha,
        model=prompt.model,
        status=core.status,
        facts=core.facts,
        issues=[CachedIssue(field=i.field, message=i.message) for i in core.issues],
        pay_source=core.pay.pay_source if core.pay is not None else None,
        display_salary=list(core.pay.display_ranges) if core.pay is not None else [],
        pay_disagreement=core.pay_disagreement,
        attempts=core.attempts,
        retry_reason=core.retry_reason,
        cost_usd=core.cost_usd,
        latency_ms=core.latency_ms,
        created_at=datetime.now(UTC),
    )


_POSTING_ID = """
    SELECT p.id FROM postings p JOIN boards b ON b.id = p.board_id
    WHERE b.ats = %s AND b.board_token = %s AND p.external_id = %s
"""


def _hooks(conn: psycopg.Connection[Any] | None, item: GoldenItem) -> CallHooks:
    """RunRecorder when there is a database (llm_runs gets the posting id if the posting
    exists there), otherwise no recording at all."""
    if conn is None:
        return NoHooks()
    row = conn.execute(_POSTING_ID, (item.ats, item.board_token, item.external_id)).fetchone()
    return RunRecorder(conn, row[0] if row else None)


def run(
    split: Split,
    *,
    prompt_version: int | None = None,
    limit: int | None = None,
    use_cache: bool = True,
    provider_factory: ProviderFactory | None = None,
    conn: psycopg.Connection[Any] | None = None,
    log: Callable[[str], None] = print,
) -> RunResult:
    """Run, score, and (unless limited) write the report. Raises StaleLabelsError,
    FileNotFoundError (no manifest) and CallUnavailable (outage; cache kept)."""
    manifest = io.read_manifest()
    if manifest is None:
        raise FileNotFoundError(f"no manifest at {paths.MANIFEST}: run `make golden-sample`")
    items = {i.key: i for i in manifest.items if i.split == split}
    labels = io.read_labels(split)
    snapshots = io.read_snapshots()
    problems = check_fresh(items, snapshots, labels)
    if problems:
        raise StaleLabelsError("\n".join(problems))
    autos = io.read_auto_labels()

    prompt = load_prompt(PROMPT_NAME, prompt_version, prompts_dir=paths.PROMPTS)
    sha = prompt_sha256(prompt)
    keys = sorted(labels)[:limit] if limit is not None else sorted(labels)

    # Built on the first cache miss only, so a fully cached rerun needs no API key.
    provider: Provider | None = None
    outcomes: dict[str, CachedOutcome] = {}
    spent = 0.0
    hits = 0
    for n, key in enumerate(keys, 1):
        snap = snapshots[key]
        cached = read_cached(prompt, sha, snap) if use_cache else None
        if cached is not None:
            outcomes[key] = cached
            hits += 1
            continue
        if provider is None:
            factory = provider_factory or _default_provider_factory()
            provider = factory(prompt.provider)
        core = extract_core(
            provider,
            snapshot_input(snap),
            prompt,
            _hooks(conn, items[key]),
            purpose="eval_extract",
        )
        outcome = _to_cached(key, snap, prompt, sha, core)
        io.atomic_write_text(
            cache_path(prompt, sha, snap), outcome.model_dump_json(indent=2) + "\n"
        )
        outcomes[key] = outcome
        spent += core.cost_usd
        log(f"[{n}/{len(keys)}] {key}: {core.status} ({core.attempts} call(s))")

    per_item = {
        key: metrics.score_item(
            outcomes[key].facts if outcomes[key].status == "ok" else None,
            labels[key],
            auto=autos.get(key),
        )
        for key in keys
    }
    report = EvalReport(
        suite="extraction",
        split=split,
        prompt_name=prompt.name,
        prompt_version=prompt.version,
        prompt_sha256=sha,
        model=prompt.model,
        manifest_sha256=io.sha256_file(paths.MANIFEST),
        labels_sha256=io.sha256_file(paths.labels_path(split)),
        created_at=datetime.now(UTC),
        n_items=len(keys),
        # What producing these outputs cost (cached ones included): the price of this
        # prompt on the golden set, which doesn't depend on how warm the cache was.
        cost_usd=sum(o.cost_usd for o in outcomes.values()),
        metrics=metrics.aggregate(per_item, n_boot=N_BOOT, seed=SEED),
        per_item=per_item,
    )
    return RunResult(report, outcomes, spent, hits, limited=limit is not None)


def _default_provider_factory() -> ProviderFactory:
    # Imported here so tests and the gate never import the SDK registry by accident.
    from jobradar.llm.registry import get_provider

    return get_provider


def baseline_comparison(report: EvalReport, th: Thresholds) -> str:
    """The paired comparison against the baseline report, as text for the terminal."""
    name, version = th.baseline_ref()
    if (name, version) == (report.prompt_name, report.prompt_version):
        return f"{name} v{version} is the baseline; nothing to compare with."
    base = read_report(report_path(report.split, name, version))
    if base is None:
        return (
            f"no baseline report for {name} v{version} on {report.split}: run "
            f'`make eval ARGS="--prompt-version {version}"` (cached outputs make it cheap).'
        )
    diffs = metrics.compare(base, report, n_boot=N_BOOT, seed=SEED)
    return format_comparison(base, report, check_regressions(diffs, th))


# --- CLI -----------------------------------------------------------------------------

_HOLDOUT_WARNING = """
!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
!! HOLDOUT RUN. The holdout is for release decisions only, and only when asked.  !!
!! Never tune a prompt on what you see here: once you do, it stops being a       !!
!! holdout and its numbers stop meaning anything.                                 !!
!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
"""


def _connect_or_none() -> psycopg.Connection[Any] | None:
    from jobradar.db import connect

    try:
        conn = connect(autocommit=True)  # each llm_runs write commits on its own (D-009)
        conn.execute("SELECT 1")
        return conn
    except (RuntimeError, psycopg.OperationalError) as e:
        print(f"no database ({e}); running without llm_runs recording")
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the extraction eval on the golden set.")
    parser.add_argument("--split", choices=["dev", "holdout"], required=True)
    parser.add_argument("--no-cache", action="store_true", help="ignore and overwrite cache")
    parser.add_argument("--limit", type=int, help="smoke run on the first N labels (no report)")
    parser.add_argument("--prompt-version", type=int, help="default: the latest on disk")
    args = parser.parse_args(argv)
    split: Split = args.split
    if split == "holdout":
        print(_HOLDOUT_WARNING)

    from jobradar.tracing import init_tracing

    init_tracing()
    conn = _connect_or_none()
    try:
        result = run(
            split,
            prompt_version=args.prompt_version,
            limit=args.limit,
            use_cache=not args.no_cache,
            conn=conn,
        )
    except StaleLabelsError as e:
        print(f"refusing to run: labels don't match the snapshots/manifest:\n{e}")
        return 1
    except CallUnavailable as e:
        print(f"LLM API error, stopping (finished items are cached; rerun to resume): {e}")
        return 1
    finally:
        if conn is not None:
            conn.close()

    report = result.report
    if report.n_items == 0:
        print(f"no labels in the {split} split yet: nothing to evaluate")
        return 0
    th = load_thresholds()
    print(render_markdown(report, th))
    print(
        f"{report.n_items} items, {result.cache_hits} from cache, "
        f"spent ${result.spent_usd:.4f} this run"
    )
    if result.limited:
        print("--limit: smoke run, report NOT written (the gate needs every label scored)")
    else:
        json_path, md_path = write_report(report, th)
        print(f"wrote {json_path} and {md_path}")
    print()
    print(baseline_comparison(report, th))
    return 0


if __name__ == "__main__":
    sys.exit(main())
