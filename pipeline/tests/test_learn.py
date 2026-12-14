"""The learn note: cache key, rendering, validation, the streaming orchestration, and
both providers' `stream_text` against fake SDK clients (no network, no paid calls).

Profiles here are synthetic (feedback_fixtures.SYNTHETIC_PROFILE), never a real resume.
"""

from collections.abc import Generator, Iterator
from typing import Any, cast

import anthropic
import httpx2
import openai
import pytest
from anthropic.types import (
    RawContentBlockDeltaEvent,
    RawMessageDeltaEvent,
    RawMessageStartEvent,
)
from openai.types.responses import (
    Response,
    ResponseCompletedEvent,
    ResponseIncompleteEvent,
    ResponseOutputItemAddedEvent,
    ResponseTextDeltaEvent,
)

from extract_fakes import Conn, good_facts, llm_result, make_board, make_posting, scalar
from feedback_fixtures import SYNTHETIC_PROFILE, add_facts
from jobradar.facts import SkillCite, TrackField
from jobradar.learn import (
    PROMPT_NAME,
    CacheKey,
    LearnStartError,
    LearnStreamError,
    LearnTarget,
    build_call,
    cache_key,
    cached_note,
    facts_hash,
    load_target,
    render_learn_posting,
    render_learn_profile,
    stream_note,
    validate_note,
)
from jobradar.llm.anthropic_provider import AnthropicProvider
from jobradar.llm.base import LLMCall, LLMResult, Outcome, StreamingProvider
from jobradar.llm.openai_provider import OpenAIProvider
from jobradar.profiles import MatchFilters, create_profile
from jobradar.prompts import load_prompt

NOTE = "You have Python and RAG [¶2]. Learn offline evals first [¶6]."


class FakeStreamer:
    """Yields scripted deltas, then returns a scripted result; records every call."""

    name = "anthropic"

    def __init__(
        self,
        deltas: list[str],
        outcome: Outcome = "ok",
        *,
        error: str | None = None,
    ) -> None:
        self.deltas = deltas
        self.outcome = outcome
        self.error = error
        self.calls: list[LLMCall] = []
        self.closed = False

    def stream_text(self, call: LLMCall) -> Generator[str, None, LLMResult[Any]]:
        self.calls.append(call)
        return self._gen()

    def _gen(self) -> Generator[str, None, LLMResult[Any]]:
        try:
            yield from self.deltas
        except GeneratorExit:
            self.closed = True
            raise
        text = "".join(self.deltas) or None
        return llm_result(self.outcome, raw_text=text, error=self.error)


def test_fake_streamer_is_a_streaming_provider() -> None:
    assert isinstance(FakeStreamer([]), StreamingProvider)


# --- cache key -----------------------------------------------------------------------


def test_facts_hash_is_canonical_and_covers_both_fact_sets() -> None:
    base = facts_hash(SYNTHETIC_PROFILE, good_facts())
    # Same values, rebuilt from a dict in another key order: same hash.
    reordered = type(SYNTHETIC_PROFILE).model_validate(
        dict(reversed(list(SYNTHETIC_PROFILE.model_dump().items())))
    )
    assert facts_hash(reordered, good_facts()) == base
    assert len(base) == 64

    more_skills = SYNTHETIC_PROFILE.model_copy(update={"skills": ["PY", "RAG", "EVALS"]})
    assert facts_hash(more_skills, good_facts()) != base
    reextracted = good_facts().model_copy(
        update={"track": TrackField(value=["platform"], evidence=[2])}
    )
    assert facts_hash(SYNTHETIC_PROFILE, reextracted) != base


# --- validation ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("", "blank note"),
        ("   \n", "blank note"),
        ("Learn evals.", "no paragraph cited"),
        ("Learn evals [¶6] and Go [¶9].", "cites paragraphs not shown: [9]"),
    ],
)
def test_validate_note_rejects(text: str, problem: str) -> None:
    assert validate_note(text, {2, 6}) == [problem]


def test_validate_note_accepts_grouped_citations() -> None:
    assert validate_note(NOTE, {2, 6}) == []
    assert validate_note("Both [¶2, ¶6].", {2, 6}) == []
    assert validate_note("Both [¶2, ¶7].", {2, 6}) == ["cites paragraphs not shown: [7]"]


# --- target and rendering ------------------------------------------------------------


