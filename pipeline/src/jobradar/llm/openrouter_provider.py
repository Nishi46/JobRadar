"""Free open-weight models through OpenRouter's Chat Completions API (D-061).

OpenRouter forwards each request to a company hosting the model. We reach it with the
`openai` SDK pointed at another base URL, because it speaks the same protocol.

Differences from `openai_provider`:
- A host's failure can arrive as HTTP 200 with an `error` object instead of an answer.
- Personal data only goes to hosts that keep nothing and don't train on it. Public job
  postings may go to any free host (D-061).
- The cost OpenRouter reports wins over our price table, so a charge would show up in
  `make cost` even if the table says the model is free.
"""

import time
from collections.abc import Generator
from typing import Any

import openai
from openai.lib import type_to_response_format_param
from pydantic import BaseModel, ValidationError

from jobradar.llm.base import LLMCall, LLMResult, Outcome, describe_validation_error
from jobradar.llm.pricing import cost_usd

BASE_URL = "https://openrouter.ai/api/v1"
_FREE_SUFFIX = ":free"


def request_params(call: LLMCall, response_format: Any | None = None) -> dict[str, Any]:
    """Keyword arguments for `chat.completions.create`.

    Raises ValueError for a model that isn't free: the same id without ":free" is the
    paid version, so a typo in prompt frontmatter would otherwise cost money.
    """
    if not call.model.endswith(_FREE_SUFFIX):
        raise ValueError(f"OpenRouter model {call.model!r} must end in {_FREE_SUFFIX!r} (D-061)")

    # Only hosts that support every parameter we send. Without this, a host may ignore
    # the JSON schema.
    routing: dict[str, Any] = {"require_parameters": True}
    if call.sensitive:
        # OpenRouter rejects the request when the model has no such host, so personal data
        # can't reach one by naming the wrong model in a prompt file.
        routing |= {"zdr": True, "data_collection": "deny"}
    # Not OpenAI parameters, so the SDK sends them through `extra_body`.
    extra_body: dict[str, Any] = {"provider": routing}
    if call.effort is not None:
        extra_body["reasoning"] = {"effort": call.effort}

    params: dict[str, Any] = {
        "model": call.model,
        "messages": [
            {"role": "system", "content": call.system},
            {"role": "user", "content": call.user},
        ],
        "max_tokens": call.max_tokens,
        "extra_body": extra_body,
    }
    if response_format is not None:
        params["response_format"] = response_format
    return params


class OpenRouterProvider:
    name = "openrouter"

    def __init__(self, client: openai.OpenAI) -> None:
        self._client = client

    def _params(self, call: LLMCall, response_format: Any | None = None) -> dict[str, Any]:
        return request_params(call, response_format)

    def complete[T: BaseModel](self, call: LLMCall, schema: type[T]) -> LLMResult[T]:
        params = self._params(call, type_to_response_format_param(schema))
        started = time.monotonic()
        try:
            response = self._client.chat.completions.create(**params)
        except openai.OpenAIError as e:
            error, retryable = _describe_failure(e)
            return _result(call, started, "api_error", error=error, retryable=retryable)

        usage = response.usage
        # The SDK doesn't validate responses: on a host failure `choices` can be missing.
        choice = response.choices[0] if response.choices else None
        failure = _error_object(response) or _error_object(choice)
        if choice is None or failure is not None or _finish(choice) == "error":
            error, retryable = _describe_error_object(failure)
            return _result(
                call, started, "api_error", error=error, retryable=retryable, usage=usage
            )

        text = choice.message.content or None
        outcome, reason = _judge(call, _finish(choice), text, choice.message.refusal)
        parsed: T | None = None
        if outcome == "ok" and text is not None:
            try:
                parsed = schema.model_validate_json(text)
            except ValidationError as e:
                outcome, reason = "invalid", describe_validation_error(e)
        return _result(
            call, started, outcome, parsed=parsed, raw_text=text, error=reason, usage=usage
        )

    def stream_text(self, call: LLMCall) -> Generator[str, None, LLMResult[Any]]:
        """Stream a plain-text answer (see `StreamingProvider`). Usage arrives in a last
        chunk that has no choices."""
        params = self._params(call)
        started = time.monotonic()
        texts: list[str] = []
        refusals: list[str] = []
        finish: str | None = None
        usage: Any | None = None
        failed = False
        failure: dict[str, Any] | None = None
        try:
            with self._client.chat.completions.create(
                **params, stream=True, stream_options={"include_usage": True}
            ) as stream:
                for chunk in stream:
                    usage = chunk.usage or usage
                    choice = chunk.choices[0] if chunk.choices else None
                    failure = _error_object(chunk) or _error_object(choice)
                    if failure is not None or (choice and _finish(choice) == "error"):
                        failed = True
                        break
                    if choice is None:
                        continue
                    finish = _finish(choice) or finish
                    if choice.delta.refusal:
                        refusals.append(choice.delta.refusal)
                    if choice.delta.content:
                        texts.append(choice.delta.content)
                        yield choice.delta.content
        except openai.OpenAIError as e:
            error, retryable = _describe_failure(e)
            return _result(
                call,
                started,
                "api_error",
                raw_text="".join(texts) or None,
                error=error,
                retryable=retryable,
                usage=usage,
            )

        text = "".join(texts) or None
        outcome: Outcome
        reason: str | None
        if failed:
            outcome = "api_error"
            reason, retryable = _describe_error_object(failure)
        elif finish is None:
            outcome, retryable = "api_error", True
            reason = "stream ended without a finish reason"
        else:
            retryable = False
            outcome, reason = _judge(call, finish, text, "".join(refusals) or None)
        return _result(
            call, started, outcome, raw_text=text, error=reason, retryable=retryable, usage=usage
        )


