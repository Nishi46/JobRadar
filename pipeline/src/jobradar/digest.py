"""The weekly email digest of new matches (M4).

    python -m jobradar.digest [--dry-run] [--profile NAME] [--match] [--limit N]

For each profile with an email and `digest_enabled` (or just `--profile`):

1. With `--match`, run matching first. That costs money (the re-ranker is a paid LLM
   call), so it is off by default and the digest uses the latest `ok` match run, which
   must be at most MAX_RUN_AGE_DAYS old: an older run is skipped (and said so), because
   its postings may be long gone.
2. New matches = that run's matches that have a "why" note and were never emailed to
   this profile (`digest_sends`), best `final_rank` first, at most `--limit`. Closed
   postings are left out, and so are postings whose text changed after the run, since
   the note was written about text that no longer exists. No new matches, no email.
3. Render and send (`DigestSender`). Only after the provider accepts the email are the
   `digests` row and its `digest_sends` rows written, in one transaction. A failed send
   writes nothing, so those postings are retried next run; the run carries on with the
   other profiles and exits non-zero at the end. (If the write itself fails after a
   send, the next run sends those postings again: a duplicate beats a lost match.)

What the email holds (CLAUDE.md): title, company, locations, pay when known, the note,
and links to our posting page and the original. Never description text: the posting
belongs to the employer. Under each posting, signed "Good match" / "Not relevant" links
(`feedback_url`) record feedback without signing in (api/digest_routes.py).

Unsubscribe without signing in: the link carries the profile id and an HMAC-SHA256 of
it under JOBRADAR_DIGEST_SECRET (`unsubscribe_token`), checked in constant time by
api/digest_routes.py. Every email also has List-Unsubscribe headers (RFC 8058), which
mail clients use for their one-click "unsubscribe" button.

Personal data: logs carry profile ids and counts, never an address or note text.
"""

import argparse
import hashlib
import hmac
import html
import logging
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlencode

import psycopg

from jobradar.db import connect
from jobradar.email import (
    ConsoleEmailSender,
    DigestSender,
    EmailMessage,
    EmailSendError,
    ResendEmailSender,
)

log = logging.getLogger(__name__)

# Weekly digest plus a day of slack for a late cron. An older run's postings are likely
# closed or re-ranked differently by now; better no email than a stale one.
MAX_RUN_AGE_DAYS = 8
DEFAULT_LIMIT = 10
# 32 characters: what `secrets.token_urlsafe(24)` or more gives, far past guessable.
MIN_SECRET_LENGTH = 32
SECRET_ENV = "JOBRADAR_DIGEST_SECRET"
# Domain separation: the same secret can never sign anything else by accident, and an
# unsubscribe token can't be replayed as a feedback token or the other way round.
_TOKEN_CONTEXT = b"jobradar-digest-unsubscribe:"
_FEEDBACK_CONTEXT = b"jobradar-digest-feedback:"
# What an email link can say about a match. Not `applied` (the email isn't where that
# happens) and not `wrong_field` (it needs a field and a value: the posting page asks).
EmailFeedbackKind = Literal["good_match", "not_relevant"]
EMAIL_FEEDBACK_KINDS: tuple[EmailFeedbackKind, ...] = ("good_match", "not_relevant")
FEEDBACK_LABEL: dict[EmailFeedbackKind, str] = {
    "good_match": "Good match",
    "not_relevant": "Not relevant",
}

Rematch = Callable[[psycopg.Connection[Any], str], object]


class DigestConfigError(Exception):
    """The digest can't run with this configuration."""


# --- signed links (unsubscribe, feedback) ----------------------------------------------


def unsubscribe_token(secret: bytes, profile_id: int) -> str:
    return hmac.new(secret, _TOKEN_CONTEXT + str(profile_id).encode(), hashlib.sha256).hexdigest()


def _same(expected: str, token: str) -> bool:
    # compare_digest on str needs ASCII; compare bytes so any input is just "wrong".
    return hmac.compare_digest(expected.encode(), token.encode("utf-8", "replace"))


def check_unsubscribe_token(secret: bytes, profile_id: int, token: str) -> bool:
    return _same(unsubscribe_token(secret, profile_id), token)


