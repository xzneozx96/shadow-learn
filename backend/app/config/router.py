from fastapi import APIRouter, Request

from app.keys.models import Provider
from app.keys.service import env_key
from app.settings import settings

router = APIRouter(prefix="/api")


@router.get("/config")
async def get_config(request: Request) -> dict:
    """Return the active providers, which providers have a shared env key, and which
    server-only keys are set (keys accounts cannot save in Settings)."""
    return {
        "llm_provider": settings.llm_provider,
        "speak_provider": settings.speak_provider,
        "stt_provider": request.app.state.stt_provider_name,
        "tts_provider": request.app.state.tts_provider_name,
        "shared_keys": {provider.value: env_key(provider) is not None for provider in Provider},
        "server_keys": {
            "alibaba": bool(settings.dashscope_api_key),
            "deepgram": bool(settings.deepgram_api_key),
            "minimax": bool(settings.minimax_api_key),
        },
    }
