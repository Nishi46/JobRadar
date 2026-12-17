"""The why-note judge: input rendering, output validation, recording, Cohen's kappa.

Everything is synthetic and the provider is fake: no paid calls. Kappa values are
computed by hand in each test's comment.
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest
from pydantic import ValidationError

from extract_fakes import PARAGRAPHS, FakeProvider, llm_result, make_board, make_posting, scalar
from jobradar.evals.judge import (
    PROMPT_NAME,
    JudgeLabel,
    JudgeOutput,
    JudgeVerdict,
    NoteToJudge,
    Pair,
    agreement,
    build_call,
    calibrate,
    cohens_kappa,
    confusion,
    format_calibration,
    judge_key,
    judge_note,
    load_notes,
    parse_judge_key,
    read_verdicts,
    render_judge_posting,
    run_judge,
    unfaithful_precision,
    unfaithful_recall,
    validate_judge_output,
    verdict_key,
)
from jobradar.llm.pricing import PRICES
from jobradar.prompts import load_prompt

NOW = datetime(2026, 11, 29, tzinfo=UTC)
Conn = psycopg.Connection[Any]


def note(**overrides: Any) -> NoteToJudge:
    values: dict[str, Any] = {
        "match_run_id": 3,
        "posting_id": 11,
        "content_hash": "hash-1",
        "company": "Examplo",
        "title": "Senior Applied AI Engineer",
        "ats": "ashby",
        "locations": ["San Francisco, CA"],
        "departments": ["Engineering"],
        "ats_raw": {"workplaceType": "Hybrid"},
        "display_salary": [
            {
                "location": "San Francisco, CA",
                "min": 180000,
                "max": 220000,
                "currency": "USD",
                "pay_type": "annual_base",
            }
        ],
        "paragraphs": PARAGRAPHS,
        "why": "  Builds retrieval pipelines in Python, which you know well.  ",
        "why_evidence": [2],
    }
    values.update(overrides)
    return NoteToJudge(**values)


def output(faithful: bool, claims: list[str], reason: str = "Paragraph 2 says so.") -> JudgeOutput:
    return JudgeOutput(faithful=faithful, unsupported_claims=claims, reason=reason)


# --- keys and labels -------------------------------------------------------------------


def test_judge_key_round_trips() -> None:
    assert judge_key(3, 11) == "3:11"
    assert parse_judge_key("3:11") == (3, 11, None)


def test_planted_judge_key_round_trips() -> None:
    assert judge_key(3, 11, plant=2) == "3:11:p2"
    assert parse_judge_key("3:11:p2") == (3, 11, 2)


@pytest.mark.parametrize("key", ["ashby:acme:1", "3:11:2", "3:11:p0", "3:11:px", "3:11:p1:p2"])
def test_judge_label_rejects_a_malformed_key(key: str) -> None:
    with pytest.raises(ValidationError):
        JudgeLabel(key=key, faithful=True, labeled_at=NOW)


def test_verdict_key_includes_the_judge_prompt_version() -> None:
    assert verdict_key("judge_why", 2, 3, 11) == "judge_why.v2:3:11"
    assert verdict_key("judge_why", 2, 3, 11, plant=1) == "judge_why.v2:3:11:p1"


# --- prompt and input ------------------------------------------------------------------


def test_prompt_loads_and_its_model_is_priced() -> None:
    prompt = load_prompt(PROMPT_NAME)
    assert prompt.provider == "openrouter"
    assert prompt.model == "z-ai/glm-5.3:free"
    # An unpriced judge would record cost NULL; we verified the price, so it must exist.
    assert prompt.model in PRICES


def test_render_shows_header_and_only_the_cited_paragraphs() -> None:
    text = render_judge_posting(note(why_evidence=[5, 2, 2]))
    lines = text.splitlines()
    assert lines[0].startswith("[0] Examplo — Senior Applied AI Engineer")
    assert "workplace type: Hybrid" in lines[0]
    assert "pay shown to the user: USD 180,000-220,000 annual_base (San Francisco, CA)" in lines[0]
    assert [line.split("]")[0] for line in lines[1:]] == ["[2", "[5"]
    assert "5+ years" not in text  # paragraph 3 is not cited


def test_render_marks_a_missing_citation_and_never_repeats_the_header() -> None:
    lines = render_judge_posting(note(why_evidence=[0, 99])).splitlines()
    assert len(lines) == 2
    assert lines[1] == "[99] (no such paragraph)"


def test_render_without_pay() -> None:
    assert "pay shown to the user: not published" in render_judge_posting(note(display_salary=[]))


def test_call_is_a_sensitive_judge_call_with_the_note() -> None:
    call = build_call(load_prompt(PROMPT_NAME), note())
    assert call.purpose == "judge"
    assert call.sensitive is True
    assert call.model == "z-ai/glm-5.3:free"
    assert (
        "<note>\nBuilds retrieval pipelines in Python, which you know well.\n</note>" in call.user
    )
    assert "[2] You will build retrieval pipelines" in call.user


# --- output validation -----------------------------------------------------------------


def test_valid_outputs_are_cleaned() -> None:
    cleaned, problem = validate_judge_output(output(False, [" requires Go ", "requires Go", " "]))
    assert problem is None and cleaned is not None
    assert cleaned.unsupported_claims == ["requires Go"]


@pytest.mark.parametrize(
    ("out", "problem"),
    [
        (output(True, ["pays 300K"]), "faithful=true but 1 unsupported claim(s) listed"),
        (output(False, ["  "]), "faithful=false but no unsupported claim listed"),
        (output(True, [], reason="  "), "empty reason"),
    ],
)
def test_inconsistent_outputs_are_rejected(out: JudgeOutput, problem: str) -> None:
    assert validate_judge_output(out) == (None, problem)


# --- judging without a database --------------------------------------------------------


def test_judge_note_returns_a_verdict() -> None:
    provider = FakeProvider([llm_result(parsed=output(True, []))])
    prompt = load_prompt(PROMPT_NAME)
    out = judge_note(provider, prompt, note())
    assert out.verdict is not None
    assert out.verdict.key == f"judge_why.v{prompt.version}:3:11"
    assert out.verdict.faithful is True
    assert out.verdict.llm_run_id is None
    assert out.verdict.content_hash == "hash-1"


def test_judge_note_on_a_planted_note_keys_the_verdict_by_the_plant() -> None:
    provider = FakeProvider([llm_result(parsed=output(False, ["requires Go"]))])
    prompt = load_prompt(PROMPT_NAME)
    out = judge_note(provider, prompt, note(plant=1, why="Requires Go."))
    assert out.verdict is not None
    assert out.verdict.key == f"judge_why.v{prompt.version}:3:11:p1"
    assert (out.verdict.plant, out.verdict.note_key) == (1, "3:11:p1")
    assert provider.calls[0].user.count("Requires Go.") == 1


def test_judge_note_invalid_output_gives_no_verdict() -> None:
    provider = FakeProvider([llm_result(parsed=output(True, ["pays 300K"]))])
    out = judge_note(provider, load_prompt(PROMPT_NAME), note())
    assert out.verdict is None and out.outcome == "invalid"


def test_judge_note_refusal_gives_no_verdict() -> None:
    provider = FakeProvider([llm_result("refused", None, error="refused")])
    out = judge_note(provider, load_prompt(PROMPT_NAME), note())
    assert out.verdict is None and out.outcome == "refused"


def test_run_judge_skips_judged_notes_and_respects_the_limit(tmp_path: Path) -> None:
    path = tmp_path / "verdicts.jsonl"
    prompt = load_prompt(PROMPT_NAME)
    notes = [note(posting_id=1), note(posting_id=2), note(posting_id=3)]
    first = run_judge(
        FakeProvider([llm_result(parsed=output(True, []))]),
        prompt,
        notes,
        verdicts_path=path,
        limit=1,
    )
    assert (first.judged, first.already) == (1, 0)
    assert first.cost_usd == pytest.approx(0.001)

    # The judged note is skipped; the rest are judged; one fails validation.
    provider = FakeProvider(
        [llm_result(parsed=output(False, ["requires Go"])), llm_result(parsed=output(True, ["x"]))]
    )
    second = run_judge(provider, prompt, notes, verdicts_path=path)
    assert (second.judged, second.already, second.failed) == (1, 1, {"invalid": 1})
    v = f"judge_why.v{prompt.version}"
    assert sorted(read_verdicts(path)) == [f"{v}:3:1", f"{v}:3:2"]


# --- kappa and calibration -------------------------------------------------------------


def pairs_from(counts: dict[tuple[bool, bool], int]) -> list[Pair]:
    return [pair for pair, n in counts.items() for _ in range(n)]


# human faithful / judge faithful = 6, H yes / J no = 1, H no / J yes = 1, H no / J no = 2
MIXED = pairs_from({(True, True): 6, (True, False): 1, (False, True): 1, (False, False): 2})


def test_kappa_hand_computed() -> None:
    # p_o = 8/10 = 0.8. Both raters say "faithful" 7/10 of the time, so
    # p_e = 0.7*0.7 + 0.3*0.3 = 0.58 and kappa = (0.8 - 0.58) / 0.42 = 0.52381.
    assert cohens_kappa(MIXED) == pytest.approx(0.22 / 0.42)
    assert agreement(MIXED) == pytest.approx(0.8)


def test_kappa_of_an_always_faithful_judge_is_zero_despite_90_percent_agreement() -> None:
    # Human 9 yes / 1 no, judge always yes: p_o = 0.9, p_e = 0.9*1 + 0.1*0 = 0.9 -> 0.
    pairs = pairs_from({(True, True): 9, (False, True): 1})
    assert agreement(pairs) == pytest.approx(0.9)
    assert cohens_kappa(pairs) == pytest.approx(0.0)


def test_kappa_perfect_and_opposite() -> None:
    assert cohens_kappa([(True, True), (False, False)]) == pytest.approx(1.0)
    # p_o = 0, p_e = 0.5*0.5 + 0.5*0.5 = 0.5 -> (0 - 0.5) / 0.5 = -1
    assert cohens_kappa([(True, False), (False, True)]) == pytest.approx(-1.0)


def test_kappa_undefined_when_everything_is_one_class() -> None:
    assert cohens_kappa([(True, True), (True, True)]) is None
    assert cohens_kappa([]) is None


def test_confusion_and_unfaithful_recall_precision() -> None:
    assert confusion(MIXED) == {
        "human_faithful/judge_faithful": 6,
        "human_faithful/judge_unfaithful": 1,
        "human_unfaithful/judge_faithful": 1,
        "human_unfaithful/judge_unfaithful": 2,
    }
    # 3 notes I marked unfaithful, the judge caught 2; it flagged 3, 2 of them right.
    assert unfaithful_recall(MIXED) == pytest.approx(2 / 3)
    assert unfaithful_precision(MIXED) == pytest.approx(2 / 3)
    assert unfaithful_recall([(True, True)]) is None


def _verdict(
    run: int, posting: int, faithful: bool, version: int = 1, plant: int | None = None
) -> JudgeVerdict:
    return JudgeVerdict(
        key=verdict_key("judge_why", version, run, posting, plant=plant),
        match_run_id=run,
        posting_id=posting,
        plant=plant,
        prompt_name="judge_why",
        prompt_version=version,
        model="claude-sonnet-5-5",
        content_hash="h",
        faithful=faithful,
        unsupported_claims=[] if faithful else ["x"],
        reason="r",
        llm_run_id=None,
        judged_at=NOW,
    )


def test_calibrate_pairs_labels_with_one_prompt_versions_verdicts() -> None:
    labels = {
        judge_key(1, p): JudgeLabel(key=judge_key(1, p), faithful=f, labeled_at=NOW)
        for p, f in [(1, True), (2, False), (3, True)]
    }
    verdicts = {
        v.key: v
        for v in [
            _verdict(1, 1, True),
            _verdict(1, 2, False),
            _verdict(1, 3, False, version=2),  # another version: not paired
        ]
    }
    cal = calibrate(labels, verdicts, prompt_name="judge_why", prompt_version=1, n_boot=50)
    assert cal.n_labels == 3 and cal.n_pairs == 2
    assert cal.missing_verdicts == ["1:3"]
    assert cal.kappa.value == pytest.approx(1.0)
    assert cal.meets_target is True
    text = format_calibration(cal)
    assert "MEETS" in text and "make judge ARGS=--labeled" in text


def test_calibrate_keeps_a_planted_note_apart_from_its_original() -> None:
    planted = judge_key(1, 2, plant=1)
    labels = {
        "1:1": JudgeLabel(key="1:1", faithful=True, labeled_at=NOW),
        planted: JudgeLabel(key=planted, faithful=False, labeled_at=NOW),
    }
    verdicts = {
        v.key: v
        for v in [_verdict(1, 1, True), _verdict(1, 2, True), _verdict(1, 2, False, plant=1)]
    }
    cal = calibrate(labels, verdicts, prompt_name="judge_why", prompt_version=1, n_boot=50)
    assert cal.n_pairs == 2
    assert cal.confusion["human_unfaithful/judge_unfaithful"] == 1
    assert cal.confusion["human_unfaithful/judge_faithful"] == 0
    # Plants reported apart from real notes (D-052): one plant, you and the judge flag it.
    assert (cal.plants.labeled, cal.plants.human_unfaithful, cal.plants.judge_unfaithful) == (
        1,
        1,
        1,
    )
    assert cal.real_kappa.n == 1
    assert "planted notes: 1 labeled" in format_calibration(cal)


def test_calibrate_with_undefined_kappa_says_so() -> None:
    labels = {"1:1": JudgeLabel(key="1:1", faithful=True, labeled_at=NOW)}
    cal = calibrate(labels, {"v": _verdict(1, 1, True)}, prompt_name="judge_why", prompt_version=1)
    assert cal.kappa.value is None and cal.meets_target is None
    assert "undefined" in format_calibration(cal)


def test_calibrate_below_target() -> None:
    labels = {
        judge_key(1, i): JudgeLabel(key=judge_key(1, i), faithful=h, labeled_at=NOW)
        for i, (h, _) in enumerate(MIXED)
    }
    verdicts = {v.key: v for v in (_verdict(1, i, j) for i, (_, j) in enumerate(MIXED))}
    cal = calibrate(labels, verdicts, prompt_name="judge_why", prompt_version=1, n_boot=200)
    assert cal.kappa.value == pytest.approx(0.22 / 0.42)
    assert cal.meets_target is False
    assert "DOES NOT MEET" in format_calibration(cal)


# --- database --------------------------------------------------------------------------


def _match_run(db: Conn) -> int:
    profile = scalar(
        db,
        "INSERT INTO profiles (name, facts, filters) VALUES ('synthetic', '{}', '{}') RETURNING id",
    )
    run_id: int = scalar(
        db, "INSERT INTO match_runs (profile_id, status) VALUES (%s, 'ok') RETURNING id", profile
    )
    return run_id


def _match(db: Conn, run_id: int, posting_id: int, why: str | None, rank: int) -> None:
    db.execute(
        "INSERT INTO matches (match_run_id, posting_id, stage1_rank, overlap_score, final_rank, "
        "why, why_evidence) VALUES (%s, %s, %s, 0.5, %s, %s, %s)",
        (run_id, posting_id, rank, rank, why, [2] if why else []),
    )


def test_load_notes_skips_missing_notes_and_edited_postings(db: Conn, empty_tables: None) -> None:
    board = make_board(db, ats="lever", token="synthco")
    kept = make_posting(db, board, external_id="a")
    no_why = make_posting(db, board, external_id="b", content_hash="hash-b")
    edited = make_posting(db, board, external_id="c", content_hash="hash-c")
    run_id = _match_run(db)
    _match(db, run_id, kept, "Builds retrieval pipelines.", 1)
    _match(db, run_id, no_why, None, 2)
    _match(db, run_id, edited, "Builds retrieval pipelines.", 3)
    db.execute(
        "UPDATE postings SET content_changed_at = now() + interval '1 minute' WHERE id = %s",
        (edited,),
    )

    notes, skipped = load_notes(db, [run_id])
    assert [n.posting_id for n in notes] == [kept]
    assert skipped == [judge_key(run_id, edited)]
    n = notes[0]
    assert (n.company, n.ats, n.why_evidence, n.display_salary) == (
        "Examplo",
        "lever",
        [2],
        [],
    )


def test_judge_note_records_a_judge_run_and_annotates_invalid_output(
    db: Conn, empty_tables: None
) -> None:
    board = make_board(db)
    posting = make_posting(db, board)
    run_id = _match_run(db)
    _match(db, run_id, posting, "Builds retrieval pipelines.", 1)
    (n,), _ = load_notes(db, [run_id])
    prompt = load_prompt(PROMPT_NAME)

    good = judge_note(FakeProvider([llm_result(parsed=output(True, []))]), prompt, n, conn=db)
    assert good.verdict is not None and good.verdict.llm_run_id is not None
    row = db.execute(
        "SELECT purpose, posting_id, match_run_id, outcome, output FROM llm_runs WHERE id = %s",
        (good.verdict.llm_run_id,),
    ).fetchone()
    # Sensitive: no output stored (D-020).
    assert row == ("judge", posting, run_id, "ok", None)

    bad = judge_note(FakeProvider([llm_result(parsed=output(True, ["x"]))]), prompt, n, conn=db)
    assert bad.verdict is None
    outcome, error = db.execute(
        "SELECT outcome, error FROM llm_runs WHERE purpose = 'judge' ORDER BY id DESC LIMIT 1"
    ).fetchone() or (None, None)
    assert outcome == "invalid"
    assert error == "faithful=true but 1 unsupported claim(s) listed"
