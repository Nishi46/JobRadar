"""Golden-set sampling (evals/sample.py): strata, balance, company cap, holdout split,
manifest safety and snapshot rebuilds. All postings here are synthetic."""

import json
import random
from collections import Counter
from pathlib import Path
from typing import Any

import psycopg
import pytest

from jobradar.evals import io, paths, sample
from jobradar.evals.sample import Candidate

Conn = psycopg.Connection[Any]

AI = ["platform", "product", "forward_deployed", "research"]


def cand(
    i: int,
    *,
    tracks: tuple[str, ...] = ("other",),
    ats: str = "ashby",
    company: str | None = None,
    stage: str | None = "A",
    pay: str = "none",
) -> Candidate:
    company = company or f"co{i}"
    return Candidate(
        key=f"{ats}:{company}:{i}",
        ats=ats,
        board_token=company,
        external_id=str(i),
        company=company,
        stage=stage,
        content_hash=f"h{i}",
        tracks=tracks,
        pay_source=pay,
    )


def realistic_pool(n: int = 3000, seed: int = 1) -> list[Candidate]:
    """Shaped like the dev DB: ~65% other, ~70% Ashby, few Lever, big companies."""
    rng = random.Random(seed)
    out = []
    for i in range(n):
        r = rng.random()
        if r < 0.65:
            tracks: tuple[str, ...] = ("other",)
        elif r < 0.67:
            tracks = ("unknown",)
        elif r < 0.69:
            tracks = ("forward_deployed", "other")
        elif r < 0.72:
            tracks = ("research",)
        else:
            tracks = tuple(rng.sample(AI[:3], rng.choice([1, 1, 2])))
        ats = rng.choices(["ashby", "greenhouse", "lever"], [0.72, 0.23, 0.05])[0]
        out.append(
            cand(
                i,
                tracks=tracks,
                ats=ats,
                company=f"{ats}-co{rng.randrange(60)}",
                stage=rng.choice(["A", "B", "C", "Late-stage", None]),
                pay=rng.choice(["ats", "text", "none"])
                if ats != "greenhouse"
                else rng.choice(["text", "none"]),
            )
        )
    return out


def draw(pool: list[Candidate], **kw: Any) -> list[Any]:
    args: dict[str, Any] = {"n": 200, "holdout_frac": 0.2, "seed": 7, "max_per_company": 4} | kw
    return sample.draw_sample(pool, **args).items


# --- pure helpers --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tracks", "stratum"),
    [
        (("platform",), "ai_track"),
        (("product", "platform"), "ai_track"),
        (("research",), "ai_track"),
        (("other",), "other_track"),
        (("unknown",), "unknown_or_mixed"),
        (("forward_deployed", "other"), "unknown_or_mixed"),
    ],
)
def test_stratum_of(tracks: tuple[str, ...], stratum: str) -> None:
    assert sample.stratum_of(tracks) == stratum


def test_quotas_follow_shares_and_sum_to_n() -> None:
    assert sample.quotas(200) == {
        "ai_track": 110,
        "other_track": 40,
        "unknown_or_mixed": 20,
        "random": 30,
    }
    for n in (1, 7, 33, 199):
        assert sum(sample.quotas(n).values()) == n


def test_split_is_a_fixed_function_of_the_key() -> None:
    keys = [f"ashby:co:{i}" for i in range(10_000)]
    splits = [sample.split_of(k, 0.2) for k in keys]
    assert splits == [sample.split_of(k, 0.2) for k in keys]
    share = splits.count("holdout") / len(keys)
    assert 0.18 < share < 0.22
    # A bigger holdout only ever moves dev items into holdout, never the other way.
    assert all(
        sample.split_of(k, 0.3) == "holdout"
        for k, s in zip(keys, splits, strict=True)
        if s == "holdout"
    )


# --- draw_sample ---------------------------------------------------------------------


def test_sample_fills_each_stratum_and_respects_company_cap() -> None:
    items = draw(realistic_pool())
    assert len(items) == 200
    assert Counter(i.stratum for i in items) == sample.quotas(200)
    assert max(Counter(i.company for i in items).values()) <= 4
    assert len({i.key for i in items}) == 200


def test_holdout_mirrors_dev_per_stratum_and_split_follows_key() -> None:
    items = draw(realistic_pool())
    for item in items:
        assert item.split == sample.split_of(item.key, 0.2)
    holdout = Counter(i.stratum for i in items if i.split == "holdout")
    for stratum, q in sample.quotas(200).items():
        assert holdout[stratum] == round(q * 0.2)


def test_sample_is_deterministic_and_independent_of_input_order() -> None:
    pool = realistic_pool()
    shuffled = pool[:]
    random.Random(99).shuffle(shuffled)
    assert draw(pool) == draw(shuffled)
    assert {i.key for i in draw(pool)} != {i.key for i in draw(pool, seed=8)}


