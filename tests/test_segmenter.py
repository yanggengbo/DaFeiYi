from __future__ import annotations

from app.live.segmenter import SentenceSegmenter


def test_basic_split() -> None:
    segmenter = SentenceSegmenter()
    assert segmenter.feed("Hello world. This is a test!") == [
        "Hello world.",
        "This is a test!",
    ]
    assert segmenter.flush() == []


def test_partial_chunks_across_calls() -> None:
    segmenter = SentenceSegmenter()
    assert segmenter.feed("Hello") == []
    assert segmenter.feed(" world.") == ["Hello world."]
    assert segmenter.feed(" Next sentence") == []
    assert segmenter.feed(" is here!") == ["Next sentence is here!"]


def test_abbreviations_not_split() -> None:
    segmenter = SentenceSegmenter()
    assert segmenter.feed("Mr. Smith went home.") == ["Mr. Smith went home."]
    result = segmenter.feed(" He met Dr. Brown at 3.14 p.m. and left.")
    assert result == ["He met Dr. Brown at 3.14 p.m. and left."], result


def test_cjk_punctuation() -> None:
    segmenter = SentenceSegmenter()
    assert segmenter.feed("你好。今天天气不错！") == ["你好。", "今天天气不错！"]


def test_newline_boundary_and_flush() -> None:
    segmenter = SentenceSegmenter()
    assert segmenter.feed("first line\nsecond line") == ["first line"]
    assert segmenter.flush() == ["second line"]


def test_max_len_forced_split() -> None:
    segmenter = SentenceSegmenter(max_len=60)
    text = "word " * 30
    completed = segmenter.feed(text)
    assert completed, "超长文本应被强制切分"
    assert len(segmenter.buffer) <= 60
    assert all(len(item) <= 60 for item in completed)


def test_empty_input() -> None:
    segmenter = SentenceSegmenter()
    assert segmenter.feed("") == []
    assert segmenter.flush() == []
