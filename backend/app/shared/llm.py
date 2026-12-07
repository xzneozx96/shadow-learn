"""The chat-completions API behind every LLM call, chosen by ``settings.llm_provider``.

``openrouter`` (the default) keeps every request exactly as the call site built it.
``alibaba`` sends it to Alibaba Model Studio's OpenAI-compatible mode: the call site's
payload loses the fields only OpenRouter understands, and its ``reasoning`` setting
becomes DashScope's ``enable_thinking`` and ``thinking_budget``.

Call sites build OpenRouter-shaped payloads and pass them through :func:`adapt_payload`;
they take the URL, models and key from here instead of from ``settings`` directly.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from app.keys.models import Provider
from app.settings import settings

if TYPE_CHECKING:
    from app.keys.service import KeyResolver

# OpenRouter routing, accounting and caching fields. DashScope has no use for them.
_OPENROUTER_ONLY_FIELDS = frozenset({"provider", "usage", "prompt_cache_key", "reasoning", "models", "transforms", "plugins"})


def is_alibaba() -> bool:
    return settings.llm_provider == "alibaba"


def base_url() -> str:
    """The OpenAI SDK base URL."""
    if is_alibaba():
        return f"{settings.dashscope_base_url.rstrip('/')}/compatible-mode/v1"
    return settings.openrouter_base_url


def chat_url() -> str:
    if is_alibaba():
        return f"{base_url()}/chat/completions"
    return settings.openrouter_chat_url


def structured_model() -> str:
    return settings.alibaba_structured_model if is_alibaba() else settings.openrouter_structured_model


def agent_model() -> str:
    return settings.alibaba_agent_model if is_alibaba() else settings.openrouter_agent_model


def vision_model() -> str:
    return settings.alibaba_vision_model if is_alibaba() else settings.openrouter_vision_model


def fallback_models() -> list[str]:
    return settings.alibaba_fallback_models if is_alibaba() else settings.openrouter_fallback_models


def _thinking_budget(payload: dict[str, Any]) -> int | None:
    """The thinking budget an OpenRouter ``reasoning`` field asks for, or None for no thinking.

    DashScope refuses structured output in thinking mode, so a payload with a
    ``response_format`` never thinks.
    """
    reasoning = payload.get("reasoning")
    if not isinstance(reasoning, dict) or "response_format" in payload:
        return None
    if reasoning.get("effort") == "none" or reasoning.get("enabled") is False:
        return None
    budget = reasoning.get("budget_tokens") or reasoning.get("max_tokens")
    return int(budget) if budget else None


def adapt_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Return the request body (or OpenAI SDK ``extra_body``) for the configured provider.

    For OpenRouter this is ``payload`` itself, unchanged.
    """
    if not is_alibaba():
        return payload
    adapted = {key: value for key, value in payload.items() if key not in _OPENROUTER_ONLY_FIELDS}
    budget = _thinking_budget(payload)
    # Always explicit: some Qwen3 models think by default, and then refuse non-streaming calls.
    adapted["enable_thinking"] = budget is not None
    if budget is not None:
        adapted["thinking_budget"] = budget
    if "max_tokens" in adapted:
        adapted["max_tokens"] = min(int(adapted["max_tokens"]), settings.alibaba_max_output_tokens)
    if "response_format" in adapted and "messages" in adapted:
        adapted["messages"] = _mention_json(adapted["messages"])
    return adapted


def _mention_json(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """DashScope refuses any ``response_format`` unless a message says "json"."""
    if any("json" in str(message.get("content", "")).lower() for message in messages):
        return messages
    note = "Respond with JSON."
    first = messages[0] if messages else None
    if first and first.get("role") == "system" and isinstance(first.get("content"), str):
        return [{**first, "content": f"{first['content']}\n\n{note}"}, *messages[1:]]
    return [{"role": "system", "content": note}, *messages]


async def api_key(keys: KeyResolver) -> str:
    """The key for this request.

    OpenRouter goes through the key resolver (the account's own key, then the env key).
    Alibaba uses only the operator's env key: a user's stored OpenRouter key must never
    be sent to DashScope.
    """
    if is_alibaba():
        if not settings.dashscope_api_key:
            raise HTTPException(status_code=400, detail="No Alibaba key configured. Set SHADOWLEARN_DASHSCOPE_API_KEY.")
        return settings.dashscope_api_key
    return (await keys(Provider.openrouter)).value


def operator_api_key() -> str | None:
    """The env key, for background work that runs outside any account."""
    return settings.dashscope_api_key if is_alibaba() else settings.openrouter_api_key