def test_ai_stratum_spreads_tracks_ats_and_pay() -> None:
    items = draw(realistic_pool())
    pool = {c.key: c for c in realistic_pool()}
    ai = [pool[i.key] for i in items if i.stratum == "ai_track"]
    tracks = Counter(t for c in ai for t in c.tracks)
    # research is ~3% of the pool but must still be well represented
    assert tracks["research"] >= 15
    ats = Counter(c.ats for c in ai)
    assert ats["lever"] >= 10  # ~5% of the pool, balanced up
    pay = Counter(pool[i.key].pay_source for i in items)
    assert min(pay.values()) >= 40


def test_short_stratum_tops_up_from_random() -> None:
    pool = [cand(i, tracks=("other",), company=f"c{i % 80}") for i in range(400)]
    pool += [cand(1000 + i, tracks=("platform",), company=f"p{i}") for i in range(300)]
    pool += [cand(2000, tracks=("unknown",), company="u0")]
    result = sample.draw_sample(pool, n=100, holdout_frac=0.2, seed=1, max_per_company=4)
    counts = Counter(i.stratum for i in result.items)
    assert counts["unknown_or_mixed"] == 1
    assert len(result.items) == 100
    assert (
        counts["random"]
        == sample.quotas(100)["random"] + sample.quotas(100)["unknown_or_mixed"] - 1
    )
    assert result.shortfalls


def test_small_pool_returns_everything_eligible() -> None:
    pool = [cand(i, tracks=("platform",)) for i in range(10)]
    assert len(draw(pool)) == 10


def test_company_cap_is_global_across_strata() -> None:
    pool = [cand(i, tracks=("platform",), company="sevenai") for i in range(50)]
    pool += [cand(100 + i, tracks=("other",), company="sevenai") for i in range(50)]
    assert len(draw(pool, max_per_company=4)) == 4


# --- the database end to end ---------------------------------------------------------


@pytest.fixture
def eval_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(paths, "MANIFEST", tmp_path / "data" / "manifest.json")
    monkeypatch.setattr(paths, "AUTO_LABELS", tmp_path / "data" / "auto_labels.jsonl")
    monkeypatch.setattr(paths, "SNAPSHOTS", tmp_path / "snapshots" / "postings.jsonl")
    return tmp_path


def _board(conn: Conn, ats: str, token: str) -> int:
    row = conn.execute(
        "INSERT INTO boards (ats, board_token, company, stage)"
        " VALUES (%s, %s, %s, 'B') RETURNING id",
        (ats, token, token.title()),
    ).fetchone()
    assert row is not None
    board_id: int = row[0]
    return board_id


def _posting(
    conn: Conn,
    board_id: int,
    ext: str,
    *,
    tracks: list[str],
    pay: str = "none",
    comp: dict[str, Any] | None = None,
    facts: str | None = "ok",
    stale: bool = False,
    status: str = "open",
    title: str | None = None,
) -> int:
    row = conn.execute(
        """
        INSERT INTO postings (board_id, external_id, url, title, locations_raw, departments,
                              description_html, cleaned_text, paragraphs, content_hash,
                              cleaner_version, ats_compensation, ats_raw, status, closed_at)
        VALUES (%s, %s, 'https://example.test/' || %s, %s,
                ARRAY['New York, NY'], ARRAY['Eng'], '<p>x</p>', 'x', %s, %s, 1, %s,
                '{"workplaceType": "Remote"}', %s, CASE WHEN %s = 'closed' THEN now() END)
        RETURNING id
        """,
        (
            board_id,
            ext,
            ext,
            title or f"Synthetic Role {ext}",
            json.dumps([{"id": 1, "text": f"synthetic text {ext}"}]),
            f"hash-{ext}",
            None if comp is None else json.dumps(comp),
            status,
            status,
        ),
    ).fetchone()
    assert row is not None
    if facts is not None:
        conn.execute(
            "INSERT INTO posting_facts (posting_id, status, facts, pay_source, content_hash)"
            " VALUES (%s, %s, %s, %s, %s)",
            (
                row[0],
                facts,
                json.dumps({"track": {"value": tracks, "evidence": [1]}})
                if facts == "ok"
                else None,
                pay,
                "stale" if stale else f"hash-{ext}",
            ),
        )
    posting_id: int = row[0]
    return posting_id


def _seed_db(conn: Conn) -> None:
    ashby = _board(conn, "ashby", "acme")
    lever = _board(conn, "lever", "lev")
    gh = _board(conn, "greenhouse", "gho")
    comp = {"compensationTiers": [{"title": "NYC", "components": [{
        "compensationType": "Salary", "interval": "1 YEAR", "minValue": 150_000,
        "maxValue": 200_000, "currencyCode": "USD"}]}]}  # fmt: skip
    _posting(conn, ashby, "a1", tracks=["platform"], pay="ats", comp=comp)
    _posting(conn, ashby, "a2", tracks=["other"])
    _posting(conn, lever, "l1", tracks=["product"], pay="text")
    _posting(conn, gh, "g1", tracks=["unknown"], pay="text")
    # not eligible: stale facts, failed facts, closed, never extracted
    _posting(conn, gh, "g2", tracks=["platform"], stale=True)
    _posting(conn, gh, "g3", tracks=["platform"], facts="failed")
    _posting(conn, gh, "g4", tracks=["platform"], status="closed")
    _posting(conn, gh, "g5", tracks=["platform"], facts=None)
    # not eligible: internships and co-ops are out of the golden set (LABELING decision 2)
    _posting(conn, gh, "g6", tracks=["platform"], title="Software Engineering Intern")
    _posting(conn, lever, "l2", tracks=["platform"], title="Co-op, Applied AI Platform")
    # eligible despite containing "intern": the rule matches whole words only
    _posting(conn, lever, "l3", tracks=["platform"], title="Engineer, Internal Tools")


