"""The HTTP API through FastAPI's TestClient, on the rolled-back test database.

TestClient (from Starlette, built on httpx) calls the app in-process: no server, no
port. `get_conn` is overridden to hand every request the test's own connection, so
whatever a route writes is rolled back with the test like any other DB test.
"""

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from extract_fakes import PARAGRAPHS, Conn, scalar
from feedback_fixtures import ATS_PAY, EXTRACT_PROMPT, RERANK_PROMPT, World, make_world
from jobradar.api.app import create_app
from jobradar.api.deps import DEV_PROFILE_HEADER, Settings, get_conn
from jobradar.facts import TrackField

DEV = Settings(env="test", auth_mode="dev_header")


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
