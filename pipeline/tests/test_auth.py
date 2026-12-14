"""Magic-link tokens and sessions (jobradar.auth), on the rolled-back test database.

Every address is under example.com: no real people in fixtures (CLAUDE.md).

`now()` in Postgres is the start of the *transaction*, and each test runs inside one
outer transaction, so "time passing" is simulated by moving `expires_at` into the past.
"""

import hashlib
from typing import Any

import psycopg
import pytest

from extract_fakes import Conn
from jobradar.auth import (
    MAGIC_LINK_TTL,
    MAX_OPEN_LINKS_PER_EMAIL,
    SESSION_TTL,
    InvalidEmailError,
    InvalidTokenError,
    RateLimitedError,
    normalize_email,
    profile_for_session,
    request_magic_link,
    revoke_session,
    verify_magic_link,
)
from jobradar.profiles import MatchFilters, ProfileFacts

EMAIL = "ada@example.com"


@pytest.fixture
def clean(db: Conn, empty_tables: None) -> None:
    # empty_tables clears profiles (sessions go with them, ON DELETE CASCADE);
    # auth_tokens hangs off no table, so it is cleared here.
    db.execute("DELETE FROM auth_tokens")


def all_values(db: Conn, table: str) -> list[Any]:
    rows = db.execute(f"SELECT * FROM {table}").fetchall()
    return [v for row in rows for v in row]


def expire_links(db: Conn) -> None:
    db.execute("UPDATE auth_tokens SET expires_at = now() - interval '1 second'")


# --- email normalization ---------------------------------------------------------------


def test_normalize_email_strips_and_lowercases() -> None:
    assert normalize_email("  Ada@Example.COM \n") == "ada@example.com"


@pytest.mark.parametrize(
    "bad",
    ["", "   ", "ada", "ada@", "@example.com", "ada@example", "a da@example.com",
     "ada@@example.com", "x" * 250 + "@example.com"],
)  # fmt: skip
def test_normalize_email_rejects_malformed(bad: str) -> None:
    with pytest.raises(InvalidEmailError):
        normalize_email(bad)


# --- magic links -----------------------------------------------------------------------


@pytest.mark.usefixtures("clean")
def test_magic_link_stores_only_the_hash(db: Conn) -> None:
    token = request_magic_link(db, " ADA@example.com ")
    assert len(token) >= 43  # 32 random bytes, base64url
    row = db.execute(
        "SELECT email, token_hash, expires_at - created_at, used_at FROM auth_tokens"
    ).fetchone()
    assert row is not None
    email, token_hash, ttl, used_at = row
    assert email == EMAIL
    assert token_hash == hashlib.sha256(token.encode()).hexdigest()
    assert ttl == MAGIC_LINK_TTL
    assert used_at is None
    assert not any(token in str(v) for v in all_values(db, "auth_tokens"))


@pytest.mark.usefixtures("clean")
def test_magic_links_are_unique(db: Conn) -> None:
    assert request_magic_link(db, EMAIL) != request_magic_link(db, EMAIL)


@pytest.mark.usefixtures("clean")
def test_rate_limit_counts_recent_links_per_normalized_email(db: Conn) -> None:
    for _ in range(MAX_OPEN_LINKS_PER_EMAIL):
        request_magic_link(db, EMAIL)
    with pytest.raises(RateLimitedError):
        request_magic_link(db, "Ada@Example.com")
    # Another address has its own budget.
    request_magic_link(db, "grace@example.com")
    # Once the window has passed, links can be requested again.
    expire_links(db)
    request_magic_link(db, EMAIL)


@pytest.mark.usefixtures("clean")
def test_used_links_still_count_toward_the_rate_limit(db: Conn) -> None:
    # The limit caps how many emails one address receives, used or not.
    for _ in range(MAX_OPEN_LINKS_PER_EMAIL):
        verify_magic_link(db, request_magic_link(db, EMAIL))
    with pytest.raises(RateLimitedError):
        request_magic_link(db, EMAIL)


# --- verification ----------------------------------------------------------------------


@pytest.mark.usefixtures("clean")
def test_verify_is_single_use(db: Conn) -> None:
    token = request_magic_link(db, EMAIL)
    verify_magic_link(db, token)
    with pytest.raises(InvalidTokenError):
        verify_magic_link(db, token)


@pytest.mark.usefixtures("clean")
def test_verify_rejects_expired_and_unknown_tokens(db: Conn) -> None:
    token = request_magic_link(db, EMAIL)
    expire_links(db)
    with pytest.raises(InvalidTokenError):
        verify_magic_link(db, token)
    with pytest.raises(InvalidTokenError):
        verify_magic_link(db, "not-a-token")
    with pytest.raises(InvalidTokenError):
        verify_magic_link(db, "")


