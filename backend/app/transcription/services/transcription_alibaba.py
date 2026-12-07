"""Alibaba Model Studio STT provider (qwen-audio-3.1-asr-flash by default).

The synchronous ASR API takes at most 300 seconds of audio per request, so the audio
is cut into chunks of up to 280 seconds, at a pause where one falls in the last part of
a chunk. Chunks are transcribed concurrently and their word timestamps shifted back to
the position of the chunk in the whole recording.
"""

import asyncio
import base64
import logging
import re
import tempfile
from pathlib import Path
from typing import Any

import ffmpeg
import httpx

from app.lessons.services.subtitle_segmenter import SubtitleSegmenter
from app.settings import settings
from app.shared._retry import http_retry
from app.transcription.services.transcription_provider import (
    TranscriptionKeys,
    _Segment,
    _Word,
)

logger = logging.getLogger(__name__)

MAX_CHUNK_SECONDS = 280.0
# A chunk is cut at the last pause after this point; with no pause there, at MAX_CHUNK_SECONDS.
MIN_CHUNK_SECONDS = 120.0
_CONCURRENCY = 4
_SILENCE_FILTER = {"noise": "-35dB", "d": 0.3}
_CHUNK_SAMPLE_RATE = 16000

# Language hints the Qwen ASR models accept. Anything else is sent without a hint.
_LANGUAGE_HINTS = {
    "zh", "yue", "en", "ja", "ko", "de", "fr", "ru", "it", "es", "pt", "ar", "id", "th", "vi", "tr",
    "hi", "ms", "nl", "sv", "da", "fi", "pl", "cs", "fil", "fa", "el", "hu", "mk", "ro",
}

_SILENCE_START = re.compile(r"silence_start: (-?[\d.]+)")
_SILENCE_END = re.compile(r"silence_end: (-?[\d.]+)")


def language_hint(language: str) -> str | None:
    base = language.split("-")[0].lower()
    return base if base in _LANGUAGE_HINTS else None


def parse_pauses(ffmpeg_stderr: str) -> list[float]:
    """The midpoint of every silence that ffmpeg's silencedetect filter reported."""
    starts = [float(m) for m in _SILENCE_START.findall(ffmpeg_stderr)]
    ends = [float(m) for m in _SILENCE_END.findall(ffmpeg_stderr)]
    return [(max(start, 0.0) + end) / 2 for start, end in zip(starts, ends)]


def plan_chunks(
    duration: float,
    pauses: list[float],
    max_seconds: float = MAX_CHUNK_SECONDS,
    min_seconds: float = MIN_CHUNK_SECONDS,
) -> list[tuple[float, float]]:
    """Split ``[0, duration]`` into ``(start, end)`` chunks no longer than ``max_seconds``."""
    chunks: list[tuple[float, float]] = []
    start = 0.0
    while duration - start > max_seconds:
        limit = start + max_seconds
        candidates = [p for p in pauses if start + min_seconds <= p <= limit]
        cut = candidates[-1] if candidates else limit
        chunks.append((start, cut))
        start = cut
    chunks.append((start, duration))
    return chunks


def words_from_response(body: dict[str, Any], offset: float) -> list[_Word]:
    """Flatten the response's words, with punctuation attached and times in seconds from ``offset``."""
    sentences = (body.get("output") or {}).get("sentence") or []
    if isinstance(sentences, dict):
        sentences = [sentences]
    words: list[_Word] = []
    for sentence in sentences:
        raw_words = sentence.get("words") or []
        if not raw_words and (sentence.get("text") or "").strip():
            raw_words = [{"text": sentence["text"], "begin_time": sentence["begin_time"], "end_time": sentence["end_time"]}]
        for raw in raw_words:
            text = f"{raw.get('text') or ''}{raw.get('punctuation') or ''}"
            if not text.strip():
                continue
            words.append({
                "text": text,
                "start": round(offset + raw["begin_time"] / 1000, 3),
                "end": round(offset + raw["end_time"] / 1000, 3),
            })
    return words


def segments_from_words(words: list[_Word], language: str) -> list[_Segment]:
    is_cjk = language.startswith("zh") or language.startswith("ja")
    segments: list[_Segment] = []
    for chunk in SubtitleSegmenter().segment_words(words, language):
        text = " ".join(w["text"] for w in chunk)
        if is_cjk:
            text = text.replace(" ", "")
        if not text.strip():
            continue
        segments.append({
            "id": len(segments),
            "start": chunk[0]["start"],
            "end": chunk[-1]["end"],
            "text": text,
            "word_timings": list(chunk),
        })
    return segments


