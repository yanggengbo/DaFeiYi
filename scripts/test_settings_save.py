"""开发辅助：验证设置窗口保存逻辑（不依赖人工点击）。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from app.config import Config  # noqa: E402
from app.core.history import HistoryStore  # noqa: E402
from app.settings_ui import SettingsDialog  # noqa: E402
from app.voice import TtsController  # noqa: E402


def main() -> int:
    app = QtWidgets.QApplication(sys.argv[:1])
    tmp = Path(tempfile.mkdtemp(prefix="snaptrans_settings_test_"))
    config_path = tmp / "config.json"
    cfg = Config(path=config_path)
    history = HistoryStore(tmp / "history.db")
    tts = TtsController(cfg)
    dialog = SettingsDialog(cfg, history, tts=tts)

    dialog.dst_combo.setCurrentIndex(dialog.dst_combo.findData("ja"))
    dialog.engine_checks["openai"].setChecked(True)
    dialog.engine_widgets["openai"]["api_key"].setText("sk-test")
    dialog.engine_widgets["openai"]["base_url"].setText("https://api.deepseek.com/v1")
    dialog.engine_widgets["openai"]["model"].setText("deepseek-chat")
    # 阅读模式引擎建议：默认（MyMemory 在前）应提示风险；把 OpenAI 上移后应显示推荐
    hint_before = dialog.reader_engine_hint.text()
    hint_warn = "⚠" in hint_before and "MyMemory" in hint_before
    live_hint_before = dialog.live_engine_hint.text()
    live_hint_warn = "⚠" in live_hint_before and "MyMemory" in live_hint_before
    for row in range(dialog.engine_list.count()):
        item = dialog.engine_list.item(row)
        if item.data(QtCore.Qt.ItemDataRole.UserRole) == "openai":
            dialog.engine_list.setCurrentRow(row)
            break
    dialog._move_engine(-1)  # noqa: SLF001 - dev test
    hint_after = dialog.reader_engine_hint.text()
    hint_ok = "✅" in hint_after and "OpenAI 兼容" in hint_after
    dialog._refresh_live_engine_hint()  # noqa: SLF001 - 刷新直播引擎提示
    live_hint_after = dialog.live_engine_hint.text()
    live_hint_ok = "✅" in live_hint_after and "OpenAI 兼容" in live_hint_after
    recommend_labels = dialog.findChildren(QtWidgets.QLabel, "recommend")
    recommend_in_engine_and_reader = len(recommend_labels) >= 2
    dialog.hotkey_edits["screenshot"].setKeySequence(QtGui.QKeySequence("Ctrl+Shift+F9"))
    dialog.pet_enable_check.setChecked(True)
    dialog.pet_scale_slider.setValue(125)
    dialog.pet_sleep_spin.setValue(120)
    dialog.tts_auto_read_check.setChecked(True)
    dialog.tts_rate_slider.setValue(3)
    dialog.tts_volume_slider.setValue(80)
    dialog.tts_provider_combo.setCurrentIndex(
        dialog.tts_provider_combo.findData("edge")
    )
    dialog.tts_voice_combo.setCurrentIndex(
        dialog.tts_voice_combo.findData("zh-CN-YunyangNeural")
    )
    dialog.reader_interval_spin.setValue(500)
    dialog.reader_settle_spin.setValue(400)
    dialog.reader_sensitivity_combo.setCurrentIndex(
        dialog.reader_sensitivity_combo.findData("high")
    )
    dialog.reader_auto_read_check.setChecked(True)
    dialog.reader_auto_scroll_check.setChecked(False)
    dialog.reader_newest_top_check.setChecked(True)
    dialog.reader_show_frame_check.setChecked(False)
    dialog.reader_keep_spin.setValue(12)
    dialog.live_enabled_check.setChecked(True)
    dialog.live_src_combo.setCurrentIndex(dialog.live_src_combo.findData("ja"))
    dialog.live_dst_combo.setCurrentIndex(dialog.live_dst_combo.findData("zh-CN"))
    dialog.live_source_combo.setCurrentIndex(
        dialog.live_source_combo.findData("loopback")
    )
    dialog.live_model_combo.setCurrentIndex(
        dialog.live_model_combo.findData("small")
    )
    dialog.live_silence_combo.setCurrentIndex(
        dialog.live_silence_combo.findData(800)
    )
    dialog.live_max_segment_spin.setValue(6)
    dialog.live_show_source_check.setChecked(False)
    dialog.live_show_previous_check.setChecked(False)
    dialog.live_font_spin.setValue(30)
    dialog.live_opacity_slider.setValue(55)
    dialog.live_prompt_edit.setPlainText("测试提示词 {src} -> {dst}")
    dialog.live_locked_check.setChecked(True)
    # 设置保存会同步系统启动项。测试只验证临时配置，不改注册表。
    with patch("app.autostart.set_enabled", return_value=True):
        dialog._on_save()
    dialog.close()

    loaded = Config.load(config_path)
    checks = {
        "config_saved": config_path.exists(),
        "dst_lang": loaded.dst_lang == "ja",
        "openai_enabled": loaded.get("engines.openai.enabled") is True,
        "api_key_saved": loaded.engine_settings("openai").get("api_key") == "sk-test",
        "hotkey_saved": loaded.hotkey("screenshot") == "Ctrl+Shift+F9",
        "pet_enabled": loaded.get("pet.enabled") is True,
        "pet_scale": abs(float(loaded.get("pet.scale", 0)) - 1.25) < 1e-6,
        "pet_sleep": int(loaded.get("pet.idle_sleep_seconds", 0)) == 120,
        "pet_pack": loaded.get("pet.pack") == "builtin_dafeiyu",
        "tts_auto_read": loaded.get("tts.auto_read") is True,
        "tts_rate": int(loaded.get("tts.rate", 99)) == 3,
        "tts_volume": int(loaded.get("tts.volume", -1)) == 80,
        "tts_provider": loaded.get("tts.provider") == "edge",
        "tts_edge_voice": loaded.get("tts.edge_voice") == "zh-CN-YunyangNeural",
        "tts_system_voice_preserved": loaded.get("tts.voice") == "",
        "reader_interval": int(loaded.get("reader.interval_ms", 0)) == 500,
        "reader_settle": int(loaded.get("reader.settle_ms", 0)) == 400,
        "reader_sensitivity": loaded.get("reader.sensitivity") == "high",
        "reader_auto_read": loaded.get("reader.auto_read") is True,
        "reader_auto_scroll": loaded.get("reader.auto_scroll") is False,
        "reader_newest_on_top": loaded.get("reader.newest_on_top") is True,
        "reader_show_frame": loaded.get("reader.show_frame") is False,
        "reader_keep": int(loaded.get("reader.keep_entries", 0)) == 12,
        "reader_engine_hint_warn": hint_warn,
        "reader_engine_hint_ok": hint_ok,
        "reader_engine_recommend_labels": recommend_in_engine_and_reader,
        "live_hint_warn": live_hint_warn,
        "live_hint_ok": live_hint_ok,
        "live_enabled": loaded.get("live.enabled") is True,
        "live_src": loaded.get("live.src") == "ja",
        "live_dst": loaded.get("live.dst") == "zh-CN",
        "live_audio_source": loaded.get("live.audio_source") == "loopback",
        "live_asr_model": loaded.get("live.asr_model") == "small",
        "live_vad_silence": int(loaded.get("live.vad_silence_ms", 0)) == 800,
        "live_max_segment": float(loaded.get("live.max_segment_sec", 0)) == 6.0,
        "live_show_source": loaded.get("live.show_source") is False,
        "live_show_previous": loaded.get("live.show_previous") is False,
        "live_font_size": int(loaded.get("live.subtitle_font_size", 0)) == 30,
        "live_opacity": abs(float(loaded.get("live.subtitle_opacity", 0)) - 0.55) < 1e-6,
        "live_prompt": loaded.get("live.prompt") == "测试提示词 {src} -> {dst}",
        "live_locked": loaded.get("live.subtitle_locked") is True,
    }
    for name, ok in checks.items():
        print(f"[{'OK' if ok else 'FAIL'}] {name}")
    success = all(checks.values())
    print("SETTINGS_SAVE_TEST_PASS" if success else "SETTINGS_SAVE_TEST_FAIL")
    tts.shutdown()
    app.quit()
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