@pytest.mark.usefixtures("clean")
def test_verify_spends_the_other_open_links_for_that_email(db: Conn) -> None:
    first = request_magic_link(db, EMAIL)
    second = request_magic_link(db, EMAIL)
    other = request_magic_link(db, "grace@example.com")
    verify_magic_link(db, second)
    with pytest.raises(InvalidTokenError):
        verify_magic_link(db, first)
    verify_magic_link(db, other)  # someone else's link is untouched


@pytest.mark.usefixtures("clean")
def test_first_sign_in_creates_one_empty_profile_and_later_ones_reuse_it(db: Conn) -> None:
    s1 = verify_magic_link(db, request_magic_link(db, EMAIL))
    s2 = verify_magic_link(db, request_magic_link(db, "ADA@example.com"))

    rows = db.execute(
        "SELECT id, name, email, resume_text, facts, filters FROM profiles"
    ).fetchall()
    assert len(rows) == 1
    profile_id, name, email, resume_text, facts, filters = rows[0]
    assert email == EMAIL
    assert resume_text is None
    # The handle is generated, never derived from the address.
    assert name.startswith("user-") and "ada" not in name and "example" not in name
    assert ProfileFacts.model_validate(facts) == ProfileFacts(
        skills=[], tracks=[], seniority="unknown", years_experience=None
    )
    assert MatchFilters.model_validate(filters) == MatchFilters()

    assert s1.profile_id == s2.profile_id == profile_id
    assert s1.token != s2.token


@pytest.mark.usefixtures("clean")
def test_sign_in_attaches_to_an_existing_profile_with_that_email(db: Conn) -> None:
    # e.g. a CLI profile the user later linked to their address.
    existing = db.execute(
        "INSERT INTO profiles (name, email, facts, filters) VALUES ('me', %s, '{}', '{}') "
        "RETURNING id",
        (EMAIL,),
    ).fetchone()
    assert existing is not None
    session = verify_magic_link(db, request_magic_link(db, EMAIL))
    assert session.profile_id == existing[0]
    assert db.execute("SELECT count(*) FROM profiles").fetchone() == (1,)


@pytest.mark.usefixtures("clean")
def test_profile_email_is_unique(db: Conn) -> None:
    db.execute(
        "INSERT INTO profiles (name, email, facts, filters) VALUES ('a', %s, '{}', '{}')", (EMAIL,)
    )
    with pytest.raises(psycopg.errors.UniqueViolation), db.transaction():
        db.execute(
            "INSERT INTO profiles (name, email, facts, filters) VALUES ('b', %s, '{}', '{}')",
            (EMAIL,),
        )
    # CLI profiles have no email, and any number of them may exist.
    db.execute("INSERT INTO profiles (name, facts, filters) VALUES ('c', '{}', '{}')")
    db.execute("INSERT INTO profiles (name, facts, filters) VALUES ('d', '{}', '{}')")


# --- sessions --------------------------------------------------------------------------


@pytest.mark.usefixtures("clean")
def test_session_stores_only_the_hash_and_lasts_30_days(db: Conn) -> None:
    session = verify_magic_link(db, request_magic_link(db, EMAIL))
    row = db.execute(
        "SELECT token_hash, expires_at - created_at, expires_at FROM sessions"
    ).fetchone()
    assert row is not None
    token_hash, ttl, expires_at = row
    assert token_hash == hashlib.sha256(session.token.encode()).hexdigest()
    assert ttl == SESSION_TTL
    assert session.expires_at == expires_at
    assert not any(session.token in str(v) for v in all_values(db, "sessions"))


@pytest.mark.usefixtures("clean")
def test_profile_for_session_and_revocation(db: Conn) -> None:
    session = verify_magic_link(db, request_magic_link(db, EMAIL))
    found = profile_for_session(db, session.token)
    assert found is not None and found[0] == session.profile_id

    assert profile_for_session(db, "nope") is None
    assert profile_for_session(db, "") is None

    assert revoke_session(db, session.token) is True
    assert profile_for_session(db, session.token) is None
    assert revoke_session(db, session.token) is False  # already revoked


@pytest.mark.usefixtures("clean")
def test_expired_session_resolves_to_nobody(db: Conn) -> None:
    session = verify_magic_link(db, request_magic_link(db, EMAIL))
    db.execute("UPDATE sessions SET expires_at = now() - interval '1 second'")
    assert profile_for_session(db, session.token) is None


@pytest.mark.usefixtures("clean")
def test_deleting_a_profile_deletes_its_sessions(db: Conn) -> None:
    verify_magic_link(db, request_magic_link(db, EMAIL))
    db.execute("DELETE FROM profiles")
    assert db.execute("SELECT count(*) FROM sessions").fetchone() == (0,)
