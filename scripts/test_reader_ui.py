"""开发辅助：离线验证阅读模式「画面检测 → OCR → 翻译 → 面板 → 可视化捕获框」链路。

用假截图 / 假 OCR / 假翻译引擎跑完整监测循环，不抓屏、不联网、不发声；
同时生成 docs/reader_panel.png 供文档使用。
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
from app.reader import (  # noqa: E402
    HIT_MOVE,
    ReaderController,
    frame_outer_rect,
    region_after_drag,
    virtual_desktop,
)
from app.style import APP_QSS  # noqa: E402


def _wait_for(predicate, timeout_ms: int = 15000) -> bool:
    loop = QtCore.QEventLoop()
    poll = QtCore.QTimer()
    poll.setInterval(20)
    poll.timeout.connect(lambda: loop.quit() if predicate() else None)
    poll.start()
    QtCore.QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()
    poll.stop()
    return bool(predicate())


def _pump(ms: int = 120) -> None:
    """空转事件循环一小段时间，让布局/QTimer(0) 生效。"""
    loop = QtCore.QEventLoop()
    QtCore.QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _page_image(seed: int, size: int = 320) -> QtGui.QImage:
    """生成一张“页面”图片：不同 seed 之间差异明显，同一 seed 完全一致。"""
    image = QtGui.QImage(size, size, QtGui.QImage.Format.Format_RGB32)
    image.fill(QtGui.QColor("#202020"))
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    for row in range(8):
        shade = (seed * 53 + row * 29) % 200 + 40
        painter.fillRect(
            QtCore.QRect(16, 12 + row * 38, size - 32, 26),
            QtGui.QColor(shade, (shade * 2) % 255, (shade * 3) % 255),
        )
    painter.end()
    return image


class FakeOCR:
    def __init__(self, page: dict):
        self.page = page
        self.calls = 0

    def recognize(self, png: bytes, lang: str = "en") -> str:
        self.calls += 1
        return {
            1: "This is page one of the novel. The hero walks into the forest.",
            2: "Page two continues the story. A dragon appears above the castle.",
            3: "Page three ends the chapter. Everyone returns home at dawn.",
        }.get(self.page["index"], "Unknown page.")


class FakeChain:
    def __init__(self, page: dict):
        self.page = page
        self.calls = 0

    def translate(self, text: str, src: str, dst: str):
        self.calls += 1
        return (f"（第 {self.page['index']} 页译文）{text[:24]}…", "FakeEngine")


class SwappedChain:
    """模拟用户在设置里更换翻译引擎后的新引擎链。"""

    def __init__(self):
        self.calls = 0

    def translate(self, text: str, src: str, dst: str):
        self.calls += 1
        return (f"（新引擎译文）{text[:24]}…", "FakeEngine2")


def main() -> int:
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setStyleSheet(APP_QSS)
    tmp = Path(tempfile.mkdtemp(prefix="dafeiyi_reader_test_"))
    config = Config(path=tmp / "config.json")
    config.set("reader.interval_ms", 200)
    config.set("reader.settle_ms", 200)
    config.set("reader.sensitivity", "high")
    config.set("reader.keep_entries", 10)
    page = {"index": 1}
    ocr = FakeOCR(page)
    chain = FakeChain(page)
    controller = ReaderController(app, config, ocr, chain, tts=None)
    controller._grab_region = lambda rect: _page_image(page["index"])  # type: ignore[method-assign]

    results: dict[str, bool] = {}
    received: list[dict] = []
    controller.translated.connect(lambda result: received.append(result))

    try:
        controller.start(QtCore.QRect(20, 20, 320, 320))
        results["started"] = controller.running
        results["first_translation"] = _wait_for(lambda: len(received) >= 1, 8000)
        page["index"] = 2
        results["second_translation"] = _wait_for(lambda: len(received) >= 2, 8000)
        panel = controller.panel
        results["panel_has_entries"] = panel is not None and panel.entry_count == 2
        results["engine_reported"] = bool(received and received[0].get("engine") == "FakeEngine")
        results["translated_text"] = bool(
            received and "译文" in str(received[0].get("translated", ""))
        )

        # 同一画面再处理一次应被相似度去重跳过
        controller._process()
        _wait_for(lambda: not controller._busy, 5000)
        QtCore.QTimer.singleShot(0, lambda: None)
        results["dedupe_skipped"] = panel is not None and panel.entry_count == 2

        # 模拟设置保存后更换引擎链：新翻译必须使用新引擎
        swapped = SwappedChain()
        controller.apply_config(chain=swapped)
        page["index"] = 3
        results["hot_swap_translation"] = _wait_for(lambda: len(received) >= 3, 8000)
        results["hot_swap_engine"] = bool(
            received and received[-1].get("engine") == "FakeEngine2"
        )

        # 暂停 / 继续
        controller._on_paused(True)
        results["pause_stops_timer"] = not controller._timer.isActive()
        controller._on_paused(False)
        results["resume_restarts_timer"] = controller._timer.isActive()

        results["copy_all"] = panel is not None and panel.copy_all() == 3
        results["ocr_called"] = ocr.calls >= 3

        # 自动滚动：短条目贴底；超长条目显示开头；关闭后不再跳
        panel.add_entry(
            90,
            {
                "translated": "这是最新的一段短译文。",
                "engine": "Test",
                "source": "x",
            },
        )
        _pump(180)
        bar = panel.scroll.verticalScrollBar()
        results["auto_scroll_short"] = bar.value() == bar.maximum()

        long_text = "这是一段很长的译文，用来测试自动滚动。" * 120
        panel.add_entry(
            91, {"translated": long_text, "engine": "Test", "source": "y"}
        )
        _pump(220)
        bar = panel.scroll.verticalScrollBar()
        results["auto_scroll_long_shows_top"] = (
            bar.value() > 0 and bar.value() < bar.maximum()
        )

        panel.set_auto_scroll(False)
        bar.setValue(0)
        panel.add_entry(
            92,
            {
                "translated": "关闭自动滚动后的新译文。",
                "engine": "Test",
                "source": "z",
            },
        )
        _pump(180)
        results["auto_scroll_disabled_keeps_position"] = (
            panel.scroll.verticalScrollBar().value() == 0
        )

        # 正/倒序切换：显示顺序、新内容位置、按钮图标
        panel.set_auto_scroll(True)
        panel.set_newest_on_top(True)
        _pump(150)
        results["order_newest_on_top"] = (
            panel._entry_layout.itemAt(0).widget() is panel._entries[-1]
        )
        bar = panel.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        panel.add_entry(
            93,
            {
                "translated": "倒序模式下的新译文。",
                "engine": "Test",
                "source": "w",
            },
        )
        _pump(200)
        results["order_newest_top_scroll"] = (
            panel.newest_on_top and panel.scroll.verticalScrollBar().value() == 0
        )
        panel.set_newest_on_top(False)
        _pump(150)
        results["order_restore_chronological"] = (
            not panel.newest_on_top
            and panel._entry_layout.itemAt(0).widget() is panel._entries[0]
        )
        close_button = panel.findChild(QtWidgets.QPushButton, "readerClose")
        results["close_button_has_icon"] = bool(
            close_button is not None and not close_button.icon().isNull()
        )

        # 可视化捕获框：区域一致、框内透明（点击穿透）、边框环可见、拖动/隐藏
        frame = controller.frame
        results["frame_created"] = frame is not None
        if frame is not None:
            _pump(120)
            region = controller.region
            results["frame_matches_region"] = frame.region == region
            results["frame_outer_geometry"] = frame.geometry() == frame_outer_rect(region)
            frame.repaint()
            image = frame.grab().toImage()
            local_center = region.center() - frame.geometry().topLeft()
            local_ring = QtCore.QPoint(frame.width() // 2, 4)
            results["frame_center_click_through"] = (
                image.pixelColor(local_center).alpha() == 0
            )
            results["frame_ring_visible"] = image.pixelColor(local_ring).alpha() > 0
            moved = QtCore.QRect(region).translated(40, 30)
            results["frame_drag_math"] = (
                region_after_drag(
                    region, HIT_MOVE, QtCore.QPoint(40, 30), virtual_desktop()
                )
                == moved
            )
            # 模拟拖动结束后控制器收到的新区域
            frame.set_region(moved)
            controller._on_frame_region_changed(moved)
            _pump(120)
            results["frame_region_synced"] = (
                controller.region == moved and controller.frame.region == moved
            )
            results["frame_region_saved"] = controller.config.get(
                "reader.region"
            ) == [moved.x(), moved.y(), moved.width(), moved.height()]
            # Alt 拖动模式：框内临时变成可交互（alpha > 0）
            local_center = moved.center() - frame.geometry().topLeft()
            frame.set_alt_mode(True)
            _pump(100)
            frame.repaint()
            results["frame_alt_interactive"] = (
                frame.grab().toImage().pixelColor(local_center).alpha() > 0
            )
            frame.set_alt_mode(False)
            _pump(60)
            frame.repaint()
            results["frame_alt_restores_click_through"] = (
                frame.grab().toImage().pixelColor(local_center).alpha() == 0
            )
            # 面板「捕获框」按钮隐藏/显示
            panel.frame_button.click()
            _pump(100)
            results["frame_hide_button"] = (
                not controller.frame_visible and not frame.isVisible()
            )
            panel.frame_button.click()
            _pump(100)
            results["frame_show_button"] = (
                controller.frame_visible and frame.isVisible()
            )
            # 拖动捕获框：暂停检测 → 松手 → 自动翻译新画面
            controller._on_frame_adjusting(True)
            results["frame_adjust_stops_timer"] = not controller._timer.isActive()
            new_region = QtCore.QRect(60, 60, 380, 300)
            frame.set_region(new_region)
            controller._on_frame_region_changed(new_region)
            page["index"] = 4
            before = len(received)
            controller._on_frame_adjusting(False)
            results["frame_adjust_resumes_timer"] = controller._timer.isActive()
            results["frame_adjust_translates"] = _wait_for(
                lambda: len(received) > before, 8000
            )
            results["frame_adjust_uses_new_region"] = controller.region == new_region
            # 设置里关闭/开启捕获框
            controller.config.set("reader.show_frame", False)
            controller.apply_config()
            _pump(100)
            results["frame_setting_hides"] = not controller.frame_visible
            controller.config.set("reader.show_frame", True)
            controller.apply_config()
            _pump(100)
            results["frame_setting_shows"] = controller.frame_visible
            # 捕获框右键菜单（重新框选 / 隐藏 / 关闭）
            menu, act_reselect, act_hide, act_close = frame._build_context_menu()
            results["frame_context_menu"] = (
                menu is not None
                and act_reselect.text() == "重新框选捕获区域"
                and act_hide.text() == "隐藏捕获框"
                and act_close.text() == "关闭阅读模式"
            )
            menu.deleteLater()
            # 暂停状态同步到捕获框
            controller._on_paused(True)
            _pump(60)
            results["frame_paused_state"] = frame.paused is True
            controller._on_paused(False)
            _pump(60)
            results["frame_resume_state"] = frame.paused is False
            # 暂停中调整捕获框：保持暂停、不误报“等待画面稳定”
            controller._on_paused(True)
            controller._on_frame_adjusting(True)
            paused_region = QtCore.QRect(70, 70, 360, 280)
            frame.set_region(paused_region)
            controller._on_frame_region_changed(paused_region)
            controller._on_frame_adjusting(False)
            _pump(80)
            results["frame_paused_adjust_keeps_pause"] = (
                not controller._timer.isActive()
                and frame.paused
                and "已暂停" in panel.status_label.text()
            )
            controller._on_paused(False)
            _pump(60)
    finally:
        controller.stop()
        controller.shutdown()
        app.quit()

    for name, ok in results.items():
        print(f"[{'OK' if ok else 'FAIL'}] {name}")
    success = all(results.values())
    print("READER_UI_TEST_PASS" if success else "READER_UI_TEST_FAIL")
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
