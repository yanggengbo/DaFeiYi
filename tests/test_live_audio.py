from __future__ import annotations

import math
import wave
from pathlib import Path

import numpy as np

from app.live.audio import (
    CaptureDevice,
    StreamResampler,
    downmix_mono,
    level_percent,
    pcm16_to_mono,
    read_audio_file,
    resample_audio,
    rms,
    select_device,
)


def test_resampler_preserves_duration_and_signal() -> None:
    rate = 48000
    seconds = 1.0
    t = np.arange(rate * seconds, dtype=np.float32) / rate
    signal = np.sin(2 * math.pi * 440 * t).astype(np.float32)
    resampler = StreamResampler(rate, 16000)
    blocks = [resampler.process(signal[i : i + 1024]) for i in range(0, signal.size, 1024)]
    output = np.concatenate(blocks)
    assert abs(output.size - 16000) <= 2
    assert float(np.max(np.abs(output))) > 0.9
    # 块边界不能出现明显跳变
    assert float(np.max(np.abs(np.diff(output)))) < 0.2


def test_resampler_passthrough_and_empty() -> None:
    resampler = StreamResampler(16000, 16000)
    samples = np.arange(10, dtype=np.float32)
    assert np.array_equal(resampler.process(samples), samples)
    assert resampler.process(np.empty(0, dtype=np.float32)).size == 0


def test_resample_audio_length() -> None:
    source = np.zeros(44100, dtype=np.float32)
    source[::2] = 0.5
    output = resample_audio(source, 44100, 16000)
    assert abs(output.size - 16000) <= 2


def test_downmix_and_pcm16() -> None:
    stereo = np.array([[1000, 3000], [-2000, 2000]], dtype=np.int16)
    mono = downmix_mono(stereo, 2)
    assert mono.shape == (2,)
    assert abs(float(mono[0]) - 2000 / 32768.0) < 1e-6
    assert abs(float(mono[1])) < 1e-7
    assert pcm16_to_mono(stereo.tobytes(), 2).shape == (2,)


def test_rms_and_level_percent() -> None:
    assert rms(np.zeros(100, dtype=np.float32)) == 0.0
    assert level_percent(0.0) == 0
    quiet = level_percent(0.001)
    normal = level_percent(0.1)
    loud = level_percent(0.9)
    assert 0 <= quiet < normal < loud <= 100
    assert loud > 95


def test_select_device_prefers_default_then_name() -> None:
    devices = [
        CaptureDevice(1, "Speaker A", 2, 48000, "loopback", False),
        CaptureDevice(2, "Speaker B", 2, 48000, "loopback", True),
    ]
    assert select_device(devices, "") == devices[1]
    assert select_device(devices, "Speaker A") == devices[0]
    assert select_device(devices, "speaker b") == devices[1]
    assert select_device([], "") is None


def test_read_wav_file(tmp_path: Path) -> None:
    path = tmp_path / "sample.wav"
    samples = (np.sin(np.arange(16000, dtype=np.float32) / 10) * 8000).astype(np.int16)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(samples.tobytes())
    data, rate = read_audio_file(path)
    assert rate == 16000
    assert data.size == 16000
    assert float(np.max(np.abs(data))) > 0.1
