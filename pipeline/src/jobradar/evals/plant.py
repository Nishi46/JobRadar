"""Planted unfaithful why-notes: known negatives for calibrating the judge (D-052).

`python -m jobradar.evals.plant --run-id N [--run-id M] --per-run K` (`make plant`) picks
K notes per match run in a fixed shuffle and asks a model to change exactly one claim
about the job so the cited text no longer supports it. The edited copy is stored in
evals/private/planted_notes.jsonl under the key `<run>:<posting>:p<N>`, never in the
`matches` table, so the product never sees it.

Why: kappa needs negatives. Real re-rank notes are almost all faithful (3 of 60, D-050),
so one note flipping swings kappa by 0.2-0.4. Plants supply enough unfaithful notes for
the interval to mean something.

Design choices:

- **Written by the re-ranker's family (OpenAI), not the judge's (Claude).** A plant
  should look like a real re-rank mistake, and a Claude judge shouldn't be grading
  Claude's own phrasing.
- **The model returns a span and a replacement; code applies them.** The span must occur
  exactly once in the note, so a plant differs from its original by exactly one edit and
  can't quietly rewrite the rest of the note.
- **Labeled blind, mixed into the queue.** In the labeling tool a planted posting shows
  only its planted copy (`label_queue`): seeing the original beside it would give the
  plant away. The person's label is what counts for calibration. A plant is *meant* to
  be unfaithful, but an edit can miss (a paraphrase that keeps the meaning), so the
  intent is kept only as a check.
- **A plant is tied to the posting text it was made on** (`content_hash`). If the
  posting changes, the plant is dropped, like the judge drops edited notes.
"""

import argparse
import hashlib
import logging
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import psycopg
from pydantic import BaseModel, ConfigDict

from jobradar.evals import paths
from jobradar.evals.io import read_jsonl, upsert_jsonl
from jobradar.evals.judge import NoteToJudge, judge_key, render_judge_input
from jobradar.llm.base import LLMCall, Provider
from jobradar.llm_runs import annotate_run, record_run
from jobradar.prompts import Prompt, load_prompt
from jobradar.tracing import llm_span

log = logging.getLogger(__name__)

PROMPT_NAME = "plant_unfaithful"
PLANTED_PATH = paths.PRIVATE / "planted_notes.jsonl"

PlantKind = Literal[
    "requirement_strength", "skill", "years", "level", "remote", "location", "pay", "role_type"
]


class PlantOutput(BaseModel):
    """The schema the planting model must return (strict structured outputs)."""

    kind: PlantKind
    original_span: str
    replacement: str
    explanation: str


class PlantedNote(BaseModel):
    """One planted copy of a real note. `why` is the edited note."""

    model_config = ConfigDict(extra="forbid")

    key: str  # judge_key(match_run_id, posting_id, plant)
    match_run_id: int
    posting_id: int
    plant: int
    content_hash: str
    kind: PlantKind
    original_span: str
    replacement: str
    explanation: str
    why: str
    prompt_name: str
    prompt_version: int
    model: str
    llm_run_id: int | None
    created_at: datetime


def read_planted(path: Path = PLANTED_PATH) -> dict[str, PlantedNote]:
    return read_jsonl(path, PlantedNote)


# --- the edit --------------------------------------------------------------------------


def apply_edit(why: str, out: PlantOutput) -> tuple[str | None, str | None]:
    """(edited note, None) or (None, problem). Problems never quote the note, which
    talks about the user (D-020)."""
    span, new = out.original_span, out.replacement
    if not span.strip():
        return None, "empty span"
    if not new.strip():
        return None, "empty replacement"
    if new == span:
        return None, "replacement equals the span"
    count = why.count(span)
    if count == 0:
        return None, "span not found in the note"
    if count > 1:
        return None, f"span occurs {count} times in the note"
    return why.replace(span, new, 1), None


def build_call(prompt: Prompt, note: NoteToJudge) -> LLMCall:
    # The same posting block the judge sees, so the edit is unsupported by exactly
    # the text the judge and the labeler read.
    system, user = prompt.render(**render_judge_input(note))
    return LLMCall(
        purpose="plant",
        prompt_name=prompt.name,
        prompt_version=prompt.version,
        provider=prompt.provider,  # type: ignore[arg-type]  # prompts.py validates it
        model=prompt.model,
        system=system,
        user=user,
        max_tokens=prompt.max_tokens,
        effort=prompt.effort,
        sensitive=True,  # the note talks about the user (D-020)
    )


@dataclass
class PlantOutcome:
    planted: PlantedNote | None
    outcome: str  # llm outcome, or "invalid" when the edit can't be applied
    cost_usd: float | None
    problem: str | None = None


def plant_note(
    provider: Provider,
    prompt: Prompt,
    note: NoteToJudge,
    *,
    plant: int,
    conn: psycopg.Connection[Any] | None = None,
) -> PlantOutcome:
    """Plant one edit in `note`. Recorded in llm_runs (purpose `plant`) before
    validation, the same order as the judge and extraction (D-009)."""
    call = build_call(prompt, note)
    with llm_span(call) as span:
        result = provider.complete(call, PlantOutput)
        span.set_result(result)
    run_id: int | None = None
    if conn is not None:
        run_id = record_run(
            conn,
            call,
            result,
            posting_id=note.posting_id,
            match_run_id=note.match_run_id,
            trace_id=span.trace_id,
        )
    if result.outcome != "ok" or result.parsed is None:
        return PlantOutcome(None, result.outcome, result.cost_usd, result.error)
    out = result.parsed
    edited, problem = apply_edit(note.why.strip(), out)
    if edited is None:
        if conn is not None and run_id is not None:
            annotate_run(conn, run_id, outcome="invalid", error=problem or "invalid")
        return PlantOutcome(None, "invalid", result.cost_usd, problem)
    planted = PlantedNote(
        key=judge_key(note.match_run_id, note.posting_id, plant),
        match_run_id=note.match_run_id,
        posting_id=note.posting_id,
        plant=plant,
        content_hash=note.content_hash,
        kind=out.kind,
        original_span=out.original_span,
        replacement=out.replacement,
        explanation=out.explanation.strip(),
        why=edited,
        prompt_name=prompt.name,
        prompt_version=prompt.version,
        model=result.model,
        llm_run_id=run_id,
        created_at=datetime.now(UTC),
    )
    return PlantOutcome(planted, "ok", result.cost_usd)