@pytest.fixture
def posting(db: Conn, empty_tables: None) -> int:
    board = make_board(db)
    pid = make_posting(db, board, external_id="p1", content_hash="hash-p1")
    add_facts(db, pid, content_hash="hash-p1")
    return pid


def test_load_target_shows_only_cited_paragraphs(db: Conn, posting: int) -> None:
    target = load_target(db, posting)
    assert target is not None
    # good_facts cites 2, 3, 4, 5, 6; paragraph 1 is never cited.
    assert target.paragraph_ids == {2, 3, 4, 5, 6}
    assert target.content_hash == "hash-p1"


def test_load_target_rebuilds_the_header_when_cited(db: Conn, empty_tables: None) -> None:
    board = make_board(db)
    pid = make_posting(db, board, content_hash="h")
    facts = good_facts().model_copy(update={"track": TrackField(value=["product"], evidence=[0])})
    add_facts(db, pid, facts, content_hash="h")
    target = load_target(db, pid)
    assert target is not None
    assert target.paragraphs[0]["id"] == 0
    assert target.paragraphs[0]["text"].startswith("Examplo")


@pytest.mark.parametrize("case", ["missing", "failed", "stale"])
def test_load_target_needs_current_ok_facts(db: Conn, empty_tables: None, case: str) -> None:
    board = make_board(db)
    pid = make_posting(db, board, content_hash="now")
    if case == "failed":
        add_facts(db, pid, content_hash="now", status="failed")
    elif case == "stale":
        add_facts(db, pid, content_hash="before")
    assert load_target(db, pid if case != "missing" else pid + 1000) is None


def _target() -> LearnTarget:
    paragraphs = [{"id": 2, "text": "Retrieval in Python."}, {"id": 6, "text": "Evals."}]
    return LearnTarget(
        posting_id=1,
        content_hash="h",
        company="Examplo",
        title="Engineer",
        facts=good_facts(),
        paragraphs=paragraphs,
    )


def test_rendered_inputs_hold_facts_only() -> None:
    profile = render_learn_profile(SYNTHETIC_PROFILE)
    assert "PY — " in profile and "Years of experience: 6" in profile
    assert "Filter" not in profile  # filters don't change what there is to learn

    posting = render_learn_posting(_target())
    assert "[¶2] Retrieval in Python." in posting
    assert "EVALS — " in posting and "(¶6)" in posting


def test_build_call_is_sensitive_and_uses_the_prompt() -> None:
    prompt = load_prompt(PROMPT_NAME)
    call = build_call(prompt, SYNTHETIC_PROFILE, _target())
    assert call.purpose == "learn"
    assert call.sensitive is True
    assert (call.prompt_name, call.prompt_version, call.model) == (
        prompt.name,
        prompt.version,
        prompt.model,
    )
    assert "[¶6] Evals." in call.user


# --- stream_note ---------------------------------------------------------------------


@pytest.fixture
def setup(db: Conn, posting: int) -> tuple[CacheKey, LLMCall, LearnTarget]:
    profile_id = create_profile(db, "learner", SYNTHETIC_PROFILE, MatchFilters(), None)
    target = load_target(db, posting)
    assert target is not None
    prompt = load_prompt(PROMPT_NAME)
    return (
        cache_key(profile_id, SYNTHETIC_PROFILE, target, prompt),
        build_call(prompt, SYNTHETIC_PROFILE, target),
        target,
    )


def _runs(db: Conn) -> list[tuple[Any, ...]]:
    return db.execute(
        "SELECT outcome, posting_id, profile_id, output, error FROM llm_runs"
        " WHERE purpose = 'learn' ORDER BY id"
    ).fetchall()


def test_a_complete_stream_is_recorded_and_stored(
    db: Conn, setup: tuple[CacheKey, LLMCall, LearnTarget]
) -> None:
    key, call, target = setup
    provider = FakeStreamer(["You have Python ", "and RAG [¶2]. ", "Learn evals [¶6]."])
    chunks = list(stream_note(db, provider, call, key, target.paragraph_ids))
    assert "".join(chunks) == "You have Python and RAG [¶2]. Learn evals [¶6]."
    assert cached_note(db, key) == "".join(chunks)
    # Sensitive: no output text in llm_runs, but the posting and profile are linked.
    assert _runs(db) == [("ok", key.posting_id, key.profile_id, None, None)]
    run_id = scalar(db, "SELECT llm_run_id FROM learn_notes")
    assert run_id == scalar(db, "SELECT id FROM llm_runs WHERE purpose = 'learn'")


