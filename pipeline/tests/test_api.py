"""The HTTP API through FastAPI's TestClient, on the rolled-back test database.

TestClient (from Starlette, built on httpx) calls the app in-process: no server, no
port. `get_conn` is overridden to hand every request the test's own connection, so
whatever a route writes is rolled back with the test like any other DB test.
"""

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from extract_fakes import (
    PARAGRAPHS,
    Conn,
    FakeProvider,
    good_facts,
    llm_result,
    make_board,
    make_posting,
    scalar,
)
from feedback_fixtures import (
    ATS_PAY,
    EXTRACT_PROMPT,
    RERANK_PROMPT,
    SYNTHETIC_PROFILE,
    World,
    add_facts,
    make_world,
)
from jobradar.api.app import create_app, get_profile_provider
from jobradar.api.deps import DEV_PROFILE_HEADER, Settings, get_conn
from jobradar.facts import SkillCite, TrackField
from jobradar.llm.base import Outcome
from jobradar.profiles import MatchFilters, ProfileFacts, create_profile

DEV = Settings(env="test", auth_mode="dev_header")
# Invented (CLAUDE.md: never a real resume in tests).
RESUME = (Path(__file__).parent / "fixtures" / "profile_synthetic.md").read_text()


def client_for(db: Conn, settings: Settings = DEV) -> TestClient:
    app = create_app(settings)
    app.dependency_overrides[get_conn] = lambda: db
    return TestClient(app)


@pytest.fixture
def world(db: Conn, empty_tables: None) -> World:
    return make_world(db)


@pytest.fixture
def api(db: Conn, world: World) -> Iterator[TestClient]:
    with client_for(db) as c:
        c.headers[DEV_PROFILE_HEADER] = "alice"
        yield c


def as_bob(api: TestClient) -> dict[str, str]:
    return {DEV_PROFILE_HEADER: "bob"}


def feedback_body(world: World, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "client_event_id": str(uuid.uuid4()),
        "posting_id": world.posting,
        "match_run_id": world.run,
        "kind": "good_match",
        "source": "card",
    }
    body.update(overrides)
    return body


# --- settings and the auth seam ------------------------------------------------------


def test_settings_default_to_production_with_auth_off(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("JOBRADAR_ENV", "JOBRADAR_AUTH_MODE", "JOBRADAR_CORS_ORIGINS"):
        monkeypatch.delenv(var, raising=False)
    s = Settings.from_env()
    assert (s.env, s.auth_mode, s.cors_origins) == ("production", "none", ())


def test_dev_auth_is_refused_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError, match="dev-only"):
        Settings(env="production", auth_mode="dev_header")
    # Forgetting JOBRADAR_ENV counts as production, so the stub alone can't switch on.
    monkeypatch.delenv("JOBRADAR_ENV", raising=False)
    monkeypatch.setenv("JOBRADAR_AUTH_MODE", "dev_header")
    with pytest.raises(ValidationError):
        Settings.from_env()


def test_without_auth_configured_every_user_route_is_401(db: Conn, world: World) -> None:
    with client_for(db, Settings(env="production")) as c:
        c.headers[DEV_PROFILE_HEADER] = "alice"  # ignored: the stub is off
        for path in ("/me/profile", "/me/feed", f"/postings/{world.posting}"):
            assert c.get(path).status_code == 401
        assert c.post("/feedback", json=feedback_body(world)).status_code == 401
        assert c.get("/market/skills").status_code == 401
        assert c.get("/docs").status_code == 404  # no interactive docs in production


def test_dev_auth_needs_a_known_profile(db: Conn, world: World) -> None:
    with client_for(db) as c:
        assert c.get("/me/profile").status_code == 401
        assert c.get("/me/profile", headers={DEV_PROFILE_HEADER: "nobody"}).status_code == 401


def test_healthz(api: TestClient) -> None:
    assert api.get("/healthz").json() == {"status": "ok"}


# --- profile -------------------------------------------------------------------------


def test_profile_never_returns_the_resume(api: TestClient, world: World) -> None:
    r = api.get("/me/profile")
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == world.alice and body["name"] == "alice"
    assert body["has_resume"] is True
    assert "Synthetic resume." not in r.text
    assert body["facts"]["skills"] == ["PY", "RAG"]


