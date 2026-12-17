"""OpenRouter provider: what we send and how answers are judged, without any network call."""

import json
from collections.abc import Generator
from typing import Any, cast

import httpx2
import openai
import pytest
from openai.types.chat import ChatCompletion, ChatCompletionChunk
from pydantic import BaseModel

from jobradar.llm.base import LLMCall, LLMResult
from jobradar.llm.openrouter_provider import OpenRouterProvider, request_params


def _call(**overrides: Any) -> LLMCall:
    fields: dict[str, Any] = {
        "purpose": "extract_posting",
        "prompt_name": "extract_posting",
        "prompt_version": 6,
        "provider": "openrouter",
        "model": "z-ai/glm-5.3:free",
        "system": "SYSTEM PROMPT",
        "user": "USER PROMPT",
        "max_tokens": 1000,
    }
    fields.update(overrides)
    return LLMCall(**fields)


@pytest.mark.parametrize("model", ["z-ai/glm-5.3", "z-ai/glm-5.3:free-trial", "openrouter/auto"])
def test_paid_model_is_refused(model: str) -> None:
    with pytest.raises(ValueError, match="must end in ':free'"):
        request_params(_call(model=model))


def test_personal_data_only_goes_to_hosts_that_keep_nothing() -> None:
    params = request_params(_call(sensitive=True))
    assert params["extra_body"]["provider"] == {
        "require_parameters": True,
        "zdr": True,
        "data_collection": "deny",
    }


def test_public_postings_may_go_to_any_free_host() -> None:
    params = request_params(_call(sensitive=False))
    assert params["extra_body"]["provider"] == {"require_parameters": True}


def test_prompt_and_limits_are_sent() -> None:
    params = request_params(_call())
    assert params["messages"] == [
        {"role": "system", "content": "SYSTEM PROMPT"},
        {"role": "user", "content": "USER PROMPT"},
    ]
    assert params["max_tokens"] == 1000


def test_optional_parameters_are_left_out_when_unset() -> None:
    # With require_parameters, sending one we don't need would rule out hosts.
    params = request_params(_call())
    assert "response_format" not in params
    assert "reasoning" not in params["extra_body"]


def test_effort_and_schema_are_sent_when_set() -> None:
    schema = {"type": "json_schema", "json_schema": {"name": "x", "strict": True, "schema": {}}}
    params = request_params(_call(effort="low"), schema)
    assert params["extra_body"]["reasoning"] == {"effort": "low"}
    assert params["response_format"] == schema


# --- answers ------------------------------------------------------------------------


class Answer(BaseModel):
    label: str
    score: int


GOOD = json.dumps({"label": "platform", "score": 3})
USAGE = {
    "prompt_tokens": 5000,
    "completion_tokens": 300,
    "total_tokens": 5300,
    "prompt_tokens_details": {"cached_tokens": 4000},
    "cost": 0,
}


class _Stream:
    def __init__(self, chunks: list[Any]) -> None:
        self.chunks = chunks

    def __enter__(self) -> "_Stream":
        return self

    def __exit__(self, *exc: object) -> None:
        pass

    def __iter__(self) -> Generator[Any]:
        for chunk in self.chunks:
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk


def _provider(result: Any) -> OpenRouterProvider:
    class Completions:
        def create(self, **kwargs: Any) -> Any:
            if isinstance(result, Exception):
                raise result
            return result

    class Chat:
        completions = Completions()

    class Client:
        chat = Chat()

    return OpenRouterProvider(client=cast(openai.OpenAI, Client()))


def _response(content: str | None = GOOD, finish: str = "stop", **extra: Any) -> ChatCompletion:
    # construct, like the SDK: responses are not validated, so hosts can send anything.
    body: dict[str, Any] = {
        "id": "x",
        "choices": [
            {
                "index": 0,
                "finish_reason": finish,
                "message": {"role": "assistant"}
                | {"content": content, "refusal": extra.pop("refusal", None)},
            }
        ],
        "usage": USAGE,
    }
    return cast(ChatCompletion, _build(ChatCompletion, body | extra))


def _build(model: Any, body: dict[str, Any]) -> Any:
    from openai._models import construct_type

    return construct_type(type_=model, value=body)


def _complete(result: Any, **overrides: Any) -> LLMResult[Answer]:
    return _provider(result).complete(_call(**overrides), Answer)


def test_ok_reports_tokens_and_zero_cost() -> None:
    result = _complete(_response())
    assert result.outcome == "ok"
    assert result.parsed == Answer(label="platform", score=3)
    assert (result.provider, result.model) == ("openrouter", "z-ai/glm-5.3:free")
    assert (result.input_tokens, result.output_tokens, result.cache_read_tokens) == (
        5000,
        300,
        4000,
    )
    assert result.cost_usd == 0.0


