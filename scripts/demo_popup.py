"""开发辅助：渲染新版可拖动/缩放弹窗的截图，并验证放大/还原。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6 import QtCore, QtWidgets  # noqa: E402

from app.core.popup import ResultPopup  # noqa: E402
from app.style import APP_QSS  # noqa: E402

SOURCE = (
    "Every morning, the lighthouse keeper walked down to the beach. "
    "He carried a lantern and a small notebook, and wrote down the color of the sea.\n\n"
    "One day, a young sailor came to the harbor with a question about last winter’s storm."
)
TRANSLATED = (
    "每天清晨，守塔人都会走到海边。他提着一盏灯，带着一本小小的笔记本，"
    "记下当天大海的颜色。\n\n"
    "有一天，一位年轻水手来到港口，向他打听去年冬天那场风暴的事。"
)


def main() -> int:
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setStyleSheet(APP_QSS)
    docs = ROOT / "docs"
    docs.mkdir(exist_ok=True)
    popup = ResultPopup(
        mode_label="划词翻译",
        mode_key="selection",
        source_text=SOURCE,
        src="en",
        dst="zh-CN",
        width=640,
        height=520,
        tts_available=True,
    )
    popup.set_result(TRANSLATED, "示例译文", 1.2)
    screen = QtWidgets.QApplication.primaryScreen().availableGeometry()
    popup.show_at(screen.center())
    normal_size = popup.size()

    def grab_normal() -> None:
        path = docs / "demo_popup.png"
        popup.grab().save(str(path))
        print(f"[POPUP] {path} size={popup.width()}x{popup.height()}")
        print(f"[SIZE_GRIP] {popup.findChild(QtWidgets.QWidget, 'resizeGrip') is not None}")
        popup.toggle_expanded()
        QtCore.QTimer.singleShot(350, grab_expanded)

    def grab_expanded() -> None:
        expanded = popup.size()
        print(f"[EXPANDED] {expanded.width()}x{expanded.height()}")
        path = docs / "demo_popup_expanded.png"
        popup.grab().save(str(path))
        print(f"[POPUP_EXPANDED] {path}")
        popup.toggle_expanded()
        restored = popup.size()
        print(f"[RESTORED] {restored.width()}x{restored.height()}")
        ok = (
            expanded.width() > normal_size.width()
            and expanded.height() > normal_size.height()
            and abs(restored.width() - normal_size.width()) <= 2
        )
        print("POPUP_LAYOUT_TEST_PASS" if ok else "POPUP_LAYOUT_TEST_FAIL")
        popup.close()
        app.quit()

    QtCore.QTimer.singleShot(700, grab_normal)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
