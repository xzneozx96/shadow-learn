import logging
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import quote

import httpx
import pytest
import respx

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import agent

BACKEND = "http://backend.test"
KEY_URL = f"{BACKEND}/api/internal/speak-sessions/session-abc/google-key"
PROVIDER_URL = f"{BACKEND}/api/internal/speak-sessions/session-abc/provider"


@pytest.fixture(autouse=True)
def backend_env(monkeypatch):
    monkeypatch.setenv("SHADOWLEARN_BACKEND_URL", BACKEND)
    monkeypatch.setenv("INTERNAL_TOKEN", "internal-token")


@respx.mock
async def test_fetch_sends_the_internal_token_and_returns_the_key(caplog):
    route = respx.get(KEY_URL).mock(
        return_value=httpx.Response(200, json={"google_key": "AIza-from-backend", "source": "user"})
    )

    with caplog.at_level(logging.INFO, logger="shadowlearn-agent"):
        key = await agent.fetch_google_key("session-abc")

    assert key == "AIza-from-backend"
    assert route.calls.last.request.headers["authorization"] == "Bearer internal-token"
    assert "[SESSION] google key fetched from backend source=user" in caplog.text
    assert "AIza-from-backend" not in caplog.text


@respx.mock
async def test_fetch_raises_when_the_backend_refuses():
    respx.get(KEY_URL).mock(return_value=httpx.Response(404, json={"detail": "Unknown speak session"}))

    with pytest.raises(httpx.HTTPStatusError):
        await agent.fetch_google_key("session-abc")


class _StopAfterLLM(Exception):
    pass


@respx.mock
async def test_session_uses_the_fetched_key_and_ignores_a_key_in_metadata(monkeypatch):
    monkeypatch.setenv("SPEECHMATICS_API_KEY", "sm-key")
    respx.get(PROVIDER_URL).mock(
        return_value=httpx.Response(200, json={"provider": "google", "google_key": "AIza-from-backend", "source": "user"})
    )
    participant = MagicMock()
    participant.identity = "user-session-abc"
    participant.metadata = f"session_id=session-abc,google_key=AIza-injected,system_prompt={quote('Be kind.')}"
    participant.attributes = {"persona_id": "friendly_buddy", "google_key": "AIza-attribute"}
    ctx = MagicMock()
    ctx.connect = AsyncMock()
    ctx.room.name = "speak-session-abc"
    ctx.wait_for_participant = AsyncMock(return_value=participant)
    used = {}

    def fake_llm(**kwargs):
        used["api_key"] = kwargs["api_key"]
        raise _StopAfterLLM

    with patch.object(agent.google, "LLM", side_effect=fake_llm), pytest.raises(_StopAfterLLM):
        await agent.shadowlearn_session(ctx)

    assert used["api_key"] == "AIza-from-backend"


def _session_ctx():
    participant = MagicMock()
    participant.identity = "user-session-abc"
    participant.metadata = f"session_id=session-abc,target_language=ja,voice_id=Zephyr,system_prompt={quote('Be kind.')}"
    participant.attributes = {"persona_id": "friendly_buddy"}
    ctx = MagicMock()
    ctx.connect = AsyncMock()
    ctx.room.name = "speak-session-abc"
    ctx.wait_for_participant = AsyncMock(return_value=participant)
    ctx.proc.userdata = {}
    return ctx


@respx.mock
async def test_alibaba_session_needs_no_speechmatics_key_and_uses_qwen(monkeypatch):
    monkeypatch.delenv("SPEECHMATICS_API_KEY", raising=False)
    respx.get(PROVIDER_URL).mock(return_value=httpx.Response(200, json={
        "provider": "alibaba", "api_key": "dashscope-key", "base_url": "https://dashscope.test",
        "llm_model": "qwen-flash", "observer_model": "qwen3.7-plus", "asr_model": "qwen3-asr-flash",
        "tts_model": "qwen3-tts-flash", "source": "env",
    }))
    built = {}

    class _Session:
        def __init__(self, **kwargs):
            built.update(kwargs)
            raise _StopAfterLLM

    llms = []
    with (
        patch.object(agent.openai, "LLM", side_effect=lambda **kw: llms.append(kw) or MagicMock()),
        patch.object(agent, "AgentSession", MagicMock(__getitem__=lambda self, _: _Session)),
        patch.object(agent.silero.VAD, "load", return_value=MagicMock()),
        pytest.raises(_StopAfterLLM),
    ):
        await agent.shadowlearn_session(_session_ctx())

    assert llms[0]["model"] == "qwen-flash"
    assert llms[0]["base_url"] == "https://dashscope.test/compatible-mode/v1"
    assert llms[0]["extra_body"] == {"enable_thinking": False}
    assert isinstance(built["stt"], agent.alibaba.AlibabaSTT)
    assert built["stt"]._language == "ja"
    assert isinstance(built["tts"], agent.alibaba.AlibabaTTS)
    assert built["tts"]._voice == "Cherry"
    assert built["tts"]._language_type == "Japanese"


@respx.mock
async def test_fetch_provider_config_sends_the_internal_token():
    route = respx.get(PROVIDER_URL).mock(return_value=httpx.Response(200, json={"provider": "google", "google_key": "k", "source": "env"}))
    assert (await agent.fetch_provider_config("session-abc"))["provider"] == "google"
    assert route.calls.last.request.headers["authorization"] == "Bearer internal-token"
