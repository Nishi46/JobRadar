""" "What would I need to learn for this role?": a streamed note per (profile, posting) (M4).

The note is a short markdown answer from `prompts/learn_gaps.vN.md`, streamed to the
user as it is written and cached in `learn_notes` after the first complete generation.

**Cache key.** Everything the answer depends on (migration 0009): the profile, the
posting's text (`content_hash`), the prompt name and version, and `facts_hash`, a sha256
of the canonical JSON of the inputs built from facts: the profile's facts *and* the
posting's facts. The posting's facts are in it because re-extraction with a new prompt
can change them while the text (and so `content_hash`) stays the same, and the note is
written from those facts. Editing your skills, or a re-extraction, is therefore a miss.

**What the model sees.** The profile's facts only (skills, tracks, seniority, years),
never the resume or the filters, and the posting's facts plus only the paragraphs those
facts cite: exactly the evidence the posting page shows (`api/app.py: get_posting`), so
every `[¶N]` in a note links to a highlighted paragraph on that page.

**Validation.** Streaming shows text before it can be checked, which is the tradeoff of
streaming at all. The complete note is validated before it is stored (non-blank, cites at
least one paragraph, cites only paragraphs it was shown); a note that fails is not
cached, its llm_runs row is marked `invalid`, and the stream is aborted so the client
shows an error instead of a finished-looking answer.

**Personal data.** The input contains the profile's facts, so the call is `sensitive`
(D-020): no text in llm_runs or traces. The note itself is personal (it is about this
person) and lives only in `learn_notes`, which cascades with the profile. Nothing here
logs note text.

Tracing: streamed calls get no Langfuse span yet. `tracing.llm_span` is a context
manager around one blocking call, and a stream is consumed across several worker threads
(Starlette runs each `next()` of a sync body in the thread pool), which an OTel "current
span" can't follow. The call is still in llm_runs, the system of record for cost.
"""

import hashlib
import json
import logging
import re
import time
from collections.abc import Generator, Iterator
from dataclasses import dataclass
from typing import Any

import psycopg
from pydantic import ValidationError

from jobradar.facts import PostingFacts
from jobradar.llm.base import LLMCall, LLMResult, StreamingProvider
from jobradar.llm_runs import annotate_run, record_run
from jobradar.match import cited_ids
from jobradar.profiles import ProfileFacts
from jobradar.prompts import Prompt
from jobradar.render import HEADER_PARAGRAPH_ID, ats_hints_from_raw, header_paragraph
from jobradar.taxonomy import SKILLS

log = logging.getLogger(__name__)

PROMPT_NAME = "learn_gaps"

# "[¶3]" is what the prompt asks for; matching any "¶<digits>" also catches "[¶3, ¶5]"
# so a slightly different bracket style is still checked rather than ignored.
_CITATION = re.compile(r"¶\s*(\d+)")


class LearnStartError(Exception):
    """The model call failed before any text was streamed. The message names the
    outcome only, never model or profile text."""


class LearnStreamError(Exception):
    """The stream failed, or the finished note failed validation, after text was sent.
    Raised inside the response body so the HTTP stream ends abnormally."""


@dataclass(frozen=True)
class LearnTarget:
    """One posting with current (fresh, ok) facts, and the paragraphs the note may cite."""

    posting_id: int
    content_hash: str
    company: str
    title: str
    facts: PostingFacts
    # The header (id 0, rebuilt, D-016) when the facts cite it, then the cited stored
    # paragraphs, in id order.
    paragraphs: list[dict[str, Any]]

    @property
    def paragraph_ids(self) -> set[int]:
        return {int(p["id"]) for p in self.paragraphs}


@dataclass(frozen=True)
class CacheKey:
    profile_id: int
    posting_id: int
    content_hash: str
    facts_hash: str
    prompt_name: str
    prompt_version: int


# --- cache key -----------------------------------------------------------------------


