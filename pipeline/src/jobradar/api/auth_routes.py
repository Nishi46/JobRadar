"""Magic-link sign-in routes: request a link, verify it, sign out.

Mounted by `create_app` with `app.include_router(auth_router)`. The routes answer 404
unless `JOBRADAR_AUTH_MODE=session`: with the dev stub or no auth configured there is
nothing for a session to do, and no email should go out.

No account enumeration: `POST /auth/magic-link` answers the same 202 and body whether
or not the address has a profile (the first sign-in creates one anyway, D-054). The
rate limit's 429 doesn't break that either, because it counts links per address
whether or not a profile exists.

Personal data: the address is never logged; the token only travels in the email and
the verify request body.
"""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from jobradar.api.deps import Conn, Settings, bearer_token, get_settings
from jobradar.auth import (
    MAX_TOKEN_LENGTH,
    InvalidTokenError,
    RateLimitedError,
    normalize_email,
    request_magic_link,
    revoke_session,
    verify_magic_link,
)
from jobradar.email import (
    ConsoleEmailSender,
    EmailSender,
    EmailSendError,
    ResendEmailSender,
    magic_link_url,
)

_UNAUTHORIZED = {"WWW-Authenticate": "Bearer"}


# --- models --------------------------------------------------------------------------


class MagicLinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str

    @field_validator("email")
    @classmethod
    def _normalized(cls, v: str) -> str:
        return normalize_email(v)  # InvalidEmailError is a ValueError -> 422


class MagicLinkAccepted(BaseModel):
    status: Literal["sent"] = "sent"
    message: str = "If the address can receive email, a sign-in link is on its way."


class VerifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=MAX_TOKEN_LENGTH)


class SessionOut(BaseModel):
    session_token: str
    expires_at: datetime


# --- dependencies --------------------------------------------------------------------


def _require_session_mode(settings: Annotated[Settings, Depends(get_settings)]) -> None:
    if settings.auth_mode != "session":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "sign-in is not enabled")


def get_email_sender(settings: Annotated[Settings, Depends(get_settings)]) -> EmailSender:
    """Tests override this to capture links."""
    if settings.email_backend == "resend":
        return ResendEmailSender.from_env()
    return ConsoleEmailSender(print_links=settings.env == "dev")


Sender = Annotated[EmailSender, Depends(get_email_sender)]

router = APIRouter(prefix="/auth", tags=["auth"], dependencies=[Depends(_require_session_mode)])


# --- routes --------------------------------------------------------------------------


@router.post(
    "/magic-link",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        429: {"description": "Too many links for this address in the last 15 minutes"},
        503: {"description": "The email provider didn't accept the email"},
    },
)
def post_magic_link(
    body: MagicLinkIn,
    conn: Conn,
    sender: Sender,
    settings: Annotated[Settings, Depends(get_settings)],
) -> MagicLinkAccepted:
    try:
        token = request_magic_link(conn, body.email)
    except RateLimitedError as e:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(e)) from e
    try:
        sender.send_magic_link(body.email, magic_link_url(settings.web_url, token))
    except EmailSendError as e:
        # The stored link is harmless: nobody has the token, and it expires.
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "could not send the email; try again"
        ) from e
    return MagicLinkAccepted()


@router.post("/verify", responses={401: {"description": "Unknown, expired or used link"}})
def post_verify(body: VerifyIn, conn: Conn) -> SessionOut:
    try:
        session = verify_magic_link(conn, body.token)
    except InvalidTokenError as e:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(e)) from e
    return SessionOut(session_token=session.token, expires_at=session.expires_at)


@router.post(
    "/sign-out",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={401: {"description": "No bearer token sent"}},
)
def post_sign_out(conn: Conn, authorization: Annotated[str | None, Header()] = None) -> Response:
    token = bearer_token(authorization)
    if token is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "not signed in", headers=_UNAUTHORIZED)
    # 204 whether or not the session was live: signing out twice is not an error, and
    # the answer says nothing about which tokens exist.
    revoke_session(conn, token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