ELIGIBLE = {
    "ashby:acme:a1",
    "ashby:acme:a2",
    "lever:lev:l1",
    "lever:lev:l3",
    "greenhouse:gho:g1",
}


def _run(conn: Conn, **kw: Any) -> int:
    args: dict[str, Any] = {
        "n": 200, "holdout_frac": 0.2, "seed": 3, "max_per_company": 4, "force": False,
        "stages": {("ashby", "acme"): "A"},
    } | kw  # fmt: skip
    return sample.run_sample(conn, **args)


@pytest.mark.usefixtures("empty_tables")
def test_run_sample_writes_manifest_snapshots_and_auto_labels(db: Conn, eval_paths: Path) -> None:
    _seed_db(db)
    assert _run(db) == 0

    manifest = io.read_manifest()
    assert manifest is not None and manifest.seed == 3
    assert {i.key for i in manifest.items} == ELIGIBLE
    by_key = {i.key: i for i in manifest.items}
    assert by_key["ashby:acme:a1"].stage == "A"  # from the seed CSV mapping
    assert by_key["lever:lev:l1"].stage == "B"  # falls back to boards.stage

    snaps = io.read_snapshots()
    assert set(snaps) == ELIGIBLE
    a1 = snaps["ashby:acme:a1"]
    assert a1.content_hash == by_key["ashby:acme:a1"].content_hash == "hash-a1"
    assert a1.paragraphs == [{"id": 1, "text": "synthetic text a1"}]
    assert a1.locations == ["New York, NY"] and a1.departments == ["Eng"]

    autos = io.read_auto_labels()
    assert autos["ashby:acme:a1"].salary_ranges is not None
    assert "greenhouse:gho:g1" not in autos


@pytest.mark.usefixtures("empty_tables")
def test_existing_manifest_is_not_overwritten_without_force(db: Conn, eval_paths: Path) -> None:
    _seed_db(db)
    assert _run(db) == 0
    before = paths.MANIFEST.read_text()
    assert _run(db, seed=4) == 1
    assert paths.MANIFEST.read_text() == before
    assert _run(db, seed=4, force=True) == 0
    manifest = io.read_manifest()
    assert manifest is not None and manifest.seed == 4


@pytest.mark.usefixtures("empty_tables")
def test_snapshot_only_rebuilds_and_keeps_old_text_on_change(
    db: Conn, eval_paths: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _seed_db(db)
    assert _run(db) == 0
    old = io.read_snapshots()

    # The posting text changes after labeling; another snapshot file is lost.
    db.execute(
        "UPDATE postings SET content_hash = 'hash-new', paragraphs = %s WHERE external_id = 'a1'",
        (json.dumps([{"id": 1, "text": "edited"}]),),
    )
    snaps = {k: v for k, v in old.items() if k != "lever:lev:l1"}
    io.write_jsonl(paths.SNAPSHOTS, snaps.values())

    assert sample.run_snapshot_only(db) == 0
    rebuilt = io.read_snapshots()
    assert set(rebuilt) == ELIGIBLE
    assert rebuilt["ashby:acme:a1"] == old["ashby:acme:a1"]  # label is for the old text
    assert rebuilt["lever:lev:l1"] == old["lever:lev:l1"]
    err = capsys.readouterr().err
    assert "ashby:acme:a1" in err and "content_hash" in err


@pytest.mark.usefixtures("empty_tables")
def test_snapshot_only_reports_missing_postings(
    db: Conn, eval_paths: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _seed_db(db)
    assert _run(db) == 0
    paths.SNAPSHOTS.unlink()
    db.execute(
        "DELETE FROM posting_facts"
        " WHERE posting_id IN (SELECT id FROM postings WHERE external_id = 'a2')"
    )
    db.execute("DELETE FROM postings WHERE external_id = 'a2'")

    assert sample.run_snapshot_only(db) == 1
    assert set(io.read_snapshots()) == ELIGIBLE - {"ashby:acme:a2"}
    assert "ashby:acme:a2" in capsys.readouterr().err


@pytest.mark.usefixtures("empty_tables")
def test_snapshot_only_without_manifest_fails(db: Conn, eval_paths: Path) -> None:
    assert sample.run_snapshot_only(db) == 1


def test_summary_table_counts_every_dimension() -> None:
    pool = realistic_pool(600)
    result = sample.draw_sample(pool, n=40, holdout_frac=0.2, seed=1, max_per_company=4)
    text = sample.summary_table(result.items, {c.key: c for c in pool})
    for heading in ("stratum", "split", "ats", "stage", "pay_source"):
        assert heading in text
    assert "total" in text
