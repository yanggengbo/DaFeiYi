"""翻译结果弹窗：无边框、可拖动/缩放、置顶、可复制、可重试、可切换语言方向。"""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from .. import langs

_QUALITY_HINT = (
    "提示：默认免费引擎（MyMemory）无上下文、按短段落翻译，长文质量有限。\n"
    "可在「设置 → 翻译引擎」启用 DeepSeek / Ollama 等 OpenAI 兼容引擎，"
    "并上移为首选，译文会更自然。"
)

_QSS = """
QWidget#card { background: transparent; }
QLabel#title { color:#e8eefc; font-size:15px; font-weight:600; }
QLabel#section { color:#8fa3c8; font-size:11px; padding-top:2px; }
QLabel#arrow { color:#6f83a6; font-size:13px; }
QLabel#status { color:#8fa3c8; font-size:11px; }
QLabel#status[state="error"] { color:#ff9292; }
QLabel#status[state="ok"] { color:#7fd1a3; }
QLabel#thumbnail { border:1px solid #2b3852; border-radius:6px; background:#10151f; }
QPlainTextEdit { background:#121824; border:1px solid #26324a; border-radius:8px;
    color:#dbe4f5; font-size:13px; padding:6px; selection-background-color:#2f6feb; }
QPlainTextEdit#translation { color:#f4f8ff; font-size:14px; }
QComboBox { background:#121824; border:1px solid #26324a; border-radius:6px;
    color:#dbe4f5; padding:3px 8px; min-height:22px; }
QComboBox::drop-down { border:none; width:18px; }
QComboBox QAbstractItemView { background:#1b2333; color:#dbe4f5;
    selection-background-color:#2f6feb; outline:none; }
QPushButton { background:#232e44; border:1px solid #31405e; border-radius:7px;
    color:#dbe4f5; padding:5px 12px; font-size:12px; }
QPushButton:hover { background:#2b3a56; }
QPushButton:disabled { color:#5c6b85; background:#1b2434; }
QPushButton#primary { background:#2f6feb; border-color:#2f6feb; color:#ffffff; }
QPushButton#primary:hover { background:#3d7df5; }
QPushButton#close { background:transparent; border:none; color:#8fa3c8;
    font-size:15px; padding:2px 8px; }
QPushButton#close:hover { color:#ff7b7b; }
QSizeGrip { width: 14px; height: 14px; background: transparent; }
QScrollBar:vertical { background:transparent; width:8px; margin:2px; }
QScrollBar::handle:vertical { background:#33415e; border-radius:4px; min-height:20px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
QScrollBar:horizontal { background:transparent; height:8px; margin:2px; }
QScrollBar::handle:horizontal { background:#33415e; border-radius:4px; min-width:20px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width:0; }
"""


