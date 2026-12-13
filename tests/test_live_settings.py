from __future__ import annotations

from pathlib import Path

from app.config import Config
from app.live.controller import LiveSettings


def test_live_settings_defaults(tmp_path: Path) -> None:
    cfg = Config(path=tmp_path / "c.json")
    settings = LiveSettings.from_config(cfg)
    assert settings.src == "ja"
    assert settings.dst == "zh-CN"
    assert settings.audio_source == "loopback"
    assert settings.asr_model == "small"
    assert settings.asr_device == "cpu"
    assert settings.vad_silence_ms == 550
    assert settings.max_segment_sec == 8.0
    assert settings.subtitle_locked is True
    assert settings.subtitle_geometry is None
    assert settings.model.id == "small"


def test_live_settings_clamps_and_validates(tmp_path: Path) -> None:
    cfg = Config(path=tmp_path / "c.json")
    cfg.set("live.src", "xx")
    cfg.set("live.dst", "yy")
    cfg.set("live.audio_source", "bogus")
    cfg.set("live.asr_model", "unknown")
    cfg.set("live.asr_device", "gpu")
    cfg.set("live.vad_silence_ms", 10)
    cfg.set("live.max_segment_sec", 99)
    cfg.set("live.subtitle_font_size", 999)
    cfg.set("live.subtitle_opacity", 2.0)
    settings = LiveSettings.from_config(cfg)
    assert settings.src == "ja"
    assert settings.dst == "zh-CN"
    assert settings.audio_source == "loopback"
    assert settings.asr_model == "small"
    assert settings.asr_device == "cpu"
    assert settings.vad_silence_ms == 200
    assert settings.max_segment_sec == 20.0
    assert settings.subtitle_font_size == 48
    assert settings.subtitle_opacity == 1.0


def test_live_settings_custom_geometry_and_model_dir(tmp_path: Path) -> None:
    cfg = Config(path=tmp_path / "c.json")
    cfg.set("live.subtitle_geometry", [100, 200, 900, 160])
    cfg.set("live.asr_model_dir", str(tmp_path / "custom-model"))
    settings = LiveSettings.from_config(cfg)
    assert settings.subtitle_geometry is not None
    assert settings.subtitle_geometry.x() == 100
    assert settings.subtitle_geometry.width() == 900
    assert settings.model_path == tmp_path / "custom-model"


def test_live_settings_invalid_geometry_falls_back(tmp_path: Path) -> None:
    cfg = Config(path=tmp_path / "c.json")
    cfg.set("live.subtitle_geometry", [1, 2])
    assert LiveSettings.from_config(cfg).subtitle_geometry is None
    cfg.set("live.subtitle_geometry", ["a", "b", "c", "d"])
    assert LiveSettings.from_config(cfg).subtitle_geometry is None
