from __future__ import annotations

import pytest

from app.core import translate as tr


class FakeResponse:
    def __init__(self, payload, status_code: int = 200, text: str = ""):
        self._payload = payload
        self.status_code = status_code
        self.text = text

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def test_mymemory_success(monkeypatch) -> None:
    captured: dict = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        captured["url"] = url
        captured.update(params or {})
        return FakeResponse(
            {"responseData": {"translatedText": "你好世界"}, "responseStatus": 200}
        )

    monkeypatch.setattr(tr.requests, "get", fake_get)
    engine = tr.MyMemoryEngine({"email": "me@example.com"})
    assert engine.translate("Hello world", "en", "zh-CN") == "你好世界"
    assert captured["langpair"] == "en|zh-CN"
    assert captured["de"] == "me@example.com"
    assert "mymemory" in captured["url"]


def test_mymemory_auto_source_rejected() -> None:
    with pytest.raises(tr.EngineError):
        tr.MyMemoryEngine().translate("Hello", "auto", "zh-CN")


def test_mymemory_quota_warning(monkeypatch) -> None:
    def fake_get(*args, **kwargs):
        return FakeResponse(
            {
                "responseData": {
                    "translatedText": "MY MEMORY WARNING: YOU USED ALL AVAILABLE FREE TRANSLATIONS"
                },
                "responseStatus": 200,
            }
        )

    monkeypatch.setattr(tr.requests, "get", fake_get)
    with pytest.raises(tr.EngineError, match="额度"):
        tr.MyMemoryEngine().translate("Hello", "en", "zh-CN")


def test_mymemory_long_text_split(monkeypatch) -> None:
    calls: list[str] = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(params["q"])
        return FakeResponse({"responseData": {"translatedText": "译文"}, "responseStatus": 200})

    monkeypatch.setattr(tr.requests, "get", fake_get)
    text = "This is a sentence. " * 80
    result = tr.MyMemoryEngine().translate(text, "en", "zh-CN")
    assert len(calls) > 1
    assert all(len(q.encode("utf-8")) <= 480 for q in calls)
    assert result


def test_mymemory_paragraphs_sent_without_newlines(monkeypatch) -> None:
    calls: list[str] = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(params["q"])
        return FakeResponse({"responseData": {"translatedText": "译文"}, "responseStatus": 200})

    monkeypatch.setattr(tr.requests, "get", fake_get)
    engine = tr.MyMemoryEngine()
    result = engine.translate("First paragraph.\n\nSecond paragraph.", "en", "zh-CN")
    assert calls == ["First paragraph.", "Second paragraph."]
    assert "\n\n" in result


def test_chain_cleans_engine_markup(monkeypatch) -> None:
    class MarkupEngine(tr.EngineBase):
        id = "markup"
        display_name = "Markup"

        def translate(self, text, src, dst):
            return "本游戏遵循<em>核心玩法</em>逻辑。"

    translated, engine = tr.ChainManager([MarkupEngine()]).translate("x", "en", "zh-CN")
    assert translated == "本游戏遵循核心玩法逻辑。"
    assert engine == "Markup"


def test_chain_reflows_hard_wrapped_input() -> None:
    class CaptureEngine(tr.EngineBase):
        id = "capture"
        display_name = "Capture"

        def __init__(self):
            super().__init__()
            self.seen = ""

        def translate(self, text, src, dst):
            self.seen = text
            return "译文"

    engine = CaptureEngine()
    tr.ChainManager([engine]).translate(
        "The blue banners above the harbor were recognized\n"
        "by players arriving at the next checkpoint.\n",
        "en",
        "zh-CN",
    )
    assert "\n" not in engine.seen
    assert "recognized by players" in engine.seen


def test_split_for_limit_preserves_utf8() -> None:
    text = "中文测试。" * 200
    chunks = tr._split_for_limit(text, 100)
    assert all(len(chunk.encode("utf-8")) <= 100 for chunk in chunks)
    assert "".join(chunks).replace(" ", "") == text.replace(" ", "")


def test_chain_fallback() -> None:
    class Failing(tr.EngineBase):
        id = "bad"
        display_name = "Bad"

        def translate(self, text, src, dst):
            raise tr.EngineError("boom")

    class Working(tr.EngineBase):
        id = "good"
        display_name = "Good"

        def translate(self, text, src, dst):
            return f"OK:{text}"

    chain = tr.ChainManager([Failing(), Working()])
    translated, engine = chain.translate("hello", "en", "zh-CN")
    assert translated == "OK:hello"
    assert engine == "Good"


def test_chain_all_failed_message() -> None:
    class Failing(tr.EngineBase):
        id = "bad"
        display_name = "Bad"

        def translate(self, text, src, dst):
            raise tr.EngineError("boom")

    with pytest.raises(tr.EngineError, match="所有翻译引擎均失败"):
        tr.ChainManager([Failing()]).translate("hi", "en", "zh-CN")


def test_openai_compat(monkeypatch) -> None:
    captured: dict = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        captured["url"] = url
        captured["payload"] = json
        captured["auth"] = headers.get("Authorization")
        return FakeResponse(
            {"choices": [{"message": {"content": " 你好，世界 "}}]}, status_code=200
        )

    monkeypatch.setattr(tr.requests, "post", fake_post)
    engine = tr.OpenAIEngine(
        {
            "base_url": "https://api.deepseek.com/v1/",
            "api_key": "sk-test",
            "model": "deepseek-chat",
        }
    )
    assert engine.translate("Hello world", "en", "zh-CN") == "你好，世界"
    assert captured["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert captured["auth"] == "Bearer sk-test"
    assert "Simplified Chinese" in captured["payload"]["messages"][0]["content"]


def test_openai_missing_key() -> None:
    engine = tr.OpenAIEngine({"base_url": "https://api.example.com/v1", "model": "m"})
    with pytest.raises(tr.EngineError, match="API Key"):
        engine.translate("hi", "en", "zh-CN")


def test_deepl(monkeypatch) -> None:
    captured: dict = {}

    def fake_post(url, data=None, headers=None, timeout=None):
        captured["url"] = url
        captured["data"] = data
        return FakeResponse({"translations": [{"text": "你好"}]})

    monkeypatch.setattr(tr.requests, "post", fake_post)
    engine = tr.DeepLEngine({"auth_key": "k", "endpoint": "api-free"})
    assert engine.translate("Hello", "en", "zh-CN") == "你好"
    assert captured["url"].startswith("https://api-free.deepl.com")
    assert captured["data"]["target_lang"] == "ZH"
    assert captured["data"]["source_lang"] == "EN"


def test_build_engine_chain(tmp_path) -> None:
    from app.config import Config

    cfg = Config(path=tmp_path / "c.json")
    chain = tr.build_engine_chain(cfg)
    assert [engine.id for engine in chain.engines] == ["mymemory"]
