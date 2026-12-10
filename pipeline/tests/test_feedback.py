"""Feedback: request validation (pure), then record_feedback and the 0005 schema
against the rolled-back test database. The API-level behavior is in test_api.py."""

import re
import uuid
from pathlib import Path
from typing import Any, get_args

import psycopg
import pytest
from pydantic import ValidationError

from extract_fakes import Conn, scalar
from feedback_fixtures import ATS_PAY, EXTRACT_PROMPT, RERANK_PROMPT, World, add_run, make_world
from jobradar.evals.matching import Grade
from jobradar.evals.schema import LabelField
from jobradar.feedback import (
    FACT_FIELDS,
    RELEVANCE_GRADE,
    FeedbackConflictError,
    FeedbackIn,
    FeedbackInvalidError,
    FeedbackNotFoundError,
    current_relevance,
    record_feedback,
    relevance_grade,
)

MIGRATION = Path(__file__).parents[1] / "migrations" / "versions" / "0005_feedback.py"


def fb(**overrides: Any) -> FeedbackIn:
    body: dict[str, Any] = {
        "client_event_id": str(uuid.uuid4()),
        "posting_id": 1,
        "match_run_id": 1,
        "kind": "good_match",
        "source": "card",
    }
    body.update(overrides)
    return FeedbackIn.model_validate(body)


# --- the contract with evals ---------------------------------------------------------


def test_fact_fields_match_eval_label_fields_and_the_migration() -> None:
    # A wrong_field correction must line up with a golden label field for field.
    assert get_args(LabelField) == FACT_FIELDS
    match = re.search(r'_FIELDS = \(\s*((?:"[^"]*"\s*)+)\)', MIGRATION.read_text())
    assert match is not None
    in_sql = re.findall(r"'(\w+)'", "".join(re.findall(r'"([^"]*)"', match.group(1))))
    assert tuple(in_sql) == FACT_FIELDS


def test_relevance_kinds_map_onto_the_eval_grade_scale() -> None:
    assert RELEVANCE_GRADE == {"not_relevant": 0, "good_match": 2, "applied": 3}
    assert set(RELEVANCE_GRADE.values()) <= set(get_args(Grade))
    assert relevance_grade("wrong_field") is None  # says nothing about relevance


# --- request validation --------------------------------------------------------------


def test_wrong_field_requires_a_field_and_others_forbid_it() -> None:
    with pytest.raises(ValidationError, match="field"):
        fb(kind="wrong_field")
    with pytest.raises(ValidationError, match="field"):
        fb(kind="good_match", field="seniority")


def test_correction_only_with_wrong_field() -> None:
    with pytest.raises(ValidationError, match="corrected_value"):
        fb(kind="not_relevant", corrected_value="senior")


def test_card_feedback_needs_its_run() -> None:
    with pytest.raises(ValidationError, match="match_run_id"):
        fb(match_run_id=None)
    assert fb(match_run_id=None, source="posting_page").match_run_id is None


def test_unknown_kind_source_or_field_is_rejected() -> None:
    for bad in ({"kind": "meh"}, {"source": "sms"}, {"kind": "wrong_field", "field": "title"}):
        with pytest.raises(ValidationError):
            fb(**bad)


def test_correction_is_checked_against_the_field_shape() -> None:
    with pytest.raises(ValidationError):
        fb(kind="wrong_field", field="seniority", corrected_value="principal")
    with pytest.raises(ValidationError, match="taxonomy"):
        fb(kind="wrong_field", field="required_skills", corrected_value=["PY", "NOPE"])
    with pytest.raises(ValidationError, match="at least one"):
        fb(kind="wrong_field", field="track", corrected_value=[])
    with pytest.raises(ValidationError):
        fb(kind="wrong_field", field="salary", corrected_value=[{"min": 1}])


def test_absent_and_null_corrections_differ() -> None:
    absent = fb(kind="wrong_field", field="years_min")
    null = fb(kind="wrong_field", field="years_min", corrected_value=None)
    assert not absent.has_correction
    assert null.has_correction and null.corrected_value is None


