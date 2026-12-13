"""开发辅助：验证应用级朗读控制器（使用 fake provider，不实际发声）。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6 import QtCore, QtWidgets  # noqa: E402

from app import voice  # noqa: E402
from app.config import Config  # noqa: E402


def wait_for(predicate, timeout_ms: int = 3000) -> bool:
    loop = QtCore.QEventLoop()
    poll = QtCore.QTimer()
    poll.setInterval(20)
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    poll.start()
    QtCore.QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()
    poll.stop()
    return bool(predicate())


def main() -> int:
    app = QtWidgets.QApplication(sys.argv[:1])
    tmp = Path(tempfile.mkdtemp(prefix="snaptrans_tts_test_"))
    config = Config(path=tmp / "config.json")
    config.set("tts.provider", "fake")
    config.set("tts.auto_read", True)

    calls: list[tuple[str, str]] = []
    events: list[str] = []

    def fake_provider(text: str, lang: str, profile: voice.VoiceProfile) -> bool:
        calls.append((text, lang))
        return True

    voice.register_provider("fake", fake_provider)
    controller = voice.TtsController(config)
    controller.started.connect(lambda *_args: events.append("started"))
    controller.finished.connect(lambda: events.append("finished"))
    controller.failed.connect(lambda message: events.append(f"failed:{message}"))

    results: dict[str, bool] = {}
    try:
        results["available"] = controller.available
        results["auto_read_short"] = voice.should_auto_read(config, "短译文")
        results["auto_read_long_skipped"] = not voice.should_auto_read(
            config, "长" * (voice.AUTO_READ_LIMIT + 1)
        )
        results["start_ok"] = controller.speak("你好，世界。", "zh-CN") is True
        results["speaking_state"] = controller.speaking
        results["started_emitted"] = wait_for(lambda: "started" in events)
        results["finish_emitted"] = wait_for(lambda: "finished" in events)
        results["provider_called"] = calls[:1] == [("你好，世界。", "zh-CN")]
        results["idle_after_finish"] = not controller.speaking

        # 朗读中再次请求（interrupt=False）应被跳过
        events.clear()
        controller.speak("第一段。", "zh-CN")
        results["interrupt_false_skipped"] = (
            controller.speak("第二段。", "zh-CN", interrupt=False) is False
        )
        # 停止后应立即复位，且不再收到 finished 以外的状态
        controller.stop()
        results["stop_resets_state"] = not controller.speaking
        results["stop_emits_finished"] = "finished" in events
        results["no_audio_fallback"] = "failed:" not in " ".join(events)
    finally:
        controller.shutdown()
        voice.unregister_provider("fake")

    for name, ok in results.items():
        print(f"[{'OK' if ok else 'FAIL'}] {name}")
    success = all(results.values())
    print("TTS_FLOW_TEST_PASS" if success else "TTS_FLOW_TEST_FAIL")
    app.quit()
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
