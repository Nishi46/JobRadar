"""The FastAPI app: profile, match feed, posting detail, feedback and market stats (PLAN M4).

Run it with `make api` (uvicorn with reload, dev auth on). `create_app()` builds a
fresh app from settings, so tests can build one per test with their own settings and
dependency overrides; uvicorn calls it as a factory (`--factory`).

Routes are plain `def`, not `async def`: psycopg here is the synchronous driver, and
FastAPI runs sync routes in a thread pool, so a slow query blocks one worker thread
rather than the event loop. The extraction and matching code is all sync too, which
keeps one code path for the CLI, the workers and the API.

Routes are thin on purpose: SQL and rules live in jobradar.match / profiles /
feedback, and this module turns their results into the response models in
`schemas.py` and their errors into status codes.

Personal data (CLAUDE.md): nothing here logs a request or response body, the resume is
never returned (`has_resume` only), and the profile is identified by the auth seam
(`/me/...`), never by a name or id in the URL, which would end up in access logs.
"""

import logging
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row
from pydantic import ValidationError

from jobradar.api.auth_routes import router as auth_router
from jobradar.api.deps import DEV_PROFILE_HEADER, Conn, Me, Settings
from jobradar.api.digest_routes import router as digest_router
from jobradar.api.learn_routes import router as learn_router
from jobradar.api.schemas import (
    FeedItem,
    FeedOut,
    Health,
    MarketSkillsOut,
    MatchContext,
    MatchRunOut,
    Paragraph,
    PostingDetail,
    ProfileOut,
    ProfileUpdate,
    ResumeUpload,
    SkillCount,
)
from jobradar.facts import PostingFacts, SalaryRange
from jobradar.feedback import (
    FeedbackConflictError,
    FeedbackIn,
    FeedbackInvalidError,
    FeedbackKind,
    FeedbackNotFoundError,
    FeedbackOut,
    PromptRef,
    current_relevance,
    record_feedback,
)
from jobradar.llm.base import Provider
from jobradar.llm.registry import MissingAPIKeyError, get_provider
from jobradar.match import cited_ids, feed
from jobradar.profiles import PROMPT_NAME as PROFILE_PROMPT
from jobradar.profiles import (
    ProfileExtractionError,
    ProfileNotFoundError,
    extract_into_profile,
    update_profile,
)
from jobradar.prompts import load_prompt
from jobradar.render import HEADER_PARAGRAPH_ID, ats_hints_from_raw, header_paragraph
from jobradar.taxonomy import SKILLS

log = logging.getLogger(__name__)

# --- SQL -----------------------------------------------------------------------------

_PROFILE = """
    SELECT id, name, facts, filters, resume_text IS NOT NULL AS has_resume,
           digest_enabled, created_at, updated_at
    FROM profiles WHERE id = %s
"""

# Newest run first; id breaks a tie between two runs started in the same instant.
_RUN_COLUMNS = "id, created_at, status, candidates, passed_filters, reranked"
_LATEST_RUN = f"""
    SELECT {_RUN_COLUMNS} FROM match_runs
    WHERE profile_id = %s ORDER BY created_at DESC, id DESC LIMIT 1
"""
# Scoped by profile: another profile's run id answers exactly like a missing one.
_OWN_RUN = f"SELECT {_RUN_COLUMNS} FROM match_runs WHERE id = %s AND profile_id = %s"

_RERANK_PROMPT = """
    SELECT prompt_name, prompt_version, model FROM llm_runs
    WHERE match_run_id = %s AND purpose = 'rerank' AND outcome = 'ok'
    ORDER BY id DESC LIMIT 1
"""

# Never description_html or cleaned_text. paragraphs is read so the route can pick
# the cited ones; the rest never leaves this function.
_POSTING = """
    SELECT p.id, b.company, b.ats, p.title, p.url, p.status, p.first_seen, p.closed_at,
           p.locations_raw, p.departments, p.ats_raw, p.paragraphs,
           f.status AS facts_status, f.facts, f.display_salary, f.pay_source,
           f.prompt_name, f.prompt_version, f.model,
           f.content_hash = p.content_hash AS facts_fresh
    FROM postings p
    JOIN boards b             ON b.id = p.board_id
    LEFT JOIN posting_facts f ON f.posting_id = p.id
    WHERE p.id = %s
"""

