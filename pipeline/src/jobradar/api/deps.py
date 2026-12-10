"""Settings, the database connection and the auth seam, as FastAPI dependencies.

FastAPI "dependencies" are plain functions a route names in its signature
(`conn: Conn`); FastAPI calls them per request and passes the result in. Tests swap
any of them with `app.dependency_overrides[...]`, which is how the API tests run
inside the rolled-back test transaction instead of on a fresh connection.

**Auth seam.** Every route that touches a user's data depends on `current_profile`,
and nothing else decides who the caller is. Magic-link sign-in (M4, later) replaces
the inside of that one function with a session lookup; routes don't change.

Until then there is one dev-only stub, the `X-Dev-Profile: <profile name>` header. It
can't be switched on in production by accident because it needs two opt-ins, and the
default for both is "off":

- `JOBRADAR_AUTH_MODE=dev_header` turns it on. With the variable unset (the default
  `none`), every authenticated route answers 401: a deploy that forgets auth config
  fails closed, not open.
- `JOBRADAR_ENV` must be `dev` or `test`. It defaults to `production`, and
  `Settings` refuses to build (so the app refuses to start) when the stub is on in
  production.

`make api` sets both for local work. The header carries a profile *name*, which is
the profile's handle in the CLI, not personal data; headers are not logged anyway.
"""

import os
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated, Any, Literal

import psycopg
from fastapi import Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, model_validator

from jobradar.db import connect

Env = Literal["dev", "test", "production"]
AuthMode = Literal["none", "dev_header"]

DEV_PROFILE_HEADER = "X-Dev-Profile"


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    # Unset means production: the safe reading of "nobody configured this".
    env: Env = "production"
    auth_mode: AuthMode = "none"
    # Browser origins allowed to call the API directly (the Next.js dev server). Empty
    # = no CORS headers at all, which is right when the web app calls server-side.
    cors_origins: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _no_dev_auth_in_production(self) -> "Settings":
        if self.auth_mode == "dev_header" and self.env == "production":
            raise ValueError(
                "JOBRADAR_AUTH_MODE=dev_header is a dev-only stub and is refused when "
                "JOBRADAR_ENV is production (or unset). Set JOBRADAR_ENV=dev locally."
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


def current_profile(
    conn: Conn,
    settings: Annotated[Settings, Depends(get_settings)],
    x_dev_profile: Annotated[str | None, Header(alias=DEV_PROFILE_HEADER)] = None,
) -> CurrentProfile:
    """Who is calling. The only place that answers that question (see module doc)."""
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
