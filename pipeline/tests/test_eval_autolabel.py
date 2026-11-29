"""ATS auto labels (evals/autolabel.py): which structured ATS fields become ground truth.

Pure tests use hand-built payloads shaped like the real Ashby/Lever responses; the DB
tests use synthetic postings in the test database.
"""

import json
from pathlib import Path
from typing import Any

import psycopg
import pytest

from jobradar.evals import autolabel, paths
from jobradar.evals.io import read_jsonl
from jobradar.evals.schema import AutoLabel, GoldSalaryRange, Snapshot

Conn = psycopg.Connection[Any]


def ashby_comp(*tiers: tuple[str | None, list[dict[str, Any]]]) -> dict[str, Any]:
    return {
        "compensationTiers": [{"title": t, "components": comps} for t, comps in tiers],
        "summaryComponents": None,
    }


def salary(lo: int | None, hi: int | None, interval: str = "1 YEAR") -> dict[str, Any]:
    return {
        "compensationType": "Salary",
        "interval": interval,
        "minValue": lo,
        "maxValue": hi,
        "currencyCode": "USD",
    }


EQUITY = {
    "compensationType": "EquityCashValue",
    "interval": "1 YEAR",
    "minValue": None,
    "maxValue": None,
    "currencyCode": "USD",
}


def label(
    ats: str,
    *,
    comp: dict[str, Any] | list[Any] | None = None,
    raw: dict[str, Any] | None = None,
    locations: list[str] | None = None,
) -> AutoLabel | None:
    return autolabel.auto_label_fields(
        key=f"{ats}:tok:1",
        content_hash="h1",
        ats=ats,
        ats_compensation=comp,
        ats_raw=raw or {},
        locations=locations or ["San Francisco, CA"],
    )


# --- pay -----------------------------------------------------------------------------


def test_ashby_tiers_become_gold_ranges_with_tier_title_as_location() -> None:
    comp = ashby_comp(
        ("San Francisco", [salary(200_000, 250_000), EQUITY]), (None, [salary(150_000, 180_000)])
    )
    got = label("ashby", comp=comp)
    assert got is not None
    assert got.salary_ranges == [
        GoldSalaryRange(
            location="San Francisco",
            min=200_000,
            max=250_000,
            currency="USD",
            pay_type="annual_base",
        ),
        GoldSalaryRange(
            location="", min=150_000, max=180_000, currency="USD", pay_type="annual_base"
        ),
    ]
    assert got.source == "ashby.compensation"
    assert got.remote_policy is None


def test_ashby_hourly_salary_is_labeled_hourly() -> None:
    got = label("ashby", comp=ashby_comp((None, [salary(60, 80, "1 HOUR")])))
    assert got is not None and got.salary_ranges is not None
    assert got.salary_ranges[0].pay_type == "hourly"


def test_ashby_hidden_pay_is_not_a_no_pay_label() -> None:
    # Ashby sends the object with empty tiers when pay is hidden; the text may still
    # state pay, so "no ATS pay" must not become "the posting has no pay".
    assert label("ashby", comp=ashby_comp()) is None


def test_ashby_monthly_salary_component_skips_the_whole_pay_label() -> None:
    # A range we can't represent would make the label silently incomplete.
    comp = ashby_comp(("US", [salary(200_000, 250_000)]), ("DE", [salary(8_000, 9_000, "1 MONTH")]))
    assert label("ashby", comp=comp) is None


def test_ashby_salary_component_with_missing_values_skips_pay() -> None:
    comp = ashby_comp(("US", [salary(200_000, 250_000)]), ("EU", [salary(None, None)]))
    assert label("ashby", comp=comp) is None


def test_lever_salary_range_has_empty_location() -> None:
    comp = {"min": 110_000, "max": 145_000, "currency": "USD", "interval": "per-year-salary"}
    got = label("lever", comp=comp)
    assert got is not None
    assert got.salary_ranges == [
        GoldSalaryRange(
            location="", min=110_000, max=145_000, currency="USD", pay_type="annual_base"
        )
    ]
    assert got.source == "lever.salaryRange"


def test_lever_unknown_interval_is_not_labeled() -> None:
    comp = {"min": 5_000, "max": 6_000, "currency": "USD", "interval": "per-month-salary"}
    assert label("lever", comp=comp) is None


def test_greenhouse_has_no_auto_label() -> None:
    assert label("greenhouse", comp={"min": 1, "max": 2}, raw={"workplaceType": "Remote"}) is None


def test_list_shaped_compensation_is_ignored() -> None:
    assert label("ashby", comp=[1, 2, 3]) is None