def test_correction_is_normalized_and_stays_marked() -> None:
    body = fb(kind="wrong_field", field="salary", corrected_value=ATS_PAY)
    assert body.has_correction
    assert body.corrected_value == ATS_PAY


def test_extra_keys_are_rejected() -> None:
    # A client can't smuggle provenance in: the server looks it up itself.
    with pytest.raises(ValidationError):
        fb(extraction_prompt_version=99)


# --- record_feedback -----------------------------------------------------------------


@pytest.fixture
def world(db: Conn, empty_tables: None) -> World:
    return make_world(db)


def test_records_provenance_from_the_database(db: Conn, world: World) -> None:
    row, created = record_feedback(
        db, world.alice, fb(posting_id=world.posting, match_run_id=world.run)
    )
    assert created
    assert row.kind == "good_match"
    assert row.extraction is not None and row.rerank is not None
    assert (row.extraction.prompt_name, row.extraction.prompt_version) == EXTRACT_PROMPT[:2]
    assert row.extraction.model == EXTRACT_PROMPT[2]
    assert (row.rerank.prompt_name, row.rerank.prompt_version, row.rerank.model) == RERANK_PROMPT
    assert scalar(db, "SELECT facts_content_hash FROM feedback WHERE id = %s", row.id) == "hash-p1"


def test_wrong_field_snapshots_what_the_card_showed(db: Conn, world: World) -> None:
    salary, _ = record_feedback(
        db,
        world.alice,
        fb(posting_id=world.posting, match_run_id=world.run, kind="wrong_field", field="salary"),
    )
    # The card shows display_salary (ATS pay here), not the model's 180-220k range.
    assert salary.shown_value == ATS_PAY
    assert not salary.has_correction

    skills, _ = record_feedback(
        db,
        world.alice,
        fb(
            posting_id=world.posting,
            match_run_id=world.run,
            kind="wrong_field",
            field="required_skills",
            corrected_value=["PY"],
        ),
    )
    assert skills.shown_value == ["PY", "RAG"]
    assert skills.has_correction and skills.corrected_value == ["PY"]


def test_null_correction_is_stored_as_json_null(db: Conn, world: World) -> None:
    row, _ = record_feedback(
        db,
        world.alice,
        fb(
            posting_id=world.posting,
            match_run_id=world.run,
            kind="wrong_field",
            field="years_min",
            corrected_value=None,
        ),
    )
    assert row.has_correction and row.corrected_value is None
    assert (
        scalar(db, "SELECT jsonb_typeof(corrected_value) FROM feedback WHERE id = %s", row.id)
        == "null"
    )


def test_same_event_id_is_recorded_once(db: Conn, world: World) -> None:
    body = fb(posting_id=world.posting, match_run_id=world.run)
    first, created_first = record_feedback(db, world.alice, body)
    again, created_again = record_feedback(db, world.alice, body)
    assert created_first and not created_again
    assert again == first
    assert scalar(db, "SELECT count(*) FROM feedback") == 1


def test_event_id_reused_for_different_feedback_conflicts(db: Conn, world: World) -> None:
    body = fb(posting_id=world.posting, match_run_id=world.run)
    record_feedback(db, world.alice, body)
    changed = body.model_copy(update={"kind": "not_relevant"})
    with pytest.raises(FeedbackConflictError):
        record_feedback(db, world.alice, changed)


def test_event_ids_are_scoped_per_profile(db: Conn, world: World) -> None:
    # bob reuses alice's id on his own posting-page feedback: a different event.
    event = uuid.uuid4()
    record_feedback(
        db, world.alice, fb(client_event_id=event, posting_id=world.posting, match_run_id=world.run)
    )
    _, created = record_feedback(
        db,
        world.bob,
        fb(
            client_event_id=event,
            posting_id=world.posting,
            match_run_id=None,
            source="posting_page",
        ),
    )
    assert created


