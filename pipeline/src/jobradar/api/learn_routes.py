"""`POST /me/postings/{posting_id}/learn`: the streamed "what would I need to learn" note.

Mounted by `create_app` with `app.include_router(learn_router)`. The rules (cache key,
validation, recording) live in `jobradar.learn`; this module maps them onto HTTP.

Stream contract (docs/API.md): `200 text/plain; charset=utf-8`, the note's markdown as
it is written, with `X-Learn-Cache: hit` (the stored note, sent as one chunk) or `miss`
(generated now). A failure before any text is a normal JSON error (`502`); a failure
after text has been sent can't change the status any more, so the body is cut off
without the terminating chunk and the client sees a broken stream, which it must treat
as an error (the note is then not cached either).

POST, not GET: a miss spends money and writes a row, and a GET would be prefetched by
browsers and link previews.

Why a sync route and a sync body iterator: the provider SDK calls and psycopg are
synchronous here (see api/app.py). Starlette runs each `next()` of a sync iterator in
its thread pool, so a slow model blocks one worker thread, never the event loop. The
request's connection (`get_conn`, a `yield` dependency) is request-scoped, so it stays
open until the body has been sent and the note can be stored at the end of the stream.
"""

from collections.abc import Callable, Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from jobradar.api.deps import Conn, Me
from jobradar.learn import (
    PROMPT_NAME,
    LearnStartError,
    build_call,
    cache_key,
    cached_note,
    load_target,
    stream_note,
)
from jobradar.llm.base import StreamingProvider
from jobradar.llm.registry import MissingAPIKeyError, get_provider
from jobradar.profiles import ProfileNotFoundError, get_profile
from jobradar.prompts import load_prompt

router = APIRouter()

MEDIA_TYPE = "text/plain; charset=utf-8"
CACHE_HEADER = "X-Learn-Cache"

# Provider name (from the prompt's frontmatter) -> a provider that can stream.
ProviderSource = Callable[[str], StreamingProvider]


def _registry_provider(name: str) -> StreamingProvider:
    provider = get_provider(name)
    if not isinstance(provider, StreamingProvider):
        raise TypeError(f"provider {name!r} cannot stream")
    return provider


def get_learn_providers() -> ProviderSource:
    """A dependency returning a *lookup*, not a provider: a cache hit must not need an
    API key, so the provider is only built on a miss. Tests override this with a fake
    (no paid calls in tests)."""
    return _registry_provider


LearnProviders = Annotated[ProviderSource, Depends(get_learn_providers)]


def _text_response(chunks: Iterator[str], cache: str) -> StreamingResponse:
    return StreamingResponse(
        chunks,
        media_type=MEDIA_TYPE,
        headers={
            CACHE_HEADER: cache,
            # Personal and per-user: never stored by a shared cache.
            "Cache-Control": "private, no-store",
            # Ask reverse proxies (nginx) not to buffer, or the stream arrives at once.
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/me/postings/{posting_id}/learn",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "The note as a plain-text stream; X-Learn-Cache says hit or miss",
            "content": {MEDIA_TYPE: {}},
        },
        404: {"description": "No such posting, or it has no current extracted facts"},
        409: {"description": "The profile has no skills yet, so there is nothing to compare"},
        502: {"description": "The model call failed before any text; nothing was stored"},
        503: {"description": "No LLM API key configured on this server"},
    },
)
def learn(posting_id: int, conn: Conn, me: Me, providers: LearnProviders) -> StreamingResponse:
    target = load_target(conn, posting_id)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "posting not found")
    try:
        _, profile, _ = get_profile(conn, me.name)
    except ProfileNotFoundError as e:  # deleted between auth and this query
        raise HTTPException(status.HTTP_404_NOT_FOUND, "profile not found") from e
    if not profile.skills:
        # Every skill would be a "gap": a paid call that says nothing useful.
        raise HTTPException(status.HTTP_409_CONFLICT, "add your skills to your profile first")

    prompt = load_prompt(PROMPT_NAME)
    key = cache_key(me.id, profile, target, prompt)
    note = cached_note(conn, key)
    if note is not None:
        return _text_response(iter([note]), "hit")

    try:
        provider = providers(prompt.provider)
    except MissingAPIKeyError as e:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "learning notes are not configured"
        ) from e
    call = build_call(prompt, profile, target)
    try:
        chunks = stream_note(conn, provider, call, key, target.paragraph_ids)
    except LearnStartError as e:
        # The message names the outcome only; the client gets a fixed sentence.
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "the model call failed, try again") from e
    return _text_response(chunks, "miss")
