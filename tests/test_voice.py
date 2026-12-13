"""应用级朗读/声线测试。"""
from __future__ import annotations

from pathlib import Path

import pytest

from PySide6 import QtCore

from app import voice
from app.config import Config
from app.core import tts, voice_packs
from app.core.voice_packs import VoicePackStore


def _ensure_app() -> QtCore.QCoreApplication:
    return QtCore.QCoreApplication.instance() or QtCore.QCoreApplication([])


def _write_ref_audio(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"RIFF0000WAVE")
    return path


@pytest.fixture
def controller(tmp_path, monkeypatch):
    _ensure_app()
    monkeypatch.setattr(
        voice.tts,
        "list_voice_infos",
        lambda: [
            tts.VoiceInfo("Microsoft Huihui Desktop", (0x0804,)),
            tts.VoiceInfo("Microsoft Zira Desktop", (0x0409,)),
        ],
    )
    store = VoicePackStore(tmp_path / "voices")
    config = Config(path=tmp_path / "config.json")
    instance = voice.TtsController(config, pack_store=store)
    try:
        yield instance
    finally:
        instance.shutdown()


def test_voice_profile_from_config_clamps_rate_and_volume():
    profile = voice.VoiceProfile.from_config(
        {"provider": " system ", "voice": " Huihui ", "rate": 99, "volume": 999}
    )
    assert profile.provider == "system"
    assert profile.voice == "Huihui"
    assert profile.rate == 10
    assert profile.volume == 100
    profile = voice.VoiceProfile.from_config({"rate": -99, "volume": -5})
    assert profile.rate == -10
    assert profile.volume == 0


@pytest.mark.parametrize(
    "data",
    [None, "bad", 42, {"provider": 5, "voice": 3, "rate": "fast", "volume": "loud"}],
)
def test_voice_profile_from_invalid_config(data):
    profile = voice.VoiceProfile.from_config(data)
    assert profile.provider == "system"
    assert profile.voice == ""
    assert profile.rate == 0
    assert profile.volume == 100


def test_voice_profile_label():
    profile = voice.VoiceProfile(voice="Microsoft Huihui", rate=2, volume=80)
    assert "Huihui" in profile.label()
    assert "+2" in profile.label()
    assert "80" in profile.label()
    assert "自动选择" in voice.VoiceProfile().label()


def test_register_custom_provider():
    calls = []

    def fake_provider(text, lang, profile):
        calls.append((text, lang, profile.provider))
        return True

    voice.register_provider("cloned", fake_provider)
    try:
        assert "cloned" in voice.providers()
    finally:
        voice.unregister_provider("cloned")
    assert "cloned" not in voice.providers()


def test_register_provider_rejects_system_and_empty():
    with pytest.raises(ValueError):
        voice.register_provider("system", lambda *args: True)
    with pytest.raises(ValueError):
        voice.register_provider("", lambda *args: True)


def test_choose_voice_by_language_and_explicit_preference():
    infos = [
        tts.VoiceInfo("Microsoft Huihui Desktop", (0x0804,)),
        tts.VoiceInfo("Microsoft Zira Desktop", (0x0409,)),
        tts.VoiceInfo("Microsoft Hanhan Desktop", (0x0404,)),
        tts.VoiceInfo("No Language Info", ()),
    ]
    assert tts.choose_voice(infos, "", "zh-CN").name == "Microsoft Huihui Desktop"
    assert tts.choose_voice(infos, "", "en").name == "Microsoft Zira Desktop"
    assert tts.choose_voice(infos, "", "zh-TW").name == "Microsoft Hanhan Desktop"
    # 显式指定优先于语言匹配
    assert tts.choose_voice(infos, "Zira", "zh-CN").name == "Microsoft Zira Desktop"
    # 已保存的语音被卸载时回退语言匹配
    assert tts.choose_voice(infos, "missing", "zh-CN").name == "Microsoft Huihui Desktop"
    # 没有匹配语言时使用系统默认
    assert tts.choose_voice(infos, "", "ja") is None
    # 部分匹配描述
    assert tts.choose_voice(infos, "hanhan", "en").name == "Microsoft Hanhan Desktop"


def test_prepare_text_cleans_markup_and_whitespace():
    assert tts.prepare_text("") == ""
    assert tts.prepare_text("<b>你好</b>\r\n\r\n\r\n世界") == "你好\n\n世界"
    assert tts.prepare_text("a&nbsp;&nbsp;b") == "a b"
    assert "\u200b" not in tts.prepare_text("你\u200b好")


