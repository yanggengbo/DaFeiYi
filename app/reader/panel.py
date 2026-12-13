"""阅读模式浮窗：持续显示自动翻译结果，提供暂停、重新框选、朗读和复制。"""
from __future__ import annotations

import time

from PySide6 import QtCore, QtGui, QtWidgets


def _close_icon(color: str = "#dbe4f5") -> QtGui.QIcon:
    """自绘关闭图标，避免不同字体下 ``×`` 显示不出来。"""
    pixmap = QtGui.QPixmap(16, 16)
    pixmap.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    pen = QtGui.QPen(QtGui.QColor(color), 1.8)
    pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.drawLine(4, 4, 12, 12)
    painter.drawLine(12, 4, 4, 12)
    painter.end()
    return QtGui.QIcon(pixmap)


class ReaderEntry(QtWidgets.QFrame):
    """一条阅读翻译结果：译文为主，可展开查看 OCR 原文。"""

    def __init__(self, index: int, result: dict, parent=None):
        super().__init__(parent)
        self.setObjectName("readerEntry")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        meta_row = QtWidgets.QHBoxLayout()
        meta_row.setSpacing(6)
        engine = str(result.get("engine") or "")
        stamp = time.strftime("%H:%M:%S")
        meta = QtWidgets.QLabel(f"第 {index} 段 · {engine} · {stamp}")
        meta.setObjectName("readerMeta")
        meta_row.addWidget(meta, 1)
        self.source_button = QtWidgets.QToolButton()
        self.source_button.setObjectName("readerLink")
        self.source_button.setText("原文")
        self.source_button.setCheckable(True)
        self.source_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        meta_row.addWidget(self.source_button)
        layout.addLayout(meta_row)

        self.source_label = QtWidgets.QLabel(str(result.get("source") or ""))
        self.source_label.setObjectName("readerSource")
        self.source_label.setWordWrap(True)
        self.source_label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.source_label.setVisible(False)
        layout.addWidget(self.source_label)
        self.source_button.toggled.connect(self.source_label.setVisible)

        translation = QtWidgets.QLabel(str(result.get("translated") or ""))
        translation.setObjectName("readerTranslation")
        translation.setWordWrap(True)
        translation.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
        )
        translation.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Minimum,
        )
        layout.addWidget(translation)