def _probe_duration(audio_path: Path) -> float:
    return float(ffmpeg.probe(str(audio_path))["format"]["duration"])


def _detect_pauses(audio_path: Path) -> list[float]:
    _stdout, stderr = (
        ffmpeg
        .input(str(audio_path))
        .filter("silencedetect", **_SILENCE_FILTER)
        .output("-", format="null")
        .run(capture_stdout=True, capture_stderr=True)
    )
    return parse_pauses(stderr.decode(errors="replace"))


def _cut_chunk(audio_path: Path, start: float, end: float, dest: Path) -> None:
    (
        ffmpeg
        .input(str(audio_path), ss=start, t=end - start)
        .output(str(dest), ac=1, ar=_CHUNK_SAMPLE_RATE, acodec="libmp3lame", audio_bitrate="48k")
        .overwrite_output()
        .run(capture_stdout=True, capture_stderr=True)
    )


async def _transcribe_chunk(chunk_path: Path, api_key: str, language: str) -> dict[str, Any]:
    audio = base64.b64encode(await asyncio.to_thread(chunk_path.read_bytes)).decode()
    parameters: dict[str, Any] = {"format": "mp3", "sample_rate": str(_CHUNK_SAMPLE_RATE)}
    hint = language_hint(language)
    if hint:
        parameters["language"] = hint
    payload = {
        "model": settings.alibaba_asr_model,
        "input": {"messages": [{"role": "user", "content": [
            {"type": "input_audio", "input_audio": {"data": f"data:audio/mpeg;base64,{audio}"}},
        ]}]},
        "parameters": parameters,
    }
    url = f"{settings.dashscope_base_url.rstrip('/')}/api/v1/services/aigc/multimodal-generation/generation"

    @http_retry(logger)
    async def _call() -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=300.0) as client:
            response = await client.post(
                url,
                headers={"Authorization": f"Bearer {api_key}", "X-DashScope-SSE": "disable"},
                json=payload,
            )
        if response.status_code != 200:
            logger.error("Alibaba ASR error %d: %s", response.status_code, response.text[:500])
        response.raise_for_status()
        return response.json()

    return await _call()


async def transcribe_audio_alibaba(audio_path: Path, api_key: str, language: str) -> list[_Segment]:
    if audio_path.stat().st_size == 0:
        raise ValueError(f"Audio file is empty (0 bytes): {audio_path.name}")

    duration = await asyncio.to_thread(_probe_duration, audio_path)
    pauses = await asyncio.to_thread(_detect_pauses, audio_path) if duration > MAX_CHUNK_SECONDS else []
    chunks = plan_chunks(duration, pauses)
    logger.info(
        "Transcribing %s (%.0f s) with Alibaba %s in %d chunk(s)",
        audio_path.name, duration, settings.alibaba_asr_model, len(chunks),
    )

    temp_root = Path(settings.temp_dir)
    temp_root.mkdir(parents=True, exist_ok=True)
    semaphore = asyncio.Semaphore(_CONCURRENCY)
    with tempfile.TemporaryDirectory(dir=temp_root, prefix="alibaba-asr-") as work_dir:

        async def _run(index: int, start: float, end: float) -> list[_Word]:
            async with semaphore:
                chunk_path = Path(work_dir) / f"chunk-{index:03d}.mp3"
                await asyncio.to_thread(_cut_chunk, audio_path, start, end, chunk_path)
                body = await _transcribe_chunk(chunk_path, api_key, language)
                return words_from_response(body, start)

        per_chunk = await asyncio.gather(*(_run(i, start, end) for i, (start, end) in enumerate(chunks)))

    words = [word for chunk_words in per_chunk for word in chunk_words]
    if not words:
        logger.warning("Alibaba ASR returned no speech")
        return []
    segments = segments_from_words(words, language)
    logger.info("Alibaba transcription complete: %d words, %d segments", len(words), len(segments))
    return segments


class AlibabaSTTProvider:
    """STTProvider implementation backed by Alibaba Model Studio ASR."""

    async def transcribe(self, audio_path: Path, keys: TranscriptionKeys, language: str) -> list[_Segment]:
        api_key = settings.dashscope_api_key
        if not api_key:
            raise ValueError("SHADOWLEARN_DASHSCOPE_API_KEY not configured")
        return await transcribe_audio_alibaba(audio_path, api_key, language)