def feedback_token(
    secret: bytes, profile_id: int, posting_id: int, match_run_id: int, kind: str
) -> str:
    msg = f"{profile_id}:{posting_id}:{match_run_id}:{kind}".encode()
    return hmac.new(secret, _FEEDBACK_CONTEXT + msg, hashlib.sha256).hexdigest()


def check_feedback_token(
    secret: bytes, profile_id: int, posting_id: int, match_run_id: int, kind: str, token: str
) -> bool:
    return _same(feedback_token(secret, profile_id, posting_id, match_run_id, kind), token)


def feedback_url(
    api_url: str, secret: bytes, profile_id: int, posting_id: int, match_run_id: int, kind: str
) -> str:
    query = urlencode(
        {
            "p": profile_id,
            "j": posting_id,
            "r": match_run_id,
            "k": kind,
            "t": feedback_token(secret, profile_id, posting_id, match_run_id, kind),
        }
    )
    return f"{api_url.rstrip('/')}/digest/feedback?{query}"


def unsubscribe_url(api_url: str, secret: bytes, profile_id: int) -> str:
    query = urlencode({"p": profile_id, "t": unsubscribe_token(secret, profile_id)})
    return f"{api_url.rstrip('/')}/digest/unsubscribe?{query}"


def secret_from_env() -> bytes:
    secret = os.environ.get(SECRET_ENV, "")
    if len(secret) < MIN_SECRET_LENGTH:
        raise DigestConfigError(
            f"{SECRET_ENV} must be set to at least {MIN_SECRET_LENGTH} characters "
            '(e.g. python -c "import secrets; print(secrets.token_urlsafe(32))")'
        )
    return secret.encode()


@dataclass(frozen=True)
class DigestConfig:
    web_url: str  # links to our pages: {web_url}/postings/{id}, {web_url}/profile
    api_url: str  # the public API base: the unsubscribe endpoint lives there
    secret: bytes

    @classmethod
    def from_env(cls) -> "DigestConfig":
        web_url = os.environ.get("JOBRADAR_WEB_URL", "http://localhost:3000")
        api_url = os.environ.get("JOBRADAR_API_URL", "http://127.0.0.1:8000")
        if os.environ.get("JOBRADAR_ENV", "production") == "production":
            # The unsubscribe link carries a token; links in real mail must be https.
            for name, url in (("JOBRADAR_WEB_URL", web_url), ("JOBRADAR_API_URL", api_url)):
                if not url.startswith("https://"):
                    raise DigestConfigError(f"{name} must be an https URL in production")
        return cls(web_url=web_url, api_url=api_url, secret=secret_from_env())


def sender_from_env() -> DigestSender:
    env = os.environ.get("JOBRADAR_ENV", "production")
    backend = os.environ.get("JOBRADAR_EMAIL_BACKEND", "console")
    if backend == "resend":
        return ResendEmailSender.from_env()
    if backend != "console":
        raise DigestConfigError(f"unknown JOBRADAR_EMAIL_BACKEND {backend!r}")
    if env == "production":
        # The console sender would mark every posting sent while emailing nobody.
        raise DigestConfigError("the digest in production needs JOBRADAR_EMAIL_BACKEND=resend")
    return ConsoleEmailSender(print_links=env == "dev")


# --- selection -------------------------------------------------------------------------


@dataclass(frozen=True)
class DigestItem:
    posting_id: int
    title: str
    company: str
    locations: list[str]
    pay: str | None
    why: str
    url: str


@dataclass(frozen=True)
class Recipient:
    id: int
    name: str
    email: str


_RECIPIENTS = """
    SELECT id, name, email FROM profiles
    WHERE email IS NOT NULL AND digest_enabled
    ORDER BY id
"""
_ONE_PROFILE = "SELECT id, name, email, digest_enabled FROM profiles WHERE name = %s"

_LATEST_OK_RUN = """
    SELECT id, created_at < now() - make_interval(days => %(max_age)s) AS stale
    FROM match_runs
    WHERE profile_id = %(profile_id)s AND status = 'ok'
    ORDER BY created_at DESC, id DESC
    LIMIT 1
"""

