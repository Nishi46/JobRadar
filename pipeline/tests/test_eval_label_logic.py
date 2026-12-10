"""Tests for the labeling tool's logic (jobradar.evals.label_logic).

Everything here is synthetic: invented companies, invented postings, an invented
profile name. Real profiles and real posting text never go into tests (CLAUDE.md).
"""

from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb

from jobradar.evals import label_logic as ll
from jobradar.evals.schema import (
    GoldenItem,
    GoldSalaryRange,
    PostingLabel,
    Snapshot,
    Suggestion,
)

Conn = psycopg.Connection[Any]
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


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


def snapshot(**overrides: Any) -> Snapshot:
    data: dict[str, Any] = {
        "key": "ashby:synthco:1",
        "content_hash": "h1",
        "company": "SynthCo",
        "ats": "ashby",
        "title": "Senior AI Engineer",
        "url": "https://jobs.example.com/synthco/1",
        "locations": ["San Francisco, CA"],
        "departments": ["Engineering"],
        "paragraphs": [{"id": 1, "text": "You will build agents."}, {"id": 2, "text": "Python."}],
        # A distinctive number: the blind view must never show ATS pay.
        "ats_compensation": {"summary": "$987,654 - $999,321"},
        "ats_raw": {"workplaceType": "Hybrid", "isRemote": False, "compensationTier": "987654"},
    }
    data.update(overrides)
    return Snapshot.model_validate(data)


def form(**overrides: Any) -> ll.FormValues:
    """A complete, valid form; tests override one thing at a time."""
    data: dict[str, Any] = {
        "track": ["platform"],
        "seniority": "senior",
        "years_min": 5,
        "salary_rows": [
            {
                "location": "San Francisco, CA",
                "min": 180000,
                "max": 220000,
                "currency": "USD",
                "pay_type": "annual_base",
            }
        ],
        "locations_text": "San Francisco, CA",
        "remote_policy": "hybrid",
        "visa_sponsorship": "unstated",
        "required_skills": ["PY", "AGENTS"],
        "preferred_skills": ["EVALS"],
        "unsure": [],
        "notes": "",
    }
    data.update(overrides)
    return ll.FormValues.model_validate(data)


def build(values: ll.FormValues) -> ll.LabelResult:
    return ll.build_label(item=item("1"), values=values, labeler="me", now=NOW)


# --- order and navigation ------------------------------------------------------------


def test_labeling_order_is_deterministic_and_only_the_split() -> None:
    items = [item(str(i), split="dev") for i in range(20)] + [item("h", split="holdout")]
    order = ll.labeling_order(items, "dev")
    assert order == ll.labeling_order(list(reversed(items)), "dev")
    assert set(order) == {f"ashby:synthco:{i}" for i in range(20)}


def test_labeling_order_is_not_key_order() -> None:
    # Key order would walk one company's postings in a row; the hash order mixes them.
    items = [item(f"{i:03d}") for i in range(30)]
    order = ll.labeling_order(items, "dev")
    assert order != sorted(order)


def test_next_key_starts_at_the_first_unlabeled() -> None:
    assert ll.next_key(["a", "b", "c"], done={"a"}, skipped=set(), after=None) == "b"


def test_next_key_moves_past_the_current_item_and_wraps() -> None:
    order = ["a", "b", "c", "d"]
    assert ll.next_key(order, done={"c"}, skipped=set(), after="b") == "d"
    assert ll.next_key(order, done={"d"}, skipped=set(), after="c") == "a"


def test_next_key_returns_skipped_items_only_when_nothing_else_is_left() -> None:
    order = ["a", "b", "c"]
    assert ll.next_key(order, done=set(), skipped={"a"}, after=None) == "b"
    assert ll.next_key(order, done={"b", "c"}, skipped={"a"}, after="c") == "a"


def test_next_key_is_none_when_everything_is_labeled() -> None:
    assert ll.next_key(["a", "b"], done={"a", "b"}, skipped={"a"}, after="a") is None


def test_next_key_with_an_unknown_current_key_starts_from_the_top() -> None:
    assert ll.next_key(["a", "b"], done=set(), skipped=set(), after="gone") == "a"


def test_progress_counts_only_items_in_the_order() -> None:
    assert ll.progress(["a", "b", "c"], {"a", "zzz"}) == (1, 3)


# --- the blind posting view ----------------------------------------------------------


def test_posting_view_shows_header_and_paragraphs_in_id_order() -> None:
    snap = snapshot(paragraphs=[{"id": 2, "text": "Second."}, {"id": 1, "text": "First."}])
    view = ll.posting_view(snap)
    assert view.header.startswith("SynthCo")
    assert "Senior AI Engineer" in view.header
    assert "workplace type: Hybrid" in view.header  # ATS hints are fine to show
    assert [pid for pid, _ in view.paragraphs] == [1, 2]


