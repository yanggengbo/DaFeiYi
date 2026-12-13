"""在线语音 / GPT-SoVITS / HTTP 合成模块测试（不联网、不发声）。"""
from __future__ import annotations

import array
import io
import threading
import types
import wave
from pathlib import Path

import pytest
import requests

from app.core import voice_synth


class _Response:
    def __init__(self, content: bytes = b"", status: int = 200, text: str = ""):
        self.content = content
        self.status_code = status
        self.text = text


def _ref_audio(tmp_path: Path) -> Path:
    path = tmp_path / "ref.wav"
    path.write_bytes(b"RIFF0000WAVE")
    return path


def test_audio_suffix():
    assert voice_synth.audio_suffix({"type": "edge"}) == ".mp3"
    assert voice_synth.audio_suffix({"type": "gptsovits"}) == ".wav"
    assert voice_synth.audio_suffix({"type": "openai", "format": "wav"}) == ".wav"
    assert voice_synth.audio_suffix({"type": "http"}) == ".mp3"


def test_auto_edge_voice_by_language():
    assert voice_synth.auto_edge_voice("zh-CN").name == "zh-CN-YunyangNeural"
    assert voice_synth.auto_edge_voice("zh-TW").name == "zh-TW-HsiaoChenNeural"
    assert voice_synth.auto_edge_voice("en").name == "en-US-AriaNeural"
    assert voice_synth.auto_edge_voice("ja-JP").name == "ja-JP-NanamiNeural"
    assert voice_synth.auto_edge_voice("fr-FR") is None


def test_edge_voice_locale_and_language_support():
    assert voice_synth.edge_voice_locale("zh-CN-YunyangNeural") == "zh-CN"
    assert voice_synth.edge_voice_locale("zh-CN-liaoning-XiaobeiNeural") == "zh-CN"
    assert voice_synth.edge_voice_locale("custom") == ""
    assert voice_synth.edge_voice_supports("zh-CN-YunyangNeural", "zh-CN")
    assert not voice_synth.edge_voice_supports("zh-CN-YunyangNeural", "en-US")
    # 未知/自定义音色交给服务端判断
    assert voice_synth.edge_voice_supports("my-custom-voice", "en-US")


def test_gptsovits_text_lang():
    assert voice_synth.gptsovits_text_lang("auto", "zh-CN") == "zh"
    assert voice_synth.gptsovits_text_lang("auto", "en-US") == "en"
    assert voice_synth.gptsovits_text_lang("auto", "ja-JP") == "ja"
    assert voice_synth.gptsovits_text_lang("auto", "fr-FR") == "auto"
    assert voice_synth.gptsovits_text_lang("ja", "zh-CN") == "ja"


def test_edge_synthesize_uses_voice_and_prosody(tmp_path, monkeypatch):
    captured: dict = {}
    audio_chunks = [{"type": "audio", "data": b"ID3part1"}, {"type": "audio", "data": b"ID3part2"}]

    class FakeCommunicate:
        def __init__(self, text, voice, **kwargs):
            captured.update({"text": text, "voice": voice, **kwargs})

        async def stream(self):
            for chunk in audio_chunks:
                yield chunk

    fake_module = types.SimpleNamespace(Communicate=FakeCommunicate)
    monkeypatch.setattr(voice_synth, "_EDGE_MODULE", fake_module)
    monkeypatch.setattr(voice_synth, "_EDGE_IMPORT_TRIED", True)
    dest = tmp_path / "edge.mp3"
    voice_synth.synthesize(
        {"type": "edge", "voice": "zh-CN-YunyangNeural", "rate": 2, "volume": 80},
        "你好",
        "zh-CN",
        dest,
    )
    assert dest.read_bytes() == b"ID3part1ID3part2"
    assert captured["voice"] == "zh-CN-YunyangNeural"
    assert captured["rate"] == "+10%"
    assert captured["volume"] == "-20%"
    assert captured["text"] == "你好"


def test_edge_synthesize_auto_picks_voice(tmp_path, monkeypatch):
    captured: dict = {}

    class FakeCommunicate:
        def __init__(self, text, voice, **kwargs):
            captured["voice"] = voice

        async def stream(self):
            yield {"type": "audio", "data": b"ID3"}

    monkeypatch.setattr(voice_synth, "_EDGE_MODULE", types.SimpleNamespace(Communicate=FakeCommunicate))
    monkeypatch.setattr(voice_synth, "_EDGE_IMPORT_TRIED", True)
    dest = tmp_path / "edge.mp3"
    voice_synth.synthesize({"type": "edge", "voice": ""}, "你好", "zh-CN", dest)
    assert captured["voice"] == "zh-CN-YunyangNeural"


