"""Alibaba Model Studio speech for Speak with AI: Qwen ASR (STT) and Qwen TTS.

Both are non-streaming LiveKit plugins. AgentSession wraps them itself: the STT in a
StreamAdapter that cuts the learner's turns with the session's VAD, the TTS in a
StreamAdapter that synthesizes the reply one sentence at a time. The conversation LLM
needs no code here: livekit.plugins.openai.LLM speaks DashScope's OpenAI-compatible mode.
"""

from __future__ import annotations

import base64
import json
import logging
import struct
import uuid

import httpx
from livekit import rtc
from livekit.agents import (
    DEFAULT_API_CONNECT_OPTIONS,
    APIConnectionError,
    APIConnectOptions,
    APIStatusError,
    APITimeoutError,
    stt,
    tts,
)
from livekit.agents.language import LanguageCode
from livekit.agents.types import NOT_GIVEN, NotGivenOr
from livekit.agents.utils import AudioBuffer, is_given

logger = logging.getLogger("shadowlearn-agent.alibaba")

TTS_SAMPLE_RATE = 24000  # qwen3-tts-flash streams 24 kHz, 16-bit, mono PCM inside a WAV header
_GENERATION_PATH = "/api/v1/services/aigc/multimodal-generation/generation"

# Personas name Gemini voices. Map each to the closest Qwen voice.
_VOICES = {
    "Puck": "Ethan",       # upbeat male
    "Zephyr": "Cherry",    # bright female
    "Gacrux": "Katerina",  # mature female
    "Fenrir": "Ryan",      # energetic male
}
_DEFAULT_VOICE = "Cherry"

# Speak's languages: (TTS language_type, ASR language hint).
_LANGUAGES = {
    "zh-CN": ("Chinese", "zh"),
    "zh": ("Chinese", "zh"),
    "en": ("English", "en"),
    "ja": ("Japanese", "ja"),
    "ko": ("Korean", "ko"),
}


# The persona prompt has no rules for spoken replies; Gemini was terse anyway, Qwen is not.
# Without these, Qwen writes paragraphs, markdown and bracketed stage directions that the
# voice reads aloud.
SPOKEN_REPLY_RULES = """

# Spoken reply rules (this is a live voice call)
- Everything you write is read aloud by a text-to-speech voice.
- Reply with one to three short sentences, then hand the turn back to the learner, usually with a simple question.
- Plain spoken words only: no markdown, no emoji, no lists, no stage directions or actions in brackets or asterisks.
- Stay in character, but keep it kind enough that a learner wants to keep talking.
"""


def qwen_voice(gemini_voice: str) -> str:
    return _VOICES.get(gemini_voice, _DEFAULT_VOICE)


def tts_language(language: str) -> str:
    return _LANGUAGES.get(language, ("Auto", None))[0]


def asr_language(language: str) -> str | None:
    return _LANGUAGES.get(language, ("Auto", None))[1]


def _status_error(response: httpx.Response, body: object) -> APIStatusError:
    status = response.status_code
    return APIStatusError(
        f"Alibaba returned HTTP {status}",
        status_code=status,
        request_id=response.headers.get("x-request-id"),
        body=body,
        retryable=status == 429 or status >= 500,
    )