# Pay only from facts that describe the current text (as the feed's card does), and
# locations from the ATS listing. Never description_html, cleaned_text or paragraphs.
_NEW_MATCHES = """
    SELECT m.posting_id, p.title, b.company, p.locations_raw, p.url, m.why,
           CASE WHEN f.status = 'ok' AND f.content_hash = p.content_hash
                THEN f.display_salary END AS display_salary
    FROM matches m
    JOIN match_runs r         ON r.id = m.match_run_id
    JOIN postings p           ON p.id = m.posting_id
    JOIN boards b             ON b.id = p.board_id
    LEFT JOIN posting_facts f ON f.posting_id = p.id
    WHERE m.match_run_id = %(run_id)s
      AND r.profile_id = %(profile_id)s
      AND m.why IS NOT NULL AND btrim(m.why) <> ''
      AND p.status = 'open'
      AND p.content_changed_at <= r.created_at
      AND NOT EXISTS (
          SELECT 1 FROM digest_sends s
          WHERE s.profile_id = %(profile_id)s AND s.posting_id = m.posting_id
      )
    ORDER BY m.final_rank NULLS LAST, m.stage1_rank
    LIMIT %(limit)s
"""


def format_pay(ranges: list[dict[str, Any]] | None) -> str | None:
    if not ranges:
        return None

    def one(r: dict[str, Any]) -> str:
        unit = "/hr" if r["pay_type"] == "hourly" else (" OTE" if r["pay_type"] == "ote" else "")
        where = f" ({r['location']})" if r.get("location") else ""
        return f"{r['currency']} {r['min']:,}-{r['max']:,}{unit}{where}"

    return "; ".join(one(r) for r in ranges)


def select_new_matches(
    conn: psycopg.Connection[Any], profile_id: int, match_run_id: int, *, limit: int
) -> list[DigestItem]:
    rows = conn.execute(
        _NEW_MATCHES, {"run_id": match_run_id, "profile_id": profile_id, "limit": limit}
    ).fetchall()
    return [
        DigestItem(
            posting_id=pid,
            title=title,
            company=company,
            locations=list(locations or []),
            pay=format_pay(salary),
            why=why.strip(),
            url=url,
        )
        for pid, title, company, locations, url, why, salary in rows
    ]


# --- rendering -------------------------------------------------------------------------


def _safe_link(url: str) -> str | None:
    # ATS data, not ours: only http(s) becomes a link (no javascript: or data:).
    return url if url.startswith(("https://", "http://")) else None


def posting_page_url(web_url: str, posting_id: int, match_run_id: int) -> str:
    query = urlencode({"match_run_id": match_run_id})
    return f"{web_url.rstrip('/')}/postings/{posting_id}?{query}"


