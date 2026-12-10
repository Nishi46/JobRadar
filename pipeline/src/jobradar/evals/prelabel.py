"""Pre-label suggestions for the golden set: `make prelabel`.

A model drafts a label for each unlabeled dev posting; the labeling tool offers the
draft as the form's starting values once enough dev labels were made blind
(label_logic.initial_form). A suggestion is never a label: only what a person saves is
gold, and the saved label records which suggestion it started from (`prefill`).

Why a separate prompt and model (prompts/prelabel.vN.md) instead of the extractor's own
output: labels prefilled from the model under test would pull gold toward it, and every
error the labeler misses would count as a hit. A different model following
docs/LABELING.md makes different mistakes, and already applies the labeling rules that
v1 doesn't (D-033), so those errors stay visible.

Every answer goes through the same validation as a hand label (label_logic.build_label);
one that fails is dropped and that posting is labeled from a blank form. Holdout items
are never prelabeled.

    python -m jobradar.evals.prelabel                 # estimate only, no API calls
    python -m jobradar.evals.prelabel --run --limit 5 # paid calls
"""

import argparse
import logging
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from pydantic import BaseModel, ConfigDict

from jobradar.evals import io, paths
from jobradar.evals import label_logic as ll
from jobradar.evals.schema import GoldenItem, GoldSalaryRange, PostingLabel, Snapshot, Suggestion
from jobradar.facts import RemotePolicy, Seniority, Track, Visa
from jobradar.llm.base import LLMCall, Provider
from jobradar.llm.pricing import cost_usd
from jobradar.llm_runs import annotate_run, record_run
from jobradar.prompts import Prompt, load_prompt
from jobradar.render import ats_hints_from_raw, render_posting, render_taxonomy
from jobradar.tracing import llm_span

log = logging.getLogger(__name__)

PROMPT_NAME = "prelabel"
SUGGESTIONS_PATH = paths.SUGGESTIONS

# For the estimate only. Input is ~4 characters per token for English text; output is
# a guess that includes adaptive thinking, which Opus 5.5 always runs and bills as
# output. Check it against the real cost of a `--limit 5` run before a full one.
_CHARS_PER_TOKEN = 4
_OUTPUT_TOKENS_GUESS = 2_000

_POSTING_ID = """
    SELECT p.id FROM postings p JOIN boards b ON b.id = p.board_id
    WHERE b.ats = %s AND b.board_token = %s AND p.external_id = %s
"""


class PrelabelOutput(BaseModel):
    """The model's answer: exactly the label fields a person fills in, minus `unsure`."""

    model_config = ConfigDict(extra="forbid")

    track: list[Track]
    seniority: Seniority
    years_min: int | None
    salary_ranges: list[GoldSalaryRange]
    locations: list[str]
    remote_policy: RemotePolicy
    visa_sponsorship: Visa
    required_skills: list[str]
    preferred_skills: list[str]


def source(prompt: Prompt) -> str:
    return f"{prompt.name}.v{prompt.version}/{prompt.model}"


def build_call(prompt: Prompt, snapshot: Snapshot) -> LLMCall:
    # The same rendering as extraction and the labeling view: header [0], then the
    # description. ATS pay is never in it.
    system, user = prompt.render(
        posting=render_posting(
            company=snapshot.company,
            title=snapshot.title,
            locations=list(snapshot.locations),
            departments=list(snapshot.departments),
            paragraphs=[dict(p) for p in snapshot.paragraphs],
            ats_hints=ats_hints_from_raw(snapshot.ats, snapshot.ats_raw),
        ),
        taxonomy=render_taxonomy(),
    )
    return LLMCall(
        purpose="prelabel",
        prompt_name=prompt.name,
        prompt_version=prompt.version,
        provider=prompt.provider,  # type: ignore[arg-type]  # prompts.py validates it
        model=prompt.model,
        system=system,
        user=user,
        max_tokens=prompt.max_tokens,
        effort=prompt.effort,
    )


def pending(
    items: Iterable[GoldenItem],
    *,
    labels: Mapping[str, PostingLabel],
    suggestions: Mapping[str, Suggestion],
    source: str,
) -> list[GoldenItem]:
    """Dev items with no label and no suggestion from this prompt version for their
    current text, in labeling order."""
    by_key = {i.key: i for i in items if i.split == "dev"}
    out = []
    for key in ll.labeling_order(by_key.values(), "dev"):
        item = by_key[key]
        s = suggestions.get(key)
        fresh = s is not None and (s.source, s.content_hash) == (source, item.content_hash)
        if key not in labels and not fresh:
            out.append(item)
    return out


@dataclass(frozen=True)
class Outcome:
    suggestion: Suggestion | None
    outcome: str  # the llm outcome, or "invalid" when label validation rejected it
    cost_usd: float | None
    problem: str | None = None


