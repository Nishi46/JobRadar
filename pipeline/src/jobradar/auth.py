"""Magic-link sign-in: emailed one-time links, and the sessions they turn into.

Flow: `request_magic_link` stores a link token for an address and returns it (the
caller emails it); `verify_magic_link` spends the token and starts a session, creating
the profile on the address's first sign-in (D-054); `profile_for_session` resolves a
session token on every request (api/deps.py); `revoke_session` signs out.

Tokens are `secrets.token_urlsafe(32)`: 256 random bits, base64url. Only their sha256
is stored (migration 0008), so the tables can't be replayed into a sign-in. A fast hash
is fine here, unlike for passwords: with 256 random bits there is nothing to guess.

Time comes from Postgres `now()`, not Python, so every expiry is judged on one clock.

Personal data (CLAUDE.md): email addresses and tokens never appear in log lines or in
exception messages.
"""

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from jobradar.profiles import MatchFilters, ProfileFacts

# Short, because the link sits in an inbox (and possibly a forwarded copy or a mail
# scanner's log) and is a full sign-in for whoever opens it first.
MAGIC_LINK_TTL = timedelta(minutes=15)
# Long enough that people rarely have to sign in again, short enough that a stolen
# token from a forgotten browser stops working on its own. Fixed, not sliding: simpler,
# and a session can't be kept alive forever by a thief using it.
SESSION_TTL = timedelta(days=30)
# Links per address per MAGIC_LINK_TTL window, used or not. Caps how many emails anyone
# can make us send to one inbox (about 20 an hour), and is generous for a person
# whose first email was slow to arrive.
MAX_OPEN_LINKS_PER_EMAIL = 5
# 32 bytes = 256 bits: unguessable, and the length most guidance recommends for
# bearer secrets.
TOKEN_BYTES = 32
# RFC 5321's limit on a forward path; anything longer can't be delivered anyway.
MAX_EMAIL_LENGTH = 254
# A token longer than this isn't one of ours; refusing it early avoids hashing
# arbitrarily large input. Ours are 43 characters.
MAX_TOKEN_LENGTH = 128
# Generated profile handles are "user-" plus this many random bytes as hex. 48 bits
# make a collision vanishingly rare at this scale, and the insert retries anyway.
HANDLE_BYTES = 6
_HANDLE_ATTEMPTS = 3

# Deliberately loose: one "@", no spaces, a dot in the domain. Real validation is
# whether the link arrives; strict regexes reject valid addresses.
_EMAIL_SHAPE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

# A profile with nothing in it yet: the resume upload (POST /me/profile/resume) fills
# the facts, and the default filters mean "no constraint".
EMPTY_FACTS = ProfileFacts(skills=[], tracks=[], seniority="unknown", years_experience=None)


class InvalidEmailError(ValueError):
    pass


class RateLimitedError(Exception):
    pass


class InvalidTokenError(Exception):
    """Unknown, expired or already used. One error for all three on purpose: the caller
    learns nothing about which tokens exist."""


@dataclass(frozen=True)
class NewSession:
    token: str
    expires_at: datetime
    profile_id: int


# --- SQL -----------------------------------------------------------------------------

# Serializes link requests for one address, so two concurrent requests can't both pass
# the rate limit check. Released when the transaction ends.
_LOCK_EMAIL = "SELECT pg_advisory_xact_lock(hashtextextended('auth_tokens:' || %s, 0))"

_COUNT_RECENT_LINKS = "SELECT count(*) FROM auth_tokens WHERE email = %s AND expires_at > now()"

_INSERT_LINK = """
    INSERT INTO auth_tokens (email, token_hash, expires_at)
    VALUES (%s, %s, now() + %s)
"""

# One statement both checks and spends the token, so two concurrent verifies of the
# same link can't both succeed.
_SPEND_LINK = """
    UPDATE auth_tokens SET used_at = now()
    WHERE token_hash = %s AND used_at IS NULL AND expires_at > now()
    RETURNING email
"""

# Once one link works, the address's other outstanding links are spent too: fewer
# live sign-ins sitting in an inbox.
_SPEND_OTHER_LINKS = """
    UPDATE auth_tokens SET used_at = now()
    WHERE email = %s AND used_at IS NULL AND expires_at > now()
"""

_PROFILE_BY_EMAIL = "SELECT id FROM profiles WHERE email = %s"

# DO NOTHING on any conflict: on email, a concurrent first sign-in won (we read its
# row next); on name, the generated handle collided (we retry with a new one).
_INSERT_PROFILE = """
    INSERT INTO profiles (name, email, facts, filters)
    VALUES (%s, %s, %s, %s)
    ON CONFLICT DO NOTHING
    RETURNING id
"""

