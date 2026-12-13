"""开发辅助：在真实桌面渲染阅读模式面板截图（docs/reader_panel.png）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6 import QtCore, QtWidgets  # noqa: E402

from app.reader.panel import ReaderPanel  # noqa: E402
from app.style import APP_QSS  # noqa: E402


def main() -> int:
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setStyleSheet(APP_QSS)
    panel = ReaderPanel(keep_entries=10, tts_available=True)
    panel.setGeometry(120, 120, 430, 620)
    panel.add_entry(
        1,
        {
            "source": "The hero walks into the forest and finds an old map.",
            "translated": "主角走进森林，发现了一张古老的地图。",
            "engine": "DeepSeek",
        },
    )
    panel.add_entry(
        2,
        {
            "source": "A dragon appears above the castle at midnight.",
            "translated": "午夜时分，一条龙出现在城堡上空。",
            "engine": "DeepSeek",
        },
    )
    panel.add_entry(
        3,
        {
            "source": "Everyone returns home when the sun rises.",
            "translated": "太阳升起时，大家都回到了家。",
            "engine": "MyMemory（免费）",
        },
    )
    panel.set_status("已翻译第 3 段（MyMemory（免费））")
    panel.show()

    def grab() -> None:
        docs = ROOT / "docs"
        docs.mkdir(exist_ok=True)
        path = docs / "reader_panel.png"
        panel.grab().save(str(path))
        print(f"[READER_PANEL_SHOT] {path}")
        panel.close()
        app.quit()

    QtCore.QTimer.singleShot(500, grab)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
