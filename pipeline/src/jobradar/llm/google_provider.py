"""Gemma through Google's Gemini API, in its OpenAI-compatible form.

Requests and answers have the same shape as OpenRouter's, so only the parameters differ.
Google may use free-tier content to improve its products, so calls marked `sensitive`
are refused here.
"""

from typing import Any

from jobradar.llm.base import LLMCall
from jobradar.llm.openrouter_provider import OpenRouterProvider

GOOGLE_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
_OPEN_MODEL_PREFIX = "gemma-"


def google_request_params(call: LLMCall, response_format: Any | None = None) -> dict[str, Any]:
    if not call.model.startswith(_OPEN_MODEL_PREFIX):
        raise ValueError(f"Google model {call.model!r} must start with {_OPEN_MODEL_PREFIX!r}")
    if call.sensitive:
        raise ValueError("personal data must not go to Google's free tier")
    if call.effort is not None:
        raise ValueError("Gemma on the Gemini API rejects a thinking setting; remove `effort`")
    params: dict[str, Any] = {
        "model": call.model,
        "messages": [
            {"role": "system", "content": call.system},
            {"role": "user", "content": call.user},
        ],
        "max_tokens": call.max_tokens,
    }
    if response_format is not None:
        params["response_format"] = response_format
    return params


class GoogleProvider(OpenRouterProvider):
    name = "google"

    def _params(self, call: LLMCall, response_format: Any | None = None) -> dict[str, Any]:
        return google_request_params(call, response_format)
