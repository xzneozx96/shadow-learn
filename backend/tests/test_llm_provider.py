from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.settings import settings
from app.shared import llm


@pytest.fixture
def alibaba(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "alibaba")
    monkeypatch.setattr(settings, "dashscope_api_key", "env-dashscope-key")
    monkeypatch.setattr(settings, "dashscope_base_url", "https://dashscope-intl.aliyuncs.com/")


def test_openrouter_payload_is_returned_unchanged():
    payload = {"model": "m", "reasoning": {"effort": "none"}, "provider": {"order": ["DeepSeek"]}, "max_tokens": 65000}
    assert llm.adapt_payload(payload) is payload
    assert llm.chat_url() == settings.openrouter_chat_url
    assert llm.structured_model() == settings.openrouter_structured_model


def test_alibaba_urls_and_models(alibaba):
    assert llm.base_url() == "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
    assert llm.chat_url() == "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions"
    assert llm.structured_model() == settings.alibaba_structured_model
    assert llm.agent_model() == settings.alibaba_agent_model
    assert llm.vision_model() == settings.alibaba_vision_model


def test_alibaba_drops_openrouter_fields_and_turns_thinking_off(alibaba):
    payload = {
        "model": "qwen3.5-flash",
        "messages": [{"role": "user", "content": "Return JSON."}],
        "response_format": {"type": "json_object"},
        "reasoning": {"budget_tokens": 256},
        "provider": {"require_parameters": True},
        "usage": {"include": True},
        "prompt_cache_key": "thread-1",
        "max_tokens": 65000,
    }
    adapted = llm.adapt_payload(payload)
    assert adapted == {
        "model": "qwen3.5-flash",
        "messages": [{"role": "user", "content": "Return JSON."}],
        "response_format": {"type": "json_object"},
        "enable_thinking": False,
        "max_tokens": settings.alibaba_max_output_tokens,
    }
    assert "reasoning" in payload  # the caller's dict is not modified


@pytest.mark.parametrize(
    ("reasoning", "thinking"),
    [({"effort": "none"}, False), ({"enabled": False, "budget_tokens": 9}, False), ({"budget_tokens": 256}, True), (None, False)],
)
def test_alibaba_maps_reasoning_to_thinking(alibaba, reasoning, thinking):
    payload = {"stream_options": {"include_usage": True}}
    if reasoning is not None:
        payload["reasoning"] = reasoning
    adapted = llm.adapt_payload(payload)
    assert adapted["enable_thinking"] is thinking
    assert adapted.get("thinking_budget") == (256 if thinking else None)
    assert adapted["stream_options"] == {"include_usage": True}


@pytest.mark.asyncio(loop_scope="session")
async def test_alibaba_key_is_the_env_key_and_never_the_resolver(alibaba):
    keys = AsyncMock(side_effect=AssertionError("the OpenRouter resolver must not be asked"))
    assert await llm.api_key(keys) == "env-dashscope-key"


@pytest.mark.asyncio(loop_scope="session")
async def test_alibaba_without_key_is_a_400(alibaba, monkeypatch):
    monkeypatch.setattr(settings, "dashscope_api_key", None)
    with pytest.raises(HTTPException) as exc:
        await llm.api_key(AsyncMock())
    assert exc.value.status_code == 400


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.usefixtures("stored_user", "provider_env", "app_s3")
async def test_router_call_goes_to_dashscope_with_adapted_body(alibaba):
    captured = {}

    def capture_post(url, **kwargs):
        captured.update(url=url, **kwargs)
        return httpx.Response(200, json={"choices": [{"message": {"content": "story"}}]}, request=httpx.Request("POST", url))

    with patch("app.vocab.router.httpx.AsyncClient") as client_cls:
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.post.side_effect = capture_post
        client_cls.return_value = client
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            resp = await http.post(
                "/api/vocab/breakdown-story",
                json={
                    "word": "学",
                    "characters": [{"char": "学", "pinyin": "xué", "sino_vietnamese": "học", "meaning": "to learn", "components": []}],
                    "force": True,
                },
            )

    assert resp.status_code == 200, resp.text
    assert captured["url"] == "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer env-dashscope-key"
    assert captured["json"]["model"] == settings.alibaba_agent_model
    assert captured["json"]["enable_thinking"] is False
    assert "reasoning" not in captured["json"]


def test_alibaba_structured_output_always_mentions_json(alibaba):
    fmt = {"type": "json_schema", "json_schema": {"name": "t", "schema": {}}}
    plain = llm.adapt_payload({"messages": [{"role": "user", "content": "Translate 你好"}], "response_format": fmt})
    assert plain["messages"] == [
        {"role": "system", "content": "Respond with JSON."},
        {"role": "user", "content": "Translate 你好"},
    ]
    with_system = llm.adapt_payload({
        "messages": [{"role": "system", "content": "You are a teacher."}, {"role": "user", "content": "Hi"}],
        "response_format": fmt,
    })
    assert with_system["messages"][0] == {"role": "system", "content": "You are a teacher.\n\nRespond with JSON."}
    already = [{"role": "user", "content": "Return JSON: {...}"}]
    assert llm.adapt_payload({"messages": already, "response_format": fmt})["messages"] is already