def test_edge_synthesize_cancel(tmp_path, monkeypatch):
    class FakeCommunicate:
        def __init__(self, text, voice, **kwargs):
            pass

        async def stream(self):
            yield {"type": "audio", "data": b"ID3"}

    monkeypatch.setattr(voice_synth, "_EDGE_MODULE", types.SimpleNamespace(Communicate=FakeCommunicate))
    monkeypatch.setattr(voice_synth, "_EDGE_IMPORT_TRIED", True)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(voice_synth.SynthCancelled):
        voice_synth.synthesize(
            {"type": "edge", "voice": "zh-CN-YunyangNeural"},
            "你好",
            "zh-CN",
            tmp_path / "edge.mp3",
            cancel,
        )


def test_gptsovits_synthesize_sends_params(tmp_path, monkeypatch):
    ref = _ref_audio(tmp_path)
    dest = tmp_path / "out.wav"
    calls: list[tuple[str, dict]] = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return _Response(b"RIFFWAVEDATA")

    monkeypatch.setattr(voice_synth.requests, "get", fake_get)
    voice_synth._WEIGHTS_CACHE.clear()
    voice_synth.synthesize(
        {
            "type": "gptsovits",
            "endpoint": "http://127.0.0.1:9880",
            "ref_audio": str(ref),
            "ref_text": "参考台词",
            "ref_lang": "zh",
            "text_lang": "auto",
        },
        "早上好",
        "zh-CN",
        dest,
    )
    assert dest.read_bytes() == b"RIFFWAVEDATA"
    url, kwargs = calls[-1]
    assert url == "http://127.0.0.1:9880/tts"
    params = kwargs["params"]
    assert params["text"] == "早上好"
    assert params["text_lang"] == "zh"
    assert params["ref_audio_path"] == str(ref)
    assert params["prompt_text"] == "参考台词"
    assert params["media_type"] == "wav"
    assert params["streaming_mode"] is False


def test_gptsovits_switches_weights_only_once(tmp_path, monkeypatch):
    ref = _ref_audio(tmp_path)
    gpt = tmp_path / "model.ckpt"
    sovits = tmp_path / "model.pth"
    endpoints: list[str] = []

    def fake_get(url, **kwargs):
        endpoints.append(url)
        return _Response(b"RIFF")

    monkeypatch.setattr(voice_synth.requests, "get", fake_get)
    voice_synth._WEIGHTS_CACHE.clear()
    spec = {
        "type": "gptsovits",
        "endpoint": "http://127.0.0.1:19999",
        "ref_audio": str(ref),
        "ref_text": "",
        "ref_lang": "zh",
        "text_lang": "auto",
        "gpt_weights": str(gpt),
        "sovits_weights": str(sovits),
    }
    voice_synth.synthesize(spec, "一", "zh-CN", tmp_path / "a.wav")
    voice_synth.synthesize(spec, "二", "zh-CN", tmp_path / "b.wav")
    assert endpoints.count("http://127.0.0.1:19999/set_gpt_weights") == 1
    assert endpoints.count("http://127.0.0.1:19999/set_sovits_weights") == 1
    assert endpoints.count("http://127.0.0.1:19999/tts") == 2


def test_gptsovits_connection_error_is_friendly(tmp_path, monkeypatch):
    ref = _ref_audio(tmp_path)

    def fake_get(url, **kwargs):
        raise requests.exceptions.ConnectionError("refused")

    monkeypatch.setattr(voice_synth.requests, "get", fake_get)
    voice_synth._WEIGHTS_CACHE.clear()
    with pytest.raises(voice_synth.SynthError) as info:
        voice_synth.synthesize(
            {
                "type": "gptsovits",
                "endpoint": "http://127.0.0.1:9880",
                "ref_audio": str(ref),
                "ref_lang": "zh",
                "text_lang": "auto",
            },
            "你好",
            "zh-CN",
            tmp_path / "out.wav",
        )
    assert "连不上 GPT-SoVITS 引擎" in str(info.value)


