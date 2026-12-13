from __future__ import annotations

import numpy as np

from app.live.vad import FRAME_SAMPLES, VadSegmenter, default_vad_model_path


def _feed(segmenter: VadSegmenter, probabilities: list[float]) -> list:
    iterator = iter(probabilities)
    segmenter._prob_fn = lambda _frame: next(iterator, 0.0)  # noqa: SLF001 - 测试用
    audio = np.zeros(len(probabilities) * FRAME_SAMPLES, dtype=np.float32)
    return segmenter.feed(audio)


def test_speech_segment_is_detected_with_preroll() -> None:
    segmenter = VadSegmenter(
        lambda _frame: 0.0,
        min_speech_ms=300,
        min_silence_ms=500,
        pre_roll_ms=200,
        pad_ms=200,
        max_segment_sec=8,
    )
    probabilities = [0.0] * 10 + [0.9] * 30 + [0.0] * 30
    segments = _feed(segmenter, probabilities)
    assert len(segments) == 1
    segment = segments[0]
    assert segment.start_ms <= 10 * 32  # 预卷让起点提前
    assert segment.duration >= 0.9
    assert segment.speech_end_ms >= segment.start_ms + 900


def test_silence_only_produces_nothing() -> None:
    segmenter = VadSegmenter(lambda _frame: 0.0)
    assert _feed(segmenter, [0.0] * 200) == []
    assert segmenter.flush() == []


def test_short_speech_is_dropped() -> None:
    segmenter = VadSegmenter(
        lambda _frame: 0.0, min_speech_ms=300, min_silence_ms=300
    )
    segments = _feed(segmenter, [0.9] * 3 + [0.0] * 20)
    assert segments == []


def test_flush_emits_pending_speech() -> None:
    segmenter = VadSegmenter(lambda _frame: 0.0, min_speech_ms=200)
    _feed(segmenter, [0.9] * 20)
    segments = segmenter.flush()
    assert len(segments) == 1
    assert segments[0].duration >= 0.5


def test_long_speech_is_split_at_max_segment() -> None:
    segmenter = VadSegmenter(
        lambda _frame: 0.0,
        min_speech_ms=200,
        min_silence_ms=500,
        max_segment_sec=2.0,
    )
    segments = _feed(segmenter, [0.9] * 150)  # 4.8 秒
    assert len(segments) >= 2
    assert all(segment.duration <= 2.2 for segment in segments)


def test_silence_between_sentences_splits() -> None:
    segmenter = VadSegmenter(
        lambda _frame: 0.0,
        min_speech_ms=200,
        min_silence_ms=400,
        pad_ms=100,
    )
    probabilities = (
        [0.9] * 25 + [0.0] * 20 + [0.9] * 25 + [0.0] * 20
    )
    segments = _feed(segmenter, probabilities)
    assert len(segments) == 2


def test_vad_model_is_bundled_with_faster_whisper() -> None:
    path = default_vad_model_path()
    assert path.is_file()
    assert path.stat().st_size > 100_000
