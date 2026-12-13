from __future__ import annotations

import json
from pathlib import Path

from app.config import DEFAULT_CONFIG, Config


def test_defaults(tmp_path: Path) -> None:
    cfg = Config(path=tmp_path / "config.json")
    assert cfg.src_lang == "en"
    assert cfg.dst_lang == "zh-CN"
    assert cfg.hotkey("screenshot") == "Ctrl+Alt+S"
    assert cfg.enabled_engine_ids() == ["mymemory"]


def test_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "config.json"
    cfg = Config(path=path)
    cfg.dst_lang = "ja"
    cfg.set("engines.mymemory.email", "me@example.com")
    cfg.set_hotkey("screenshot", "Ctrl+Shift+Q")
    cfg.save()
    assert path.exists()

    loaded = Config.load(path)
    assert loaded.dst_lang == "ja"
    assert loaded.engine_settings("mymemory")["email"] == "me@example.com"
    assert loaded.hotkey("screenshot") == "Ctrl+Shift+Q"


def test_deep_merge_keeps_defaults(tmp_path: Path) -> None:
    cfg = Config({"engines": {"mymemory": {"email": "x@y.z"}}}, path=tmp_path / "c.json")
    assert cfg.engine_settings("mymemory")["email"] == "x@y.z"
    assert cfg.engine_settings("mymemory")["enabled"] is True
    assert cfg.get("engines.order") == DEFAULT_CONFIG["engines"]["order"]


def test_invalid_json_falls_back_to_defaults(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text("{not valid json", encoding="utf-8")
    cfg = Config.load(path)
    assert cfg.dst_lang == "zh-CN"


def test_enabled_engine_order(tmp_path: Path) -> None:
    cfg = Config(path=tmp_path / "c.json")
    cfg.set("engines.mymemory.enabled", False)
    cfg.set("engines.openai.enabled", True)
    cfg.set("engines.deepl.enabled", True)
    assert cfg.enabled_engine_ids() == ["openai", "deepl"]


def test_default_tts_config(tmp_path: Path) -> None:
    cfg = Config(path=tmp_path / "c.json")
    assert cfg.get("tts.provider") == "system"
    assert cfg.get("tts.voice") == ""
    assert cfg.get("tts.rate") == 0
    assert cfg.get("tts.volume") == 100
    assert cfg.get("tts.auto_read") is False


def test_migrate_legacy_pet_voice_and_speak(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "ui": {"tts_enabled": True, "tts_voice": ""},
                "pet": {
                    "voice": {"provider": "system", "voice": "Microsoft Huihui", "rate": 3},
                    "speak_translation": True,
                },
            }
        ),
        encoding="utf-8",
    )
    cfg = Config.load(path)
    assert cfg.get("tts.voice") == "Microsoft Huihui"
    assert cfg.get("tts.rate") == 3
    assert cfg.get("tts.auto_read") is True
    assert cfg.get("ui.tts_enabled") is None
    assert cfg.get("pet.voice") is None
    assert cfg.get("pet.speak_translation") is None


def test_live_defaults(tmp_path: Path) -> None:
    cfg = Config(path=tmp_path / "c.json")
    assert cfg.get("live.src") == "ja"
    assert cfg.get("live.dst") == "zh-CN"
    assert cfg.get("live.asr_model") == "small"
    assert cfg.get("live.subtitle_locked") is True
    assert cfg.get("live.vad_silence_ms") == 550
    assert cfg.hotkey("live") == "Ctrl+Alt+L"
    assert cfg.get("version") == 2


def test_live_legacy_src_migrates_to_japanese(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"version": 1, "live": {"src": "en", "dst": "zh-CN"}}),
        encoding="utf-8",
    )
    cfg = Config.load(path)
    assert cfg.get("live.src") == "ja"
    assert cfg.get("version") == 2


def test_live_explicit_source_is_preserved_for_v2(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"version": 2, "live": {"src": "en", "dst": "zh-CN"}}),
        encoding="utf-8",
    )
    cfg = Config.load(path)
    assert cfg.get("live.src") == "en"


def test_explicit_tts_wins_over_legacy(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "tts": {"voice": "Microsoft Zira", "rate": -2, "auto_read": False},
                "pet": {
                    "voice": {"provider": "system", "voice": "Microsoft Huihui", "rate": 3},
                    "speak_translation": True,
                },
            }
        ),
        encoding="utf-8",
    )
    cfg = Config.load(path)
    assert cfg.get("tts.voice") == "Microsoft Zira"
    assert cfg.get("tts.rate") == -2
    assert cfg.get("tts.auto_read") is False
