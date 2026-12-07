# backend/app/config.py
import re
from typing import Literal
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    max_video_duration_seconds: int = 1200  # 20 minutes
    max_upload_size_bytes: int = 2_147_483_648  # 2 GB
    max_article_chars: int = 8000  # ~5 min of TTS audio at average reading speed
    allowed_media_formats: list[str] = [
        "mp4", "mkv", "webm", "mov",  # Video
        "wav", "mp3", "m4a", "aac", "flac", "ogg", "opus"  # Audio
    ]
    translation_batch_size: int = 30
    translation_max_retries: int = 2
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_chat_url: str = "https://openrouter.ai/api/v1/chat/completions"
    openrouter_structured_model: str = "qwen/qwen3.5-flash-02-23" # "openai/gpt-4o-mini"
    openrouter_agent_model: str = "qwen/qwen3.6-35b-a3b"
    openrouter_agent_max_tokens: int = 8192
    openrouter_vision_model: str = "qwen/qwen3.6-35b-a3b"  # env: SHADOWLEARN_OPENROUTER_VISION_MODEL
    # When set, requests that contain image attachments are routed to this model instead of
    # openrouter_agent_model. Must support vision inputs (e.g. "google/gemini-2.0-flash-001").
    # Leave empty to use openrouter_agent_model for all requests (vision may fail silently).
    openrouter_fallback_models: list[str] = []
    # env: SHADOWLEARN_OPENROUTER_FALLBACK_MODELS
    # Set as JSON array: '["google/gemini-2.0-flash-001","anthropic/claude-haiku-4-5"]'
    # Which chat-completions API serves every LLM call (app/shared/llm.py).
    # openrouter: the openrouter_* settings and the OpenRouter key (a user's own, then the env key).
    # alibaba: Alibaba Model Studio's OpenAI-compatible mode, the alibaba_* models and the env DashScope key.
    llm_provider: Literal["openrouter", "alibaba"] = "openrouter"  # env: SHADOWLEARN_LLM_PROVIDER
    dashscope_api_key: str | None = None  # env: SHADOWLEARN_DASHSCOPE_API_KEY; a key from the region of dashscope_base_url
    dashscope_base_url: str = "https://dashscope-intl.aliyuncs.com"  # env: SHADOWLEARN_DASHSCOPE_BASE_URL; Singapore
    # Must enforce json_schema: qwen3.5-flash and qwen3.5-plus accept it but ignore the field names.
    # qwen3.7-flash enforces it and is the cheapest (Dec 2026: $0.03 in / $0.13 out per 1M tokens up to 32K).
    alibaba_structured_model: str = "qwen3.7-flash"  # env: SHADOWLEARN_ALIBABA_STRUCTURED_MODEL
    alibaba_agent_model: str = "qwen3.7-flash"  # env: SHADOWLEARN_ALIBABA_AGENT_MODEL
    alibaba_vision_model: str = "qwen3.7-flash"  # env: SHADOWLEARN_ALIBABA_VISION_MODEL
    alibaba_fallback_models: list[str] = []  # env: SHADOWLEARN_ALIBABA_FALLBACK_MODELS='["qwen-plus"]'
    alibaba_max_output_tokens: int = Field(default=32768, gt=0)  # env: SHADOWLEARN_ALIBABA_MAX_OUTPUT_TOKENS
    alibaba_asr_model: str = "qwen-audio-3.1-asr-flash"  # env: SHADOWLEARN_ALIBABA_ASR_MODEL; needs word timestamps
    # Who serves Speak with AI: google (Gemini + Speechmatics, the Google key) or alibaba
    # (Qwen chat, ASR and TTS with the DashScope key). LiveKit carries the audio either way.
    speak_provider: Literal["google", "alibaba"] = "google"  # env: SHADOWLEARN_SPEAK_PROVIDER
    alibaba_speak_model: str = "qwen-flash"  # env: SHADOWLEARN_ALIBABA_SPEAK_MODEL; the persona's replies, low latency
    # Grammar notes, suggestions, translations and the evaluation run beside the conversation,
    # so accuracy beats speed: qwen-flash garbled Vietnamese feedback; qwen3.7-plus and qwen3.7-flash do not.
    alibaba_speak_observer_model: str = "qwen3.7-flash"  # env: SHADOWLEARN_ALIBABA_SPEAK_OBSERVER_MODEL
    # Scene generation, once per session start: qwen-flash wrote the opening line in the
    # interface language; qwen3.7-plus and qwen3.7-flash keep it in the target language.
    alibaba_speak_scene_model: str = "qwen3.7-flash"  # env: SHADOWLEARN_ALIBABA_SPEAK_SCENE_MODEL
    alibaba_speak_asr_model: str = "qwen3-asr-flash"  # env: SHADOWLEARN_ALIBABA_SPEAK_ASR_MODEL; short turns
    alibaba_speak_tts_model: str = "qwen3-tts-flash"  # env: SHADOWLEARN_ALIBABA_SPEAK_TTS_MODEL
    minimax_tts_url: str = "https://api.minimax.io/v1/t2a_v2"
    tts_provider: str = "minimax"  # env: SHADOWLEARN_TTS_PROVIDER; values: azure | minimax
    stt_provider: str = "deepgram"  # env: SHADOWLEARN_STT_PROVIDER; values: deepgram | azure | gladia | alibaba
    ytdlp_cookies_file: str = ""  # env: SHADOWLEARN_YTDLP_COOKIES_FILE; path to Netscape cookies.txt
    ytdlp_proxy: str = ""  # env: SHADOWLEARN_YTDLP_PROXY; e.g. http://user:pass@brd.superproxy.io:22225
    ytdlp_bgutil_url: str = ""  # env: SHADOWLEARN_YTDLP_BGUTIL_URL; e.g. http://bgutil-provider:4416

    # LiveKit configuration for voice agent
    livekit_url: str = ""  # env: SHADOWLEARN_LIVEKIT_URL; e.g. wss://your-project.livekit.cloud
    livekit_api_key: str = ""  # env: SHADOWLEARN_LIVEKIT_API_KEY
    livekit_api_secret: str = ""  # env: SHADOWLEARN_LIVEKIT_API_SECRET

    openrouter_api_key: str | None = None       # env: SHADOWLEARN_OPENROUTER_API_KEY
    deepgram_api_key: str | None = None         # env: SHADOWLEARN_DEEPGRAM_API_KEY
    azure_speech_key: str | None = None         # env: SHADOWLEARN_AZURE_SPEECH_KEY
    gladia_api_keys: list[str] = []            # env: SHADOWLEARN_GLADIA_API_KEYS='["key1","key2"]' — tried in order, rotated on 402/403
    # env: SHADOWLEARN_FRONTEND_ORIGIN_ALLOWLIST='["http://localhost:5173","https://shadowlearn.app"]'
    frontend_origin_allowlist: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    frontend_origin_regex: str = ""  # env: SHADOWLEARN_FRONTEND_ORIGIN_REGEX; e.g. https://.*\.vercel\.app
    azure_speech_region: str | None = None      # env: SHADOWLEARN_AZURE_SPEECH_REGION
    minimax_api_key: str | None = None          # env: SHADOWLEARN_MINIMAX_API_KEY
    google_api_key: str | None = None
    encryption_key: str = Field(default="", validate_default=True)
    rate_limit_per_minute: int = Field(default=60, gt=0)
    youtube_api_key: str | None = None          # env: SHADOWLEARN_YOUTUBE_API_KEY

    # agentic-rag retrieval backend. The companion proxies the RAG MCP tools to
    # this externally-running service. Its /api/pageindex/tool route is now
    # authenticated: we are the external full-access consumer, so the proxy sends
    # Authorization: Bearer <agentic_rag_api_key> (== agentic-rag's API_SECRET_KEY).
    # NOTE: must point at agentic-rag's OWN port (8010 in dev), NOT this backend's
    # port (8000) — pointing at 8000 makes the proxy forward to itself.
    agentic_rag_base_url: str = "http://localhost:8010"  # env: SHADOWLEARN_AGENTIC_RAG_BASE_URL
    agentic_rag_api_key: str = ""                         # env: SHADOWLEARN_AGENTIC_RAG_API_KEY

    # Offshore Gemini proxy — see backend/livekit_agent/http_server.py.
    # The China-side backend forwards Gemini-bound traffic here so it never
    # crosses the GFW directly. Empty base_url disables the proxy and
    # surfaces an explicit error from offshore_client.
    offshore_base_url: str = ""                 # env: SHADOWLEARN_OFFSHORE_BASE_URL
    offshore_internal_token: str = ""           # env: SHADOWLEARN_OFFSHORE_INTERNAL_TOKEN

    database_url: str = "postgresql+asyncpg://shadowlearn:shadowlearn@127.0.0.1:5435/shadowlearn"
    s3_endpoint: str = "http://127.0.0.1:9005"
    s3_access_key: str = "shadowlearn"
    s3_secret_key: str = "shadowlearn"
    s3_bucket: str = "shadowlearn"
    s3_region: str = "us-east-1"
    temp_dir: str = "/tmp/shadowlearn"

    jwt_secret: str
    jwt_refresh_secret: str
    access_token_minutes: int = Field(default=15, gt=0)
    refresh_token_days: int = Field(default=30, gt=0)
    media_token_minutes: int = Field(default=10, gt=0)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_security: Literal["none", "starttls", "ssl"] = "starttls"
    public_app_url: str = "http://localhost:5173"
    enable_test_routes: bool = False
    import_fault: str = ""

    @field_validator("jwt_secret", "jwt_refresh_secret")
    @classmethod
    def _require_long_secret(cls, value: str) -> str:
        if len(value) < 32:
            raise ValueError("must be at least 32 characters; generate one with `openssl rand -hex 32`")
        return value

    @field_validator("encryption_key")
    @classmethod
    def _require_fernet_key(cls, value: str) -> str:
        try:
            Fernet(value)
        except ValueError:
            raise ValueError(
                "SHADOWLEARN_ENCRYPTION_KEY must be a Fernet key; generate one with "
                "`python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'`"
            ) from None
        return value

    def _is_local_dev(self) -> bool:
        return urlsplit(self.public_app_url).hostname in {"localhost", "127.0.0.1"}

    @model_validator(mode="after")
    def _require_smtp_outside_local_dev(self) -> "Settings":
        if not self.smtp_host and not self._is_local_dev():
            raise ValueError(
                "SHADOWLEARN_SMTP_HOST is required outside local dev: without it the backend would "
                f"log password reset links for {self.public_app_url}"
            )
        return self

    @model_validator(mode="after")
    def _refuse_test_routes_outside_local_dev(self) -> "Settings":
        if self.enable_test_routes and not self._is_local_dev():
            raise ValueError(
                "SHADOWLEARN_ENABLE_TEST_ROUTES is refused outside local dev: the seed routes write "
                f"lessons without the pipeline for {self.public_app_url}"
            )
        return self

    @model_validator(mode="after")
    def _refuse_import_fault_outside_local_dev(self) -> "Settings":
        if self.import_fault and not self._is_local_dev():
            raise ValueError(
                "SHADOWLEARN_IMPORT_FAULT is refused outside local dev: it makes every import manifest "
                f"mismatch for {self.public_app_url}"
            )
        return self

    def origin_allowed(self, origin: str | None) -> bool:
        """The CORS middleware's rule: an exact allowlist entry, ``*``, or a full regex match."""
        if origin is None:
            return False
        if "*" in self.frontend_origin_allowlist or origin in self.frontend_origin_allowlist:
            return True
        return bool(self.frontend_origin_regex and re.fullmatch(self.frontend_origin_regex, origin))

    model_config = {"env_prefix": "SHADOWLEARN_", "env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore", "hide_input_in_errors": True}


settings = Settings()
