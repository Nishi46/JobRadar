"""Unsubscribe from the weekly digest without signing in (jobradar/digest.py).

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

These are the only routes that answer HTML: they are opened from an email, not by the
web app. The token is in the URL, so the pages are `no-store` and send no Referer.
"""

import html
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import HTMLResponse

from jobradar.api.deps import Conn
from jobradar.digest import DigestConfigError, check_unsubscribe_token, secret_from_env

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