def test_auto_read_decision():
    config = Config()
    assert voice.should_auto_read(config, "短译文") is False
    config.set("tts.auto_read", True)
    assert voice.should_auto_read(config, "短译文") is True
    assert voice.should_auto_read(config, "") is False
    too_long = "长" * (voice.AUTO_READ_LIMIT + 1)
    assert voice.should_auto_read(config, too_long) is False


def test_estimate_seconds_is_sane():
    assert tts.estimate_seconds("") == 0.0
    short = tts.estimate_seconds("你好")
    long = tts.estimate_seconds("你好，这是一段比较长的译文，用来估算朗读时间。")
    assert 0.8 <= short <= 2.0
    assert long > short
    assert tts.estimate_seconds("a" * 5000) <= 30.0


def test_voice_profile_edge_uses_edge_voice_field():
    profile = voice.VoiceProfile.from_config(
        {"provider": "EDGE", "voice": "Microsoft Zira", "edge_voice": "zh-CN-YunyangNeural"}
    )
    assert profile.provider == "EDGE"
    assert profile.voice == "zh-CN-YunyangNeural"
    profile = voice.VoiceProfile.from_config(
        {"provider": "system", "voice": "Zira", "edge_voice": "zh-CN-YunyangNeural"}
    )
    assert profile.voice == "Zira"


def test_provider_entries_include_edge_and_packs(tmp_path):
    store = VoicePackStore(tmp_path / "voices")
    ref = _write_ref_audio(tmp_path / "refs" / "refer.wav")
    pack = store.install(
        {
            "name": "曼波音",
            "type": "gptsovits",
            "ref_audio": str(ref),
        }
    )
    entries = voice.provider_entries(store)
    kinds = {entry[0]: entry[2] for entry in entries}
    assert kinds[voice.SYSTEM_PROVIDER] == "system"
    assert kinds[voice.EDGE_PROVIDER] == "edge"
    assert kinds[pack.id] == "pack"
    labels = {entry[0]: entry[1] for entry in entries}
    assert "曼波音" in labels[pack.id]


def test_resolution_auto_edge_voice(controller):
    controller.config.set("tts.provider", "edge")
    controller.config.set("tts.edge_voice", "")
    zh = controller.resolve_for_lang("zh-CN")
    assert zh.kind == "edge"
    assert zh.voice == "zh-CN-YunyangNeural"
    en = controller.resolve_for_lang("en")
    assert en.kind == "edge"
    assert en.voice == "en-US-AriaNeural"
    other = controller.resolve_for_lang("fr-FR")
    assert other.kind == "system"
    assert other.fallback


def test_resolution_explicit_edge_voice_mismatch_falls_back(controller):
    controller.config.set("tts.provider", "edge")
    controller.config.set("tts.edge_voice", "en-US-AriaNeural")
    assert controller.resolve_for_lang("en").kind == "edge"
    zh = controller.resolve_for_lang("zh-CN")
    assert zh.kind == "system"
    assert "不支持" in zh.fallback


def test_resolution_pack_language_fallback(controller, tmp_path):
    ref = _write_ref_audio(tmp_path / "refs" / "refer.wav")
    pack = controller.packs.install(
        {
            "name": "曼波音",
            "type": "gptsovits",
            "ref_audio": str(ref),
            "langs": ["zh"],
        }
    )
    controller.config.set("tts.provider", pack.id)
    zh = controller.resolve_for_lang("zh-CN")
    assert zh.kind == "pack"
    assert zh.pack is not None and zh.pack.id == pack.id
    en = controller.resolve_for_lang("en")
    assert en.kind == "system"
    assert "曼波音" in en.fallback


def test_resolution_unknown_provider_falls_back(controller):
    controller.config.set("tts.provider", "ghost-voice")
    resolved = controller.resolve_for_lang("zh-CN")
    assert resolved.kind == "system"
    assert "未知声线来源" in resolved.fallback


def test_summary_mentions_fallback(controller):
    controller.config.set("tts.provider", "edge")
    controller.config.set("tts.edge_voice", "en-US-AriaNeural")
    summary = controller.summary_for(controller.profile(), "zh-CN")
    assert "回退系统语音" in summary
