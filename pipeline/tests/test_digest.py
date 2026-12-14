"""The weekly digest: token, selection, rendering, send-then-record and the CLI's config.

Everything is synthetic (example.com addresses, extract_fakes.PARAGRAPHS); the sender is
a fake, so nothing is sent and no LLM is called.
"""

from dataclasses import dataclass, field
from typing import Any

import pytest

from extract_fakes import PARAGRAPHS, Conn, make_board, make_posting, scalar
from feedback_fixtures import SYNTHETIC_PROFILE, add_facts
from jobradar.digest import (
    MAX_RUN_AGE_DAYS,
    DigestConfig,
    DigestConfigError,
    DigestItem,
    check_feedback_token,
    check_unsubscribe_token,
    feedback_token,
    feedback_url,
    main,
    render_digest,
    run_digests,
    select_new_matches,
    unsubscribe_token,
    unsubscribe_url,
)
from jobradar.email import EmailMessage, EmailSendError
from jobradar.profiles import MatchFilters, create_profile

SECRET = b"s" * 32
CONFIG = DigestConfig(
    web_url="https://app.example.com", api_url="https://api.example.com", secret=SECRET
)
WHY = "Retrieval work in Python, which you have done."


@dataclass
class FakeSender:
    sent: list[tuple[str, EmailMessage]] = field(default_factory=list)
    fail_for: set[str] = field(default_factory=set)

    def send_digest(self, to: str, message: EmailMessage) -> str | None:
        if to in self.fail_for:
            raise EmailSendError("resend returned 500")
        self.sent.append((to, message))
        return f"msg-{len(self.sent)}"


# --- token -----------------------------------------------------------------------------


def test_token_round_trips_and_is_bound_to_profile_and_secret() -> None:
    token = unsubscribe_token(SECRET, 7)
    assert check_unsubscribe_token(SECRET, 7, token)
    assert not check_unsubscribe_token(SECRET, 8, token)  # another profile
    assert not check_unsubscribe_token(b"t" * 32, 7, token)  # another secret
    assert not check_unsubscribe_token(SECRET, 7, token[:-1] + ("0" if token[-1] != "0" else "1"))
    assert not check_unsubscribe_token(SECRET, 7, "")
    assert not check_unsubscribe_token(SECRET, 7, "é" * 64)  # non-ASCII doesn't crash


def test_unsubscribe_url_carries_profile_and_token() -> None:
    url = unsubscribe_url("https://api.example.com/", SECRET, 7)
    assert url == f"https://api.example.com/digest/unsubscribe?p=7&t={unsubscribe_token(SECRET, 7)}"


def test_config_refuses_a_missing_or_short_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBRADAR_ENV", "dev")
    monkeypatch.delenv("JOBRADAR_DIGEST_SECRET", raising=False)
    with pytest.raises(DigestConfigError, match="JOBRADAR_DIGEST_SECRET"):
        DigestConfig.from_env()
    monkeypatch.setenv("JOBRADAR_DIGEST_SECRET", "short")
    with pytest.raises(DigestConfigError, match="JOBRADAR_DIGEST_SECRET"):
        DigestConfig.from_env()
    monkeypatch.setenv("JOBRADAR_DIGEST_SECRET", "x" * 32)
    cfg = DigestConfig.from_env()
    assert cfg.secret == b"x" * 32


def test_config_in_production_needs_https_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBRADAR_DIGEST_SECRET", "x" * 32)
    monkeypatch.setenv("JOBRADAR_ENV", "production")
    monkeypatch.setenv("JOBRADAR_WEB_URL", "https://app.example.com")
    monkeypatch.setenv("JOBRADAR_API_URL", "http://api.example.com")
    with pytest.raises(DigestConfigError, match="https"):
        DigestConfig.from_env()
    monkeypatch.setenv("JOBRADAR_API_URL", "https://api.example.com")
    assert DigestConfig.from_env().api_url == "https://api.example.com"


def test_cli_refuses_to_run_without_the_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBRADAR_ENV", "dev")
    monkeypatch.delenv("JOBRADAR_DIGEST_SECRET", raising=False)
    with pytest.raises(SystemExit) as e:
        main(["--dry-run"])
    assert "JOBRADAR_DIGEST_SECRET" in str(e.value.code)


# --- rendering -------------------------------------------------------------------------


def _item(**over: Any) -> DigestItem:
    base: dict[str, Any] = {
        "posting_id": 42,
        "title": "Senior Applied AI Engineer",
        "company": "Examplo",
        "locations": ["San Francisco, CA"],
        "pay": "USD 190,000-230,000",
        "why": WHY,
        "url": "https://jobs.example.com/examplo/1",
    }
    return DigestItem(**{**base, **over})


