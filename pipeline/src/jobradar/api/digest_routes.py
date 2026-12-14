"""Unsubscribe from the digest, and vote on its matches, without signing in
(jobradar/digest.py).

Mounted by `create_app` with `app.include_router(digest_router)`. Not behind the auth
seam: the link in the email is the credential, `?p=<profile id>&t=<HMAC token>`.

- `GET /digest/unsubscribe` only shows a page with a button. It never changes state,
  because mail scanners and link previews open every link in an email.
- `POST /digest/unsubscribe` turns the digest off. The page's button posts here, and so
  does a mail client's one-click unsubscribe (RFC 8058: a POST to the List-Unsubscribe
  URL with the body `List-Unsubscribe=One-Click`). Both carry `p` and `t` in the query
  string, so the body is not read at all (and no form parser is needed).

A bad or missing token is a 400 with one fixed message, whatever was wrong, so the
answer reveals nothing about which profiles exist. A valid link for a deleted profile
answers like a success: there is nothing left to email.

Feedback links work the same way: `/digest/feedback?p=&j=&r=&k=&t=` (profile, posting,
match run, kind, HMAC over all four). GET shows a button; POST records the vote through
`record_feedback` with source `email`, so it lands in the same table the eval tools read.
The page's form adds `e`, a fresh event id per page view: resubmitting that page is
deduplicated, while a later click on another link (or the same one) is a new vote, so
"good, then not relevant, then good" ends on good. One fixed id per link would instead
replay the first vote on the third click and leave "not relevant" as the latest.

These are the only routes that answer HTML: they are opened from an email, not by the
web app. The token is in the URL, so the pages are `no-store` and send no Referer.
"""

import html
from typing import Annotated
from urllib.parse import urlencode
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import HTMLResponse

from jobradar.api.deps import Conn
from jobradar.digest import (
    EMAIL_FEEDBACK_KINDS,
    FEEDBACK_LABEL,
    DigestConfigError,
    EmailFeedbackKind,
    check_feedback_token,
    check_unsubscribe_token,
    secret_from_env,
)
from jobradar.feedback import FeedbackConflictError, FeedbackError, FeedbackIn, record_feedback

# Postgres bigint has at most 19 digits; longer input can't be a profile id.
_MAX_ID_DIGITS = 19
_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def get_digest_secret() -> bytes:
    """Tests override this. Without a configured secret no link can be checked."""
    try:
        return secret_from_env()
    except DigestConfigError as e:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "unsubscribe is not available right now"
        ) from e


Secret = Annotated[bytes, Depends(get_digest_secret)]
P = Annotated[str | None, Query()]
T = Annotated[str | None, Query()]

router = APIRouter(prefix="/digest", tags=["digest"])


def _page(title: str, body: str, status_code: int = 200) -> HTMLResponse:
    doc = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width">'
        '<meta name="robots" content="noindex">'
        f"<title>{html.escape(title)}</title></head>"
        '<body style="font-family:sans-serif;max-width:32rem;margin:3rem auto;padding:0 1rem">'
        f"<h1>{html.escape(title)}</h1>{body}</body></html>"
    )
    return HTMLResponse(doc, status_code=status_code, headers=_HEADERS)


def _bad_link() -> HTMLResponse:
    # One fixed page for every failure, with no digits in it: nothing echoes the input.
    return _page(
        "Link not valid",
        "<p>This unsubscribe link isn't valid. Use the link from your latest digest email.</p>",
        status_code=status.HTTP_400_BAD_REQUEST,
    )


def _verified_profile(p: str | None, t: str | None, secret: bytes) -> int | None:
    if not p or not t or not p.isascii() or not p.isdigit() or len(p) > _MAX_ID_DIGITS:
        return None
    profile_id = int(p)
    return profile_id if check_unsubscribe_token(secret, profile_id, t) else None


@router.get("/unsubscribe", response_class=HTMLResponse)
def get_unsubscribe(secret: Secret, p: P = None, t: T = None) -> HTMLResponse:
    profile_id = _verified_profile(p, t, secret)
    if profile_id is None:
        return _bad_link()
    action = html.escape(f"/digest/unsubscribe?{urlencode({'p': profile_id, 't': t})}")
    return _page(
        "Unsubscribe from the weekly digest?",
        "<p>You'll stop getting the weekly email of new AI Job Radar matches. "
        "Your profile and matches stay as they are.</p>"
        f'<form method="post" action="{action}">'
        '<button type="submit">Unsubscribe</button></form>',
    )