def test_posting_view_never_shows_ats_compensation() -> None:
    # Blind labeling: ATS pay is the independent label extraction is checked against,
    # so seeing it would turn the human label into a copy of the ATS one.
    view = ll.posting_view(snapshot())
    shown = view.header + " ".join(text for _, text in view.paragraphs)
    assert "987" not in shown
    assert "999" not in shown


def test_snapshot_problem_flags_missing_and_changed_text() -> None:
    assert ll.snapshot_problem(item("1"), None) is not None
    assert ll.snapshot_problem(item("1", content_hash="other"), snapshot()) is not None
    assert ll.snapshot_problem(item("1"), snapshot()) is None


# --- building a label ----------------------------------------------------------------


def test_build_label_from_a_complete_form() -> None:
    result = build(form())
    assert result.errors == []
    label = result.label
    assert label is not None
    assert label.key == "ashby:synthco:1"
    assert label.content_hash == "h1"  # the manifest's hash: what was labeled
    assert label.salary_ranges == [
        GoldSalaryRange(
            location="San Francisco, CA",
            min=180000,
            max=220000,
            currency="USD",
            pay_type="annual_base",
        )
    ]
    assert label.labeled_at == NOW


@pytest.mark.parametrize(
    "overrides",
    [
        {"track": []},
        {"track": ["unknown", "platform"]},
        {"track": ["platfrom"]},
        {"seniority": None},
        {"remote_policy": None},
        {"visa_sponsorship": None},
        {"years_min": -1},
        {"required_skills": ["NOT_A_CODE"]},
        {"required_skills": ["PY"], "preferred_skills": ["PY"]},
        {"unsure": ["nonsense"]},
    ],
)
def test_build_label_rejects_invalid_fields(overrides: dict[str, Any]) -> None:
    result = build(form(**overrides))
    assert result.label is None
    assert result.errors


def test_an_unsure_field_may_be_left_blank_and_gets_the_neutral_value() -> None:
    # The field is left out of every metric anyway; forcing a guess would add nothing.
    result = build(
        form(
            track=[],
            seniority=None,
            remote_policy=None,
            visa_sponsorship=None,
            unsure=["track", "seniority", "remote_policy", "visa_sponsorship"],
        )
    )
    assert result.errors == []
    assert result.label is not None
    assert result.label.track == ["unknown"]
    assert result.label.seniority == "unknown"
    assert result.label.remote_policy == "unknown"
    assert result.label.visa_sponsorship == "unstated"


def test_locations_are_trimmed_and_deduplicated_in_order() -> None:
    assert ll.parse_locations(" New York, NY \n\nRemote - US\nNew York,  NY\n") == [
        "New York, NY",
        "Remote - US",
    ]


def test_location_format_warnings() -> None:
    result = build(form(locations_text="SF", salary_rows=[]))
    assert result.label is not None  # a warning never blocks saving
    assert any("SF" in w for w in result.warnings)
    ok = build(form(locations_text="London, United Kingdom\nRemote\nRemote - US", salary_rows=[]))
    assert not any("format" in w for w in ok.warnings)


@pytest.mark.parametrize(
    "row",
    [
        {"location": "San Francisco, CA", "min": 220000, "max": 180000},  # min > max
        {"location": "Austin, TX", "min": 1, "max": 2},  # not one of the locations
        {"location": "San Francisco, CA", "min": None, "max": 200000},  # one-sided
        {"location": "San Francisco, CA", "min": 180000.5, "max": 200000},  # not whole
        {"location": "San Francisco, CA", "min": 1, "max": 2, "currency": "dollars"},
        {"location": "San Francisco, CA", "min": 1, "max": 2, "pay_type": "monthly"},
        {"location": "San Francisco, CA", "min": 0, "max": 2},
    ],
)
def test_build_label_rejects_bad_salary_rows(row: dict[str, Any]) -> None:
    full = {"currency": "USD", "pay_type": "annual_base", **row}
    result = build(form(salary_rows=[full]))
    assert result.label is None
    assert any("salary" in e for e in result.errors)


def test_duplicate_salary_rows_are_rejected() -> None:
    row = {
        "location": "",
        "min": 1000,
        "max": 2000,
        "currency": "USD",
        "pay_type": "hourly",
    }
    result = build(form(salary_rows=[row, dict(row)]))
    assert result.label is None