def test_patch_profile_replaces_filters(api: TestClient) -> None:
    r = api.patch("/me/profile", json={"filters": {"tracks": ["platform"], "min_pay_usd": 150000}})
    assert r.status_code == 200
    assert r.json()["filters"]["tracks"] == ["platform"]
    assert r.json()["filters"]["min_pay_usd"] == 150000
    assert r.json()["facts"]["skills"] == ["PY", "RAG"]  # untouched


def test_patch_profile_rejects_bad_input(api: TestClient) -> None:
    assert api.patch("/me/profile", json={}).status_code == 422
    bad_skill = {
        "facts": {"skills": ["NOPE"], "tracks": [], "seniority": "senior", "years_experience": 3}
    }
    r = api.patch("/me/profile", json=bad_skill)
    assert r.status_code == 422 and "NOPE" in r.text


# --- feed ----------------------------------------------------------------------------


def test_feed_is_the_latest_run_with_card_fields(api: TestClient, world: World) -> None:
    r = api.get("/me/feed")
    assert r.status_code == 200
    body = r.json()
    run = body["match_run"]
    assert run["id"] == world.run and run["status"] == "ok"
    assert run["rerank"] == dict(
        zip(("prompt_name", "prompt_version", "model"), RERANK_PROMPT, strict=True)
    )

    first, second = body["items"]
    assert (first["rank"], first["posting_id"]) == (1, world.posting)
    assert first["url"] == "https://jobs.example.com/examplo/p1"
    assert first["track"] == ["product"] and first["seniority"] == "senior"
    assert first["locations"] == ["San Francisco, CA"]
    assert first["display_salary"] == ATS_PAY and first["pay_source"] == "ats"
    assert first["why"].startswith("Retrieval work")
    assert first["why_evidence"] == [2] and first["skills_to_learn"] == ["EVALS"]
    assert first["extraction"]["prompt_version"] == EXTRACT_PROMPT[1]
    assert first["facts_fresh"] is True and first["my_feedback"] is None
    # The posting whose extraction failed still appears, with no fields.
    assert second["posting_id"] == world.other
    assert second["track"] is None and second["extraction"] is None and second["why"] is None


def test_feed_never_contains_posting_text(api: TestClient) -> None:
    text = api.get("/me/feed").text
    for paragraph in PARAGRAPHS:
        assert paragraph["text"] not in text
    for key in ("cleaned_text", "description_html", "paragraphs"):
        assert key not in text


def test_feed_shows_my_latest_relevance(api: TestClient, world: World) -> None:
    for kind in ("good_match", "not_relevant"):
        assert api.post("/feedback", json=feedback_body(world, kind=kind)).status_code == 201
    items = api.get("/me/feed").json()["items"]
    assert items[0]["my_feedback"] == "not_relevant"
    # bob's view of the world is his own: no runs yet.
    assert api.get("/me/feed", headers=as_bob(api)).json() == {"match_run": None, "items": []}


def test_feed_by_run_id_is_scoped_to_the_profile(api: TestClient, world: World) -> None:
    assert api.get("/me/feed", params={"match_run_id": world.run}).status_code == 200
    r = api.get("/me/feed", params={"match_run_id": world.run}, headers=as_bob(api))
    assert r.status_code == 404


# --- posting detail ------------------------------------------------------------------


def test_posting_returns_only_cited_paragraphs(api: TestClient, world: World) -> None:
    r = api.get(f"/postings/{world.posting}")
    assert r.status_code == 200
    body = r.json()
    # good_facts cites paragraphs 2-6; paragraph 1 is uncited and must not be returned.
    assert [p["id"] for p in body["evidence_paragraphs"]] == [2, 3, 4, 5, 6]
    assert PARAGRAPHS[0]["text"] not in r.text
    assert body["facts"]["seniority"] == {"value": "senior", "evidence": [3]}
    assert body["display_salary"] == ATS_PAY
    assert body["url"] == "https://jobs.example.com/examplo/p1"
    assert body["match"] is None and body["facts_fresh"] is True


def test_posting_with_match_context(api: TestClient, world: World) -> None:
    body = api.get(f"/postings/{world.posting}", params={"match_run_id": world.run}).json()
    assert body["match"]["why_evidence"] == [2] and body["match"]["rank"] == 1
    # Another profile can't read alice's why-note through the run id.
    r = api.get(
        f"/postings/{world.posting}", params={"match_run_id": world.run}, headers=as_bob(api)
    )
    assert r.status_code == 404