def prelabel_one(
    provider: Provider,
    prompt: Prompt,
    item: GoldenItem,
    snapshot: Snapshot,
    *,
    now: datetime,
    conn: psycopg.Connection[Any] | None = None,
) -> Outcome:
    """One call. With `conn` it is recorded in llm_runs (purpose `prelabel`) before
    validation, and annotated if validation rejects it (same order as extraction)."""
    call = build_call(prompt, snapshot)
    with llm_span(call) as span:
        result = provider.complete(call, PrelabelOutput)
        span.set_result(result)
    run_id = None
    if conn is not None:
        row = conn.execute(_POSTING_ID, (item.ats, item.board_token, item.external_id)).fetchone()
        run_id = record_run(
            conn, call, result, posting_id=row[0] if row else None, trace_id=span.trace_id
        )
    if result.outcome != "ok" or result.parsed is None:
        return Outcome(None, result.outcome, result.cost_usd, result.error)

    src = source(prompt)
    draft = Suggestion.model_validate(
        result.parsed.model_dump()
        | {"key": item.key, "content_hash": item.content_hash, "source": src, "created_at": now}
    )
    checked = ll.build_label(
        item=item, values=ll.form_from_suggestion(draft), labeler="prelabel", now=now
    )
    if checked.label is None:
        problem = "; ".join(checked.errors)
        if conn is not None and run_id is not None:
            annotate_run(conn, run_id, outcome="invalid", error=problem)
        return Outcome(None, "invalid", result.cost_usd, problem)
    # Store the normalized values (trimmed, deduplicated, currency upper-cased), so the
    # form starts from exactly what Save would keep.
    label = checked.label
    suggestion = draft.model_copy(
        update={
            "locations": label.locations,
            "salary_ranges": label.salary_ranges,
            "required_skills": label.required_skills,
            "preferred_skills": label.preferred_skills,
            "track": label.track,
        }
    )
    return Outcome(suggestion, "ok", result.cost_usd)


@dataclass
class Summary:
    made: int = 0
    no_snapshot: int = 0
    failed: dict[str, int] = field(default_factory=dict)
    cost_usd: float = 0.0
    unpriced: int = 0


def run(
    provider: Provider,
    prompt: Prompt,
    items: Sequence[GoldenItem],
    snapshots: Mapping[str, Snapshot],
    *,
    path: Path = SUGGESTIONS_PATH,
    limit: int | None = None,
    conn: psycopg.Connection[Any] | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Summary:
    """Suggest a label for each item, at most `limit` calls (failed ones count). Each
    suggestion is written as soon as it exists, so an interrupted run keeps what it
    paid for."""
    summary = Summary()
    calls = 0
    for item in items:
        snap = snapshots.get(item.key)
        if snap is None or snap.content_hash != item.content_hash:
            summary.no_snapshot += 1
            continue
        if limit is not None and calls >= limit:
            break
        calls += 1
        out = prelabel_one(provider, prompt, item, snap, now=now(), conn=conn)
        if out.cost_usd is None:
            summary.unpriced += 1
        else:
            summary.cost_usd += out.cost_usd
        if out.suggestion is None:
            summary.failed[out.outcome] = summary.failed.get(out.outcome, 0) + 1
            log.warning("%s: no suggestion (%s: %s)", item.key, out.outcome, out.problem)
            continue
        io.upsert_jsonl(path, Suggestion, out.suggestion)
        summary.made += 1
    return summary


def estimate_usd(prompt: Prompt, snapshots: Sequence[Snapshot]) -> float | None:
    """A rough upper-ish estimate: no prompt caching, a guessed output size."""
    total = 0.0
    for snap in snapshots:
        call = build_call(prompt, snap)
        input_tokens = (len(call.system) + len(call.user)) // _CHARS_PER_TOKEN
        cost = cost_usd(prompt.model, input_tokens, _OUTPUT_TOKENS_GUESS, 0, 0)
        if cost is None:
            return None
        total += cost
    return total


# --- CLI ---------------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="python -m jobradar.evals.prelabel")
    p.add_argument("--run", action="store_true", help="make the paid calls (default: estimate)")
    p.add_argument("--limit", type=int, help="at most this many calls")
    p.add_argument("--prompt-version", type=int, help="prelabel prompt version (default latest)")
    args = p.parse_args(argv)

    try:
        prompt = load_prompt(PROMPT_NAME, args.prompt_version)
    except FileNotFoundError as e:
        sys.exit(f"{e}\nA draft in prompts/drafts/ is not used until it is moved to prompts/.")
    manifest = io.read_manifest()
    if manifest is None:
        sys.exit("no golden set: run `make golden-sample` first")
    snapshots = io.read_snapshots()
    todo = pending(
        manifest.items,
        labels=io.read_labels("dev"),
        suggestions=io.read_suggestions(),
        source=source(prompt),
    )
    if args.limit is not None:
        todo = todo[: args.limit]
    usable = [snapshots[i.key] for i in todo if i.key in snapshots]
    estimate = estimate_usd(prompt, usable)
    shown = "unknown (no price for this model)" if estimate is None else f"~${estimate:.2f}"
    print(f"{len(todo)} dev posting(s) to prelabel with {source(prompt)}: {shown}")
    if not args.run:
        print("estimate only; add --run to make the calls")
        return

    from jobradar.db import connect
    from jobradar.llm.registry import get_provider
    from jobradar.tracing import init_tracing

    init_tracing()
    with connect(autocommit=True) as conn:
        summary = run(get_provider(prompt.provider), prompt, todo, snapshots, conn=conn)
    unpriced = f" (+{summary.unpriced} unpriced)" if summary.unpriced else ""
    print(
        f"made {summary.made}, failed {summary.failed or 0}, no snapshot {summary.no_snapshot}, "
        f"cost ${summary.cost_usd:.4f}{unpriced}"
    )
    print(f"suggestions: {SUGGESTIONS_PATH}")


if __name__ == "__main__":
    main()