_MATCH_CONTEXT = """
    SELECT m.match_run_id, m.final_rank, m.stage1_rank, m.why, m.why_evidence,
           m.skills_to_learn
    FROM matches m
    JOIN match_runs r ON r.id = m.match_run_id
    WHERE m.match_run_id = %s AND r.profile_id = %s AND m.posting_id = %s
"""


# Skill demand over the open market: one row per taxonomy code, counting *postings*
# (DISTINCT, so a code cited twice in one list counts once). Codes outside the taxonomy
# are left out by `= ANY(codes)`; validate.py rejects them at extraction, so that only
# matters for rows stored before a taxonomy change. The total rides on every row and
# the LEFT JOIN keeps one row when nothing is cited, so one statement (one snapshot)
# answers both and the counts can't disagree with the total.
_MARKET_SKILLS = """
    WITH base AS (
        SELECT p.id, f.facts
        FROM postings p
        JOIN posting_facts f ON f.posting_id = p.id
        WHERE p.status = 'open' AND f.status = 'ok'
    ),
    cites AS (
        SELECT b.id, 'required' AS list, s->>'code' AS code
        FROM base b, jsonb_array_elements(b.facts->'required_skills') s
        UNION ALL
        SELECT b.id, 'preferred', s->>'code'
        FROM base b, jsonb_array_elements(b.facts->'preferred_skills') s
    ),
    counts AS (
        SELECT code,
               count(DISTINCT id) FILTER (WHERE list = 'required')  AS required,
               count(DISTINCT id) FILTER (WHERE list = 'preferred') AS preferred
        FROM cites
        WHERE code = ANY(%(codes)s)
        GROUP BY code
    )
    SELECT (SELECT count(*) FROM base) AS total, c.code, c.required, c.preferred
    FROM (SELECT 1) AS one
    LEFT JOIN counts c ON true
    ORDER BY c.required + c.preferred DESC, c.code
"""

_EXTRACTION_FAILED = "resume extraction failed, try again"


# --- dependencies --------------------------------------------------------------------


def get_profile_provider() -> Provider:
    """The provider the profile-extraction prompt names. A dependency so tests swap in
    a fake (no paid calls in tests); get_provider caches the real client."""
    try:
        return get_provider(load_prompt(PROFILE_PROMPT).provider)
    except MissingAPIKeyError as e:
        # A server without the key can still serve everything else; say so plainly.
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "resume extraction is not configured"
        ) from e


ProfileProvider = Annotated[Provider, Depends(get_profile_provider)]


# --- helpers -------------------------------------------------------------------------


def _prompt_ref(name: str | None, version: int | None, model: str | None) -> PromptRef | None:
    if name is None or version is None:
        return None
    return PromptRef(prompt_name=name, prompt_version=version, model=model)


def _run_out(conn: Conn, run: dict[str, Any]) -> MatchRunOut:
    rerank = None
    if run["status"] == "ok":
        row = conn.execute(_RERANK_PROMPT, (run["id"],)).fetchone()
        if row is not None:
            rerank = _prompt_ref(*row)
    return MatchRunOut(**run, rerank=rerank)