def test_posting_header_citation_returns_the_derived_header(
    db: Conn, api: TestClient, world: World
) -> None:
    # Cite paragraph 0 (the header, D-016) for track on the posting outside the run.
    facts = scalar(db, "SELECT facts FROM posting_facts WHERE posting_id = %s", world.outside)
    facts["track"] = TrackField(value=["product"], evidence=[0]).model_dump()
    db.execute(
        "UPDATE posting_facts SET facts = %s WHERE posting_id = %s",
        (Jsonb(facts), world.outside),
    )
    paras = api.get(f"/postings/{world.outside}").json()["evidence_paragraphs"]
    assert paras[0]["id"] == 0
    assert paras[0]["text"].startswith("Examplo — Senior Applied AI Engineer")


def test_stale_facts_come_without_evidence(db: Conn, api: TestClient, world: World) -> None:
    db.execute("UPDATE postings SET content_hash = 'edited' WHERE id = %s", (world.posting,))
    body = api.get(f"/postings/{world.posting}").json()
    assert body["facts"] is not None and body["facts_fresh"] is False
    assert body["evidence_paragraphs"] == []


def test_posting_without_facts(api: TestClient, world: World) -> None:
    body = api.get(f"/postings/{world.other}").json()
    assert body["facts"] is None and body["evidence_paragraphs"] == []
    assert body["display_salary"] == [] and body["extraction"] is None


def test_missing_posting_is_404(api: TestClient) -> None:
    assert api.get("/postings/999999999").status_code == 404


# --- feedback ------------------------------------------------------------------------


def test_feedback_created_then_replayed(db: Conn, api: TestClient, world: World) -> None:
    body = feedback_body(world)
    first = api.post("/feedback", json=body)
    assert first.status_code == 201
    out = first.json()
    assert out["kind"] == "good_match" and out["rerank"]["prompt_version"] == RERANK_PROMPT[1]
    again = api.post("/feedback", json=body)  # the double click
    assert again.status_code == 200 and again.json() == out
    assert scalar(db, "SELECT count(*) FROM feedback") == 1


def test_feedback_event_id_reuse_conflicts(api: TestClient, world: World) -> None:
    body = feedback_body(world)
    api.post("/feedback", json=body)
    assert api.post("/feedback", json={**body, "kind": "applied"}).status_code == 409


def test_feedback_on_another_profiles_feed_item_is_404(
    db: Conn, api: TestClient, world: World
) -> None:
    r = api.post("/feedback", json=feedback_body(world), headers=as_bob(api))
    assert r.status_code == 404
    assert scalar(db, "SELECT count(*) FROM feedback") == 0


def test_feedback_validation_errors_are_422(api: TestClient, world: World) -> None:
    cases = [
        feedback_body(world, kind="wrong_field"),  # no field
        feedback_body(world, kind="wrong_field", field="seniority", corrected_value="boss"),
        feedback_body(world, match_run_id=None),  # a card without its run
        feedback_body(world, client_event_id="not-a-uuid"),
        feedback_body(world, prompt_version=7),  # provenance is the server's job
        feedback_body(world, posting_id=world.other, kind="wrong_field", field="track"),
    ]
    for body in cases:
        assert api.post("/feedback", json=body).status_code == 422, body


def test_feedback_wrong_field_with_correction(api: TestClient, world: World) -> None:
    body = feedback_body(world, kind="wrong_field", field="seniority", corrected_value="staff_plus")
    out = api.post("/feedback", json=body).json()
    assert out["shown_value"] == "senior"
    assert out["has_correction"] is True and out["corrected_value"] == "staff_plus"
    assert out["extraction"]["prompt_name"] == EXTRACT_PROMPT[0]


def test_feedback_on_a_missing_posting_is_404(api: TestClient, world: World) -> None:
    body = feedback_body(world, posting_id=999999999, match_run_id=None, source="posting_page")
    assert api.post("/feedback", json=body).status_code == 404


def test_feedback_facts_refresh_does_not_rewrite_history(
    db: Conn, api: TestClient, world: World
) -> None:
    out = api.post("/feedback", json=feedback_body(world)).json()
    # Re-extraction with a new prompt replaces posting_facts; the row keeps v2.
    db.execute(
        "UPDATE posting_facts SET prompt_version = 9 WHERE posting_id = %s", (world.posting,)
    )
    row = scalar(db, "SELECT extraction_prompt_version FROM feedback WHERE id = %s", out["id"])
    assert row == EXTRACT_PROMPT[1]


# --- resume upload -------------------------------------------------------------------