def render_digest(
    items: Sequence[DigestItem], cfg: DigestConfig, profile_id: int, *, match_run_id: int
) -> EmailMessage:
    n = len(items)
    subject = f"{n} new AI job match{'es' if n != 1 else ''} for you"
    profile_url = f"{cfg.web_url.rstrip('/')}/profile"
    unsub = unsubscribe_url(cfg.api_url, cfg.secret, profile_id)
    why_you_get_it = (
        "You get this weekly email because you signed in to AI Job Radar with this "
        "address and digests are on. Each posting is sent at most once."
    )

    text_parts = [f"{subject} this week, best first.", ""]
    html_parts = [
        '<div style="font-family:sans-serif;max-width:640px">',
        f"<p>{html.escape(subject)} this week, best first.</p>",
    ]
    for i, it in enumerate(items, start=1):
        page = posting_page_url(cfg.web_url, it.posting_id, match_run_id)
        votes = {
            k: feedback_url(cfg.api_url, cfg.secret, profile_id, it.posting_id, match_run_id, k)
            for k in EMAIL_FEEDBACK_KINDS
        }
        original = _safe_link(it.url)
        meta = " · ".join(
            x for x in (", ".join(it.locations) or None, it.pay or "pay not published") if x
        )
        text_parts += [
            f"{i}. {it.title} — {it.company}",
            f"   {meta}",
            f"   Why it matches: {it.why}",
            f"   Details: {page}",
            *([f"   Original posting: {original}"] if original else []),
            *(f"   {FEEDBACK_LABEL[k]}: {votes[k]}" for k in EMAIL_FEEDBACK_KINDS),
            "",
        ]
        e = html.escape
        links = f'<a href="{e(page)}">Details</a>'
        if original:
            links += f' · <a href="{e(original)}">Original posting</a>'
        vote_links = " · ".join(
            f'<a href="{e(votes[k])}">{FEEDBACK_LABEL[k]}</a>' for k in EMAIL_FEEDBACK_KINDS
        )
        html_parts.append(
            '<div style="margin:0 0 20px">'
            f'<p style="margin:0"><strong>{i}. {e(it.title)}</strong> — {e(it.company)}</p>'
            f'<p style="margin:2px 0;color:#555">{e(meta)}</p>'
            f'<p style="margin:2px 0">Why it matches: {e(it.why)}</p>'
            f'<p style="margin:2px 0">{links}</p>'
            f'<p style="margin:2px 0;font-size:13px">Was this useful? {vote_links}</p>'
            "</div>"
        )
    text_parts += [
        "--",
        why_you_get_it,
        f"Manage your profile: {profile_url}",
        f"Unsubscribe: {unsub}",
    ]
    html_parts += [
        '<hr><p style="font-size:12px;color:#555">'
        f"{html.escape(why_you_get_it)}<br>"
        f'<a href="{html.escape(profile_url)}">Manage your profile</a> · '
        f'<a href="{html.escape(unsub)}">Unsubscribe</a></p>',
        "</div>",
    ]
    return EmailMessage(
        subject=subject,
        html="".join(html_parts),
        text="\n".join(text_parts),
        headers={
            "List-Unsubscribe": f"<{unsub}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        },
    )


# --- sending ---------------------------------------------------------------------------

_INSERT_DIGEST = """
    INSERT INTO digests (profile_id, match_run_id, posting_count, provider_message_id)
    VALUES (%s, %s, %s, %s) RETURNING id
"""
# A concurrent run may have recorded the same posting a moment ago; the email went out
# either way, so keep this digest's row rather than roll it back.
_INSERT_SEND = """
    INSERT INTO digest_sends (profile_id, posting_id, digest_id, match_run_id)
    VALUES (%s, %s, %s, %s)
    ON CONFLICT (profile_id, posting_id) DO NOTHING
"""


def record_sent(
    conn: psycopg.Connection[Any],
    profile_id: int,
    match_run_id: int,
    posting_ids: Sequence[int],
    provider_message_id: str | None,
) -> int:
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            _INSERT_DIGEST, (profile_id, match_run_id, len(posting_ids), provider_message_id)
        )
        row = cur.fetchone()
        assert row is not None
        digest_id: int = row[0]
        cur.executemany(
            _INSERT_SEND, [(profile_id, pid, digest_id, match_run_id) for pid in posting_ids]
        )
    return digest_id


Outcome = Literal["sent", "would_send", "no_new", "stale", "no_run", "failed"]


@dataclass
class DigestSummary:
    profiles: int = 0
    sent: int = 0
    would_send: int = 0
    no_new: int = 0
    stale: int = 0
    no_run: int = 0
    failed: int = 0
    postings: int = 0  # emailed (or, in a dry run, that would be)

    def count(self, outcome: Outcome) -> None:
        setattr(self, outcome, getattr(self, outcome) + 1)


