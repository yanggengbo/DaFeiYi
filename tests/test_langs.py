from __future__ import annotations

from app import langs


def test_registry_integrity() -> None:
    assert langs.registry_errors() == []


def test_engine_codes() -> None:
    assert langs.engine_code("mymemory", "en") == "en"
    assert langs.engine_code("deepl", "zh-CN") == "ZH"
    assert langs.engine_code("openai", "zh-TW") == "Traditional Chinese"
    assert langs.engine_code("mymemory", "auto") is None
    assert langs.engine_code("deepl", "xx") is None


def test_language_helpers() -> None:
    assert langs.language_name("en") == "英语"
    assert langs.language_name("auto") == "自动检测"
    assert langs.lcid("zh-CN") == 0x0804
    assert langs.lcid("en") == 0x0409
    assert langs.lcid("xx") is None
    assert langs.is_cjk("zh-CN")
    assert not langs.is_cjk("en")
    assert langs.direction_label("en", "zh-CN") == "英语 → 简体中文"
    assert "en" in langs.source_languages()
    assert "auto" in langs.source_languages()
    assert "zh-CN" in langs.target_languages()


def test_first_batch_languages_present() -> None:
    for code in ("en", "zh-CN", "zh-TW", "ja", "ko", "fr", "de", "es", "ru"):
        assert code in langs.LANGUAGES