class ReaderPanel(QtWidgets.QWidget):
    """不抢焦点、始终置顶的阅读翻译面板。"""

    close_requested = QtCore.Signal()
    reselect_requested = QtCore.Signal()
    frame_visibility_changed = QtCore.Signal(bool)
    paused_changed = QtCore.Signal(bool)
    order_changed = QtCore.Signal(bool)
    settings_requested = QtCore.Signal()
    speak_requested = QtCore.Signal()
    cleared = QtCore.Signal()
    geometry_changed = QtCore.Signal(QtCore.QRect)

    def __init__(
        self,
        *,
        keep_entries: int = 30,
        geometry: QtCore.QRect | None = None,
        tts_available: bool = True,
        auto_scroll: bool = True,
        newest_on_top: bool = False,
        frame_visible: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self._keep_entries = max(5, int(keep_entries))
        self._entries: list[ReaderEntry] = []
        self._results: list[dict] = []
        self._auto_scroll = bool(auto_scroll)
        self._newest_on_top = bool(newest_on_top)
        self._frame_visible = bool(frame_visible)
        self._drag_offset: QtCore.QPoint | None = None
        self._closing = False
        self.setWindowFlags(
            QtCore.Qt.WindowType.Tool
            | QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle("大肥译 阅读翻译")
        self._geometry_timer = QtCore.QTimer(self)
        self._geometry_timer.setSingleShot(True)
        self._geometry_timer.setInterval(500)
        self._geometry_timer.timeout.connect(self._emit_geometry)
        self._build_ui(tts_available)
        if geometry is not None and geometry.width() >= 320 and geometry.height() >= 300:
            self.setGeometry(geometry)
        else:
            self.resize(430, 600)

    # ------------------------------------------------------------------
    def _build_ui(self, tts_available: bool) -> None:
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame = QtWidgets.QFrame(self)
        frame.setObjectName("readerPanel")
        outer.addWidget(frame)
        layout = QtWidgets.QVBoxLayout(frame)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        title_row = QtWidgets.QHBoxLayout()
        title_row.setSpacing(6)
        self.title_label = QtWidgets.QLabel("阅读翻译 · 漫画/小说")
        self.title_label.setObjectName("readerTitle")
        title_row.addWidget(self.title_label, 1)
        self.frame_button = QtWidgets.QPushButton("捕获框")
        self.frame_button.setObjectName("readerFrameToggle")
        self.frame_button.setCheckable(True)
        self.frame_button.setChecked(self._frame_visible)
        self.frame_button.setFixedHeight(24)
        self.frame_button.setMinimumWidth(66)
        self.frame_button.setToolTip(
            "显示/隐藏屏幕上的蓝色捕获框。\n"
            "捕获框标出正在翻译的画面区域：框内可以直接点击/滚动，"
            "拖动蓝框边框可移动，拖四角可缩放。"
        )
        self.frame_button.toggled.connect(self._on_frame_toggled)
        title_row.addWidget(self.frame_button)
        close = QtWidgets.QPushButton()
        close.setObjectName("readerClose")
        close.setFixedSize(26, 26)
        close.setIcon(_close_icon())
        close.setIconSize(QtCore.QSize(14, 14))
        close.setToolTip("关闭阅读模式（Esc）")
        close.clicked.connect(self.close_requested.emit)
        title_row.addWidget(close)
        layout.addLayout(title_row)

        actions = QtWidgets.QHBoxLayout()
        actions.setSpacing(6)
        self.pause_button = QtWidgets.QPushButton("暂停")
        self.pause_button.setFixedWidth(58)
        self.pause_button.setToolTip("暂停自动检测，保留已翻译内容")
        self.pause_button.setCheckable(True)
        self.pause_button.toggled.connect(self._on_pause_toggled)
        actions.addWidget(self.pause_button)
        reselect = QtWidgets.QPushButton("框选")
        reselect.setFixedWidth(58)
        reselect.setToolTip("重新框选要监测的阅读区域")
        reselect.clicked.connect(self.reselect_requested.emit)
        actions.addWidget(reselect)
        settings = QtWidgets.QPushButton("设置")
        settings.setFixedWidth(58)
        settings.clicked.connect(self.settings_requested.emit)
        actions.addWidget(settings)
        self.order_button = QtWidgets.QPushButton("最新在下")
        self.order_button.setMinimumWidth(80)
        self.order_button.setCheckable(True)
        self.order_button.setChecked(self._newest_on_top)
        self.order_button.setText("最新在上" if self._newest_on_top else "最新在下")
        self.order_button.setToolTip(
            "切换译文顺序：\n"
            "· 最新在下（正序，默认）：新译文追加到底部\n"
            "· 最新在上（倒序）：新译文显示在最上面"
        )
        self.order_button.toggled.connect(self._on_order_toggled)
        actions.addWidget(self.order_button)
        actions.addStretch(1)
        layout.addLayout(actions)

        self.status_label = QtWidgets.QLabel("监测中：等待画面变化…")
        self.status_label.setObjectName("readerStatus")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(
            QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        container = QtWidgets.QWidget()
        self._entry_layout = QtWidgets.QVBoxLayout(container)
        self._entry_layout.setContentsMargins(0, 0, 4, 0)
        self._entry_layout.setSpacing(8)
        self._entry_layout.addStretch(1)
        self.scroll.setWidget(container)
        layout.addWidget(self.scroll, 1)

        footer = QtWidgets.QHBoxLayout()
        footer.setSpacing(6)
        self.speak_button = QtWidgets.QPushButton("朗读最新")
        self.speak_button.setEnabled(bool(tts_available))
        self.speak_button.setToolTip(
            "用「设置 → 朗读」的声线朗读最新一段译文" if tts_available else "没有可用的声线"
        )
        self.speak_button.clicked.connect(self.speak_requested.emit)
        footer.addWidget(self.speak_button)
        copy_button = QtWidgets.QPushButton("复制全部")
        copy_button.clicked.connect(self.copy_all)
        footer.addWidget(copy_button)
        clear_button = QtWidgets.QPushButton("清空")
        clear_button.clicked.connect(self.clear_entries)
        footer.addWidget(clear_button)
        footer.addStretch(1)
        grip = QtWidgets.QSizeGrip(frame)
        footer.addWidget(grip)
        layout.addLayout(footer)

        hint = QtWidgets.QLabel(
            "翻页/滚动后自动翻译；蓝框内可直接点击，拖蓝框边框可移动、拖四角可缩放。"
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

    # ------------------------------------------------------------------
    @property
    def entry_count(self) -> int:
        return len(self._results)

    def latest_result(self) -> dict | None:
        return self._results[-1] if self._results else None

    def set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def set_paused(self, paused: bool) -> None:
        self.pause_button.blockSignals(True)
        self.pause_button.setChecked(bool(paused))
        self.pause_button.setText("继续" if paused else "暂停")
        self.pause_button.blockSignals(False)

    @property
    def frame_visible(self) -> bool:
        return self._frame_visible

    def set_frame_visible(self, visible: bool) -> None:
        """同步「捕获框」按钮状态（不触发信号，避免与控制器来回调用）。"""
        visible = bool(visible)
        if visible == self._frame_visible:
            return
        self._frame_visible = visible
        self.frame_button.blockSignals(True)
        self.frame_button.setChecked(visible)
        self.frame_button.blockSignals(False)

    def _on_frame_toggled(self, checked: bool) -> None:
        self._frame_visible = bool(checked)
        self.frame_visibility_changed.emit(bool(checked))

    def set_keep_entries(self, keep: int) -> None:
        self._keep_entries = max(5, int(keep))
        while len(self._entries) > self._keep_entries:
            entry = self._entries.pop(0)
            self._results.pop(0)
            self._entry_layout.removeWidget(entry)
            entry.deleteLater()

    def set_auto_scroll(self, enabled: bool) -> None:
        """新译文出现时是否总是跳到最新内容。"""
        self._auto_scroll = bool(enabled)

    def set_newest_on_top(self, enabled: bool, *, scroll: bool = True) -> None:
        """切换译文顺序：True = 最新在上（倒序），False = 最新在下（正序）。"""
        enabled = bool(enabled)
        changed = enabled != self._newest_on_top
        self._newest_on_top = enabled
        self.order_button.blockSignals(True)
        self.order_button.setChecked(enabled)
        self.order_button.setText("最新在上" if enabled else "最新在下")
        self.order_button.blockSignals(False)
        if not changed:
            return
        self._rebuild_entries()
        if scroll and self._entries:
            newest = self._entries[-1]
            QtCore.QTimer.singleShot(0, lambda: self._scroll_to_newest(newest))

    @property
    def newest_on_top(self) -> bool:
        return self._newest_on_top

    def _on_order_toggled(self, checked: bool) -> None:
        self.set_newest_on_top(bool(checked))
        self.order_changed.emit(bool(checked))

    def _display_entries(self) -> list[ReaderEntry]:
        if self._newest_on_top:
            return list(reversed(self._entries))
        return list(self._entries)

    def _rebuild_entries(self) -> None:
        for entry in self._entries:
            self._entry_layout.removeWidget(entry)
        for index, entry in enumerate(self._display_entries()):
            self._entry_layout.insertWidget(index, entry)

    def add_entry(self, index: int, result: dict) -> None:
        """追加一条译文，并按当前顺序插入/滚动到最新内容。"""
        at_latest = self._at_latest_edge()
        entry = ReaderEntry(index, result)
        self._results.append(dict(result))
        self._entries.append(entry)
        if self._newest_on_top:
            self._entry_layout.insertWidget(0, entry)
        else:
            self._entry_layout.insertWidget(self._entry_layout.count() - 1, entry)
        while len(self._entries) > self._keep_entries:
            old = self._entries.pop(0)
            self._results.pop(0)
            self._entry_layout.removeWidget(old)
            old.deleteLater()
        if self._auto_scroll or at_latest:
            QtCore.QTimer.singleShot(0, lambda: self._scroll_to_newest(entry))

    def clear_entries(self) -> None:
        for entry in self._entries:
            self._entry_layout.removeWidget(entry)
            entry.deleteLater()
        self._entries.clear()
        self._results.clear()
        self.set_status("已清空，继续检测画面变化…")
        self.cleared.emit()

    def copy_all(self) -> int:
        if not self._results:
            self.set_status("还没有可复制的译文。")
            return 0
        lines = [
            f"【第 {index} 段】\n{item.get('translated', '')}"
            for index, item in enumerate(self._results, start=1)
        ]
        QtWidgets.QApplication.clipboard().setText("\n\n".join(lines))
        self.set_status(f"已复制 {len(lines)} 段译文到剪贴板。")
        return len(lines)

    def _at_latest_edge(self) -> bool:
        """当前是否停在“最新内容”那一端（正序看底部，倒序看顶部）。"""
        bar = self.scroll.verticalScrollBar()
        if self._newest_on_top:
            return bar.value() <= 12
        return bar.value() >= bar.maximum() - 12

    def _scroll_to_newest(self, entry: ReaderEntry, attempt: int = 0) -> None:
        """把最新一条完整显示；条目比窗口高时显示它的开头。"""
        try:
            height = entry.height()
        except RuntimeError:  # 条目已被删除（清空/裁剪）
            return
        if height <= 0:
            if attempt < 6:
                QtCore.QTimer.singleShot(
                    30, lambda: self._scroll_to_newest(entry, attempt + 1)
                )
            return
        bar = self.scroll.verticalScrollBar()
        if self._newest_on_top:
            bar.setValue(bar.minimum())
            return
        # 先强制容器完成布局，否则刚插入的条目位置/滚动范围可能还是旧值
        container = self.scroll.widget()
        try:
            layout = container.layout()
            if layout is not None:
                layout.activate()
        except (RuntimeError, AttributeError):
            pass
        viewport = self.scroll.viewport().height()
        if height <= viewport - 8:
            if bar.maximum() <= 0 and attempt < 3:
                # 内容还没撑开滚动条，稍后再试
                QtCore.QTimer.singleShot(
                    40, lambda: self._scroll_to_newest(entry, attempt + 1)
                )
                return
            bar.setValue(bar.maximum())
            return
        try:
            top = entry.mapTo(container, QtCore.QPoint(0, 0)).y()
        except RuntimeError:
            return
        if top <= 0 and attempt < 3:
            QtCore.QTimer.singleShot(
                40, lambda: self._scroll_to_newest(entry, attempt + 1)
            )
            return
        bar.setValue(max(bar.minimum(), min(bar.maximum(), top)))

    # ------------------------------------------------------------------
    def _on_pause_toggled(self, paused: bool) -> None:
        self.pause_button.setText("继续" if paused else "暂停")
        self.paused_changed.emit(bool(paused))

    # 只在顶部标题/状态区拖动窗口，避免影响正文选择
    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if (
            event.button() == QtCore.Qt.MouseButton.LeftButton
            and event.position().toPoint().y() <= 112
        ):
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & QtCore.Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if self._drag_offset is not None:
            self._drag_offset = None
            self._emit_geometry()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._geometry_timer.start()

    def moveEvent(self, event: QtGui.QMoveEvent) -> None:  # noqa: N802
        super().moveEvent(event)
        self._geometry_timer.start()

    def _emit_geometry(self) -> None:
        self.geometry_changed.emit(self.geometry())

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:  # noqa: N802
        if event.key() == QtCore.Qt.Key.Key_Escape:
            self.close_requested.emit()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:  # noqa: N802
        if not self._closing:
            self._closing = True
            self.close_requested.emit()
            self._closing = False
        super().closeEvent(event)