@router.post("/unsubscribe", response_class=HTMLResponse)
def post_unsubscribe(conn: Conn, secret: Secret, p: P = None, t: T = None) -> HTMLResponse:
    profile_id = _verified_profile(p, t, secret)
    if profile_id is None:
        return _bad_link()
    with conn.transaction():
        conn.execute("UPDATE profiles SET digest_enabled = false WHERE id = %s", (profile_id,))
    return _page(
        "You're unsubscribed",
        "<p>You won't get the weekly digest any more.</p>",
    )


# --- feedback links --------------------------------------------------------------------

J = Annotated[str | None, Query()]
R = Annotated[str | None, Query()]
K = Annotated[str | None, Query()]
E = Annotated[str | None, Query()]


def _as_id(value: str | None) -> int | None:
    if not value or not value.isascii() or not value.isdigit() or len(value) > _MAX_ID_DIGITS:
        return None
    return int(value)


def _as_event(value: str | None) -> UUID | None:
    try:
        return UUID(value) if value else None
    except ValueError:
        return None


def _verified_vote(
    secret: bytes, p: str | None, j: str | None, r: str | None, k: str | None, t: str | None
) -> tuple[int, int, int, EmailFeedbackKind] | None:
    ids = (_as_id(p), _as_id(j), _as_id(r))
    kind = next((x for x in EMAIL_FEEDBACK_KINDS if x == k), None)
    if None in ids or kind is None or not t:
        return None
    profile_id, posting_id, run_id = (int(x) for x in ids if x is not None)
    if not check_feedback_token(secret, profile_id, posting_id, run_id, kind, t):
        return None
    return profile_id, posting_id, run_id, kind


def _bad_feedback_link() -> HTMLResponse:
    return _page(
        "Link not valid",
        "<p>This feedback link isn't valid. Use a link from your latest digest email.</p>",
        status_code=status.HTTP_400_BAD_REQUEST,
    )


@router.get("/feedback", response_class=HTMLResponse)
def get_feedback(
    secret: Secret,
    p: P = None,
    j: J = None,
    r: R = None,
    k: K = None,
    t: T = None,
    e: E = None,
) -> HTMLResponse:
    vote = _verified_vote(secret, p, j, r, k, t)
    if vote is None or (e is not None and _as_event(e) is None):
        return _bad_feedback_link()
    profile_id, posting_id, run_id, kind = vote
    query = {"p": profile_id, "j": posting_id, "r": run_id, "k": kind, "t": t, "e": uuid4()}
    action = html.escape(f"/digest/feedback?{urlencode(query)}")
    return _page(
        f"Mark this match as \u201c{FEEDBACK_LABEL[kind]}\u201d?",
        "<p>Your answer improves future matches. You can change it later from the "
        "posting's page.</p>"
        f'<form method="post" action="{action}">'
        f'<button type="submit">{html.escape(FEEDBACK_LABEL[kind])}</button></form>',
    )


@router.post("/feedback", response_class=HTMLResponse)
def post_feedback(
    conn: Conn,
    secret: Secret,
    p: P = None,
    j: J = None,
    r: R = None,
    k: K = None,
    t: T = None,
    e: E = None,
) -> HTMLResponse:
    vote = _verified_vote(secret, p, j, r, k, t)
    event = _as_event(e)
    # No event id: not from our confirmation page (a scanner or a hand-made POST).
    if vote is None or event is None:
        return _bad_feedback_link()
    profile_id, posting_id, run_id, kind = vote
    fb = FeedbackIn(
        client_event_id=event, posting_id=posting_id, match_run_id=run_id, kind=kind, source="email"
    )
    try:
        record_feedback(conn, profile_id, fb)
    except FeedbackConflictError:
        return _bad_feedback_link()  # the event id was used for a different vote
    except FeedbackError:
        # The match is gone (re-matched away, or the profile was deleted): say so plainly.
        return _page(
            "This match is no longer available",
            "<p>We couldn't record your answer because this match has changed since the "
            "email was sent. Newer matches are on your feed.</p>",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    return _page(
        "Thanks, noted",
        f"<p>We recorded \u201c{html.escape(FEEDBACK_LABEL[kind])}\u201d for this match.</p>",
    )