def test_salary_row_accepts_editor_floats_blank_location_and_lowercase_currency() -> None:
    # The table widget hands back floats (180000.0) and None for empty cells.
    row = {"location": None, "min": 180000.0, "max": 200000.0, "currency": "usd"}
    result = build(form(salary_rows=[{**row, "pay_type": "annual_base"}]))
    assert result.errors == []
    assert result.label is not None
    r = result.label.salary_ranges[0]
    assert (r.location, r.min, r.max, r.currency) == ("", 180000, 200000, "USD")


def test_suspicious_pay_magnitudes_warn() -> None:
    hourly = {"location": "", "min": 150000, "max": 160000, "currency": "USD"}
    annual = {"location": "", "min": 180, "max": 220, "currency": "USD"}
    w1 = build(form(salary_rows=[{**hourly, "pay_type": "hourly"}])).warnings
    w2 = build(form(salary_rows=[{**annual, "pay_type": "annual_base"}])).warnings
    assert any("hourly" in w for w in w1)
    assert any("annual" in w for w in w2)


def test_unknown_seniority_with_years_warns() -> None:
    result = build(form(seniority="unknown", years_min=6))
    assert result.label is not None
    assert any("years" in w for w in result.warnings)


def test_onsite_with_a_remote_location_warns() -> None:
    result = build(form(remote_policy="onsite", locations_text="Remote - US", salary_rows=[]))
    assert any("remote" in w.lower() for w in result.warnings)


# --- salary table and form round trips ------------------------------------------------


def test_salary_rows_from_editor_drops_blank_rows() -> None:
    data: dict[str, list[Any]] = {
        "location": ["", None],
        "min": [100.0, None],
        "max": [200.0, None],
        "currency": ["USD", None],
        "pay_type": ["hourly", None],
    }
    assert ll.salary_rows_from_editor(data) == [
        {"location": "", "min": 100.0, "max": 200.0, "currency": "USD", "pay_type": "hourly"}
    ]


def test_salary_editor_data_has_every_column_even_when_empty() -> None:
    # The table widget infers its columns from the data, so an empty table still needs them.
    assert ll.salary_editor_data([]) == {c: [] for c in ll.SALARY_COLUMNS}


def test_form_from_label_round_trips() -> None:
    first = build(form()).label
    assert first is not None
    values = ll.form_from_label(first)
    again = ll.build_label(item=item("1"), values=values, labeler="me", now=NOW).label
    assert again == first


def test_form_round_trip_through_the_salary_editor() -> None:
    first = build(form()).label
    assert first is not None
    rows = ll.salary_rows_from_editor(ll.salary_editor_data(first.salary_ranges))
    again = build(form(salary_rows=rows)).label
    assert again is not None
    assert again.salary_ranges == first.salary_ranges


def test_blank_form_has_no_preselected_answers() -> None:
    # No defaults to anchor on: the labeler must choose each value.
    blank = ll.blank_form()
    assert blank.track == []
    assert blank.seniority is None
    assert blank.remote_policy is None
    assert blank.visa_sponsorship is None


def test_skill_option_label_includes_the_description() -> None:
    assert ll.skill_option("EVALS") == "EVALS — Evals and quality measurement"


def test_label_is_a_posting_label() -> None:
    label = build(form()).label
    assert isinstance(label, PostingLabel)


# --- pre-label suggestions -------------------------------------------------------------

SOURCE = "prelabel.v1/claude-opus-5-5"


def suggestion(**overrides: Any) -> Suggestion:
    data: dict[str, Any] = {
        "key": "ashby:synthco:1",
        "content_hash": "h1",
        "source": SOURCE,
        "track": ["research"],
        "seniority": "staff_plus",
        "years_min": 8,
        "salary_ranges": [],
        "locations": ["New York, NY", "Remote - US"],
        "remote_policy": "remote",
        "visa_sponsorship": "no",
        "required_skills": ["MLFUND"],
        "preferred_skills": [],
        "created_at": NOW,
    }
    data.update(overrides)
    return Suggestion.model_validate(data)


def labels(n_blind: int, n_prefilled: int = 0) -> dict[str, PostingLabel]:
    out: dict[str, PostingLabel] = {}
    for i in range(n_blind + n_prefilled):
        prefill = None if i < n_blind else SOURCE
        label = ll.build_label(
            item=item(f"l{i}"), values=form(), labeler="me", now=NOW, prefill=prefill
        ).label
        assert label is not None
        out[label.key] = label
    return out


def test_blind_label_has_no_prefill_and_old_rows_still_load() -> None:
    label = build(form()).label
    assert label is not None
    assert label.prefill is None
    # Rows saved before the field existed have no "prefill" key at all.
    raw = label.model_dump(mode="json")
    del raw["prefill"]
    assert PostingLabel.model_validate(raw).prefill is None


