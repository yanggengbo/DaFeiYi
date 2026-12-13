"""开发辅助：在真实桌面上验证阅读模式捕获框的点击穿透与拖动。

会临时创建两个测试窗口并模拟鼠标（约 3 秒），结束后恢复鼠标位置；
点击只落在测试窗口上，不会点到其它程序。

用法：.venv\\Scripts\\python.exe scripts\\test_frame_clickthrough.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6 import QtWidgets  # noqa: E402

from app.reader.frame_probe import run_frame_probe  # noqa: E402


def main() -> int:
    app = QtWidgets.QApplication(sys.argv[:1])
    result = run_frame_probe(app)
    checks = result.get("checks") or {}
    for name, ok in checks.items():
        print(f"[{'OK' if ok else 'FAIL'}] {name}")
    if result.get("details"):
        print(f"[DETAIL] {result['details']}")
    print(result.get("message", ""))
    app.quit()
    passed = bool(result.get("pass"))
    print(
        "CAPTURE_FRAME_CLICKTHROUGH_PASS"
        if passed
        else "CAPTURE_FRAME_CLICKTHROUGH_FAIL"
    )
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