class AlibabaSTT(stt.STT):
    """One request per learner turn to Qwen ASR (qwen3-asr-flash: text only, no timings)."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str = "qwen3-asr-flash",
        language: str = "zh-CN",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(capabilities=stt.STTCapabilities(streaming=False, interim_results=False))
        self._api_key = api_key
        self._url = f"{base_url.rstrip('/')}{_GENERATION_PATH}"
        self._model = model
        self._language = language
        self._client = client or httpx.AsyncClient()

    @property
    def model(self) -> str:
        return self._model

    @property
    def provider(self) -> str:
        return "Alibaba"

    async def _recognize_impl(
        self,
        buffer: AudioBuffer,
        *,
        language: NotGivenOr[str] = NOT_GIVEN,
        conn_options: APIConnectOptions,
    ) -> stt.SpeechEvent:
        lang = language if is_given(language) else self._language
        wav = rtc.combine_audio_frames(buffer).to_wav_bytes()
        asr_options: dict[str, object] = {"enable_itn": False}
        hint = asr_language(lang)
        if hint:
            asr_options["language"] = hint
        payload = {
            "model": self._model,
            "input": {"messages": [{"role": "user", "content": [
                {"audio": f"data:audio/wav;base64,{base64.b64encode(wav).decode()}"},
            ]}]},
            "parameters": {"asr_options": asr_options},
        }
        try:
            response = await self._client.post(
                self._url,
                headers={"Authorization": f"Bearer {self._api_key}"},
                json=payload,
                timeout=httpx.Timeout(conn_options.timeout + 10, connect=conn_options.timeout),
            )
        except httpx.TimeoutException:
            raise APITimeoutError() from None
        except httpx.HTTPError as exc:
            raise APIConnectionError() from exc
        body = response.json() if response.content else None
        if response.status_code != 200:
            raise _status_error(response, body)
        text = transcript_text(body)
        return stt.SpeechEvent(
            type=stt.SpeechEventType.FINAL_TRANSCRIPT,
            request_id=(body or {}).get("request_id", ""),
            alternatives=[stt.SpeechData(text=text, language=LanguageCode(lang))],
        )


def transcript_text(body: object) -> str:
    """The text of a qwen3-asr-flash response: output.choices[0].message.content[*].text."""
    if not isinstance(body, dict):
        return ""
    choices = (body.get("output") or {}).get("choices") or []
    if not choices:
        return ""
    content = (choices[0].get("message") or {}).get("content") or []
    if isinstance(content, str):
        return content.strip()
    return "".join(part.get("text", "") for part in content if isinstance(part, dict)).strip()


class WavHeaderStripper:
    """Pass PCM through, dropping a RIFF/WAVE header when the stream starts with one."""

    def __init__(self) -> None:
        self._pending = b""
        self._done = False

    def feed(self, data: bytes) -> bytes:
        if self._done:
            return data
        self._pending += data
        buf = self._pending
        if len(buf) < 12:
            return b""
        if buf[:4] != b"RIFF" or buf[8:12] != b"WAVE":
            self._done = True
            self._pending = b""
            return buf
        offset = 12
        while len(buf) >= offset + 8:
            chunk_id = buf[offset:offset + 4]
            (size,) = struct.unpack("<I", buf[offset + 4:offset + 8])
            if chunk_id == b"data":
                self._done = True
                self._pending = b""
                return buf[offset + 8:]
            if len(buf) < offset + 8 + size:
                return b""
            offset += 8 + size + (size & 1)
        return b""


class AlibabaTTS(tts.TTS):
    """Qwen TTS (qwen3-tts-flash), streamed over SSE as PCM chunks."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        voice: str,
        language: str = "zh-CN",
        model: str = "qwen3-tts-flash",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=False),
            sample_rate=TTS_SAMPLE_RATE,
            num_channels=1,
        )
        self._api_key = api_key
        self._url = f"{base_url.rstrip('/')}{_GENERATION_PATH}"
        self._model = model
        self._voice = voice
        self._language_type = tts_language(language)
        self._client = client or httpx.AsyncClient()

    @property
    def model(self) -> str:
        return self._model

    @property
    def provider(self) -> str:
        return "Alibaba"

    def synthesize(
        self, text: str, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> tts.ChunkedStream:
        return _AlibabaChunkedStream(tts=self, input_text=text, conn_options=conn_options)


class _AlibabaChunkedStream(tts.ChunkedStream):
    def __init__(self, *, tts: AlibabaTTS, input_text: str, conn_options: APIConnectOptions) -> None:
        super().__init__(tts=tts, input_text=input_text, conn_options=conn_options)
        self._tts: AlibabaTTS = tts

    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        payload = {
            "model": self._tts._model,
            "input": {"text": self.input_text, "voice": self._tts._voice, "language_type": self._tts._language_type},
        }
        output_emitter.initialize(
            request_id=uuid.uuid4().hex,
            sample_rate=TTS_SAMPLE_RATE,
            num_channels=1,
            mime_type="audio/pcm",
        )
        stripper = WavHeaderStripper()
        try:
            async with self._tts._client.stream(
                "POST",
                self._tts._url,
                headers={"Authorization": f"Bearer {self._tts._api_key}", "X-DashScope-SSE": "enable"},
                json=payload,
                timeout=httpx.Timeout(30, connect=self._conn_options.timeout),
            ) as response:
                if response.status_code != 200:
                    raw = await response.aread()
                    try:
                        body: object = json.loads(raw)
                    except ValueError:
                        body = raw[:500].decode(errors="replace")
                    raise _status_error(response, body)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    event = json.loads(line[5:])
                    if event.get("code"):
                        raise APIStatusError(
                            f"Alibaba TTS error: {event.get('message')}",
                            status_code=200,
                            body=event,
                            retryable=False,
                        )
                    audio = ((event.get("output") or {}).get("audio") or {}).get("data")
                    if audio:
                        pcm = stripper.feed(base64.b64decode(audio))
                        if pcm:
                            output_emitter.push(pcm)
            output_emitter.flush()
        except APIStatusError:
            raise
        except httpx.TimeoutException:
            raise APITimeoutError() from None
        except Exception as exc:
            raise APIConnectionError() from exc