def test_another_profiles_feed_item_is_not_found(db: Conn, world: World) -> None:
    with pytest.raises(FeedbackNotFoundError, match="feed item"):
        record_feedback(db, world.bob, fb(posting_id=world.posting, match_run_id=world.run))


def test_posting_not_in_the_run_is_not_found(db: Conn, world: World) -> None:
    with pytest.raises(FeedbackNotFoundError, match="feed item"):
        record_feedback(db, world.alice, fb(posting_id=world.outside, match_run_id=world.run))


def test_missing_posting_is_not_found(db: Conn, world: World) -> None:
    with pytest.raises(FeedbackNotFoundError, match="posting"):
        record_feedback(
            db, world.alice, fb(posting_id=999_999_999, match_run_id=None, source="email")
        )


def test_wrong_field_needs_extracted_fields(db: Conn, world: World) -> None:
    with pytest.raises(FeedbackInvalidError, match="no extracted fields"):
        record_feedback(
            db,
            world.alice,
            fb(posting_id=world.other, match_run_id=world.run, kind="wrong_field", field="track"),
        )
    # Relevance on the same posting is fine: the user still saw the card.
    row, _ = record_feedback(db, world.alice, fb(posting_id=world.other, match_run_id=world.run))
    assert row.extraction is None


def test_stage1_fallback_run_records_no_rerank_prompt(db: Conn, world: World) -> None:
    failed_run = add_run(db, world.alice, [world.outside], status="rerank_failed")
    row, _ = record_feedback(db, world.alice, fb(posting_id=world.outside, match_run_id=failed_run))
    assert row.rerank is None


def test_posting_page_feedback_without_a_run(db: Conn, world: World) -> None:
    row, _ = record_feedback(
        db,
        world.alice,
        fb(posting_id=world.outside, match_run_id=None, source="posting_page", kind="applied"),
    )
    assert row.match_run_id is None and row.rerank is None and row.extraction is not None


def test_log_is_append_only_and_latest_relevance_wins(db: Conn, world: World) -> None:
    for kind in ("good_match", "not_relevant"):
        record_feedback(
            db, world.alice, fb(posting_id=world.posting, match_run_id=world.run, kind=kind)
        )
    record_feedback(
        db,
        world.alice,
        fb(posting_id=world.posting, match_run_id=world.run, kind="wrong_field", field="seniority"),
    )
    assert scalar(db, "SELECT count(*) FROM feedback") == 3
    # wrong_field is not a relevance opinion, so it doesn't override not_relevant.
    assert current_relevance(db, world.alice) == {world.posting: "not_relevant"}
    assert current_relevance(db, world.bob) == {}
    assert current_relevance(db, world.alice, [world.other]) == {}


# --- schema guarantees ---------------------------------------------------------------


def test_deleting_a_profile_takes_its_feedback(db: Conn, world: World) -> None:
    record_feedback(db, world.alice, fb(posting_id=world.posting, match_run_id=world.run))
    db.execute("DELETE FROM profiles WHERE id = %s", (world.alice,))
    assert scalar(db, "SELECT count(*) FROM feedback") == 0


def test_a_run_with_feedback_cant_be_deleted_on_its_own(db: Conn, world: World) -> None:
    record_feedback(db, world.alice, fb(posting_id=world.posting, match_run_id=world.run))
    with pytest.raises(psycopg.errors.ForeignKeyViolation), db.transaction():
        db.execute("DELETE FROM match_runs WHERE id = %s", (world.run,))


def test_checks_hold_even_without_the_python_validation(db: Conn, world: World) -> None:
    # A card row with no run, written straight to SQL, is refused by the table itself.
    with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
        db.execute(
            "INSERT INTO feedback (client_event_id, profile_id, posting_id, kind, source)"
            " VALUES (gen_random_uuid(), %s, %s, 'good_match', 'card')",
            (world.alice, world.posting),
        )