def test_a_reported_charge_is_recorded() -> None:
    # The price table says free; the bill is what counts.
    assert _complete(_response(usage=USAGE | {"cost": 0.02})).cost_usd == 0.02


def test_cut_off_answer_is_truncated_even_if_it_parses() -> None:
    result = _complete(_response(finish="length"))
    assert result.outcome == "truncated"
    assert result.parsed is None
    assert result.raw_text == GOOD


@pytest.mark.parametrize("content", [None, ""])
def test_empty_answer_is_invalid(content: str | None) -> None:
    result = _complete(_response(content))
    assert result.outcome == "invalid"
    assert result.raw_text is None


def test_schema_mismatch_is_invalid_without_quoting_the_value() -> None:
    bad = json.dumps({"label": "SECRET", "score": "SECRET"})
    result = _complete(_response(bad), sensitive=True)
    assert result.outcome == "invalid"
    assert result.raw_text == bad
    assert result.error is not None and "score" in result.error and "SECRET" not in result.error


def test_refusals() -> None:
    assert _complete(_response(None, refusal="no")).outcome == "refused"
    assert _complete(_response("{", finish="content_filter")).outcome == "refused"


@pytest.mark.parametrize(("code", "retryable"), [(429, True), (502, True), (400, False)])
def test_error_inside_a_200_is_an_api_error(code: int, retryable: bool) -> None:
    body: dict[str, Any] = {
        "choices": None,
        "usage": None,
        "error": {"code": code, "message": "boom"},
    }
    result = _complete(_response(**body))
    assert (result.outcome, result.retryable) == ("api_error", retryable)
    assert result.error is not None and str(code) in result.error and "boom" in result.error


def test_host_that_fails_midway_is_an_api_error() -> None:
    result = _complete(_response("{", finish="error"))
    assert (result.outcome, result.retryable) == ("api_error", True)


@pytest.mark.parametrize(
    ("status", "retryable"), [(429, True), (503, True), (401, False), (402, False), (404, False)]
)
def test_http_errors(status: int, retryable: bool) -> None:
    request = httpx2.Request("POST", "https://openrouter.ai")
    response = httpx2.Response(status, request=request)
    result = _complete(openai.APIStatusError("nope", response=response, body=None))
    assert (result.outcome, result.retryable) == ("api_error", retryable)
    assert result.error is not None and str(status) in result.error


def test_connection_error_is_retryable() -> None:
    request = httpx2.Request("POST", "https://openrouter.ai")
    result = _complete(openai.APIConnectionError(request=request))
    assert (result.outcome, result.retryable) == ("api_error", True)


# --- streaming ----------------------------------------------------------------------


def _chunk(content: str | None = None, finish: str | None = None, **extra: Any) -> Any:
    choice = {"index": 0, "delta": {"content": content}, "finish_reason": finish}
    return _build(ChatCompletionChunk, {"id": "x", "choices": [choice]} | extra)


def _stream(chunks: list[Any]) -> tuple[list[str], LLMResult[Any]]:
    stream = _provider(_Stream(chunks)).stream_text(_call(purpose="learn"))
    texts = []
    while True:
        try:
            texts.append(next(stream))
        except StopIteration as stop:
            return texts, stop.value


def test_stream_yields_text_then_usage() -> None:
    texts, result = _stream(
        [_chunk("Learn "), _chunk("RAG"), _chunk(finish="stop"), _chunk(choices=[], usage=USAGE)]
    )
    assert texts == ["Learn ", "RAG"]
    assert (result.outcome, result.raw_text, result.input_tokens) == ("ok", "Learn RAG", 5000)


def test_stream_cut_off_is_truncated() -> None:
    assert _stream([_chunk("Le"), _chunk(finish="length")])[1].outcome == "truncated"


@pytest.mark.parametrize(
    "ending",
    [
        [],  # connection closed with no finish reason
        [_chunk(error={"code": 502, "message": "host died"})],
        [_chunk(finish="error")],
        [openai.APIConnectionError(request=httpx2.Request("POST", "https://x"))],
    ],
)
def test_broken_stream_is_a_retryable_api_error_and_keeps_the_text(ending: list[Any]) -> None:
    texts, result = _stream([_chunk("Le"), *ending])
    assert texts == ["Le"]
    assert (result.outcome, result.retryable, result.raw_text) == ("api_error", True, "Le")