# What the fake model "extracts": MADE_UP is not a taxonomy code and the duplicate PY
# must go, so the stored facts show the route went through clean_extracted.
EXTRACTED = ProfileFacts(
    skills=["PY", "EVALS", "MADE_UP", "PY", "BACKEND"],
    tracks=["platform"],
    seniority="mid",
    years_experience=5,
)


def use_provider(api: TestClient, provider: FakeProvider) -> None:
    api.app.dependency_overrides[get_profile_provider] = lambda: provider  # type: ignore[attr-defined]


def test_resume_upload_replaces_facts_and_keeps_filters(api: TestClient, world: World) -> None:
    # The user's own edits: filters must survive the upload, facts must not.
    api.patch("/me/profile", json={"filters": {"tracks": ["platform"], "min_pay_usd": 150000}})
    provider = FakeProvider([llm_result("ok", EXTRACTED)])
    use_provider(api, provider)

    r = api.post("/me/profile/resume", json={"resume_text": RESUME})

    assert r.status_code == 200
    body = r.json()
    assert body["facts"] == {
        "skills": ["PY", "EVALS", "BACKEND"],
        "tracks": ["platform"],
        "seniority": "mid",
        "years_experience": 5,
    }
    assert body["filters"]["tracks"] == ["platform"] and body["filters"]["min_pay_usd"] == 150000
    assert body["has_resume"] is True and body["id"] == world.alice
    assert RESUME not in r.text
    assert body == api.get("/me/profile").json()  # the same shape as GET /me/profile
    assert len(provider.calls) == 1 and provider.calls[0].sensitive


def test_resume_upload_records_a_run_without_output(
    db: Conn, api: TestClient, world: World
) -> None:
    use_provider(api, FakeProvider([llm_result("ok", EXTRACTED)]))
    api.post("/me/profile/resume", json={"resume_text": RESUME})
    runs = db.execute(
        "SELECT profile_id, outcome, output FROM llm_runs WHERE purpose = 'extract_profile'"
    ).fetchall()
    assert runs == [(world.alice, "ok", None)]


def test_bob_without_a_resume_gets_one(api: TestClient) -> None:
    use_provider(api, FakeProvider([llm_result("ok", EXTRACTED)]))
    r = api.post("/me/profile/resume", json={"resume_text": RESUME}, headers=as_bob(api))
    assert r.status_code == 200
    assert r.json()["name"] == "bob" and r.json()["has_resume"] is True


@pytest.mark.parametrize(
    "resume_text", ["", "   \n\t  ", "x" * 50_001], ids=["empty", "blank", "too-long"]
)
def test_resume_upload_rejects_blank_or_huge_text(api: TestClient, resume_text: str) -> None:
    provider = FakeProvider([])  # any call would fail the test: nothing is paid for
    use_provider(api, provider)
    r = api.post("/me/profile/resume", json={"resume_text": resume_text})
    assert r.status_code == 422
    assert provider.calls == []


def test_digest_can_be_turned_off_and_back_on(api: TestClient) -> None:
    assert api.get("/me/profile").json()["digest_enabled"] is True
    before = api.get("/me/profile").json()
    r = api.patch("/me/profile", json={"digest_enabled": False})
    assert r.status_code == 200 and r.json()["digest_enabled"] is False
    assert (r.json()["facts"], r.json()["filters"]) == (before["facts"], before["filters"])
    r = api.patch("/me/profile", json={"digest_enabled": True})
    assert r.json()["digest_enabled"] is True


def test_patch_with_nothing_to_change_is_rejected(api: TestClient) -> None:
    assert api.patch("/me/profile", json={}).status_code == 422


def test_a_422_never_echoes_the_resume(api: TestClient) -> None:
    use_provider(api, FakeProvider([]))
    too_long = RESUME + "x" * 50_001
    r = api.post("/me/profile/resume", json={"resume_text": too_long})
    assert r.status_code == 422
    assert RESUME[:40] not in r.text
    assert all("input" not in e for e in r.json()["detail"])
    assert r.json()["detail"][0]["loc"] == ["body", "resume_text"]


def test_sign_in_routes_are_mounted(db: Conn, empty_tables: None) -> None:
    # 401 (bad link) rather than 404 (no such route) proves create_app mounts them.
    with client_for(db, Settings(env="test", auth_mode="session")) as c:
        assert c.post("/auth/verify", json={"token": "not-a-real-token"}).status_code == 401


