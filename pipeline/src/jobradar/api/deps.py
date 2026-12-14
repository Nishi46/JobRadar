"""Settings, the database connection and the auth seam, as FastAPI dependencies.

FastAPI "dependencies" are plain functions a route names in its signature
(`conn: Conn`); FastAPI calls them per request and passes the result in. Tests swap
any of them with `app.dependency_overrides[...]`, which is how the API tests run
inside the rolled-back test transaction instead of on a fresh connection.

**Auth seam.** Every route that touches a user's data depends on `current_profile`,
and nothing else decides who the caller is. `JOBRADAR_AUTH_MODE` picks how:

- `session`: magic-link sign-in (jobradar/auth.py, api/auth_routes.py). Requests send
  `Authorization: Bearer <session token>`. In production this mode also needs the
  Resend email backend and an https `JOBRADAR_WEB_URL`, or `Settings` refuses to build.
- `dev_header`: a dev-only stub, the `X-Dev-Profile: <profile name>` header. It can't
  be switched on in production by accident because it needs two opt-ins, and the
  default for both is "off": the mode itself, and `JOBRADAR_ENV` = `dev` or `test`.
  `JOBRADAR_ENV` defaults to `production`, and `Settings` refuses to build (so the
  app refuses to start) when the stub is on in production.
- `none` (the default when unset): every authenticated route answers 401, so a deploy
  that forgets auth config fails closed, not open.

`make api` sets dev_header for local work. The header carries a profile *name*, which
is the profile's handle in the CLI, not personal data; headers are not logged anyway.
"""

import os
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated, Any, Literal

import psycopg
from fastapi import Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, model_validator

from jobradar.auth import profile_for_session
from jobradar.db import connect

Env = Literal["dev", "test", "production"]
AuthMode = Literal["none", "dev_header", "session"]
EmailBackend = Literal["console", "resend"]

DEV_PROFILE_HEADER = "X-Dev-Profile"


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    # Unset means production: the safe reading of "nobody configured this".
    env: Env = "production"
    auth_mode: AuthMode = "none"
    # Browser origins allowed to call the API directly (the Next.js dev server). Empty
    # = no CORS headers at all, which is right when the web app calls server-side.
    cors_origins: tuple[str, ...] = ()
    # The web app's base URL: sign-in emails link to {web_url}/auth/verify?token=...
    web_url: str = "http://localhost:3000"
    # console sends nothing (dev and test); resend needs RESEND_API_KEY and
    # JOBRADAR_EMAIL_FROM (jobradar/email.py).
    email_backend: EmailBackend = "console"

    @model_validator(mode="after")
    def _no_dev_auth_in_production(self) -> "Settings":
        if self.auth_mode == "dev_header" and self.env == "production":
            raise ValueError(
                "JOBRADAR_AUTH_MODE=dev_header is a dev-only stub and is refused when "
                "JOBRADAR_ENV is production (or unset). Set JOBRADAR_ENV=dev locally."
            )
        return self

    @model_validator(mode="after")
    def _real_email_for_production_sign_in(self) -> "Settings":
        # Production sign-in with the console sender would silently email nobody, and an
        # http link would send a sign-in token over the network in clear text.
        if self.auth_mode == "session" and self.env == "production":
            if self.email_backend != "resend":
                raise ValueError(
                    "JOBRADAR_AUTH_MODE=session in production needs JOBRADAR_EMAIL_BACKEND=resend"
                )
            if not self.web_url.startswith("https://"):
                raise ValueError(
                    "JOBRADAR_AUTH_MODE=session in production needs an https JOBRADAR_WEB_URL"
                )
        return self

    @classmethod
    def from_env(cls) -> "Settings":
        origins = os.environ.get("JOBRADAR_CORS_ORIGINS", "")
        return cls.model_validate(
            {
                "env": os.environ.get("JOBRADAR_ENV", "production"),
                "auth_mode": os.environ.get("JOBRADAR_AUTH_MODE", "none"),
                "cors_origins": tuple(o.strip() for o in origins.split(",") if o.strip()),
                "web_url": os.environ.get("JOBRADAR_WEB_URL", "http://localhost:3000"),
                "email_backend": os.environ.get("JOBRADAR_EMAIL_BACKEND", "console"),
            }
        )


def get_settings(request: Request) -> Settings:
    # Stored on the app by create_app, so each app (and each test) has its own.
    settings: Settings = request.app.state.settings
    return settings


def get_conn() -> Iterator[psycopg.Connection[Any]]:
    """One connection per request, autocommit like the workers: every
    `conn.transaction()` block in the code below commits on its own, and nothing stays
    open between requests. A pool (psycopg_pool) replaces this when there is real
    traffic (M5); at a handful of users a connect per request is a few ms."""
    with connect(autocommit=True) as conn:
        yield conn


Conn = Annotated[psycopg.Connection[Any], Depends(get_conn)]


@dataclass(frozen=True)
class CurrentProfile:
    id: int
    name: str


_UNAUTHORIZED = {"WWW-Authenticate": "Bearer"}


def bearer_token(authorization: str | None) -> str | None:
    """The token from an `Authorization: Bearer <token>` header, else None."""
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    token = token.strip()
    return token if scheme.lower() == "bearer" and token else None


def current_profile(
    conn: Conn,
    settings: Annotated[Settings, Depends(get_settings)],
    x_dev_profile: Annotated[str | None, Header(alias=DEV_PROFILE_HEADER)] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> CurrentProfile:
    """Who is calling. The only place that answers that question (see module doc)."""
    if settings.auth_mode == "session":
        token = bearer_token(authorization)
        found = profile_for_session(conn, token) if token else None
        if found is None:
            # One answer for missing, unknown, expired and revoked: nothing to probe.
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED, "not signed in", headers=_UNAUTHORIZED
            )
        return CurrentProfile(id=found[0], name=found[1])
    if settings.auth_mode != "dev_header":
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "sign-in is not available yet", headers=_UNAUTHORIZED
        )
    if not x_dev_profile:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            f"dev auth: send the {DEV_PROFILE_HEADER} header",
            headers=_UNAUTHORIZED,
        )
    row = conn.execute("SELECT id, name FROM profiles WHERE name = %s", (x_dev_profile,)).fetchone()
    if row is None:
        # 401, not 404: the caller isn't anyone we know.
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "dev auth: unknown profile", headers=_UNAUTHORIZED
        )
    return CurrentProfile(id=row[0], name=row[1])


Me = Annotated[CurrentProfile, Depends(current_profile)]
