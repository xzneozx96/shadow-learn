from pathlib import Path
from unittest.mock import patch

import pytest

from app.settings import Settings
from app.transcription.services import transcription_alibaba as alibaba
from app.transcription.services.transcription_factory import get_stt_provider


def test_factory_returns_alibaba_provider():
    assert isinstance(get_stt_provider(Settings(stt_provider="alibaba")), alibaba.AlibabaSTTProvider)


def test_short_audio_is_one_chunk():
    assert alibaba.plan_chunks(200.0, []) == [(0.0, 200.0)]


def test_long_audio_is_cut_at_the_last_pause_inside_each_chunk():
    chunks = alibaba.plan_chunks(700.0, [50.0, 150.0, 260.0, 290.0, 400.0, 530.0])
    assert chunks == [(0.0, 260.0), (260.0, 530.0), (530.0, 700.0)]
    assert all(end - start <= alibaba.MAX_CHUNK_SECONDS for start, end in chunks)


def test_long_audio_without_pauses_is_cut_at_the_limit():
    assert alibaba.plan_chunks(600.0, [10.0]) == [(0.0, 280.0), (280.0, 560.0), (560.0, 600.0)]


def test_parse_pauses_returns_silence_midpoints():
    stderr = (
        "[silencedetect @ 0x1] silence_start: -0.01\n"
        "[silencedetect @ 0x1] silence_end: 0.5 | silence_duration: 0.51\n"
        "[silencedetect @ 0x1] silence_start: 10.2\n"
        "[silencedetect @ 0x1] silence_end: 11 | silence_duration: 0.8\n"
    )
    assert alibaba.parse_pauses(stderr) == pytest.approx([0.25, 10.6])


def test_language_hint():
    assert alibaba.language_hint("zh-CN") == "zh"
    assert alibaba.language_hint("ja") == "ja"
    assert alibaba.language_hint("xx-YY") is None


# The shape qwen-audio-3.1-asr-flash returns: one sentence object for the whole chunk,
# times in ms from the chunk start, punctuation in its own field.
_RESPONSE = {
    "output": {
        "sentence": {
            "begin_time": 160,
            "end_time": 2680,
            "text": "大家好，欢迎来到中文课。",
            "words": [
                {"begin_time": 160, "end_time": 880, "text": "大家好", "punctuation": "，"},
                {"begin_time": 880, "end_time": 1400, "text": "欢迎来到", "punctuation": ""},
                {"begin_time": 1400, "end_time": 2080, "text": "中文", "punctuation": ""},
                {"begin_time": 2080, "end_time": 2680, "text": "课", "punctuation": "。"},
            ],
        },
        "text": "大家好，欢迎来到中文课。",
    },
}


def test_words_carry_punctuation_and_the_chunk_offset():
    words = alibaba.words_from_response(_RESPONSE, offset=260.0)
    assert words[0] == {"text": "大家好，", "start": 260.16, "end": 260.88}
    assert words[-1] == {"text": "课。", "start": 262.08, "end": 262.68}


def test_empty_response_has_no_words():
    assert alibaba.words_from_response({"output": {"text": ""}}, 0.0) == []


def test_segments_split_on_sentence_end():
    words = alibaba.words_from_response(_RESPONSE, 0.0) + alibaba.words_from_response(_RESPONSE, 10.0)
    segments = alibaba.segments_from_words(words, "zh-CN")
    assert [s["text"] for s in segments] == ["大家好，欢迎来到中文课。", "大家好，欢迎来到中文课。"]
    assert segments[1]["start"] == 10.16
    assert [s["id"] for s in segments] == [0, 1]


@pytest.mark.asyncio(loop_scope="session")
async def test_provider_shifts_each_chunk_by_its_start(tmp_path, monkeypatch):
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")
    monkeypatch.setattr(alibaba.settings, "temp_dir", str(tmp_path))
    monkeypatch.setattr(alibaba.settings, "dashscope_api_key", "k")
    sent = []

    async def fake_chunk(chunk_path: Path, api_key: str, language: str):
        sent.append((chunk_path.name, api_key, language))
        return _RESPONSE

    with (
        patch.object(alibaba, "_probe_duration", return_value=400.0),
        patch.object(alibaba, "_detect_pauses", return_value=[250.0]),
        patch.object(alibaba, "_cut_chunk"),
        patch.object(alibaba, "_transcribe_chunk", side_effect=fake_chunk),
    ):
        segments = await alibaba.AlibabaSTTProvider().transcribe(audio, {}, "zh-CN")

    assert sorted(sent) == [("chunk-000.mp3", "k", "zh-CN"), ("chunk-001.mp3", "k", "zh-CN")]
    assert [s["start"] for s in segments] == [0.16, 250.16]


@pytest.mark.asyncio(loop_scope="session")
async def test_provider_needs_the_dashscope_key(tmp_path, monkeypatch):
    monkeypatch.setattr(alibaba.settings, "dashscope_api_key", None)
    with pytest.raises(ValueError, match="DASHSCOPE"):
        await alibaba.AlibabaSTTProvider().transcribe(tmp_path / "a.mp3", {}, "zh-CN")
