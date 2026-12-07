import base64
import json
import os
import struct
import sys

import httpx
import pytest
import respx
from livekit import rtc
from livekit.agents import APIStatusError

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import alibaba

BASE = "https://dashscope.test"
URL = f"{BASE}/api/v1/services/aigc/multimodal-generation/generation"


def _wav_header(extra_chunk: bytes = b"") -> bytes:
    fmt = struct.pack("<HHIIHH", 1, 1, 24000, 48000, 2, 16)
    return b"RIFF" + struct.pack("<I", 0xFFFFFFFF) + b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + extra_chunk + b"data" + struct.pack("<I", 0xFFFFFFFF)


def test_voices_and_languages_map_to_qwen():
    assert alibaba.qwen_voice("Puck") == "Ethan"
    assert alibaba.qwen_voice("Unknown") == "Cherry"
    assert alibaba.tts_language("zh-CN") == "Chinese"
    assert alibaba.asr_language("zh-CN") == "zh"
    assert alibaba.asr_language("vi") is None


def test_wav_header_is_dropped_even_when_split_across_chunks():
    header = _wav_header(extra_chunk=b"LIST" + struct.pack("<I", 4) + b"abcd")
    pcm = b"\x01\x02" * 50
    stripper = alibaba.WavHeaderStripper()
    data = header + pcm
    out = b"".join(stripper.feed(data[i:i + 7]) for i in range(0, len(data), 7))
    assert out == pcm


def test_raw_pcm_passes_through():
    stripper = alibaba.WavHeaderStripper()
    assert stripper.feed(b"\x00" * 20) + stripper.feed(b"\x01\x01") == b"\x00" * 20 + b"\x01\x01"


def test_transcript_text_reads_the_asr_reply():
    body = {"output": {"choices": [{"message": {"content": [{"text": "你好。"}]}}]}}
    assert alibaba.transcript_text(body) == "你好。"
    assert alibaba.transcript_text({"output": {}}) == ""


def _frames():
    data = b"\x00\x00" * 4800
    return [rtc.AudioFrame(data=data, sample_rate=48000, num_channels=1, samples_per_channel=4800)]


@respx.mock
async def test_stt_sends_wav_with_the_language_hint():
    route = respx.post(URL).respond(200, json={"request_id": "r1", "output": {"choices": [{"message": {"content": [{"text": "你好"}]}}]}})
    event = await alibaba.AlibabaSTT(api_key="k", base_url=BASE, language="zh-CN").recognize(_frames())
    assert event.alternatives[0].text == "你好"
    sent = json.loads(route.calls.last.request.content)
    assert sent["parameters"]["asr_options"]["language"] == "zh"
    assert sent["input"]["messages"][0]["content"][0]["audio"].startswith("data:audio/wav;base64,UklGR")
    assert route.calls.last.request.headers["authorization"] == "Bearer k"


@respx.mock
async def test_stt_throttling_is_a_retryable_status_error():
    respx.post(URL).respond(429, json={"code": "Throttling.RateQuota"})
    stt = alibaba.AlibabaSTT(api_key="k", base_url=BASE)
    with pytest.raises(APIStatusError) as exc:
        await stt._recognize_impl(_frames(), conn_options=alibaba.DEFAULT_API_CONNECT_OPTIONS)
    assert exc.value.status_code == 429
    assert exc.value.retryable


@respx.mock
async def test_tts_streams_pcm_without_the_wav_header():
    pcm = b"\x10\x00" * 2400  # 0.1 s at 24 kHz
    first = _wav_header() + pcm[:1000]
    events = [
        {"output": {"audio": {"data": base64.b64encode(first).decode()}}},
        {"output": {"audio": {"data": base64.b64encode(pcm[1000:]).decode()}}},
        {"output": {"audio": {"data": ""}, "finish_reason": "stop"}},
    ]
    body = "".join(f"id:{i}\nevent:result\ndata:{json.dumps(e)}\n\n" for i, e in enumerate(events))
    route = respx.post(URL).respond(200, content=body.encode(), headers={"content-type": "text/event-stream"})
    tts = alibaba.AlibabaTTS(api_key="k", base_url=BASE, voice="Cherry", language="en")
    frames = []
    async with tts.synthesize("Hello") as stream:
        async for audio in stream:
            frames.append(audio.frame)
    audio = rtc.combine_audio_frames(frames)
    assert audio.sample_rate == 24000
    assert bytes(audio.data)[: len(pcm)] == pcm
    sent = json.loads(route.calls.last.request.content)
    assert sent["input"] == {"text": "Hello", "voice": "Cherry", "language_type": "English"}
    assert route.calls.last.request.headers["x-dashscope-sse"] == "enable"
