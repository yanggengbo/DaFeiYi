"""开发辅助：离线验证直播字幕窗/设置页/控制器基础逻辑。

不抓真实音频、不加载 Whisper、不联网；使用假翻译引擎和临时配置。
用法：.venv\\Scripts\\python.exe scripts\\test_live_ui.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from app.config import Config  # noqa: E402
from app.core.history import HistoryStore  # noqa: E402
from app.core.translate import ChainManager, EngineBase  # noqa: E402
from app.live.controller import LiveController, LiveSettings  # noqa: E402
from app.live.subtitle_window import SubtitleWindow, default_geometry  # noqa: E402
from app.live.translator import LiveTranslator  # noqa: E402
from app.settings_ui import SettingsDialog  # noqa: E402
from app.style import APP_QSS  # noqa: E402
from app.voice import TtsController  # noqa: E402


class _Echo(EngineBase):
    id = "echo"
    display_name = "Echo"

    def translate(self, text: str, src: str, dst: str) -> str:
        return f"中:{text}"


def _pump(app: QtWidgets.QApplication, ms: int = 120) -> None:
    loop = QtCore.QEventLoop()
    QtCore.QTimer.singleShot(ms, loop.quit)
    loop.exec()


def main() -> int:
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setStyleSheet(APP_QSS)
    checks: dict[str, bool] = {}
    details: dict[str, object] = {}

    # ---------- 字幕窗 ----------
    window = SubtitleWindow(font_size=26, opacity=0.72, locked=True)
    window.show()
    _pump(app, 150)
    checks["window_visible"] = window.isVisible()
    checks["window_locked"] = window.locked
    checks["default_geometry_width"] = window.width() >= 420
    checks["default_geometry_height"] = window.height() >= 96
    geo = default_geometry(26, True)
    checks["default_geometry_on_screen"] = any(
        screen.availableGeometry().intersects(geo)
        for screen in QtGui.QGuiApplication.screens()
    )
    window.push("こんにちは。今日も配信を見ています。", "你好。今天也在看直播。")
    window.push("このゲーム、面白いですね。", "这个游戏很有意思呢。")
    checks["current_updated"] = window.current is not None and window.current.translated == "这个游戏很有意思呢。"
    window.set_status("测试状态", "listening")
    first = window.grab()
    checks["window_paint"] = not first.isNull() and first.width() > 100

    window.set_locked(False)
    checks["unlocked"] = not window.locked
    window.set_locked(True)
    checks["relocked"] = window.locked

    # 长句自动缩字号/省略不应崩溃
    window.push("あ" * 300, "这是一段非常长的中文译文，用来验证字幕窗会在空间不足时自动缩小字号，并在极端情况下截断。" * 5)
    long_shot = window.grab()
    checks["long_text_paint"] = not long_shot.isNull()
    window.set_style(font_size=32, opacity=0.5, show_source=False, show_previous=False)
    checks["style_applied"] = True
    window.trigger_preview()
    checks["preview_paint"] = not window.grab().isNull()
    window.reset_position()
    checks["reset_position"] = window.geometry().width() >= 420
    window.clear()
    checks["clear"] = window.current is None
    window.close()

    # ---------- 设置页 ----------
    tmp = Path(tempfile.mkdtemp(prefix="dafeiyi_live_ui_"))
    cfg = Config(path=tmp / "config.json")
    history = HistoryStore(tmp / "history.db")
    tts = TtsController(cfg)
    dialog = SettingsDialog(cfg, history, tts=tts)
    checks["settings_live_tab"] = dialog.tabs.count() == 9 and dialog.tabs.tabText(6) == "直播字幕"
    checks["live_model_combo"] = dialog.live_model_combo.count() >= 3
    checks["live_device_combo"] = dialog.live_device_combo.count() >= 1
    checks["live_model_status"] = bool(dialog.live_model_status_label.text().strip())
    checks["live_engine_hint"] = "直播字幕" in dialog.live_engine_hint.text()
    collected = dialog._collect_live_settings()  # noqa: SLF001 - dev test
    checks["collect_live_keys"] = {
        "enabled",
        "src",
        "dst",
        "audio_source",
        "input_device",
        "asr_model",
        "vad_silence_ms",
        "max_segment_sec",
        "prompt",
        "show_source",
        "show_previous",
        "subtitle_font_size",
        "subtitle_opacity",
        "subtitle_locked",
    }.issubset(set(collected))
    dialog.close()
    tts.shutdown()

    # ---------- 控制器（不启动音频） ----------
    cfg2 = Config(path=tmp / "config2.json")
    cfg2.set("engines.mymemory.enabled", False)
    cfg2.set("engines.openai.enabled", True)
    cfg2.set("engines.openai.api_key", "test")
    cfg2.set("engines.openai.model", "deepseek-chat")
    cfg2.set("engines.openai.base_url", "https://api.deepseek.com/v1")
    created: list[SubtitleWindow] = []

    def factory(settings: LiveSettings) -> SubtitleWindow:
        win = SubtitleWindow(
            font_size=settings.subtitle_font_size,
            opacity=settings.subtitle_opacity,
            show_source=settings.show_source,
            show_previous=settings.show_previous,
            locked=settings.subtitle_locked,
            geometry=settings.subtitle_geometry,
        )
        created.append(win)
        return win

    controller = LiveController(app, cfg2, window_factory=factory)
    checks["controller_available"] = controller.available
    checks["controller_not_running"] = not controller.running
    controller.edit_subtitles()
    _pump(app, 120)
    checks["edit_shows_window"] = bool(created) and created[0].isVisible()
    checks["edit_unlocks"] = bool(created) and not created[0].locked
    controller.lock_subtitles()
    _pump(app, 120)
    checks["lock_hides_window"] = bool(created) and not created[0].isVisible()
    controller.edit_subtitles()
    _pump(app, 80)
    controller.reset_subtitle_position()
    checks["reset_geometry"] = bool(created) and created[0].width() >= 420
    controller.lock_subtitles()

    # 翻译任务（同步执行，验证信号与清理）
    from app.live.controller import _TranslateTask

    translator = LiveTranslator(ChainManager([_Echo()]))
    task = _TranslateTask(translator, "テスト", "ja", "zh-CN", {"captured_at": 0.0}, 1)
    received: list[dict] = []
    task.signals.done.connect(received.append)
    task.run()
    checks["translate_task_done"] = bool(received) and received[0]["translated"] == "中:テスト"
    checks["translate_task_seq"] = bool(received) and received[0]["sequence"] == 1

    # LiveSettings 解析
    settings = LiveSettings.from_config(cfg2)
    checks["settings_ja"] = settings.src == "ja"
    checks["settings_locked"] = settings.subtitle_locked is True
    controller.shutdown()
    app.quit()

    for name, ok in checks.items():
        print(f"[{'OK' if ok else 'FAIL'}] {name}")
    details["screens"] = [
        [s.geometry().x(), s.geometry().y(), s.geometry().width(), s.geometry().height()]
        for s in QtGui.QGuiApplication.screens()
    ]
    print(f"[DETAIL] {details}")
    passed = bool(checks) and all(checks.values())
    print("LIVE_UI_TEST_PASS" if passed else "LIVE_UI_TEST_FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
