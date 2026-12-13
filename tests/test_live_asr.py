from __future__ import annotations

from app.live.asr import (
    AsrResult,
    LiveTextFilter,
    clean_asr_text,
    whisper_language,
)


def test_whisper_language_mapping() -> None:
    assert whisper_language("ja") == "ja"
    assert whisper_language("en") == "en"
    assert whisper_language("zh-CN") == "zh"
    assert whisper_language("zh-TW") == "zh"
    assert whisper_language("ko") == "ko"
    assert whisper_language("xx") == "xx"


def test_clean_asr_text() -> None:
    assert clean_asr_text(" こんにちは。\n今日は  ") == "こんにちは。 今日は"
    assert clean_asr_text("[\u97f3\u697d]") == ""
    assert clean_asr_text("（拍手）") == ""
    assert clean_asr_text("。。。！？") == ""
    assert clean_asr_text("これはテストです。") == "これはテストです。"
    assert clean_asr_text("\u200bこんにちは\ufeff") == "こんにちは"


def test_filter_rejects_silence_and_compression() -> None:
    text_filter = LiveTextFilter()
    no_speech = AsrResult("あ", no_speech_prob=0.9)
    assert text_filter.evaluate(no_speech, now=0.0) == ("", "no_speech")
    compressed = AsrResult("これは長い文章です。", compression_ratio=3.0)
    assert text_filter.evaluate(compressed, now=0.0) == ("", "compression")


def test_filter_accepts_and_deduplicates() -> None:
    text_filter = LiveTextFilter(window_seconds=10.0)
    first = AsrResult("こんにちは、今日も配信を見ています。")
    text, reason = text_filter.evaluate(first, now=0.0)
    assert text and reason == ""
    duplicate = AsrResult("こんにちは 今日も配信を見ています")
    assert text_filter.evaluate(duplicate, now=1.0) == ("", "duplicate")
    # 超过窗口后允许重复（主播真的重复同一句）
    assert text_filter.evaluate(duplicate, now=12.0)[0]


def test_filter_keeps_similar_but_not_duplicate() -> None:
    text_filter = LiveTextFilter()
    text_filter.evaluate(AsrResult("今日はゲームをします。"), now=0.0)
    text, reason = text_filter.evaluate(
        AsrResult("明日はゲームをしません。"), now=1.0
    )
    assert text and reason == ""


def test_asr_result_chars() -> None:
    result = AsrResult(" こんにちは "
                       "世界 ")
    assert result.chars == len("こんにちは 世界")