# --- remote policy -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ats", "raw", "locations", "expected"),
    [
        ("ashby", {"workplaceType": "Remote", "isRemote": True}, ["US - Remote"], "remote"),
        ("ashby", {"workplaceType": "Remote"}, ["NYC"], "remote"),
        # contradiction inside the ATS payload: not unambiguous
        ("ashby", {"workplaceType": "Remote", "isRemote": False}, ["NYC"], None),
        ("ashby", {"workplaceType": "Hybrid", "isRemote": True}, ["New York, NY"], "hybrid"),
        # a remote location may make "remote" the most flexible option (labeling rule)
        (
            "ashby",
            {"workplaceType": "Hybrid"},
            ["New York, NY", "United States - 100% Remote"],
            None,
        ),
        # ATS "OnSite" often covers hybrid offices (measured on real data): never labeled
        ("ashby", {"workplaceType": "OnSite", "isRemote": False}, ["New York, NY"], None),
        ("ashby", {}, ["New York, NY"], None),
        ("lever", {"workplaceType": "remote"}, ["Remote USA"], "remote"),
        ("lever", {"workplaceType": "hybrid"}, ["Austin, Texas"], "hybrid"),
        ("lever", {"workplaceType": "hybrid"}, ["Austin, Texas", "Remote USA"], None),
        ("lever", {"workplaceType": "onsite"}, ["Geneva"], None),
        ("lever", {"workplaceType": "unspecified"}, ["Geneva"], None),
    ],
)
def test_remote_policy_mapping(
    ats: str, raw: dict[str, Any], locations: list[str], expected: str | None
) -> None:
    got = label(ats, raw=raw, locations=locations)
    if expected is None:
        assert got is None
    else:
        assert got is not None
        assert got.remote_policy == expected
        assert got.salary_ranges is None
        assert got.source == f"{ats}.workplaceType"


def test_pay_and_remote_together_join_sources() -> None:
    comp = {"min": 110_000, "max": 145_000, "currency": "USD", "interval": "per-year-salary"}
    got = label("lever", comp=comp, raw={"workplaceType": "remote"})
    assert got is not None
    assert got.source == "lever.salaryRange+lever.workplaceType"
    assert got.remote_policy == "remote"
    assert got.salary_ranges is not None


def test_auto_label_reads_a_snapshot() -> None:
    snap = Snapshot(
        key="lever:acme:42",
        content_hash="abc",
        company="Acme",
        ats="lever",
        title="Engineer",
        url="https://example.test/42",
        locations=["Remote USA"],
        departments=[],
        paragraphs=[],
        ats_compensation=None,
        ats_raw={"workplaceType": "remote"},
    )
    got = autolabel.auto_label(snap)
    assert got == AutoLabel(
        key="lever:acme:42",
        content_hash="abc",
        source="lever.workplaceType",
        remote_policy="remote",
    )


# --- --all over the database ---------------------------------------------------------


def _posting(
    conn: Conn,
    board_id: int,
    external_id: str,
    *,
    comp: dict[str, Any] | None,
    raw: dict[str, Any],
    facts_status: str | None = "ok",
    stale: bool = False,
    status: str = "open",
) -> None:
    row = conn.execute(
        """
        INSERT INTO postings (board_id, external_id, url, title, locations_raw, description_html,
                              cleaned_text, content_hash, cleaner_version, ats_compensation,
                              ats_raw, status, closed_at)
        VALUES (%s, %s, 'https://example.test/j', 'Synthetic Engineer', ARRAY['New York, NY'],
                '<p>x</p>', 'x', %s, 1, %s, %s, %s,
                CASE WHEN %s = 'closed' THEN now() END)
        RETURNING id
        """,
        (
            board_id,
            external_id,
            f"hash-{external_id}",
            None if comp is None else json.dumps(comp),
            json.dumps(raw),
            status,
            status,
        ),
    ).fetchone()
    assert row is not None
    if facts_status is not None:
        conn.execute(
            "INSERT INTO posting_facts (posting_id, status, facts, content_hash)"
            " VALUES (%s, %s, '{}', %s)",
            (row[0], facts_status, "old" if stale else f"hash-{external_id}"),
        )


@pytest.mark.usefixtures("empty_tables")
def test_all_auto_labels_cover_fresh_ok_postings_only(db: Conn, tmp_path: Path) -> None:
    row = db.execute(
        "INSERT INTO boards (ats, board_token, company)"
        " VALUES ('lever', 'acme', 'Acme') RETURNING id"
    ).fetchone()
    assert row is not None
    board = row[0]
    pay = {"min": 100_000, "max": 120_000, "currency": "USD", "interval": "per-year-salary"}
    _posting(db, board, "ok-pay", comp=pay, raw={"workplaceType": "onsite"})
    _posting(db, board, "ok-closed", comp=None, raw={"workplaceType": "remote"}, status="closed")
    _posting(db, board, "ok-nothing", comp=None, raw={"workplaceType": "onsite"})
    _posting(db, board, "stale", comp=pay, raw={}, stale=True)
    _posting(db, board, "failed", comp=pay, raw={}, facts_status="failed")
    _posting(db, board, "unextracted", comp=pay, raw={}, facts_status=None)

    labels = autolabel.load_all_auto_labels(db)
    assert sorted(lab.key for lab in labels) == ["lever:acme:ok-closed", "lever:acme:ok-pay"]
    by_key = {lab.key: lab for lab in labels}
    assert by_key["lever:acme:ok-pay"].content_hash == "hash-ok-pay"
    assert by_key["lever:acme:ok-closed"].remote_policy == "remote"


@pytest.mark.usefixtures("empty_tables")
def test_main_all_writes_private_file(
    db: Conn, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = db.execute(
        "INSERT INTO boards (ats, board_token, company)"
        " VALUES ('lever', 'acme', 'Acme') RETURNING id"
    ).fetchone()
    assert row is not None
    _posting(db, row[0], "r1", comp=None, raw={"workplaceType": "remote"})
    monkeypatch.setattr(paths, "PRIVATE", tmp_path / "private")

    assert autolabel.write_all_auto_labels(db) == 1
    written = read_jsonl(tmp_path / "private" / "auto_labels_all.jsonl", AutoLabel)
    assert list(written) == ["lever:acme:r1"]


def test_main_requires_all_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        autolabel.main([])
