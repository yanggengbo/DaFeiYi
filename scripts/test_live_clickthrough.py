"""开发辅助：在真实桌面验证直播字幕窗的点击穿透/编辑模式。

只点击本脚本创建的测试窗口，结束后恢复鼠标位置。
用法：.venv\\Scripts\\python.exe scripts\\test_live_clickthrough.py
"""
from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from app.live.subtitle_window import SubtitleWindow  # noqa: E402
from app.reader.frame_probe import (  # noqa: E402
    _ProbeTarget,
    _click,
    _cursor_pos,
    _ex_style,
    _left_down,
    _left_up,
    _move_to,
    _pump,
    _restore_cursor,
)

WS_EX_TRANSPARENT = 0x20


class _ProbeSubtitle(SubtitleWindow):
    def __init__(self):
        super().__init__(locked=True)
        self.press_count = 0
        self.release_count = 0

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        self.press_count += 1
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        self.release_count += 1
        super().mouseReleaseEvent(event)


def main() -> int:
    app = QtWidgets.QApplication(sys.argv[:1])
    checks: dict[str, bool] = {}
    details: dict[str, object] = {}
    screen = QtGui.QGuiApplication.primaryScreen()
    if screen is None:
        print("NO_SCREEN")
        return 1
    avail = screen.availableGeometry()
    saved_cursor = _cursor_pos()
    target = _ProbeTarget()
    window = _ProbeSubtitle()
    try:
        geo = QtCore.QRect(
            avail.left() + 160,
            avail.top() + 220,
            min(1000, avail.width() - 320),
            168,
        )
        target.setGeometry(
            QtCore.QRect(
                geo.left() - 40,
                geo.top() - 80,
                geo.width() + 80,
                geo.height() + 160,
            )
        )
        target.setStyleSheet("background: #eef2f8; border: 3px solid #d05050;")
        target.show()
        target.raise_()
        window.setGeometry(geo)
        window.push(
            "こんにちは、今日もライブ配信を見てくれてありがとう！",
            "大家好，感谢今天也来看直播！",
        )
        window.set_status("点击穿透测试", "listening")
        window.show()
        window.raise_()
        _pump(app, 500)

        checks["window_visible"] = window.isVisible()
        try:
            exstyle = _ex_style(int(window.winId()))
            details["exstyle_locked"] = hex(exstyle)
            checks["locked_transparent"] = bool(exstyle & WS_EX_TRANSPARENT)
        except Exception:  # noqa: BLE001
            checks["locked_transparent"] = False

        center = geo.center()
        target_before = target.hits
        subtitle_before = window.press_count
        _click(center)
        _pump(app, 260)
        checks["locked_click_passes_to_target"] = target.hits > target_before
        checks["locked_click_not_captured"] = window.press_count == subtitle_before

        # 解锁 → 整窗可交互
        window.set_locked(False)
        _pump(app, 300)
        try:
            exstyle = _ex_style(int(window.winId()))
            details["exstyle_editing"] = hex(exstyle)
            checks["editing_not_transparent"] = not bool(exstyle & WS_EX_TRANSPARENT)
        except Exception:  # noqa: BLE001
            checks["editing_not_transparent"] = False
        window.raise_()
        _pump(app, 150)
        target_before = target.hits
        subtitle_before = window.press_count
        _click(center)
        _pump(app, 220)
        checks["editing_click_captured"] = window.press_count > subtitle_before
        checks["editing_click_not_through"] = target.hits == target_before

        # 拖动移动
        before_geo = QtCore.QRect(window.geometry())
        start = window.geometry().center()
        _move_to(start)
        _left_down()
        _pump(app, 100)
        delta = QtCore.QPoint(70, -30)
        _move_to(start + delta)
        _pump(app, 180)
        _left_up()
        _pump(app, 220)
        checks["editing_drag_moves"] = window.geometry().topLeft() == before_geo.topLeft() + delta
        details["geometry"] = [
            window.geometry().x(),
            window.geometry().y(),
            window.geometry().width(),
            window.geometry().height(),
        ]

        # 重新锁定 → 点击再次穿透
        window.set_locked(True)
        _pump(app, 300)
        window.raise_()
        _pump(app, 150)
        target_before = target.hits
        subtitle_before = window.press_count
        _click(window.geometry().center())
        _pump(app, 240)
        checks["relocked_click_passes"] = target.hits > target_before
        checks["relocked_click_not_captured"] = window.press_count == subtitle_before
        try:
            exstyle = _ex_style(int(window.winId()))
            checks["relocked_transparent"] = bool(exstyle & WS_EX_TRANSPARENT)
        except Exception:  # noqa: BLE001
            checks["relocked_transparent"] = False
    finally:
        _restore_cursor(saved_cursor)
        try:
            window.close()
            target.close()
        except RuntimeError:
            pass
        _pump(app, 150)

    for name, ok in checks.items():
        print(f"[{'OK' if ok else 'FAIL'}] {name}")
    if details:
        print(f"[DETAIL] {details}")
    passed = bool(checks) and all(checks.values())
    print("LIVE_CLICKTHROUGH_PASS" if passed else "LIVE_CLICKTHROUGH_FAIL")
    app.quit()
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