def test_a_different_key_is_a_miss(db: Conn, setup: tuple[CacheKey, LLMCall, LearnTarget]) -> None:
    key, call, target = setup
    list(stream_note(db, FakeStreamer([NOTE]), call, key, target.paragraph_ids))
    edited = SYNTHETIC_PROFILE.model_copy(update={"skills": ["PY"]})
    prompt = load_prompt(PROMPT_NAME)
    assert cached_note(db, cache_key(key.profile_id, edited, target, prompt)) is None
    assert cached_note(db, key) == NOTE


def test_a_failure_before_any_text_raises_start_error(
    db: Conn, setup: tuple[CacheKey, LLMCall, LearnTarget]
) -> None:
    key, call, target = setup
    provider = FakeStreamer([], "api_error", error="HTTP 529: overloaded")
    with pytest.raises(LearnStartError, match="api_error"):
        stream_note(db, provider, call, key, target.paragraph_ids)
    assert cached_note(db, key) is None
    assert [r[0] for r in _runs(db)] == ["api_error"]


def test_a_mid_stream_failure_stores_nothing_and_records_the_run(
    db: Conn, setup: tuple[CacheKey, LLMCall, LearnTarget]
) -> None:
    key, call, target = setup
    provider = FakeStreamer(["You have Python [¶2]", " and"], "api_error", error="HTTP 500")
    chunks = stream_note(db, provider, call, key, target.paragraph_ids)
    received = []
    with pytest.raises(LearnStreamError, match="api_error"):
        for chunk in chunks:
            received.append(chunk)
    assert received == ["You have Python [¶2]", " and"]
    assert cached_note(db, key) is None
    assert _runs(db) == [("api_error", key.posting_id, key.profile_id, None, "HTTP 500")]


def test_a_note_that_fails_validation_is_not_stored(
    db: Conn, setup: tuple[CacheKey, LLMCall, LearnTarget]
) -> None:
    key, call, target = setup
    provider = FakeStreamer(["Learn Go [¶1]."])  # paragraph 1 was not shown
    with pytest.raises(LearnStreamError, match="validation"):
        list(stream_note(db, provider, call, key, target.paragraph_ids))
    assert cached_note(db, key) is None
    assert [(r[0], r[4]) for r in _runs(db)] == [("invalid", "cites paragraphs not shown: [1]")]


def test_a_client_that_leaves_closes_the_model_stream_and_is_recorded(
    db: Conn, setup: tuple[CacheKey, LLMCall, LearnTarget]
) -> None:
    key, call, target = setup
    provider = FakeStreamer(["one [¶2] ", "two ", "three"])
    chunks = cast(
        Generator[str, None, None], stream_note(db, provider, call, key, target.paragraph_ids)
    )
    assert next(chunks) == "one [¶2] "
    chunks.close()
    assert provider.closed
    assert cached_note(db, key) is None
    runs = db.execute("SELECT outcome, cost_usd FROM llm_runs WHERE purpose = 'learn'").fetchall()
    assert runs == [("api_error", None)]  # cost unknown, not free


# --- AnthropicProvider.stream_text ---------------------------------------------------

HAIKU = "claude-haiku-5-5"


def _call(provider: str = "anthropic", model: str = HAIKU) -> LLMCall:
    return LLMCall(
        purpose="learn",
        prompt_name="learn_gaps",
        prompt_version=1,
        provider=provider,  # type: ignore[arg-type]
        model=model,
        system="SYSTEM",
        user="USER",
        max_tokens=2000,
        effort="low",
        sensitive=True,
    )


def drain(gen: Generator[str, None, LLMResult[Any]]) -> tuple[list[str], LLMResult[Any]]:
    out: list[str] = []
    while True:
        try:
            out.append(next(gen))
        except StopIteration as stop:
            return out, stop.value


def _a_start() -> RawMessageStartEvent:
    return RawMessageStartEvent.model_validate(
        {
            "type": "message_start",
            "message": {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": HAIKU,
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {
                    "input_tokens": 900,
                    "output_tokens": 1,
                    "cache_read_input_tokens": 0,
                    "cache_creation_input_tokens": 0,
                },
            },
        }
    )