def facts_hash(profile: ProfileFacts, posting: PostingFacts) -> str:
    """sha256 of the canonical JSON of both fact sets: sorted keys, no whitespace,
    UTF-8. The same facts always hash the same, whatever order the jsonb came back in."""
    canonical = json.dumps(
        {"profile": profile.model_dump(mode="json"), "posting": posting.model_dump(mode="json")},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def cache_key(
    profile_id: int, profile: ProfileFacts, target: LearnTarget, prompt: Prompt
) -> CacheKey:
    return CacheKey(
        profile_id=profile_id,
        posting_id=target.posting_id,
        content_hash=target.content_hash,
        facts_hash=facts_hash(profile, target.facts),
        prompt_name=prompt.name,
        prompt_version=prompt.version,
    )


# --- SQL -----------------------------------------------------------------------------

# Fresh facts only: stale facts cite paragraph ids of a text that no longer exists.
_TARGET = """
    SELECT p.id, b.company, b.ats, p.title, p.locations_raw, p.departments, p.ats_raw,
           p.paragraphs, p.content_hash, f.facts
    FROM postings p
    JOIN boards b        ON b.id = p.board_id
    JOIN posting_facts f ON f.posting_id = p.id
    WHERE p.id = %s AND f.status = 'ok' AND f.content_hash = p.content_hash
"""

_KEY_MATCH = """
    profile_id = %(profile_id)s AND posting_id = %(posting_id)s
    AND content_hash = %(content_hash)s AND facts_hash = %(facts_hash)s
    AND prompt_name = %(prompt_name)s AND prompt_version = %(prompt_version)s
"""

_CACHED = f"SELECT body FROM learn_notes WHERE {_KEY_MATCH} ORDER BY id DESC LIMIT 1"

# Two first requests can race; the second insert is a no-op and both users saw a note.
_STORE = """
    INSERT INTO learn_notes (profile_id, posting_id, content_hash, facts_hash,
                             prompt_name, prompt_version, body, llm_run_id)
    VALUES (%(profile_id)s, %(posting_id)s, %(content_hash)s, %(facts_hash)s,
            %(prompt_name)s, %(prompt_version)s, %(body)s, %(llm_run_id)s)
    ON CONFLICT (profile_id, posting_id, content_hash, facts_hash, prompt_name,
                 prompt_version) DO NOTHING
"""


def load_target(conn: psycopg.Connection[Any], posting_id: int) -> LearnTarget | None:
    """The posting and its shown paragraphs, or None if it doesn't exist or has no
    current ok facts (the route answers 404 for both)."""
    row = conn.execute(_TARGET, (posting_id,)).fetchone()
    if row is None:
        return None
    pid, company, ats, title, locations, departments, ats_raw, paragraphs, content_hash, raw = row
    try:
        facts = PostingFacts.model_validate(raw)
    except ValidationError:
        # Stored facts from an older schema (match.load_candidates does the same).
        log.warning("posting %s: stored facts no longer parse", pid)
        return None

    cited = cited_ids(facts)
    shown = [p for p in paragraphs if int(p["id"]) in cited and int(p["id"]) != HEADER_PARAGRAPH_ID]
    if HEADER_PARAGRAPH_ID in cited:
        shown.append(
            header_paragraph(
                company=company,
                title=title,
                locations=locations,
                departments=departments,
                ats_hints=ats_hints_from_raw(ats, ats_raw),
            )
        )
    shown.sort(key=lambda p: int(p["id"]))
    return LearnTarget(
        posting_id=pid,
        content_hash=content_hash,
        company=company,
        title=title,
        facts=facts,
        paragraphs=shown,
    )


def cached_note(conn: psycopg.Connection[Any], key: CacheKey) -> str | None:
    row = conn.execute(_CACHED, vars(key)).fetchone()
    return None if row is None else str(row[0])


def store_note(
    conn: psycopg.Connection[Any], key: CacheKey, body: str, llm_run_id: int | None
) -> None:
    with conn.transaction():
        conn.execute(_STORE, {**vars(key), "body": body, "llm_run_id": llm_run_id})


# --- prompt --------------------------------------------------------------------------


def _skill(code: str) -> str:
    return f"{code} — {SKILLS[code]}" if code in SKILLS else code


def render_learn_profile(facts: ProfileFacts) -> str:
    """Facts only: no resume, and no filters (they don't change what there is to learn)."""
    years = facts.years_experience
    lines = [
        "Skills:",
        *([f"- {_skill(code)}" for code in facts.skills] or ["(none)"]),
        f"Tracks: {', '.join(facts.tracks) or '(none)'}",
        f"Seniority: {facts.seniority}",
        f"Years of experience: {'unknown' if years is None else years}",
    ]
    return "\n".join(lines)


def render_learn_posting(target: LearnTarget) -> str:
    f = target.facts
    years = f.years_min.value

    def skills(items: list[Any]) -> list[str]:
        return [f"- {_skill(s.code)} (¶{s.evidence})" for s in items] or ["(none)"]

    lines = [
        f"Company: {target.company}",
        f"Title: {target.title}",
        f"Track: {', '.join(f.track.value)}",
        f"Seniority: {f.seniority.value}",
        f"Minimum years: {'unknown' if years is None else years}",
        "Required skills:",
        *skills(f.required_skills),
        "Preferred skills:",
        *skills(f.preferred_skills),
        "",
        "Paragraphs:",
        *([f"[¶{p['id']}] {p['text']}" for p in target.paragraphs] or ["(none)"]),
    ]
    return "\n".join(lines)


def build_call(prompt: Prompt, profile: ProfileFacts, target: LearnTarget) -> LLMCall:
    system, user = prompt.render(
        profile=render_learn_profile(profile), posting=render_learn_posting(target)
    )
    return LLMCall(
        purpose="learn",
        prompt_name=prompt.name,
        prompt_version=prompt.version,
        provider=prompt.provider,  # type: ignore[arg-type]  # prompts.py validates it
        model=prompt.model,
        system=system,
        user=user,
        max_tokens=prompt.max_tokens,
        effort=prompt.effort,
        sensitive=True,  # contains the user's profile facts
    )


# --- validation ----------------------------------------------------------------------


def validate_note(text: str, shown_ids: set[int]) -> list[str]:
    """Problems with a finished note; empty means it may be stored. Messages hold
    paragraph ids only, never note text (they go into llm_runs.error)."""
    if not text.strip():
        return ["blank note"]
    cited = {int(n) for n in _CITATION.findall(text)}
    if not cited:
        return ["no paragraph cited"]
    unseen = sorted(cited - shown_ids)
    if unseen:
        return [f"cites paragraphs not shown: {unseen}"]
    return []


# --- streaming -----------------------------------------------------------------------


def stream_note(
    conn: psycopg.Connection[Any],
    provider: StreamingProvider,
    call: LLMCall,
    key: CacheKey,
    shown_ids: set[int],
) -> Iterator[str]:
    """Start the model stream and return an iterator over its text.

    Pulls the first delta before returning, so a failure before any text (a 4xx/5xx,
    a refusal, an empty answer) raises `LearnStartError` here, while the route can still
    answer with a status code. After that, the returned iterator records the run when
    the stream ends, stores the note only if the stream finished ok and the note
    validates, and otherwise raises `LearnStreamError` to cut the response off.
    """
    started = time.monotonic()
    model_stream = provider.stream_text(call)
    try:
        first = next(model_stream)
    except StopIteration as stop:
        result: LLMResult[Any] = stop.value
        run_id = _record(conn, call, result, key)
        if result.outcome == "ok":
            # ok with no text at all: the provider calls that "invalid" already, so this
            # is only reached by a provider that yields nothing and still says ok.
            annotate_run(conn, run_id, outcome="invalid", error="blank note")
        raise LearnStartError(f"model call failed before streaming: {result.outcome}") from None
    return _rest(conn, model_stream, first, call, key, shown_ids, started)


def _rest(
    conn: psycopg.Connection[Any],
    model_stream: Generator[str, None, LLMResult[Any]],
    first: str,
    call: LLMCall,
    key: CacheKey,
    shown_ids: set[int],
    started: float,
) -> Iterator[str]:
    parts = [first]
    try:
        yield first
        while True:
            try:
                delta = next(model_stream)
            except StopIteration as stop:
                result: LLMResult[Any] = stop.value
                break
            parts.append(delta)
            yield delta
    except GeneratorExit:
        # The client went away (Starlette stops iterating and the body is closed). Stop
        # the model too, and still log the call: it cost money. The provider can't
        # report usage for a stream it didn't finish, so the cost is unknown (None).
        model_stream.close()
        _record_abandoned(conn, call, key, started)
        raise

    run_id = _record(conn, call, result, key)
    if result.outcome != "ok":
        log.warning("learn: posting %s: stream ended %s", key.posting_id, result.outcome)
        raise LearnStreamError(f"model stream ended: {result.outcome}")
    note = "".join(parts)
    problems = validate_note(note, shown_ids)
    if problems:
        annotate_run(conn, run_id, outcome="invalid", error="; ".join(problems))
        log.warning("learn: posting %s: note not stored: %s", key.posting_id, problems)
        raise LearnStreamError("note failed validation")
    store_note(conn, key, note, run_id)


def _record(
    conn: psycopg.Connection[Any], call: LLMCall, result: LLMResult[Any], key: CacheKey
) -> int:
    return record_run(conn, call, result, posting_id=key.posting_id, profile_id=key.profile_id)


def _record_abandoned(
    conn: psycopg.Connection[Any], call: LLMCall, key: CacheKey, started: float
) -> None:
    result: LLMResult[Any] = LLMResult(
        parsed=None,
        raw_text=None,
        outcome="api_error",
        error="client disconnected mid-stream; usage unknown",
        retryable=False,
        provider=call.provider,
        model=call.model,
        input_tokens=0,
        output_tokens=0,
        cache_read_tokens=0,
        cache_write_tokens=0,
        latency_ms=round((time.monotonic() - started) * 1000),
        cost_usd=None,
    )
    try:
        _record(conn, call, result, key)
    except Exception:
        # This runs while the response is being torn down; the connection may already
        # be closed. Losing the row beats raising into the server's cleanup.
        log.warning("learn: posting %s: could not record an abandoned stream", key.posting_id)