def test_build_label_records_the_prefill_source() -> None:
    label = ll.build_label(item=item("1"), values=form(), labeler="me", now=NOW, prefill=SOURCE)
    assert label.label is not None
    assert label.label.prefill == SOURCE


def test_blind_count_ignores_prefilled_labels() -> None:
    assert ll.blind_count(labels(3, 4)) == 3


def test_no_suggestion_before_the_blind_minimum() -> None:
    start = ll.initial_form(
        item("1"),
        "dev",
        existing=None,
        suggestion=suggestion(),
        blind_labeled=ll.BLIND_MINIMUM - 1,
    )
    assert start == ll.FormStart(values=ll.blank_form(), prefill=None)


def test_suggestion_fills_an_unlabeled_dev_item_once_enough_are_blind() -> None:
    start = ll.initial_form(
        item("1"),
        "dev",
        existing=None,
        suggestion=suggestion(),
        blind_labeled=ll.BLIND_MINIMUM,
    )
    assert start.prefill == SOURCE
    assert start.values.track == ["research"]
    assert start.values.seniority == "staff_plus"
    assert start.values.years_min == 8
    assert start.values.locations_text == "New York, NY\nRemote - US"
    assert start.values.visa_sponsorship == "no"
    assert start.values.unsure == []  # unsure is the labeler's own judgment, never suggested


def test_suggestion_round_trips_into_a_label_unchanged() -> None:
    start = ll.initial_form(
        item("1"),
        "dev",
        existing=None,
        suggestion=suggestion(),
        blind_labeled=ll.BLIND_MINIMUM,
    )
    label = ll.build_label(
        item=item("1"), values=start.values, labeler="me", now=NOW, prefill=start.prefill
    ).label
    assert label is not None
    s = suggestion()
    assert (label.track, label.seniority, label.locations, label.remote_policy) == (
        s.track,
        s.seniority,
        s.locations,
        s.remote_policy,
    )


def test_holdout_is_always_blind() -> None:
    start = ll.initial_form(
        item("1", split="holdout"),
        "holdout",
        existing=None,
        suggestion=suggestion(),
        blind_labeled=1000,
    )
    assert start.prefill is None
    assert start.values == ll.blank_form()


@pytest.mark.parametrize(
    "overrides",
    [{"content_hash": "h-old"}, {"key": "ashby:synthco:2"}],
    ids=["text changed since the suggestion", "suggestion for another posting"],
)
def test_a_stale_or_mismatched_suggestion_is_ignored(overrides: dict[str, Any]) -> None:
    start = ll.initial_form(
        item("1"),
        "dev",
        existing=None,
        suggestion=suggestion(**overrides),
        blind_labeled=ll.BLIND_MINIMUM,
    )
    assert start == ll.FormStart(values=ll.blank_form(), prefill=None)


@pytest.mark.parametrize("prefill", [None, SOURCE])
def test_an_existing_label_wins_and_keeps_its_own_prefill(prefill: str | None) -> None:
    existing = ll.build_label(
        item=item("1"), values=form(), labeler="me", now=NOW, prefill=prefill
    ).label
    assert existing is not None
    start = ll.initial_form(
        item("1"),
        "dev",
        existing=existing,
        suggestion=suggestion(),
        blind_labeled=ll.BLIND_MINIMUM,
    )
    # Editing a blind label must not turn it into a prefilled one, and vice versa.
    assert start == ll.FormStart(values=ll.form_from_label(existing), prefill=prefill)


# --- relevance and judge helpers -----------------------------------------------------


def test_keys() -> None:
    assert ll.posting_key("lever", "acme", "x1") == "lever:acme:x1"
    assert ll.relevance_key("synthetic-sam", "lever:acme:x1") == "synthetic-sam:lever:acme:x1"


def test_blind_order_is_a_stable_permutation_that_depends_on_the_salt() -> None:
    keys = [f"k{i}" for i in range(20)]
    a = ll.blind_order(keys, salt="run-1")
    assert sorted(a) == sorted(keys)
    assert a == ll.blind_order(list(reversed(keys)), salt="run-1")
    assert a != keys  # not the model's rank order
    assert a != ll.blind_order(keys, salt="run-2")


def test_format_pay() -> None:
    assert ll.format_pay([]) == "pay not published"
    assert (
        ll.format_pay(
            [
                {
                    "location": "New York, NY",
                    "min": 150000,
                    "max": 200000,
                    "currency": "USD",
                    "pay_type": "annual_base",
                },
                {"location": "", "min": 90, "max": 90, "currency": "USD", "pay_type": "hourly"},
            ]
        )
        == "USD 150,000-200,000 (New York, NY); USD 90/hr"
    )