def test_openai_synthesize_builds_request(tmp_path, monkeypatch):
    captured: dict = {}

    def fake_post(url, **kwargs):
        captured.update({"url": url, **kwargs})
        return _Response(b"ID3DATA")

    monkeypatch.setattr(voice_synth.requests, "post", fake_post)
    dest = tmp_path / "openai.mp3"
    voice_synth.synthesize(
        {
            "type": "openai",
            "base_url": "https://api.example.com/v1",
            "api_key": "sk-test",
            "model": "tts-1",
            "voice": "nova",
            "format": "mp3",
        },
        "Hello",
        "en",
        dest,
    )
    assert dest.read_bytes() == b"ID3DATA"
    assert captured["url"] == "https://api.example.com/v1/audio/speech"
    assert captured["json"]["input"] == "Hello"
    assert captured["json"]["voice"] == "nova"
    assert captured["headers"]["Authorization"] == "Bearer sk-test"


def test_openai_error_message(tmp_path, monkeypatch):
    monkeypatch.setattr(
        voice_synth.requests,
        "post",
        lambda url, **kwargs: _Response(b"", 401, "invalid api key"),
    )
    with pytest.raises(voice_synth.SynthError, match="鉴权失败"):
        voice_synth.synthesize(
            {"type": "openai", "base_url": "https://api.example.com/v1"},
            "Hello",
            "en",
            tmp_path / "out.mp3",
        )


def test_http_synthesize_substitutes_json_body(tmp_path, monkeypatch):
    captured: dict = {}

    def fake_request(method, url, **kwargs):
        captured.update({"method": method, "url": url, **kwargs})
        return _Response(b"ID3")

    monkeypatch.setattr(voice_synth.requests, "request", fake_request)
    dest = tmp_path / "http.mp3"
    voice_synth.synthesize(
        {
            "type": "http",
            "url": "https://example.com/tts",
            "method": "POST",
            "body": {"text": "{text}", "lang": "{lang}", "fixed": 1},
            "format": "mp3",
        },
        "你好",
        "zh-CN",
        dest,
    )
    assert dest.read_bytes() == b"ID3"
    assert captured["json"] == {"text": "你好", "lang": "zh-CN", "fixed": 1}
    assert captured["headers"]["Content-Type"] == "application/json"


def test_http_synthesize_get_uses_query(tmp_path, monkeypatch):
    captured: dict = {}

    def fake_request(method, url, **kwargs):
        captured.update({"method": method, **kwargs})
        return _Response(b"ID3")

    monkeypatch.setattr(voice_synth.requests, "request", fake_request)
    voice_synth.synthesize(
        {
            "type": "http",
            "url": "https://example.com/tts",
            "method": "GET",
            "query": {"q": "{text}"},
        },
        "嗨",
        "zh-CN",
        tmp_path / "http.mp3",
    )
    assert captured["method"] == "GET"
    assert captured["params"] == {"q": "嗨"}


def test_http_synthesize_reports_status(tmp_path, monkeypatch):
    monkeypatch.setattr(
        voice_synth.requests,
        "request",
        lambda method, url, **kwargs: _Response(b"", 500, "server error"),
    )
    with pytest.raises(voice_synth.SynthError, match="500"):
        voice_synth.synthesize(
            {"type": "http", "url": "https://example.com/tts"},
            "嗨",
            "zh-CN",
            tmp_path / "http.mp3",
        )


def _wav_with_samples(value: int = 10000, frames: int = 100) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(int(value).to_bytes(2, "little", signed=True) * frames)
    return buffer.getvalue()


def test_wav_volume_is_scaled(tmp_path, monkeypatch):
    monkeypatch.setattr(
        voice_synth.requests,
        "request",
        lambda method, url, **kwargs: _Response(_wav_with_samples()),
    )
    dest = tmp_path / "loud.wav"
    voice_synth.synthesize(
        {
            "type": "http",
            "url": "https://example.com/tts",
            "format": "wav",
            "volume": 50,
        },
        "嗨",
        "zh-CN",
        dest,
    )
    with wave.open(str(dest), "rb") as reader:
        samples = array.array("h")
        samples.frombytes(reader.readframes(reader.getnframes()))
    assert samples
    assert max(abs(value) for value in samples) <= 5001
    assert any(value != 0 for value in samples)


def test_wav_volume_zero_is_silent(tmp_path, monkeypatch):
    monkeypatch.setattr(
        voice_synth.requests,
        "request",
        lambda method, url, **kwargs: _Response(_wav_with_samples()),
    )
    dest = tmp_path / "silent.wav"
    voice_synth.synthesize(
        {
            "type": "http",
            "url": "https://example.com/tts",
            "format": "wav",
            "volume": 0,
        },
        "嗨",
        "zh-CN",
        dest,
    )
    with wave.open(str(dest), "rb") as reader:
        samples = array.array("h")
        samples.frombytes(reader.readframes(reader.getnframes()))
    assert samples and all(value == 0 for value in samples)