# --- choosing notes and building queues ------------------------------------------------


def choose_notes(
    notes: Sequence[NoteToJudge], *, per_run: int, seed: int, already: set[str]
) -> list[NoteToJudge]:
    """A fixed shuffle of each run's notes, first `per_run` not already planted.
    Seeded rather than "the top K" so plants aren't all on the best matches."""

    def order(n: NoteToJudge) -> str:
        return hashlib.sha256(f"plant:{seed}:{n.key}".encode()).hexdigest()

    chosen: list[NoteToJudge] = []
    for run in sorted({n.match_run_id for n in notes}):
        run_notes = [n for n in notes if n.match_run_id == run and n.key not in already]
        chosen.extend(sorted(run_notes, key=order)[:per_run])
    return chosen


def _planted_copies(
    notes: Iterable[NoteToJudge], plants: Mapping[str, PlantedNote]
) -> dict[str, list[NoteToJudge]]:
    """Original note key -> its planted copies, skipping plants whose posting changed."""
    by_original = {n.key: n for n in notes}
    copies: dict[str, list[NoteToJudge]] = {}
    for p in sorted(plants.values(), key=lambda p: p.key):
        original = by_original.get(judge_key(p.match_run_id, p.posting_id))
        if original is None or original.content_hash != p.content_hash:
            continue
        copies.setdefault(original.key, []).append(replace(original, why=p.why, plant=p.plant))
    return copies


def with_plants(
    notes: Sequence[NoteToJudge], plants: Mapping[str, PlantedNote]
) -> list[NoteToJudge]:
    """What the judge judges: every real note, each followed by its planted copies."""
    copies = _planted_copies(notes, plants)
    return [x for n in notes for x in [n, *copies.get(n.key, [])]]


def label_queue(
    notes: Sequence[NoteToJudge], plants: Mapping[str, PlantedNote]
) -> list[NoteToJudge]:
    """What the person labels: a planted posting shows its planted copy instead of the
    original, so the two are never seen side by side."""
    copies = _planted_copies(notes, plants)
    return [x for n in notes for x in copies.get(n.key, [n])]


@dataclass
class PlantSummary:
    planted: int = 0
    failed: dict[str, int] = field(default_factory=dict)
    cost_usd: float = 0.0
    unpriced: int = 0


def run_plants(
    provider: Provider,
    prompt: Prompt,
    notes: Sequence[NoteToJudge],
    *,
    conn: psycopg.Connection[Any] | None = None,
    planted_path: Path = PLANTED_PATH,
) -> PlantSummary:
    """Plant one edit in each note; each plant is written as soon as it exists."""
    existing = read_planted(planted_path)
    summary = PlantSummary()
    for note in notes:
        taken = {p.plant for p in existing.values() if p.key.startswith(f"{note.key}:p")}
        out = plant_note(provider, prompt, note, plant=max(taken, default=0) + 1, conn=conn)
        if out.cost_usd is None:
            summary.unpriced += 1
        else:
            summary.cost_usd += out.cost_usd
        if out.planted is None:
            summary.failed[out.outcome] = summary.failed.get(out.outcome, 0) + 1
            log.warning("note %s: no plant (%s: %s)", note.key, out.outcome, out.problem)
            continue
        upsert_jsonl(planted_path, PlantedNote, out.planted)
        existing[out.planted.key] = out.planted
        summary.planted += 1
    return summary


# --- CLI -------------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> None:
    from jobradar.db import connect
    from jobradar.evals.judge import load_notes
    from jobradar.llm.registry import get_provider
    from jobradar.tracing import init_tracing

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="python -m jobradar.evals.plant")
    p.add_argument("--run-id", type=int, action="append", required=True, help="repeatable")
    p.add_argument("--per-run", type=int, required=True, help="notes to plant per run")
    p.add_argument("--seed", type=int, default=0)
    args = p.parse_args(argv)

    prompt = load_prompt(PROMPT_NAME)
    init_tracing()
    already = {judge_key(x.match_run_id, x.posting_id) for x in read_planted().values()}
    with connect(autocommit=True) as conn:
        notes, _ = load_notes(conn, args.run_id)
        chosen = choose_notes(notes, per_run=args.per_run, seed=args.seed, already=already)
        print(
            f"planting {len(chosen)} note(s) from run(s) {args.run_id} with "
            f"{prompt.name} v{prompt.version} ({prompt.model})",
            file=sys.stderr,
        )
        summary = run_plants(get_provider(prompt.provider), prompt, chosen, conn=conn)
    unpriced = f" (+{summary.unpriced} unpriced)" if summary.unpriced else ""
    print(
        f"planted {summary.planted}, failed {summary.failed or 0}, "
        f"cost ${summary.cost_usd:.4f}{unpriced}"
    )
    print(f"planted notes: {PLANTED_PATH}")


if __name__ == "__main__":
    main()
