"""MCI 音频播放器测试（使用静音 wav，不产生可听声音）。"""
from __future__ import annotations

import threading
import wave
from pathlib import Path

import pytest

from app.core import audio


def _write_silence(path: Path, seconds: float = 0.2) -> Path:
    rate = 8000
    frames = max(1, int(rate * seconds))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * frames)
    return path


class _Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, int, str]] = []
        self.reached_end = threading.Event()
        self.started = threading.Event()

    def __call__(self, event: str, seq: int, message: str) -> None:
        self.events.append((event, seq, message))
        if event == "started":
            self.started.set()
        elif event in ("finished", "failed", "stopped"):
            self.reached_end.set()


@pytest.mark.skipif(not audio.available(), reason="当前系统没有 MCI")
def test_audio_player_plays_wav_and_finishes(tmp_path):
    path = _write_silence(tmp_path / "silence.wav")
    recorder = _Recorder()
    player = audio.AudioPlayer(recorder)
    try:
        seq = player.play(str(path), volume=0)
        assert seq is not None
        assert recorder.started.wait(10), "音频没有开始播放"
        assert recorder.reached_end.wait(15), "音频没有播放结束"
    finally:
        player.shutdown()
    names = [event for event, _seq, _message in recorder.events]
    assert names[0] == "started"
    assert names[-1] == "finished"
    assert recorder.events[0][1] == seq


@pytest.mark.skipif(not audio.available(), reason="当前系统没有 MCI")
def test_audio_player_stop_emits_stopped(tmp_path):
    path = _write_silence(tmp_path / "long.wav", seconds=2.0)
    recorder = _Recorder()
    player = audio.AudioPlayer(recorder)
    try:
        assert player.play(str(path), volume=0) is not None
        assert recorder.started.wait(10), "音频没有开始播放"
        player.stop()
        assert recorder.reached_end.wait(10), "停止后没有事件"
    finally:
        player.shutdown()
    names = [event for event, _seq, _message in recorder.events]
    assert "stopped" in names


def test_audio_player_rejects_missing_file(tmp_path):
    player = audio.AudioPlayer()
    try:
        assert player.play(str(tmp_path / "missing.wav")) is None
    finally:
        player.shutdown()