class _DragArea(QtWidgets.QWidget):
    """标题栏拖拽区：按住移动窗口，双击放大/还原。"""

    def __init__(self, parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        self.setCursor(QtCore.Qt.CursorShape.OpenHandCursor)
        self.setToolTip("按住拖动窗口；双击放大/还原")
        self._layout = QtWidgets.QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)
        self._press_global: QtCore.QPoint | None = None
        self._window_origin: QtCore.QPoint | None = None

    def addWidget(self, widget: QtWidgets.QWidget, stretch: int = 0) -> None:
        self._layout.addWidget(widget, stretch)

    def addStretch(self, stretch: int = 1) -> None:
        self._layout.addStretch(stretch)

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            self._window_origin = self.window().pos()
            self.setCursor(QtCore.Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if (
            self._press_global is not None
            and self._window_origin is not None
            and event.buttons() & QtCore.Qt.MouseButton.LeftButton
        ):
            delta = event.globalPosition().toPoint() - self._press_global
            self.window().move(self._window_origin + delta)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._press_global = None
            self._window_origin = None
            self.setCursor(QtCore.Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            window = self.window()
            toggle = getattr(window, "toggle_expanded", None)
            if callable(toggle):
                toggle()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class _ResizeGrip(QtWidgets.QWidget):
    """右下角缩放控件（自定义实现，确保无边框窗口可用）。"""

    def __init__(self, parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("resizeGrip")
        self.setFixedSize(20, 20)
        self.setCursor(QtCore.Qt.CursorShape.SizeFDiagCursor)
        self.setToolTip("拖动调整窗口大小")
        self._press_global: QtCore.QPoint | None = None
        self._start_size: QtCore.QSize | None = None

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setPen(QtGui.QPen(QtGui.QColor("#5f7396"), 1.2))
        for offset in (4, 8, 12):
            painter.drawLine(
                QtCore.QPoint(self.width() - offset, self.height() - 2),
                QtCore.QPoint(self.width() - 2, self.height() - offset),
            )

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            self._start_size = self.window().size()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if (
            self._press_global is not None
            and self._start_size is not None
            and event.buttons() & QtCore.Qt.MouseButton.LeftButton
        ):
            delta = event.globalPosition().toPoint() - self._press_global
            minimum = self.window().minimumSize()
            width = max(minimum.width(), self._start_size.width() + delta.x())
            height = max(minimum.height(), self._start_size.height() + delta.y())
            self.window().resize(width, height)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._press_global = None
            self._start_size = None
            event.accept()
            return
        super().mouseReleaseEvent(event)


class ResultPopup(QtWidgets.QWidget):
    """翻译结果卡片。"""

    retry_requested = QtCore.Signal()
    direction_changed = QtCore.Signal(str, str)  # (src, dst)
    settings_requested = QtCore.Signal()
    speak_requested = QtCore.Signal(str, str)  # 待朗读文本, 语言
    stop_speak_requested = QtCore.Signal()
    closed = QtCore.Signal()

    def __init__(
        self,
        *,
        mode_label: str,
        source_text: str,
        src: str,
        dst: str,
        mode_key: str = "",
        thumbnail: QtGui.QPixmap | None = None,
        width: int = 620,
        height: int = 500,
        tts_available: bool = False,
        parent: QtWidgets.QWidget | None = None,
    ):
        super().__init__(None)
        self.mode_key = mode_key
        self.setWindowFlags(
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
            | QtCore.Qt.WindowType.Tool
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle(f"大肥译 - {mode_label}")
        self._mode_label = mode_label
        self._translated = ""
        self._tts_available = tts_available
        self._speaking = False
        self._src = src
        self._dst = dst
        self._initializing = True
        self._default_width = max(520, int(width))
        self._default_height = max(360, int(height))
        self._expanded = False
        self._normal_geometry: QtCore.QRect | None = None
        self.setMinimumSize(520, 360)
        self._build_ui(source_text, thumbnail)
        self._initializing = False
        self.setStyleSheet(_QSS)
        self.resize(self._default_width, self._default_height)

    # ---------- UI ----------
    def _build_ui(self, source_text: str, thumbnail: QtGui.QPixmap | None) -> None:
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(1, 1, 1, 1)
        card = QtWidgets.QWidget(self)
        card.setObjectName("card")
        root.addWidget(card)
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(18, 14, 18, 10)
        layout.setSpacing(8)

        header = QtWidgets.QHBoxLayout()
        header.setSpacing(8)
        drag_area = _DragArea(card)
        self.title_label = QtWidgets.QLabel(self._mode_label, drag_area)
        self.title_label.setObjectName("title")
        self.title_label.setAttribute(
            QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        drag_area.addWidget(self.title_label)
        drag_area.addStretch(1)
        header.addWidget(drag_area, 1)

        self.src_combo = QtWidgets.QComboBox(card)
        self.src_combo.setToolTip("源语言")
        self._fill_language_combo(self.src_combo, langs.source_languages(), self._src)
        header.addWidget(self.src_combo)
        arrow = QtWidgets.QLabel("→", card)
        arrow.setObjectName("arrow")
        header.addWidget(arrow)
        self.dst_combo = QtWidgets.QComboBox(card)
        self.dst_combo.setToolTip("目标语言")
        self._fill_language_combo(self.dst_combo, langs.target_languages(), self._dst)
        header.addWidget(self.dst_combo)

        close_button = QtWidgets.QPushButton("✕", card)
        close_button.setObjectName("close")
        close_button.setToolTip("关闭（Esc）")
        close_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        close_button.clicked.connect(self.close)
        header.addWidget(close_button)
        layout.addLayout(header)

        if thumbnail is not None and not thumbnail.isNull():
            thumb = QtWidgets.QLabel(card)
            thumb.setObjectName("thumbnail")
            scaled = thumbnail.scaled(
                QtCore.QSize(240, 84),
                QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                QtCore.Qt.TransformationMode.SmoothTransformation,
            )
            thumb.setPixmap(scaled)
            thumb.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            thumb.setFixedHeight(min(scaled.height() + 6, 90))
            layout.addWidget(thumb)

        source_label = QtWidgets.QLabel("原文（已自动整理换行/标记）", card)
        source_label.setObjectName("section")
        layout.addWidget(source_label)
        self.source_view = QtWidgets.QPlainTextEdit(source_text, card)
        self.source_view.setReadOnly(True)
        self.source_view.setMinimumHeight(64)
        self.source_view.setVerticalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.source_view.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )
        layout.addWidget(self.source_view, 1)

        translation_label = QtWidgets.QLabel("译文", card)
        translation_label.setObjectName("section")
        layout.addWidget(translation_label)
        self.translation_view = QtWidgets.QPlainTextEdit(card)
        self.translation_view.setObjectName("translation")
        self.translation_view.setReadOnly(True)
        self.translation_view.setMinimumHeight(140)
        self.translation_view.setPlaceholderText("正在翻译…")
        self.translation_view.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )
        layout.addWidget(self.translation_view, 2)

        self.status_label = QtWidgets.QLabel("准备中…", card)
        self.status_label.setObjectName("status")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        footer = QtWidgets.QHBoxLayout()
        footer.setSpacing(6)
        footer.addStretch(1)
        self.copy_source_button = QtWidgets.QPushButton("复制原文", card)
        self.copy_source_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.copy_source_button.clicked.connect(self._on_copy_source)
        footer.addWidget(self.copy_source_button)
        self.retry_button = QtWidgets.QPushButton("重试", card)
        self.retry_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.retry_button.clicked.connect(self._on_retry)
        self.retry_button.setEnabled(False)
        footer.addWidget(self.retry_button)
        self.speak_button = QtWidgets.QPushButton("朗读", card)
        self.speak_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.speak_button.setToolTip("朗读译文（Windows 本机语音）")
        self.speak_button.clicked.connect(self._on_speak_toggle)
        self.speak_button.setEnabled(False)
        self.speak_button.setVisible(self._tts_available)
        footer.addWidget(self.speak_button)
        self.copy_button = QtWidgets.QPushButton("复制译文", card)
        self.copy_button.setObjectName("primary")
        self.copy_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.copy_button.clicked.connect(self._on_copy)
        self.copy_button.setEnabled(False)
        footer.addWidget(self.copy_button)
        self.settings_button = QtWidgets.QPushButton("设置", card)
        self.settings_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.settings_button.clicked.connect(self.settings_requested.emit)
        footer.addWidget(self.settings_button)
        grip = _ResizeGrip(card)
        grip.setToolTip("拖动调整窗口大小")
        footer.addWidget(grip, 0, QtCore.Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(footer)

        self.src_combo.currentIndexChanged.connect(self._on_direction_changed)
        self.dst_combo.currentIndexChanged.connect(self._on_direction_changed)

    @staticmethod
    def _fill_language_combo(combo: QtWidgets.QComboBox, codes: list[str], current: str) -> None:
        combo.clear()
        for code in codes:
            combo.addItem(langs.language_name(code), code)
            combo.setItemData(
                combo.count() - 1, langs.display_label(code), QtCore.Qt.ItemDataRole.ToolTipRole
            )
        index = combo.findData(current)
        if index >= 0:
            combo.setCurrentIndex(index)

    # ---------- 状态更新 ----------
    def current_direction(self) -> tuple[str, str]:
        src = self.src_combo.currentData() or self._src
        dst = self.dst_combo.currentData() or self._dst
        return str(src), str(dst)

    def set_direction(self, src: str, dst: str) -> None:
        self._src, self._dst = src, dst
        self._initializing = True
        for combo, value in ((self.src_combo, src), (self.dst_combo, dst)):
            index = combo.findData(value)
            if index >= 0:
                combo.setCurrentIndex(index)
        self._initializing = False

    def set_source_text(self, text: str) -> None:
        self.source_view.setPlainText(text or "")

    def set_stage(self, text: str) -> None:
        self._set_status(text, "busy")
        self.set_speaking(False)
        self.copy_button.setEnabled(bool(self._translated))
        self.retry_button.setEnabled(False)
        self.speak_button.setEnabled(False)

    def set_result(self, translated: str, engine: str, elapsed: float | None = None) -> None:
        self._translated = translated
        self.translation_view.setPlainText(translated)
        status = engine
        if elapsed is not None:
            status = f"{engine} · {elapsed:.1f}s"
        self._set_status(status, "ok")
        self.status_label.setToolTip(status + "\n\n" + _QUALITY_HINT)
        self.copy_button.setEnabled(True)
        self.retry_button.setEnabled(True)
        self.set_speaking(False)
        self.speak_button.setEnabled(True)

    def set_error(self, message: str) -> None:
        self._translated = ""
        self.translation_view.setPlainText("")
        self.translation_view.setPlaceholderText("翻译失败")
        self._set_status(message, "error")
        self.copy_button.setEnabled(False)
        self.retry_button.setEnabled(True)
        self.set_speaking(False)
        self.speak_button.setEnabled(False)

    def set_speaking(self, speaking: bool) -> None:
        """更新朗读按钮状态（由主程序收到 TtsController 信号后调用）。"""
        self._speaking = bool(speaking)
        if not self._tts_available:
            return
        self.speak_button.setText("停止" if self._speaking else "朗读")
        self.speak_button.setToolTip(
            "停止当前朗读" if self._speaking else "朗读译文（Windows 本机语音）"
        )

    def _set_status(self, text: str, state: str) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text)
        self.status_label.setProperty("state", state)
        style = self.status_label.style()
        style.unpolish(self.status_label)
        style.polish(self.status_label)

    # ---------- 动作 ----------
    def _on_direction_changed(self) -> None:
        if self._initializing:
            return
        src, dst = self.current_direction()
        if (src, dst) == (self._src, self._dst):
            return
        self._src, self._dst = src, dst
        self.direction_changed.emit(src, dst)

    def _on_retry(self) -> None:
        self.set_stage("正在重新翻译…")
        self.retry_requested.emit()

    def _on_speak_toggle(self) -> None:
        if self._speaking:
            self.stop_speak_requested.emit()
            return
        if self._translated:
            self.speak_requested.emit(self._translated, self.current_direction()[1])

    def _on_copy(self) -> None:
        text = self._translated or self.translation_view.toPlainText()
        if not text:
            return
        QtWidgets.QApplication.clipboard().setText(text)
        self._set_status("已复制译文到剪贴板", "ok")

    def _on_copy_source(self) -> None:
        text = self.source_view.toPlainText()
        if not text:
            return
        QtWidgets.QApplication.clipboard().setText(text)
        self._set_status("已复制原文到剪贴板", "ok")

    # ---------- 窗口 ----------
    def toggle_expanded(self) -> None:
        """双击标题栏：放大到屏幕大部分区域 / 还原。"""
        screen = QtGui.QGuiApplication.screenAt(self.frameGeometry().center())
        if screen is None:
            screen = QtGui.QGuiApplication.primaryScreen()
        available = screen.availableGeometry()
        if self._expanded:
            if self._normal_geometry is not None:
                self.setGeometry(self._normal_geometry)
            self._expanded = False
            return
        self._normal_geometry = self.geometry()
        target = available.adjusted(
            max(20, int(available.width() * 0.06)),
            max(20, int(available.height() * 0.06)),
            -max(20, int(available.width() * 0.06)),
            -max(20, int(available.height() * 0.06)),
        )
        self.setGeometry(target)
        self._expanded = True

    def show_at(self, anchor: QtCore.QPoint) -> None:
        self.resize(self._default_width, self._default_height)
        screen = QtGui.QGuiApplication.screenAt(anchor) or QtGui.QGuiApplication.primaryScreen()
        available = screen.availableGeometry()
        width = min(self.width(), available.width() - 40)
        height = min(self.height(), available.height() - 60)
        self.resize(max(520, width), max(360, height))
        margin = 18
        pos = QtCore.QPoint(anchor.x() + margin, anchor.y() + margin)
        if pos.x() + self.width() > available.right() - 8:
            pos.setX(anchor.x() - self.width() - margin)
        if pos.y() + self.height() > available.bottom() - 8:
            pos.setY(anchor.y() - self.height() - margin)
        pos.setX(max(available.left() + 8, min(pos.x(), available.right() - self.width() - 8)))
        pos.setY(max(available.top() + 8, min(pos.y(), available.bottom() - self.height() - 8)))
        self.move(pos)
        self.show()
        self.raise_()
        self.activateWindow()

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:  # noqa: N802
        if event.key() == QtCore.Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:  # noqa: N802
        self.closed.emit()
        super().closeEvent(event)

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        rect = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QtGui.QPainterPath()
        path.addRoundedRect(rect, 12, 12)
        painter.fillPath(path, QtGui.QColor("#1a2232"))
        painter.setPen(QtGui.QPen(QtGui.QColor("#33415e"), 1))
        painter.drawPath(path)