def digest_one(
    conn: psycopg.Connection[Any],
    sender: DigestSender,
    cfg: DigestConfig,
    who: Recipient,
    *,
    limit: int,
    dry_run: bool,
) -> tuple[Outcome, int]:
    """One profile's digest. Returns the outcome and the number of postings in it."""
    run = conn.execute(
        _LATEST_OK_RUN, {"profile_id": who.id, "max_age": MAX_RUN_AGE_DAYS}
    ).fetchone()
    if run is None:
        log.info("profile %s: no ok match run, skipped", who.id)
        return "no_run", 0
    run_id, stale = run
    if stale:
        log.info(
            "profile %s: latest ok match run %s is older than %d days, skipped "
            "(run with --match to refresh it)",
            who.id,
            run_id,
            MAX_RUN_AGE_DAYS,
        )
        return "stale", 0
    items = select_new_matches(conn, who.id, run_id, limit=limit)
    if not items:
        log.info("profile %s: no new matches in run %s", who.id, run_id)
        return "no_new", 0
    message = render_digest(items, cfg, who.id, match_run_id=run_id)
    if dry_run:
        log.info("profile %s: would send %d posting(s) from run %s", who.id, len(items), run_id)
        return "would_send", len(items)
    try:
        message_id = sender.send_digest(who.email, message)
    except EmailSendError as e:
        # The error names only a status or exception type (email.py).
        log.warning("profile %s: digest send failed (%s); will retry next run", who.id, e)
        return "failed", 0
    record_sent(conn, who.id, run_id, [i.posting_id for i in items], message_id)
    log.info("profile %s: sent %d posting(s) from run %s", who.id, len(items), run_id)
    return "sent", len(items)


def _recipients(conn: psycopg.Connection[Any], profile_name: str | None) -> list[Recipient]:
    if profile_name is None:
        return [Recipient(*r) for r in conn.execute(_RECIPIENTS).fetchall()]
    row = conn.execute(_ONE_PROFILE, (profile_name,)).fetchone()
    if row is None:
        raise DigestConfigError(f"no profile named {profile_name!r}")
    pid, name, email, enabled = row
    if email is None:
        log.info("profile %s has no email address, skipped", pid)
        return []
    if not enabled:
        log.info("profile %s has unsubscribed from the digest, skipped", pid)
        return []
    return [Recipient(pid, name, email)]


def run_digests(
    conn: psycopg.Connection[Any],
    sender: DigestSender,
    cfg: DigestConfig,
    *,
    profile_name: str | None = None,
    limit: int = DEFAULT_LIMIT,
    dry_run: bool = False,
    rematch: Rematch | None = None,
) -> DigestSummary:
    summary = DigestSummary()
    for who in _recipients(conn, profile_name):
        summary.profiles += 1
        if rematch is not None:
            try:
                rematch(conn, who.name)
            except Exception as e:  # one profile's matching failure mustn't stop the rest
                log.warning("profile %s: matching failed (%s), skipped", who.id, type(e).__name__)
                summary.count("failed")
                continue
        outcome, n = digest_one(conn, sender, cfg, who, limit=limit, dry_run=dry_run)
        summary.count(outcome)
        summary.postings += n
    return summary


# --- CLI -------------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="python -m jobradar.digest")
    p.add_argument("--dry-run", action="store_true", help="render and count; send nothing")
    p.add_argument("--profile", help="only this profile (by name)")
    p.add_argument(
        "--match",
        action="store_true",
        help="run matching first (costs money: the re-ranker is a paid LLM call)",
    )
    p.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="postings per email")
    args = p.parse_args(argv)
    if args.limit < 1:
        p.error("--limit must be at least 1")

    try:
        cfg = DigestConfig.from_env()
        sender = sender_from_env()
    except (DigestConfigError, RuntimeError) as e:
        sys.exit(f"error: {e}")

    rematch: Rematch | None = None
    if args.match:
        # Imported here: plain digests never load the LLM stack.
        from jobradar.match import run_match
        from jobradar.tracing import init_tracing

        init_tracing()
        rematch = run_match

    with connect(autocommit=True) as conn:
        try:
            summary = run_digests(
                conn,
                sender,
                cfg,
                profile_name=args.profile,
                limit=args.limit,
                dry_run=args.dry_run,
                rematch=rematch,
            )
        except DigestConfigError as e:
            sys.exit(f"error: {e}")

    s = summary
    verb = f"would send {s.would_send}" if args.dry_run else f"sent {s.sent}"
    print(
        f"digest{' (dry run)' if args.dry_run else ''}: {s.profiles} profile(s), {verb} "
        f"email(s) with {s.postings} posting(s); no new matches {s.no_new}, "
        f"stale run {s.stale}, no ok run {s.no_run}, failed {s.failed}"
    )
    if s.failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
