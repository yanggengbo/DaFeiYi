from __future__ import annotations

from pathlib import Path

from app.config import Config
from app.core.translate import EngineBase
from app.live.translator import (
    LIVE_PROMPT,
    LiveTranslateError,
    LiveTranslator,
    build_live_chain,
    live_prompt,
)


class _Echo(EngineBase):
    id = "echo"
    display_name = "Echo"

    def translate(self, text: str, src: str, dst: str) -> str:
        return f"「{text}」"


def test_live_prompt_placeholders(tmp_path: Path) -> None:
    cfg = Config(path=tmp_path / "c.json")
    prompt = live_prompt(cfg, "ja", "zh-CN")
    assert "Japanese" in prompt
    assert "Simplified Chinese" in prompt
    assert "{src}" not in prompt


def test_custom_prompt_used(tmp_path: Path) -> None:
    cfg = Config(path=tmp_path / "c.json")
    cfg.set("live.prompt", "把 {src} 变成 {dst}")
    assert live_prompt(cfg, "ja", "zh-CN") == "把 Japanese 变成 Simplified Chinese"
    assert "实时字幕翻译" in LIVE_PROMPT


def test_build_live_chain_injects_prompt(tmp_path: Path) -> None:
    cfg = Config(path=tmp_path / "c.json")
    cfg.set("engines.mymemory.enabled", False)
    cfg.set("engines.openai.enabled", True)
    cfg.set("engines.openai.api_key", "test")
    cfg.set("engines.openai.model", "deepseek-chat")
    cfg.set("engines.openai.base_url", "https://api.deepseek.com/v1")
    chain = build_live_chain(cfg)
    assert len(chain.engines) == 1
    assert "直播口语" in str(chain.engines[0].params.get("prompt", ""))


def test_translator_cleans_wrapping_quotes() -> None:
    from app.core.translate import ChainManager

    translator = LiveTranslator(ChainManager([_Echo()]))
    translated, engine = translator.translate("こんにちは", "ja", "zh-CN")
    assert engine == "Echo"
    assert translated == "こんにちは"


def test_translator_without_engines_raises() -> None:
    from app.core.translate import ChainManager

    translator = LiveTranslator(ChainManager([]))
    try:
        translator.translate("hello", "en", "zh-CN")
    except LiveTranslateError as exc:
        assert "未启用" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("空引擎链应报错")