_INSERT_SESSION = """
    INSERT INTO sessions (profile_id, token_hash, expires_at)
    VALUES (%s, %s, now() + %s)
    RETURNING expires_at
"""

_PROFILE_FOR_SESSION = """
    SELECT p.id, p.name
    FROM sessions s JOIN profiles p ON p.id = s.profile_id
    WHERE s.token_hash = %s AND s.revoked_at IS NULL AND s.expires_at > now()
"""

_REVOKE = """
    UPDATE sessions SET revoked_at = now()
    WHERE token_hash = %s AND revoked_at IS NULL
"""


# --- helpers -------------------------------------------------------------------------


def normalize_email(raw: str) -> str:
    email = raw.strip().lower()
    if len(email) > MAX_EMAIL_LENGTH or not _EMAIL_SHAPE.fullmatch(email):
        raise InvalidEmailError("not an email address")
    return email


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _usable(token: str) -> bool:
    return 0 < len(token) <= MAX_TOKEN_LENGTH


def _find_or_create_profile(cur: psycopg.Cursor[Any], email: str) -> int:
    for _ in range(_HANDLE_ATTEMPTS):
        row = cur.execute(_PROFILE_BY_EMAIL, (email,)).fetchone()
        if row is not None:
            return int(row[0])
        # The handle is the profile's name in the CLI and in X-Dev-Profile, and the API
        # returns it: so it must not be the email or derived from it (personal data).
        handle = f"user-{secrets.token_hex(HANDLE_BYTES)}"
        row = cur.execute(
            _INSERT_PROFILE,
            (handle, email, Jsonb(EMPTY_FACTS.model_dump()), Jsonb(MatchFilters().model_dump())),
        ).fetchone()
        if row is not None:
            return int(row[0])
    raise RuntimeError("could not create a profile: handle collisions")


# --- public API ----------------------------------------------------------------------


def request_magic_link(conn: psycopg.Connection[Any], email: str) -> str:
    """Store a new sign-in link for `email` and return its token, for the caller to
    email. Works the same for addresses with and without a profile.

    Raises InvalidEmailError for a malformed address and RateLimitedError when the
    address already has MAX_OPEN_LINKS_PER_EMAIL links in the current window."""
    email = normalize_email(email)
    token = secrets.token_urlsafe(TOKEN_BYTES)
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(_LOCK_EMAIL, (email,))
        row = cur.execute(_COUNT_RECENT_LINKS, (email,)).fetchone()
        if row is not None and row[0] >= MAX_OPEN_LINKS_PER_EMAIL:
            raise RateLimitedError("too many sign-in links requested; try again later")
        cur.execute(_INSERT_LINK, (email, hash_token(token), MAGIC_LINK_TTL))
    return token


def verify_magic_link(conn: psycopg.Connection[Any], token: str) -> NewSession:
    """Spend a sign-in link and start a session for its address's profile, creating an
    empty profile on the first sign-in. Raises InvalidTokenError if the link is
    unknown, expired or already used."""
    if not _usable(token):
        raise InvalidTokenError("invalid or expired sign-in link")
    session_token = secrets.token_urlsafe(TOKEN_BYTES)
    with conn.transaction(), conn.cursor() as cur:
        row = cur.execute(_SPEND_LINK, (hash_token(token),)).fetchone()
        if row is None:
            raise InvalidTokenError("invalid or expired sign-in link")
        email: str = row[0]
        cur.execute(_SPEND_OTHER_LINKS, (email,))
        profile_id = _find_or_create_profile(cur, email)
        session = cur.execute(
            _INSERT_SESSION, (profile_id, hash_token(session_token), SESSION_TTL)
        ).fetchone()
        assert session is not None  # INSERT ... RETURNING always returns the row
    return NewSession(token=session_token, expires_at=session[0], profile_id=profile_id)


def profile_for_session(conn: psycopg.Connection[Any], token: str) -> tuple[int, str] | None:
    """The (id, name) of the profile a live session token belongs to, else None."""
    if not _usable(token):
        return None
    row = conn.execute(_PROFILE_FOR_SESSION, (hash_token(token),)).fetchone()
    return (int(row[0]), str(row[1])) if row is not None else None


def revoke_session(conn: psycopg.Connection[Any], token: str) -> bool:
    """Sign a session out. True if a live-or-expired, unrevoked session was revoked."""
    if not _usable(token):
        return False
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(_REVOKE, (hash_token(token),))
        return cur.rowcount > 0