def _a_delta(text: str, kind: str = "text_delta") -> RawContentBlockDeltaEvent:
    delta = (
        {"type": kind, "text": text} if kind == "text_delta" else {"type": kind, "thinking": text}
    )
    return RawContentBlockDeltaEvent.model_validate(
        {"type": "content_block_delta", "index": 0, "delta": delta}
    )


def _a_stop(stop_reason: str = "end_turn", output_tokens: int = 250) -> RawMessageDeltaEvent:
    return RawMessageDeltaEvent.model_validate(
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": output_tokens},
        }
    )


class _AStream:
    def __init__(self, events: list[Any], fail: Exception | None) -> None:
        self.events = events
        self.fail = fail

    def __enter__(self) -> Iterator[Any]:
        return self._iter()

    def __exit__(self, *_: object) -> None:
        return None

    def _iter(self) -> Iterator[Any]:
        yield from self.events
        if self.fail is not None:
            raise self.fail


class _AMessages:
    def __init__(self, events: list[Any], fail: Exception | None, fail_at_start: bool) -> None:
        self.events, self.fail, self.fail_at_start = events, fail, fail_at_start
        self.calls: list[dict[str, Any]] = []

    def stream(self, **kwargs: Any) -> _AStream:
        self.calls.append(kwargs)
        if self.fail_at_start and self.fail is not None:
            raise self.fail
        return _AStream(self.events, self.fail)


def _anthropic(
    events: list[Any], fail: Exception | None = None, *, fail_at_start: bool = False
) -> tuple[AnthropicProvider, _AMessages]:
    messages = _AMessages(events, fail, fail_at_start)
    client = type("C", (), {"messages": messages})()
    return AnthropicProvider(client=cast(anthropic.Anthropic, client)), messages


def _a_status(status: int) -> anthropic.APIStatusError:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return anthropic.APIStatusError(
        f"status {status}", response=httpx2.Response(status, request=request), body=None
    )


