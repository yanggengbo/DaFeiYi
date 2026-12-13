"""生成 docs/live_subtitle.png：模拟直播画面 + 真实字幕窗渲染。

只用于文档展示，不采集音频。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from app.style import APP_QSS  # noqa: E402
from app.live.subtitle_window import SubtitleWindow  # noqa: E402


def _background(width: int = 1600, height: int = 900) -> QtGui.QImage:
    image = QtGui.QImage(width, height, QtGui.QImage.Format.Format_RGB32)
    image.fill(QtGui.QColor("#0d1420"))
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    gradient = QtGui.QLinearGradient(0, 0, 0, height)
    gradient.setColorAt(0.0, QtGui.QColor("#1b2a44"))
    gradient.setColorAt(0.55, QtGui.QColor("#101827"))
    gradient.setColorAt(1.0, QtGui.QColor("#080b12"))
    painter.fillRect(image.rect(), gradient)

    # 视频画面占位
    video = QtCore.QRectF(44, 92, 1180, 650)
    painter.setPen(QtCore.Qt.PenStyle.NoPen)
    painter.setBrush(QtGui.QColor("#0a101a"))
    painter.drawRoundedRect(video, 18, 18)
    inner = QtGui.QLinearGradient(video.topLeft(), video.bottomRight())
    inner.setColorAt(0.0, QtGui.QColor("#2b3b59"))
    inner.setColorAt(1.0, QtGui.QColor("#111a2a"))
    painter.setBrush(inner)
    painter.drawRoundedRect(video.adjusted(6, 6, -6, -6), 14, 14)

    # 抽象的主播/游戏画面
    painter.setBrush(QtGui.QColor(70, 120, 190, 80))
    painter.drawEllipse(QtCore.QPointF(420, 420), 170, 170)
    painter.setBrush(QtGui.QColor(120, 200, 230, 55))
    painter.drawEllipse(QtCore.QPointF(760, 360), 230, 130)
    painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 26), 2))
    for i in range(6):
        painter.drawLine(90, 180 + i * 80, 1160, 150 + i * 80)

    # 顶部直播条
    painter.setPen(QtCore.Qt.PenStyle.NoPen)
    painter.setBrush(QtGui.QColor("#e5484d"))
    painter.drawRoundedRect(QtCore.QRectF(64, 120, 86, 34), 17, 17)
    font = QtGui.QFont("Microsoft YaHei UI")
    font.setPixelSize(18)
    font.setWeight(QtGui.QFont.Weight.DemiBold)
    painter.setFont(font)
    painter.setPen(QtGui.QColor("#ffffff"))
    painter.drawText(QtCore.QRectF(64, 120, 86, 34), QtCore.Qt.AlignmentFlag.AlignCenter, "LIVE")
    painter.setPen(QtGui.QColor("#e8f1ff"))
    font.setPixelSize(24)
    painter.setFont(font)
    painter.drawText(QtCore.QRectF(170, 116, 700, 40), QtCore.Qt.AlignmentFlag.AlignVCenter, "日语直播 · 游戏实况")
    font.setPixelSize(16)
    painter.setFont(font)
    painter.setPen(QtGui.QColor("#9fb0c9"))
    painter.drawText(
        QtCore.QRectF(170, 150, 700, 26),
        QtCore.Qt.AlignmentFlag.AlignVCenter,
        "大肥译 · 实时中文字幕演示",
    )

    # 右侧聊天
    painter.setBrush(QtGui.QColor(16, 24, 38, 230))
    painter.setPen(QtGui.QPen(QtGui.QColor(42, 55, 82), 1))
    chat = QtCore.QRectF(1252, 92, 304, 650)
    painter.drawRoundedRect(chat, 14, 14)
    font.setPixelSize(14)
    painter.setFont(font)
    for i, text in enumerate(
        ["こんにちは！", "このゲーム面白い", "字幕ありがとう", "うまい！", "また来ます"]
    ):
        y = 120 + i * 72
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QColor("#1b2740"))
        painter.drawRoundedRect(QtCore.QRectF(1272, y, 264, 48), 9, 9)
        painter.setPen(QtGui.QColor("#b9c8dd"))
        painter.drawText(
            QtCore.QRectF(1286, y + 4, 236, 40),
            QtCore.Qt.AlignmentFlag.AlignVCenter,
            text,
        )
    painter.end()
    return image


def main() -> int:
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setStyleSheet(APP_QSS)
    canvas = _background()
    window = SubtitleWindow(
        font_size=26,
        opacity=0.78,
        show_source=True,
        show_previous=True,
        locked=True,
    )
    window.resize(1400, 168)
    window.push(
        "このゲーム、本当に面白いですね。",
        "这个游戏真的很有意思呢。",
        "OpenAI 兼容（DeepSeek）",
        2.4,
    )
    window.push(
        "今日もライブ配信を見てくれてありがとうございます！",
        "感谢大家今天也来看直播！",
        "OpenAI 兼容（DeepSeek）",
        2.1,
    )
    window.set_status("正在听声音…", "listening")
    window.show()
    QtWidgets.QApplication.processEvents()
    pix = window.grab()
    window.hide()
    painter = QtGui.QPainter(canvas)
    painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
    target = QtCore.QRect(100, 700, 1400, 168)
    painter.drawPixmap(target, pix)
    painter.end()
    out = ROOT / "docs" / "live_subtitle.png"
    canvas.save(str(out))
    print(f"LIVE_SCREENSHOT={out}")
    window.close()
    app.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