# --- DB loaders (synthetic rows in the test database) ---------------------------------


def _posting(db: Conn, board_id: int, ext: str, paragraphs: list[dict[str, Any]]) -> int:
    row = db.execute(
        """
        INSERT INTO postings (board_id, external_id, url, title, locations_raw, departments,
                              description_html, cleaned_text, paragraphs, content_hash,
                              cleaner_version, ats_raw)
        VALUES (%s, %s, %s, %s, %s, %s, '<p>x</p>', 'x', %s, %s, 1, %s)
        RETURNING id
        """,
        (
            board_id,
            ext,
            f"https://jobs.example.com/{ext}",
            f"Engineer {ext}",
            ["New York, NY"],
            ["Eng"],
            Jsonb(paragraphs),
            f"hash-{ext}",
            Jsonb({"workplaceType": "Remote"}),
        ),
    ).fetchone()
    assert row is not None
    posting_id: int = row[0]
    db.execute(
        """
        INSERT INTO posting_facts (posting_id, status, facts, display_salary, content_hash)
        VALUES (%s, 'ok', %s, %s, %s)
        """,
        (
            posting_id,
            Jsonb({"track": {"value": ["platform", "product"], "evidence": [1]}}),
            Jsonb(
                [
                    {
                        "location": "",
                        "min": 1,
                        "max": 2,
                        "currency": "USD",
                        "pay_type": "annual_base",
                    }
                ]
            ),
            f"hash-{ext}",
        ),
    )
    return posting_id


@pytest.fixture
def run(db: Conn, empty_tables: None) -> dict[str, int]:
    """One synthetic profile with an ok run (3 matches) and an older failed run."""
    board = db.execute(
        "INSERT INTO boards (ats, board_token, company) VALUES ('ashby', 'synthco', 'SynthCo')"
        " RETURNING id"
    ).fetchone()
    assert board is not None
    paragraphs = [{"id": 1, "text": "Build agents."}, {"id": 2, "text": "Own evals."}]
    p1 = _posting(db, board[0], "a", paragraphs)
    p2 = _posting(db, board[0], "b", paragraphs)
    p3 = _posting(db, board[0], "c", paragraphs)
    prof = db.execute(
        "INSERT INTO profiles (name, facts, filters) VALUES ('synthetic-sam', '{}', '{}')"
        " RETURNING id"
    ).fetchone()
    assert prof is not None
    db.execute(
        "INSERT INTO match_runs (profile_id, status, created_at)"
        " VALUES (%s, 'rerank_failed', now() - interval '1 day')",
        (prof[0],),
    )
    ok = db.execute(
        "INSERT INTO match_runs (profile_id, status) VALUES (%s, 'ok') RETURNING id", (prof[0],)
    ).fetchone()
    assert ok is not None
    run_id: int = ok[0]
    rows = [
        (p1, 1, 2, "Agents work matches.", [1]),
        (p2, 2, 1, "Evals and agents.", [2, 1, 9]),  # 9 doesn't exist
        (p3, 3, None, None, []),  # not re-ranked: no why-note
    ]
    for pid, s1, final, why, ev in rows:
        db.execute(
            "INSERT INTO matches (match_run_id, posting_id, stage1_rank, overlap_score,"
            " final_rank, why, why_evidence) VALUES (%s, %s, %s, 0.5, %s, %s, %s)",
            (run_id, pid, s1, final, why, ev),
        )
    return {"run": run_id, "p1": p1, "p2": p2, "p3": p3}


def test_profiles_and_ok_runs(db: Conn, run: dict[str, int]) -> None:
    assert ll.profiles_with_ok_runs(db) == ["synthetic-sam"]
    runs = ll.ok_runs(db, "synthetic-sam")
    assert [r.id for r in runs] == [run["run"]]  # the failed run is not offered
    assert ll.ok_runs(db, "nobody") == []


def test_relevance_items_in_feed_order_without_description(db: Conn, run: dict[str, int]) -> None:
    items = ll.relevance_items(db, run["run"])
    assert [i.posting_id for i in items] == [run["p2"], run["p1"], run["p3"]]
    first = items[0]
    assert first.posting_key == "ashby:synthco:b"
    assert first.company == "SynthCo"
    assert first.track == ["platform", "product"]
    assert first.pay == "USD 1-2"
    assert first.url == "https://jobs.example.com/b"
    assert ll.relevance_items(db, run["run"], top_n=1) == items[:1]