def test_anthropic_stream_yields_text_only_and_reports_usage() -> None:
    provider, messages = _anthropic(
        [
            _a_start(),
            _a_delta("hmm", "thinking_delta"),
            _a_delta("Learn "),
            _a_delta("evals."),
            _a_stop(),
        ]
    )
    deltas, result = drain(provider.stream_text(_call()))
    assert deltas == ["Learn ", "evals."]
    assert (result.outcome, result.raw_text, result.parsed) == ("ok", "Learn evals.", None)
    assert (result.input_tokens, result.output_tokens) == (900, 250)
    assert result.cost_usd is not None and result.cost_usd > 0
    sent = messages.calls[0]
    assert sent["output_config"] == {"effort": "low"}
    assert sent["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "output_format" not in sent  # plain text, not structured output


def test_anthropic_status_error_before_streaming() -> None:
    provider, _ = _anthropic([], _a_status(529), fail_at_start=True)
    deltas, result = drain(provider.stream_text(_call()))
    assert deltas == []
    assert (result.outcome, result.retryable, result.raw_text) == ("api_error", True, None)


def test_anthropic_error_mid_stream_keeps_partial_text_and_input_usage() -> None:
    provider, _ = _anthropic([_a_start(), _a_delta("Learn ")], _a_status(500))
    deltas, result = drain(provider.stream_text(_call()))
    assert deltas == ["Learn "]
    assert (result.outcome, result.raw_text, result.input_tokens) == ("api_error", "Learn ", 900)


@pytest.mark.parametrize(
    ("stop_reason", "outcome"), [("max_tokens", "truncated"), ("refusal", "refused")]
)
def test_anthropic_stop_reasons(stop_reason: str, outcome: str) -> None:
    provider, _ = _anthropic([_a_start(), _a_delta("Learn"), _a_stop(stop_reason)])
    _, result = drain(provider.stream_text(_call()))
    assert result.outcome == outcome


def test_anthropic_stream_without_a_stop_reason_is_an_error() -> None:
    provider, _ = _anthropic([_a_start(), _a_delta("Learn")])
    _, result = drain(provider.stream_text(_call()))
    assert result.outcome == "api_error"


# --- OpenAIProvider.stream_text ------------------------------------------------------

GPT = "gpt-6.2-sol"


def _o_response(status: str = "completed", reason: str | None = None) -> dict[str, Any]:
    return Response.model_validate(
        {
            "id": "resp_1",
            "object": "response",
            "created_at": 0,
            "model": GPT,
            "status": status,
            "output": [],
            "incomplete_details": {"reason": reason} if reason else None,
            "error": None,
            "parallel_tool_calls": False,
            "tool_choice": "auto",
            "tools": [],
            "usage": {
                "input_tokens": 800,
                "output_tokens": 120,
                "total_tokens": 920,
                "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                "output_tokens_details": {"reasoning_tokens": 0},
            },
        }
    ).model_dump()


def _o_item(item_id: str, phase: str | None) -> ResponseOutputItemAddedEvent:
    return ResponseOutputItemAddedEvent.model_validate(
        {
            "type": "response.output_item.added",
            "output_index": 0,
            "sequence_number": 1,
            "item": {
                "type": "message",
                "id": item_id,
                "role": "assistant",
                "status": "in_progress",
                "content": [],
                "phase": phase,
            },
        }
    )


def _o_delta(item_id: str, text: str) -> ResponseTextDeltaEvent:
    return ResponseTextDeltaEvent.model_validate(
        {
            "type": "response.output_text.delta",
            "item_id": item_id,
            "output_index": 0,
            "content_index": 0,
            "delta": text,
            "logprobs": [],
            "sequence_number": 2,
        }
    )


class _OStream:
    def __init__(self, events: list[Any]) -> None:
        self.events = events

    def __enter__(self) -> "_OStream":
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def __iter__(self) -> Iterator[Any]:
        return iter(self.events)


class _OResponses:
    def __init__(self, events: list[Any] | Exception) -> None:
        self.events = events
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> _OStream:
        self.calls.append(kwargs)
        if isinstance(self.events, Exception):
            raise self.events
        return _OStream(self.events)


def _openai(events: list[Any] | Exception) -> tuple[OpenAIProvider, _OResponses]:
    responses = _OResponses(events)
    client = type("C", (), {"responses": responses})()
    return OpenAIProvider(client=cast(openai.OpenAI, client)), responses


def test_openai_stream_skips_commentary_and_reports_usage() -> None:
    done = ResponseCompletedEvent.model_validate(
        {"type": "response.completed", "sequence_number": 9, "response": _o_response()}
    )
    provider, responses = _openai(
        [
            _o_item("c1", "commentary"),
            _o_delta("c1", "thinking aloud"),
            _o_item("m1", "final_answer"),
            _o_delta("m1", "Learn "),
            _o_delta("m1", "evals."),
            done,
        ]
    )
    deltas, result = drain(provider.stream_text(_call("openai", GPT)))
    assert deltas == ["Learn ", "evals."]
    assert (result.outcome, result.input_tokens, result.output_tokens) == ("ok", 800, 120)
    assert responses.calls[0]["stream"] is True
    assert responses.calls[0]["store"] is False


def test_openai_incomplete_is_truncated() -> None:
    event = ResponseIncompleteEvent.model_validate(
        {
            "type": "response.incomplete",
            "sequence_number": 9,
            "response": _o_response("incomplete", "max_output_tokens"),
        }
    )
    provider, _ = _openai([_o_item("m1", None), _o_delta("m1", "Learn"), event])
    _, result = drain(provider.stream_text(_call("openai", GPT)))
    assert result.outcome == "truncated"


def test_openai_stream_cut_without_a_final_response_has_unknown_cost() -> None:
    provider, _ = _openai([_o_item("m1", None), _o_delta("m1", "Learn")])
    _, result = drain(provider.stream_text(_call("openai", GPT)))
    assert (result.outcome, result.cost_usd, result.raw_text) == ("api_error", None, "Learn")


def test_openai_status_error_before_streaming() -> None:
    request = httpx2.Request("POST", "https://api.openai.com/v1/responses")
    error = openai.APIStatusError("x", response=httpx2.Response(429, request=request), body=None)
    provider, _ = _openai(error)
    deltas, result = drain(provider.stream_text(_call("openai", GPT)))
    assert (deltas, result.outcome, result.retryable, result.cost_usd) == (
        [],
        "api_error",
        True,
        0.0,
    )


def test_skill_cite_fixture_sanity() -> None:
    # The validation tests above assume good_facts cites paragraphs 2 and 6 for skills.
    assert SkillCite(code="EVALS", evidence=6) in good_facts().preferred_skills
