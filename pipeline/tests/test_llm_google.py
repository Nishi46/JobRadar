"""Google provider: which calls it refuses and what it sends. No network calls."""

from typing import Any

import pytest

from jobradar.llm.base import LLMCall
from jobradar.llm.google_provider import google_request_params


def _call(**overrides: Any) -> LLMCall:
    fields: dict[str, Any] = {
        "purpose": "extract_posting",
        "prompt_name": "extract_posting",
        "prompt_version": 7,
        "provider": "google",
        "model": "gemma-4-31b-it",
        "system": "SYSTEM PROMPT",
        "user": "USER PROMPT",
        "max_tokens": 1000,
    }
    fields.update(overrides)
    return LLMCall(**fields)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"model": "gemini-3.8-flash"}, "must start with"),
        ({"sensitive": True}, "personal data"),
        ({"effort": "low"}, "thinking setting"),
    ],
)
def test_refuses_before_sending(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        google_request_params(_call(**overrides))


def test_sends_prompt_limits_and_schema_only() -> None:
    schema = {"type": "json_schema", "json_schema": {"name": "x", "strict": True, "schema": {}}}
    assert google_request_params(_call(), schema) == {
        "model": "gemma-4-31b-it",
        "messages": [
            {"role": "system", "content": "SYSTEM PROMPT"},
            {"role": "user", "content": "USER PROMPT"},
        ],
        "max_tokens": 1000,
        "response_format": schema,
    }