def _finish(choice: Any) -> str | None:
    # A plain string: OpenRouter adds "error", which the SDK's Literal doesn't have.
    reason: str | None = choice.finish_reason
    return reason


def _judge(
    call: LLMCall, finish: str | None, text: str | None, refusal: str | None
) -> tuple[Outcome, str | None]:
    """Outcome before any schema check. Order matters: a cut-off answer is `truncated`
    even when the part that arrived parses."""
    if refusal:
        return "refused", f"refusal: {refusal}"
    if finish == "content_filter":
        return "refused", "finish_reason: content_filter"
    if finish == "length":
        return "truncated", f"stopped at max_tokens={call.max_tokens}"
    if text is None:
        return "invalid", f"no text in the response (finish_reason={finish})"
    return "ok", None


def _transient(status: int) -> bool:
    return status in (408, 409, 429) or status >= 500


def _describe_failure(e: openai.OpenAIError) -> tuple[str, bool]:
    """(error text, retryable) for an exception from the SDK."""
    if isinstance(e, openai.APIStatusError):
        return f"HTTP {e.status_code}: {e.message}", _transient(e.status_code)
    if isinstance(e, openai.APIConnectionError):  # includes APITimeoutError
        return f"{type(e).__name__}: {e}", True
    if isinstance(e, openai.APIError):
        # An error event inside a stream, raised by the SDK.
        return _describe_error_object({"code": e.code, "message": e.message})
    return f"{type(e).__name__}: {e}", False


def _error_object(part: Any) -> dict[str, Any] | None:
    """The `error` OpenRouter puts in a 200 body. Not in the SDK's types, so it lands in
    the pydantic model's extra fields."""
    error = (getattr(part, "model_extra", None) or {}).get("error")
    if not error:
        return None
    return error if isinstance(error, dict) else {"message": str(error)}


def _describe_error_object(error: dict[str, Any] | None) -> tuple[str, bool]:
    if error is None:
        return "response had no answer and no error details", True
    code = error.get("code")
    try:
        retryable = _transient(int(str(code)))
    except ValueError:
        retryable = True  # no status to judge by: a host failure, usually temporary
    return f"host error ({code}): {error.get('message')}", retryable


def _result(
    call: LLMCall,
    started: float,
    outcome: Outcome,
    *,
    parsed: Any | None = None,
    raw_text: str | None = None,
    error: str | None = None,
    retryable: bool = False,
    usage: Any | None = None,
) -> LLMResult[Any]:
    input_tokens = (usage.prompt_tokens or 0) if usage else 0
    output_tokens = (usage.completion_tokens or 0) if usage else 0
    details = usage.prompt_tokens_details if usage else None
    cached = (details.cached_tokens or 0) if details else 0
    billed = (usage.model_extra or {}).get("cost") if usage else None
    return LLMResult(
        parsed=parsed,
        raw_text=raw_text,
        outcome=outcome,
        error=error,
        retryable=retryable,
        provider=call.provider,
        model=call.model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cached,
        cache_write_tokens=0,
        # Includes the host's queueing: how long the caller was blocked.
        latency_ms=round((time.monotonic() - started) * 1000),
        cost_usd=float(billed)
        if billed is not None
        else cost_usd(call.model, input_tokens, output_tokens, cached, 0),
    )
