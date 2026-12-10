"""Tests for pre-label suggestions (jobradar.evals.prelabel).

Synthetic postings and a scripted provider only: no network, no real posting text.
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from extract_fakes import FakeProvider, llm_result
from jobradar.evals import prelabel
from jobradar.evals.io import read_jsonl
from jobradar.evals.schema import GoldenItem, PostingLabel, Snapshot, Suggestion
from jobradar.prompts import Prompt, parse_prompt

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
DRAFT = Path(__file__).resolve().parents[2] / "prompts" / "drafts" / "prelabel.v1.md"


@pytest.fixture
def prompt() -> Prompt:
    return parse_prompt(DRAFT.read_text(encoding="utf-8"), filename=DRAFT.name)


def item(ext: str, split: str = "dev", content_hash: str = "h1") -> GoldenItem:
    return GoldenItem.model_validate(
        {
            "key": f"ashby:synthco:{ext}",
            "ats": "ashby",
            "board_token": "synthco",
            "external_id": ext,
            "company": "SynthCo",
            "stage": "A",
            "content_hash": content_hash,
            "split": split,
            "stratum": "random",
        }
    )


def snapshot(ext: str = "1", content_hash: str = "h1") -> Snapshot:
    return Snapshot.model_validate(
        {
            "key": f"ashby:synthco:{ext}",
            "content_hash": content_hash,
            "company": "SynthCo",
            "ats": "ashby",
            "title": "Senior AI Engineer",
            "url": "https://jobs.example.com/synthco/1",
            "locations": ["San Francisco, CA"],
            "departments": ["Engineering"],
            "paragraphs": [
                {"id": 1, "text": "You will build agents in Python."},
                {"id": 2, "text": "The base salary is $180,000 - $220,000."},
            ],
            # A distinctive number: ATS pay is never part of what the model reads.
            "ats_compensation": {"summary": "$987,654 - $999,321"},
            "ats_raw": {"workplaceType": "Hybrid"},
        }
    )


def output(**overrides: Any) -> prelabel.PrelabelOutput:
    data: dict[str, Any] = {
        "track": ["product"],
        "seniority": "senior",
        "years_min": None,
        "salary_ranges": [
            {
                "location": "",
                "min": 180000,
                "max": 220000,
                "currency": "USD",
                "pay_type": "annual_base",
            }
        ],
        "locations": ["San Francisco, CA"],
        "remote_policy": "hybrid",
        "visa_sponsorship": "unstated",
        "required_skills": ["PY", "AGENTS"],
        "preferred_skills": [],
    }
    data.update(overrides)
    return prelabel.PrelabelOutput.model_validate(data)


def label(key: str) -> PostingLabel:
    return PostingLabel.model_validate(
        {
            "key": key,
            "content_hash": "h1",
            "track": ["product"],
            "seniority": "senior",
            "years_min": None,
            "salary_ranges": [],
            "locations": [],
            "remote_policy": "unknown",
            "visa_sponsorship": "unstated",
            "required_skills": [],
            "preferred_skills": [],
            "labeled_at": NOW,
        }
    )


def suggestion(key: str, *, content_hash: str = "h1", source: str) -> Suggestion:
    return Suggestion.model_validate(
        {**output().model_dump(), "key": key, "content_hash": content_hash, "source": source}
        | {"created_at": NOW}
    )


# --- the prompt and the call -----------------------------------------------------------


def test_draft_prompt_parses_and_names_the_prelabel_model(prompt: Prompt) -> None:
    assert (prompt.name, prompt.version) == ("prelabel", 1)
    # A different model from the extractor under test (extract_posting v1 is Haiku).
    assert prompt.model == "claude-opus-5-5"


def test_source_names_prompt_version_and_model(prompt: Prompt) -> None:
    assert prelabel.source(prompt) == "prelabel.v1/claude-opus-5-5"


def test_build_call_renders_the_posting_without_ats_pay(prompt: Prompt) -> None:
    call = prelabel.build_call(prompt, snapshot())
    assert call.purpose == "prelabel"
    assert (call.prompt_name, call.prompt_version, call.model) == ("prelabel", 1, prompt.model)
    assert "[1] You will build agents in Python." in call.user
    assert "[0]" in call.user  # the header paragraph, as the labeler sees it
    assert "987,654" not in call.user + call.system
    assert "AGENTS" in call.system  # the taxonomy is filled in


# --- which items get a suggestion ------------------------------------------------------


def test_pending_is_unlabeled_dev_items_without_a_fresh_suggestion(prompt: Prompt) -> None:
    src = prelabel.source(prompt)
    items = [item("1"), item("2"), item("3"), item("4", content_hash="h2"), item("5", "holdout")]
    labels = {"ashby:synthco:1": label("ashby:synthco:1")}
    suggestions = {
        "ashby:synthco:2": suggestion("ashby:synthco:2", source=src),  # fresh: skip
        # made from older text: redo
        "ashby:synthco:4": suggestion("ashby:synthco:4", source=src, content_hash="h1"),
    }
    pending = prelabel.pending(items, labels=labels, suggestions=suggestions, source=src)
    # In labeling order (a fixed shuffle), so compare as a set.
    assert sorted(i.key for i in pending) == ["ashby:synthco:3", "ashby:synthco:4"]


def test_a_suggestion_from_another_prompt_version_is_redone(prompt: Prompt) -> None:
    old = {"ashby:synthco:1": suggestion("ashby:synthco:1", source="prelabel.v0/other")}
    pending = prelabel.pending(
        [item("1")], labels={}, suggestions=old, source=prelabel.source(prompt)
    )
    assert [i.key for i in pending] == ["ashby:synthco:1"]


# --- one call ----------------------------------------------------------------------------


def test_a_valid_answer_becomes_a_suggestion(prompt: Prompt) -> None:
    provider = FakeProvider([llm_result(parsed=output())])
    out = prelabel.prelabel_one(provider, prompt, item("1"), snapshot(), now=NOW)
    assert out.outcome == "ok"
    s = out.suggestion
    assert s is not None
    assert (s.key, s.content_hash, s.source) == ("ashby:synthco:1", "h1", prelabel.source(prompt))
    assert s.required_skills == ["PY", "AGENTS"]
    assert s.created_at == NOW


@pytest.mark.parametrize(
    "overrides",
    [
        {"required_skills": ["NOT_A_CODE"]},
        {"track": ["unknown", "product"]},
        {"required_skills": ["PY"], "preferred_skills": ["PY"]},
        {
            "salary_ranges": [
                {
                    "location": "Austin, TX",  # not one of the answer's locations
                    "min": 1,
                    "max": 2,
                    "currency": "USD",
                    "pay_type": "annual_base",
                }
            ]
        },
    ],
    ids=["unknown skill code", "unknown plus a track", "skill in both lists", "pay location"],
)
def test_an_answer_that_fails_label_validation_is_dropped(
    prompt: Prompt, overrides: dict[str, Any]
) -> None:
    provider = FakeProvider([llm_result(parsed=output(**overrides))])
    out = prelabel.prelabel_one(provider, prompt, item("1"), snapshot(), now=NOW)
    assert out.suggestion is None
    assert out.outcome == "invalid"
    assert out.problem


def test_a_refusal_gives_no_suggestion(prompt: Prompt) -> None:
    provider = FakeProvider([llm_result("refused", None, error="refused")])
    out = prelabel.prelabel_one(provider, prompt, item("1"), snapshot(), now=NOW)
    assert (out.suggestion, out.outcome) == (None, "refused")


# --- the run -----------------------------------------------------------------------------


def test_run_writes_each_suggestion_and_respects_the_limit(prompt: Prompt, tmp_path: Path) -> None:
    path = tmp_path / "suggestions.jsonl"
    items = [item("1"), item("2"), item("3")]
    snaps = {s.key: s for s in (snapshot("1"), snapshot("2"), snapshot("3"))}
    provider = FakeProvider(
        [llm_result("refused", None, error="refused"), llm_result(parsed=output())]
    )
    summary = prelabel.run(provider, prompt, items, snaps, path=path, limit=2, now=lambda: NOW)
    assert len(provider.calls) == 2  # the limit counts calls, failed ones included
    assert summary.made == 1
    assert summary.failed == {"refused": 1}
    assert summary.cost_usd == pytest.approx(0.002)
    assert list(read_jsonl(path, Suggestion)) == ["ashby:synthco:2"]


def test_run_skips_items_without_a_matching_snapshot(prompt: Prompt, tmp_path: Path) -> None:
    provider = FakeProvider([])
    summary = prelabel.run(
        provider,
        prompt,
        [item("1"), item("2", content_hash="h9")],
        {"ashby:synthco:2": snapshot("2")},  # item 1 has none; item 2's text changed
        path=tmp_path / "s.jsonl",
        now=lambda: NOW,
    )
    assert provider.calls == []
    assert summary.no_snapshot == 2


# --- the estimate ------------------------------------------------------------------------


def test_estimate_scales_with_the_number_of_postings(prompt: Prompt) -> None:
    one = prelabel.estimate_usd(prompt, [snapshot("1")])
    three = prelabel.estimate_usd(prompt, [snapshot("1"), snapshot("2"), snapshot("3")])
    assert one is not None and one > 0
    assert three == pytest.approx(3 * one)


def test_estimate_is_none_for_an_unpriced_model(prompt: Prompt) -> None:
    unpriced = Prompt(**{**prompt.__dict__, "model": "no-such-model"})
    assert prelabel.estimate_usd(unpriced, [snapshot()]) is None