def test_resume_upload_rejects_a_missing_field(api: TestClient) -> None:
    use_provider(api, FakeProvider([]))
    assert api.post("/me/profile/resume", json={}).status_code == 422
    assert api.post("/me/profile/resume", json={"resume": RESUME}).status_code == 422


def test_resume_at_the_limit_is_accepted(api: TestClient) -> None:
    use_provider(api, FakeProvider([llm_result("ok", EXTRACTED)]))
    r = api.post("/me/profile/resume", json={"resume_text": "x" * 50_000})
    assert r.status_code == 200


@pytest.mark.parametrize("outcome", ["refused", "truncated"])
def test_failed_resume_extraction_is_502_and_changes_nothing(
    db: Conn, api: TestClient, world: World, outcome: Outcome
) -> None:
    before = api.get("/me/profile").json()
    # A truncated reply that echoes the resume: none of it may reach the response.
    leaked = llm_result(outcome, None, raw_text=RESUME[:200], error="stopped early")
    use_provider(api, FakeProvider([leaked]))

    r = api.post("/me/profile/resume", json={"resume_text": RESUME})

    assert r.status_code == 502
    assert r.json() == {"detail": "resume extraction failed, try again"}
    assert api.get("/me/profile").json() == before
    stored = scalar(db, "SELECT resume_text FROM profiles WHERE id = %s", world.alice)
    assert stored == "Synthetic resume."
    # The failed (paid) call is still on record, against the profile.
    runs = db.execute(
        "SELECT profile_id, outcome FROM llm_runs WHERE purpose = 'extract_profile'"
    ).fetchall()
    assert runs == [(world.alice, outcome)]


def test_resume_upload_needs_auth(db: Conn, world: World) -> None:
    with client_for(db) as c:
        provider = FakeProvider([])
        c.app.dependency_overrides[get_profile_provider] = lambda: provider  # type: ignore[attr-defined]
        r = c.post("/me/profile/resume", json={"resume_text": RESUME})
        assert r.status_code == 401
        assert provider.calls == []


# --- market skills -------------------------------------------------------------------


def test_market_skills_counts_open_postings_with_ok_facts(
    db: Conn, api: TestClient, world: World
) -> None:
    # The world has two open postings with good_facts (required PY, RAG; preferred
    # EVALS) and one whose extraction failed. Add one more open posting that repeats a
    # code, cites PY in both lists and cites a code outside the taxonomy, and a closed
    # posting that must not count at all.
    board = make_board(db, token="other")
    extra = make_posting(db, board, external_id="p4", content_hash="hash-p4")
    add_facts(
        db,
        extra,
        good_facts().model_copy(
            update={
                "required_skills": [
                    SkillCite(code="PY", evidence=2),
                    SkillCite(code="PY", evidence=3),
                    SkillCite(code="DATA", evidence=2),
                ],
                "preferred_skills": [
                    SkillCite(code="PY", evidence=6),
                    SkillCite(code="NOT_A_SKILL", evidence=6),
                ],
            }
        ),
        content_hash="hash-p4",
    )
    closed = make_posting(db, board, external_id="p5", content_hash="hash-p5", status="closed")
    add_facts(
        db,
        closed,
        good_facts().model_copy(
            update={"required_skills": [SkillCite(code="SERVING", evidence=2)]}
        ),
        content_hash="hash-p5",
    )

    r = api.get("/market/skills")

    assert r.status_code == 200
    assert r.json() == {
        "total_postings": 3,
        "skills": [
            {"code": "PY", "name": "Python", "required": 3, "preferred": 1},
            # EVALS and RAG tie at 2: code order breaks it.
            {
                "code": "EVALS",
                "name": "Evals and quality measurement",
                "required": 0,
                "preferred": 2,
            },
            {
                "code": "RAG",
                "name": "RAG, retrieval, vector DBs, embeddings",
                "required": 2,
                "preferred": 0,
            },
            {
                "code": "DATA",
                "name": "SQL, data modeling, pipelines",
                "required": 1,
                "preferred": 0,
            },
        ],
    }


def test_market_skills_with_no_postings(db: Conn, empty_tables: None) -> None:
    create_profile(db, "carol", SYNTHETIC_PROFILE, MatchFilters(), resume_text=None)
    with client_for(db) as c:
        r = c.get("/market/skills", headers={DEV_PROFILE_HEADER: "carol"})
    assert r.status_code == 200
    assert r.json() == {"total_postings": 0, "skills": []}