def _not_found(what: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")


def _feed_item(r: dict[str, Any], my_feedback: FeedbackKind | None) -> FeedItem:
    # A failed extraction row still names its prompt, but nothing it produced is
    # shown, so the card reports no extraction at all.
    ok = r["facts_status"] == "ok"
    return FeedItem(
        # final_rank is NULL only mid-write; stage-1 rank is the same fallback
        # order the feed query sorts by.
        rank=r["final_rank"] if r["final_rank"] is not None else r["stage1_rank"],
        posting_id=r["posting_id"],
        company=r["company"],
        title=r["title"],
        url=r["url"],
        posting_status=r["posting_status"],
        track=r["track"],
        seniority=r["seniority"],
        remote_policy=r["remote_policy"],
        locations=r["locations"],
        display_salary=[SalaryRange.model_validate(s) for s in r["display_salary"] or []]
        if ok
        else [],
        pay_source=r["pay_source"] if ok else None,
        why=r["why"],
        why_evidence=r["why_evidence"],
        skills_to_learn=r["skills_to_learn"],
        extraction=_prompt_ref(r["prompt_name"], r["prompt_version"], r["model"]) if ok else None,
        facts_fresh=bool(r["facts_fresh"]),
        my_feedback=my_feedback,
    )


# --- app -----------------------------------------------------------------------------


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(
        title="AI Job Radar API",
        version="0.1.0",
        # The interactive docs are handy locally and pointless to expose in prod.
        docs_url="/docs" if settings.env != "production" else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.env != "production" else None,
    )
    app.state.settings = settings
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["GET", "POST", "PATCH"],
            allow_headers=["Content-Type", "Authorization", DEV_PROFILE_HEADER],
        )
    app.include_router(auth_router)
    app.include_router(digest_router)
    app.include_router(learn_router)

    @app.exception_handler(RequestValidationError)
    def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI's default 422 echoes each bad field's `input`, which for a resume
        # upload or a sign-in email is personal data. Keep where and why, drop what.
        errors = [{k: v for k, v in e.items() if k not in ("input", "ctx")} for e in exc.errors()]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": jsonable_encoder(errors)},
        )

    if settings.auth_mode == "dev_header":
        log.warning("dev auth is ON (%s header): never expose this server", DEV_PROFILE_HEADER)

    @app.get("/healthz")
    def healthz(conn: Conn) -> Health:
        # Touches the database: an API that can't reach Postgres is not healthy.
        conn.execute("SELECT 1")
        return Health(status="ok")

    # --- profile ---------------------------------------------------------------------

    @app.get("/me/profile")
    def get_my_profile(conn: Conn, me: Me) -> ProfileOut:
        with conn.cursor(row_factory=dict_row) as cur:
            row = cur.execute(_PROFILE, (me.id,)).fetchone()
        if row is None:  # deleted between auth and this query
            raise _not_found("profile")
        return ProfileOut.model_validate(row)

    @app.patch("/me/profile")
    def patch_my_profile(body: ProfileUpdate, conn: Conn, me: Me) -> ProfileOut:
        try:
            update_profile(
                conn,
                me.name,
                facts=body.facts,
                filters=body.filters,
                digest_enabled=body.digest_enabled,
            )
        except ProfileNotFoundError as e:
            raise _not_found("profile") from e
        except ValueError as e:
            # Unknown skill codes: rejected, not cleaned (profiles._check_skills).
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
        return get_my_profile(conn, me)

    @app.post(
        "/me/profile/resume",
        responses={
            502: {"description": "The model returned no usable facts; nothing was changed"},
            503: {"description": "No LLM API key configured on this server"},
        },
    )
    def upload_my_resume(
        body: ResumeUpload, conn: Conn, me: Me, provider: ProfileProvider
    ) -> ProfileOut:
        # `me` comes before `provider` so an unauthenticated caller gets 401, not 503.
        # A paid call: the new facts replace the stored ones whole (user edits too);
        # filters stay. Nothing here logs the resume or the facts.
        try:
            extract_into_profile(conn, provider, me.id, body.resume_text)
        except ProfileNotFoundError as e:
            raise _not_found("profile") from e
        except ProfileExtractionError as e:
            # The message names the outcome only (profiles.ProfileExtractionError), but
            # the client gets a fixed sentence regardless: model output never leaves.
            log.warning("profile %s: resume extraction failed: %s", me.id, e)
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, _EXTRACTION_FAILED) from e
        return get_my_profile(conn, me)

    # --- feed ------------------------------------------------------------------------

    @app.get("/me/feed")
    def get_my_feed(
        conn: Conn,
        me: Me,
        match_run_id: Annotated[int | None, Query(description="default: latest run")] = None,
    ) -> FeedOut:
        with conn.cursor(row_factory=dict_row) as cur:
            if match_run_id is None:
                run = cur.execute(_LATEST_RUN, (me.id,)).fetchone()
                if run is None:
                    return FeedOut(match_run=None, items=[])
            else:
                run = cur.execute(_OWN_RUN, (match_run_id, me.id)).fetchone()
                if run is None:
                    raise _not_found("match run")
        rows = feed(conn, run["id"])
        mine = current_relevance(conn, me.id, [r["posting_id"] for r in rows])
        items = [_feed_item(r, mine.get(r["posting_id"])) for r in rows]
        return FeedOut(match_run=_run_out(conn, run), items=items)

    # --- posting ---------------------------------------------------------------------

    @app.get("/postings/{posting_id}")
    def get_posting(
        posting_id: int,
        conn: Conn,
        me: Me,
        match_run_id: Annotated[int | None, Query(description="add this feed's why-note")] = None,
    ) -> PostingDetail:
        # Postings aren't personal, but the route still requires a signed-in caller:
        # an open endpoint returning extracted employer content invites scraping.
        with conn.cursor(row_factory=dict_row) as cur:
            p = cur.execute(_POSTING, (posting_id,)).fetchone()
            if p is None:
                raise _not_found("posting")
            ctx = None
            if match_run_id is not None:
                ctx = cur.execute(_MATCH_CONTEXT, (match_run_id, me.id, posting_id)).fetchone()
                if ctx is None:
                    raise _not_found("feed item")

        facts: PostingFacts | None = None
        if p["facts_status"] == "ok":
            try:
                facts = PostingFacts.model_validate(p["facts"])
            except ValidationError:
                # Stored facts from an older schema (match.load_candidates does the same).
                # The posting id is enough to find it; the content stays out of logs.
                log.warning("posting %s: stored facts no longer parse", posting_id)
        fresh = facts is not None and bool(p["facts_fresh"])

        cited: set[int] = set()
        if fresh and facts is not None:
            cited = cited_ids(facts)
            if ctx is not None:
                cited |= set(ctx["why_evidence"])
        by_id = {int(para["id"]): str(para["text"]) for para in p["paragraphs"]}
        evidence = [Paragraph(id=i, text=by_id[i]) for i in sorted(cited) if i in by_id]
        if HEADER_PARAGRAPH_ID in cited:
            # The header is derived, never stored (D-016): rebuild it exactly as
            # extraction rendered it, so the highlighted text is what the model read.
            header = header_paragraph(
                company=p["company"],
                title=p["title"],
                locations=p["locations_raw"],
                departments=p["departments"],
                ats_hints=ats_hints_from_raw(p["ats"], p["ats_raw"]),
            )
            evidence.insert(0, Paragraph(id=header["id"], text=header["text"]))

        return PostingDetail(
            id=p["id"],
            company=p["company"],
            title=p["title"],
            url=p["url"],
            status=p["status"],
            first_seen=p["first_seen"],
            closed_at=p["closed_at"],
            facts=facts,
            facts_fresh=fresh,
            display_salary=[SalaryRange.model_validate(s) for s in p["display_salary"] or []]
            if facts is not None
            else [],
            pay_source=p["pay_source"] if facts is not None else None,
            extraction=_prompt_ref(p["prompt_name"], p["prompt_version"], p["model"])
            if facts is not None
            else None,
            evidence_paragraphs=evidence,
            match=MatchContext(
                match_run_id=ctx["match_run_id"],
                rank=ctx["final_rank"] if ctx["final_rank"] is not None else ctx["stage1_rank"],
                why=ctx["why"],
                why_evidence=ctx["why_evidence"],
                skills_to_learn=ctx["skills_to_learn"],
            )
            if ctx is not None
            else None,
            my_feedback=current_relevance(conn, me.id, [posting_id]).get(posting_id),
        )

    # --- market ----------------------------------------------------------------------

    @app.get("/market/skills")
    def get_market_skills(conn: Conn, me: Me) -> MarketSkillsOut:
        # `me` is unused beyond auth: the counts aren't personal, but like postings they
        # are derived from employer content, so only signed-in callers get them.
        with conn.cursor(row_factory=dict_row) as cur:
            rows = cur.execute(_MARKET_SKILLS, {"codes": sorted(SKILLS)}).fetchall()
        return MarketSkillsOut(
            total_postings=rows[0]["total"],
            skills=[
                SkillCount(
                    code=r["code"],
                    name=SKILLS[r["code"]],
                    required=r["required"],
                    preferred=r["preferred"],
                )
                for r in rows
                if r["code"] is not None  # the LEFT JOIN's empty row
            ],
        )

    # --- feedback --------------------------------------------------------------------

    @app.post(
        "/feedback",
        status_code=status.HTTP_201_CREATED,
        responses={
            200: {"description": "Replay of an already recorded client_event_id"},
            404: {"description": "No such posting, or no such item in your feeds"},
            409: {"description": "client_event_id reused for different feedback"},
        },
    )
    def post_feedback(body: FeedbackIn, conn: Conn, me: Me, response: Response) -> FeedbackOut:
        try:
            row, created = record_feedback(conn, me.id, body)
        except FeedbackNotFoundError as e:
            raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
        except FeedbackConflictError as e:
            raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
        except FeedbackInvalidError as e:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
        if not created:
            # Same body as the first time, different status: the client can tell a
            # replay from a new vote, and either way the UI state is the same.
            response.status_code = status.HTTP_200_OK
        return row

    return app
