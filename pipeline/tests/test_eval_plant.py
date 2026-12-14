"""Planted unfaithful notes: validating the model's edit, choosing notes, the label queue.

Everything is synthetic and the provider is fake: no paid calls.
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest

from extract_fakes import FakeProvider, llm_result, make_board, make_posting, scalar
from jobradar.evals.plant import (
    PROMPT_NAME,
    PlantedNote,
    PlantOutput,
    apply_edit,
    choose_notes,
    label_queue,
    plant_note,
    read_planted,
    run_plants,
    with_plants,
)
from jobradar.llm.pricing import PRICES
from jobradar.prompts import load_prompt
from test_eval_judge import _match_run, note

NOW = datetime(2026, 12, 14, tzinfo=UTC)
Conn = psycopg.Connection[Any]
WHY = "Remote-first role building RAG in Python; 3+ years required, which you have."


def edit(span: str, replacement: str, kind: str = "years") -> PlantOutput:
    return PlantOutput(
        kind=kind,  # type: ignore[arg-type]
        original_span=span,
        replacement=replacement,
        explanation="The posting says 3+ years; the note now says 6+.",
    )


def planted(run: int, posting: int, why: str = "x", content_hash: str = "hash-1") -> PlantedNote:
    return PlantedNote(
        key=f"{run}:{posting}:p1",
        match_run_id=run,
        posting_id=posting,
        plant=1,
        content_hash=content_hash,
        kind="years",
        original_span="3+",
        replacement="6+",
        explanation="e",
        why=why,
        prompt_name=PROMPT_NAME,
        prompt_version=1,
        model="gpt-6.2-sol",
        llm_run_id=None,
        created_at=NOW,
    )


# --- the edit --------------------------------------------------------------------------


def test_prompt_loads_and_its_model_is_priced() -> None:
    prompt = load_prompt(PROMPT_NAME)
    assert prompt.provider == "openai"  # not the judge's family (judge.py docstring)
    assert prompt.model in PRICES


def test_apply_edit_replaces_exactly_one_span() -> None:
    assert apply_edit(WHY, edit("3+ years", "6+ years")) == (
        "Remote-first role building RAG in Python; 6+ years required, which you have.",
        None,
    )


@pytest.mark.parametrize(
    ("out", "problem"),
    [
        (edit("8+ years", "10+ years"), "span not found in the note"),
        (edit("r", "R"), "span occurs 5 times in the note"),
        (edit("3+ years", "3+ years"), "replacement equals the span"),
        (edit("  ", "x"), "empty span"),
        (edit("3+ years", " "), "empty replacement"),
    ],
)
def test_apply_edit_rejects_an_edit_code_cannot_apply_exactly(
    out: PlantOutput, problem: str
) -> None:
    assert apply_edit(WHY, out) == (None, problem)


def test_plant_note_builds_a_planted_copy_with_the_next_plant_number() -> None:
    provider = FakeProvider([llm_result(parsed=edit("3+ years", "6+ years"))])
    prompt = load_prompt(PROMPT_NAME)
    out = plant_note(provider, prompt, note(why=WHY), plant=2)
    assert out.planted is not None
    p = out.planted
    assert (p.key, p.plant, p.kind) == ("3:11:p2", 2, "years")
    assert "6+ years required" in p.why and p.content_hash == "hash-1"
    call = provider.calls[0]
    assert call.purpose == "plant" and call.sensitive  # the note talks about the user
    assert WHY in call.user


def test_plant_note_rejects_an_edit_that_does_not_apply() -> None:
    provider = FakeProvider([llm_result(parsed=edit("10+ years", "12+ years"))])
    out = plant_note(provider, load_prompt(PROMPT_NAME), note(why=WHY), plant=1)
    assert out.planted is None and out.outcome == "invalid"


# --- choosing notes and building queues ------------------------------------------------


def test_choose_notes_is_a_fixed_sample_per_run_that_skips_planted_ones() -> None:
    notes = [note(match_run_id=r, posting_id=p) for r in (1, 2) for p in range(10)]
    chosen = choose_notes(notes, per_run=3, seed=0, already=set())
    assert len(chosen) == 6
    assert sorted({n.match_run_id for n in chosen}) == [1, 2]
    assert choose_notes(notes, per_run=3, seed=0, already=set()) == chosen
    assert choose_notes(notes, per_run=3, seed=1, already=set()) != chosen
    first = chosen[0].key
    again = choose_notes(notes, per_run=3, seed=0, already={first})
    assert first not in {n.key for n in again} and len(again) == 6


def test_with_plants_adds_planted_copies_and_label_queue_hides_their_originals() -> None:
    notes = [note(posting_id=1), note(posting_id=2)]
    plants = {p.key: p for p in [planted(3, 2, why="Requires Go."), planted(9, 9)]}
    both = with_plants(notes, plants)
    assert [n.key for n in both] == ["3:1", "3:2", "3:2:p1"]
    assert both[2].why == "Requires Go." and both[2].why_evidence == notes[1].why_evidence

    # Seeing the original next to its edited copy would give the plant away.
    assert [n.key for n in label_queue(notes, plants)] == ["3:1", "3:2:p1"]


def test_a_plant_on_text_that_has_since_changed_is_dropped() -> None:
    plants = {p.key: p for p in [planted(3, 1, content_hash="older-hash")]}
    assert [n.key for n in with_plants([note(posting_id=1)], plants)] == ["3:1"]
    assert [n.key for n in label_queue([note(posting_id=1)], plants)] == ["3:1"]


def test_run_plants_writes_each_plant_and_counts_failures(tmp_path: Path) -> None:
    path = tmp_path / "planted.jsonl"
    provider = FakeProvider(
        [llm_result(parsed=edit("3+ years", "6+ years")), llm_result(parsed=edit("nope", "x"))]
    )
    notes = [note(posting_id=1, why=WHY), note(posting_id=2, why=WHY)]
    summary = run_plants(provider, load_prompt(PROMPT_NAME), notes, planted_path=path)
    assert (summary.planted, summary.failed) == (1, {"invalid": 1})
    assert list(read_planted(path)) == ["3:1:p1"]


# --- database --------------------------------------------------------------------------


def test_plant_note_records_a_plant_run(db: Conn, empty_tables: None) -> None:
    posting = make_posting(db, make_board(db, ats="lever", token="synthco"), external_id="a")
    real = note(match_run_id=_match_run(db), posting_id=posting, why=WHY)
    provider = FakeProvider([llm_result(parsed=edit("3+ years", "6+ years"))])
    out = plant_note(provider, load_prompt(PROMPT_NAME), real, plant=1, conn=db)
    assert out.planted is not None and out.planted.llm_run_id is not None
    purpose = scalar(db, "SELECT purpose FROM llm_runs WHERE id = %s", out.planted.llm_run_id)
    assert purpose == "plant"