def test_render_has_links_and_footer_and_no_description() -> None:
    msg = render_digest([_item(), _item(posting_id=43, pay=None)], CONFIG, 7, match_run_id=99)
    unsub = unsubscribe_url(CONFIG.api_url, SECRET, 7)
    assert "2 new" in msg.subject
    for body in (msg.text, msg.html.replace("&amp;", "&")):
        assert "https://app.example.com/postings/42?match_run_id=99" in body
        assert "https://app.example.com/postings/43?match_run_id=99" in body
        assert "https://jobs.example.com/examplo/1" in body
        assert "https://app.example.com/profile" in body
        assert unsub in body
        assert WHY in body
        assert "Examplo" in body and "Senior Applied AI Engineer" in body
        assert "San Francisco, CA" in body and "USD 190,000-230,000" in body
        assert "signed in" in body  # why they get it
        for p in PARAGRAPHS:
            assert p["text"] not in body
    assert msg.headers == {
        "List-Unsubscribe": f"<{unsub}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }


def test_feedback_token_is_bound_to_every_part_and_not_an_unsubscribe_token() -> None:
    token = feedback_token(SECRET, 7, 42, 99, "good_match")
    assert check_feedback_token(SECRET, 7, 42, 99, "good_match", token)
    for other in [(8, 42, 99, "good_match"), (7, 43, 99, "good_match"),
                  (7, 42, 98, "good_match"), (7, 42, 99, "not_relevant")]:  # fmt: skip
        assert not check_feedback_token(SECRET, *other, token)
    assert not check_feedback_token(b"t" * 32, 7, 42, 99, "good_match", token)
    assert not check_feedback_token(SECRET, 7, 42, 99, "good_match", "é" * 64)
    # Separate contexts: neither link can be replayed as the other.
    assert token != unsubscribe_token(SECRET, 7)
    assert not check_unsubscribe_token(SECRET, 7, token)


def test_render_has_a_feedback_link_per_posting_and_kind() -> None:
    msg = render_digest([_item(), _item(posting_id=43)], CONFIG, 7, match_run_id=99)
    for pid in (42, 43):
        for kind in ("good_match", "not_relevant"):
            url = feedback_url(CONFIG.api_url, SECRET, 7, pid, 99, kind)
            assert url.startswith("https://api.example.com/digest/feedback?")
            assert url in msg.text and url in msg.html.replace("&amp;", "&")
    assert "Good match" in msg.html and "Not relevant" in msg.html


def test_render_escapes_html_and_drops_non_http_links() -> None:
    msg = render_digest(
        [_item(title="<script>x</script>", why='a "quote" & <b>', url="javascript:alert(1)")],
        CONFIG,
        7,
        match_run_id=1,
    )
    assert "<script>" not in msg.html and "&lt;script&gt;" in msg.html
    assert "<b>" not in msg.html
    assert "javascript:" not in msg.html and "javascript:" not in msg.text


def test_render_singular_subject() -> None:
    assert "1 new AI job match" in render_digest([_item()], CONFIG, 7, match_run_id=1).subject


# --- database world --------------------------------------------------------------------


def _profile(db: Conn, name: str, email: str | None, *, enabled: bool = True) -> int:
    pid = create_profile(db, name, SYNTHETIC_PROFILE, MatchFilters(), resume_text=None)
    db.execute(
        "UPDATE profiles SET email = %s, digest_enabled = %s WHERE id = %s", (email, enabled, pid)
    )
    return pid


def _postings(db: Conn, n: int) -> list[int]:
    board = make_board(db)
    ids = []
    for i in range(n):
        pid = make_posting(db, board, external_id=f"d{i}", content_hash=f"hash-d{i}")
        add_facts(db, pid, content_hash=f"hash-d{i}")
        ids.append(pid)
    # Edited long before any run below, so "changed since the run" is opt-in per test.
    db.execute("UPDATE postings SET content_changed_at = now() - interval '30 days'")
    return ids


def _run(
    db: Conn,
    profile_id: int,
    ranked: list[tuple[int, str | None]],
    *,
    age: str = "1 day",
    status: str = "ok",
) -> int:
    """A run created `age` ago; `ranked` is (posting, why) in final_rank order."""
    row = db.execute(
        "INSERT INTO match_runs (profile_id, created_at, candidates, passed_filters, reranked,"
        " status) VALUES (%s, now() - %s::interval, 10, %s, %s, %s) RETURNING id",
        (profile_id, age, len(ranked), len(ranked), status),
    ).fetchone()
    assert row is not None
    run_id: int = row[0]
    for rank, (pid, why) in enumerate(ranked, start=1):
        db.execute(
            "INSERT INTO matches (match_run_id, posting_id, stage1_rank, overlap_score,"
            " final_rank, why) VALUES (%s, %s, %s, 0.5, %s, %s)",
            (run_id, pid, len(ranked) - rank + 1, rank, why),
        )
    return run_id


def _sent_postings(db: Conn, profile_id: int) -> set[int]:
    rows = db.execute(
        "SELECT posting_id FROM digest_sends WHERE profile_id = %s", (profile_id,)
    ).fetchall()
    return {r[0] for r in rows}


@pytest.fixture
def world(db: Conn, empty_tables: None) -> Conn:
    return db


# --- selection -------------------------------------------------------------------------


def test_selection_skips_sent_closed_changed_and_no_why(world: Conn) -> None:
    db = world
    alice = _profile(db, "alice", "alice@example.com")
    good, sent, closed, changed, no_why, blank_why = _postings(db, 6)
    run = _run(
        db,
        alice,
        [(good, WHY), (sent, WHY), (closed, WHY), (changed, WHY), (no_why, None), (blank_why, " ")],
    )
    db.execute("UPDATE postings SET status = 'closed', closed_at = now() WHERE id = %s", (closed,))
    db.execute("UPDATE postings SET content_changed_at = now() WHERE id = %s", (changed,))
    digest = db.execute(
        "INSERT INTO digests (profile_id, posting_count) VALUES (%s, 1) RETURNING id", (alice,)
    ).fetchone()
    assert digest is not None
    db.execute(
        "INSERT INTO digest_sends (profile_id, posting_id, digest_id) VALUES (%s, %s, %s)",
        (alice, sent, digest[0]),
    )

    items = select_new_matches(db, alice, run, limit=10)
    assert [i.posting_id for i in items] == [good]
    (item,) = items
    assert item.why == WHY and item.company == "Examplo"
    assert item.url == "https://jobs.example.com/examplo/d0"
    assert item.pay is not None and "190,000" in item.pay


def test_selection_sent_to_another_profile_still_counts_as_new(world: Conn) -> None:
    db = world
    alice = _profile(db, "alice", "alice@example.com")
    bob = _profile(db, "bob", "bob@example.com")
    (p,) = _postings(db, 1)
    _run(db, bob, [(p, WHY)])
    run_digests(db, FakeSender(), CONFIG)
    run = _run(db, alice, [(p, WHY)])
    assert [i.posting_id for i in select_new_matches(db, alice, run, limit=10)] == [p]


def test_selection_orders_by_final_rank_and_limits(world: Conn) -> None:
    db = world
    alice = _profile(db, "alice", "alice@example.com")
    ps = _postings(db, 4)
    run = _run(db, alice, [(ps[2], WHY), (ps[0], WHY), (ps[3], WHY), (ps[1], WHY)])
    assert [i.posting_id for i in select_new_matches(db, alice, run, limit=3)] == [
        ps[2],
        ps[0],
        ps[3],
    ]


# --- run_digests -----------------------------------------------------------------------


def test_send_writes_digest_and_sends_in_one_go(world: Conn) -> None:
    db = world
    alice = _profile(db, "alice", "alice@example.com")
    ps = _postings(db, 3)
    run = _run(db, alice, [(ps[0], WHY), (ps[1], WHY), (ps[2], None)])
    sender = FakeSender()

    summary = run_digests(db, sender, CONFIG)

    assert summary.sent == 1 and summary.failed == 0 and summary.postings == 2
    ((to, msg),) = sender.sent
    assert to == "alice@example.com"
    assert f"/postings/{ps[0]}?match_run_id={run}" in msg.text
    digest = db.execute(
        "SELECT id, match_run_id, posting_count, provider_message_id FROM digests"
        " WHERE profile_id = %s",
        (alice,),
    ).fetchall()
    assert len(digest) == 1
    digest_id, run_id, count, message_id = digest[0]
    assert (run_id, count, message_id) == (run, 2, "msg-1")
    rows = db.execute(
        "SELECT posting_id, digest_id, match_run_id FROM digest_sends WHERE profile_id = %s",
        (alice,),
    ).fetchall()
    assert sorted(rows) == sorted([(ps[0], digest_id, run), (ps[1], digest_id, run)])

    # Next week, same run: nothing new, no email.
    again = run_digests(db, sender, CONFIG)
    assert again.sent == 0 and again.no_new == 1 and len(sender.sent) == 1


def test_failed_send_records_nothing_and_others_still_go(world: Conn) -> None:
    db = world
    alice = _profile(db, "alice", "alice@example.com")
    bob = _profile(db, "bob", "bob@example.com")
    (p,) = _postings(db, 1)
    _run(db, alice, [(p, WHY)])
    _run(db, bob, [(p, WHY)])
    sender = FakeSender(fail_for={"alice@example.com"})

    summary = run_digests(db, sender, CONFIG)

    assert summary.failed == 1 and summary.sent == 1
    assert _sent_postings(db, alice) == set()
    assert scalar(db, "SELECT count(*) FROM digests WHERE profile_id = %s", alice) == 0
    assert _sent_postings(db, bob) == {p}


def test_dry_run_sends_and_writes_nothing(world: Conn) -> None:
    db = world
    alice = _profile(db, "alice", "alice@example.com")
    (p,) = _postings(db, 1)
    _run(db, alice, [(p, WHY)])
    sender = FakeSender()

    summary = run_digests(db, sender, CONFIG, dry_run=True)

    assert summary.would_send == 1 and summary.sent == 0 and summary.postings == 1
    assert sender.sent == []
    assert scalar(db, "SELECT count(*) FROM digests") == 0
    assert scalar(db, "SELECT count(*) FROM digest_sends") == 0


def test_only_enabled_profiles_with_an_email_get_one(world: Conn) -> None:
    db = world
    ps = _postings(db, 1)
    for name, email, enabled in [
        ("on", "on@example.com", True),
        ("off", "off@example.com", False),
        ("cli", None, True),
    ]:
        _run(db, _profile(db, name, email, enabled=enabled), [(ps[0], WHY)])
    sender = FakeSender()
    summary = run_digests(db, sender, CONFIG)
    assert [to for to, _ in sender.sent] == ["on@example.com"]
    assert summary.profiles == 1


def test_profile_option_picks_one_profile(world: Conn) -> None:
    db = world
    (p,) = _postings(db, 1)
    _run(db, _profile(db, "alice", "alice@example.com"), [(p, WHY)])
    _run(db, _profile(db, "bob", "bob@example.com"), [(p, WHY)])
    sender = FakeSender()
    run_digests(db, sender, CONFIG, profile_name="bob")
    assert [to for to, _ in sender.sent] == ["bob@example.com"]


def test_stale_or_missing_ok_run_is_skipped(world: Conn) -> None:
    db = world
    (p,) = _postings(db, 1)
    old = _profile(db, "old", "old@example.com")
    _run(db, old, [(p, WHY)], age=f"{MAX_RUN_AGE_DAYS + 1} days")
    failed = _profile(db, "failed", "failed@example.com")
    _run(db, failed, [(p, WHY)], status="rerank_failed")
    _profile(db, "none", "none@example.com")
    sender = FakeSender()

    summary = run_digests(db, sender, CONFIG)

    assert sender.sent == []
    assert summary.stale == 1 and summary.no_run == 2


def test_latest_ok_run_is_used(world: Conn) -> None:
    db = world
    alice = _profile(db, "alice", "alice@example.com")
    a, b = _postings(db, 2)
    _run(db, alice, [(a, WHY)], age="3 days")
    newer = _run(db, alice, [(b, WHY)], age="1 day")
    _run(db, alice, [(a, WHY)], age="1 hour", status="rerank_failed")
    sender = FakeSender()
    run_digests(db, sender, CONFIG)
    assert _sent_postings(db, alice) == {b}
    assert f"match_run_id={newer}" in sender.sent[0][1].text


def test_rematch_runs_first_and_its_failure_counts(world: Conn) -> None:
    db = world
    (p,) = _postings(db, 1)
    alice = _profile(db, "alice", "alice@example.com")
    _profile(db, "bob", "bob@example.com")
    calls: list[str] = []

    def rematch(conn: Conn, name: str) -> int:
        calls.append(name)
        if name == "bob":
            raise RuntimeError("no API key")
        return _run(conn, alice, [(p, WHY)], age="0 days")

    sender = FakeSender()
    summary = run_digests(db, sender, CONFIG, rematch=rematch)
    assert calls == ["alice", "bob"]
    assert summary.sent == 1 and summary.failed == 1


def test_logs_never_hold_addresses_or_notes(world: Conn, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("DEBUG")
    db = world
    (p,) = _postings(db, 1)
    _run(db, _profile(db, "alice", "alice@example.com"), [(p, WHY)])
    _run(db, _profile(db, "bob", "bob@example.com"), [(p, WHY)])
    run_digests(db, FakeSender(fail_for={"bob@example.com"}), CONFIG)
    assert "@example.com" not in caplog.text and WHY not in caplog.text
