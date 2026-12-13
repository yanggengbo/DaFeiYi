"""DaFeiYi 主程序：托盘、全局热键、截图/划词/剪贴板翻译流程。"""
from __future__ import annotations

import argparse
import ctypes
import json
import logging
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from . import APP_DISPLAY_NAME, APP_NAME, ORG_NAME, __version__
from . import autostart
from . import langs
from . import voice as voice_service
from .config import HOTKEY_LABELS, Config
from .core import clipboard
from .core import ocr as ocr_module
from .core import popup as popup_module
from .core import tts as tts_core
from .core.hotkey import HotkeyManager, format_hotkey
from .core.history import HistoryStore
from .core.overlay import RegionOverlay
from .core.popup import ResultPopup
from .core.textproc import prepare_source_text
from .core.translate import ChainManager, EngineError, build_engine_chain
from .live.controller import LiveController
from .pet.manager import PetManager
from .reader import ReaderController
from .respath import logs_dir, resource_path, user_data_dir
from .selftest import run_selftest
from .settings_ui import (
    TAB_ENGINE,
    TAB_GENERAL,
    TAB_HISTORY,
    TAB_LIVE,
    TAB_PET,
    TAB_READER,
    TAB_SPEECH,
    SettingsDialog,
)
from .style import APP_QSS

log = logging.getLogger("dafeiyi")

# ============================================================================
# 基础设施
# ============================================================================


def _setup_logging() -> None:
    log_dir = logs_dir()
    handler = RotatingFileHandler(
        log_dir / "dafeiyi.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if sys.stderr is not None:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        root.addHandler(stream)


def _enable_dpi_awareness() -> None:
    """声明 Per-Monitor DPI 感知，保证多屏与高缩放下截图坐标正确。"""
    try:
        user32 = ctypes.windll.user32
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _single_instance() -> tuple[bool, int]:
    """CreateMutex 防止重复启动；返回 (是否首个实例, 互斥体句柄)。"""
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        handle = kernel32.CreateMutexW(None, False, "Local\\DaFeiYi_SingleInstance")
        if not handle:
            return True, 0
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            return False, int(handle)
        return True, int(handle)
    except Exception:
        return True, 0


def _load_icon() -> QtGui.QIcon:
    icon_path = resource_path("icon.png")
    if icon_path.exists():
        return QtGui.QIcon(str(icon_path))
    return _fallback_icon()


def _fallback_icon() -> QtGui.QIcon:
    pixmap = QtGui.QPixmap(64, 64)
    pixmap.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    gradient = QtGui.QLinearGradient(0, 0, 64, 64)
    gradient.setColorAt(0, QtGui.QColor("#4f7cff"))
    gradient.setColorAt(1, QtGui.QColor("#2b4bd8"))
    painter.setBrush(QtGui.QBrush(gradient))
    painter.setPen(QtCore.Qt.PenStyle.NoPen)
    painter.drawRoundedRect(QtCore.QRectF(2, 2, 60, 60), 14, 14)
    painter.setPen(QtGui.QColor("white"))
    font = QtGui.QFont("Microsoft YaHei UI", 30, QtGui.QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(QtCore.QRectF(0, 0, 64, 64), QtCore.Qt.AlignmentFlag.AlignCenter, "译")
    painter.end()
    return QtGui.QIcon(pixmap)


def _qimage_to_png(image: QtGui.QImage) -> bytes:
    buffer = QtCore.QBuffer()
    buffer.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    data = bytes(buffer.data())
    buffer.close()
    return data


def _thumbnail_png(image: QtGui.QImage, width: int = 420) -> bytes:
    pixmap = QtGui.QPixmap.fromImage(image)
    if pixmap.width() > width:
        pixmap = pixmap.scaledToWidth(
            width, QtCore.Qt.TransformationMode.SmoothTransformation
        )
    thumb = QtGui.QPixmap.fromImage(pixmap.toImage())
    return _qimage_to_png(thumb.toImage())


def _now() -> float:
    return time.monotonic()


# ============================================================================
# 后台任务
# ============================================================================


class _TaskSignals(QtCore.QObject):
    stage = QtCore.Signal(object, str)  # (task, 状态文本)
    finished = QtCore.Signal(object, object)  # (task, 结果 dict)
    failed = QtCore.Signal(object, str)  # (task, 错误信息)


class _Task(QtCore.QRunnable):
    """在线程池中执行 OCR / 翻译，进度与结果通过 Qt 信号回到 GUI 线程。"""

    def __init__(self, fn):
        super().__init__()
        self.setAutoDelete(False)
        self.fn = fn
        self.signals = _TaskSignals()
        self.popup: ResultPopup | None = None
        self.restore_clipboard: QtCore.QMimeData | None = None
        self.clipboard_expected: str = ""
        self.preview_source: str = ""

    def run(self) -> None:  # noqa: D401
        try:
            result = self.fn(self.signals, self)
        except (EngineError, ocr_module.OCRError) as exc:
            self.signals.failed.emit(self, str(exc))
        except Exception as exc:  # noqa: BLE001 - 兜底并记录日志
            log.exception("后台任务异常")
            self.signals.failed.emit(self, f"未预期错误：{exc}")
        else:
            self.signals.finished.emit(self, result)


# ============================================================================
# 主控制器
# ============================================================================


class DaFeiYi(QtCore.QObject):
    def __init__(self, app: QtWidgets.QApplication, config_path: str | None = None):
        super().__init__()
        self.app = app
        self.config = Config.load(config_path)
        try:
            autostart.migrate_legacy()
        except Exception:  # noqa: BLE001 - 注册表迁移失败不影响启动
            log.exception("迁移开机自启设置失败")
        self.history = HistoryStore()
        self._tasks: set[_Task] = set()
        self._popup: ResultPopup | None = None
        self._overlay: RegionOverlay | None = None
        self._settings: SettingsDialog | None = None
        self._last_translation: tuple[str, str] | None = None
        self._last_popup_size: QtCore.QSize | None = None
        self.icon = _load_icon()
        app.setWindowIcon(self.icon)
        self.tts = voice_service.TtsController(self.config, self)
        self.chain = build_engine_chain(self.config)
        self.ocr = self._build_ocr_engine()
        self.pool = QtCore.QThreadPool.globalInstance()
        try:
            self.pool.setMaxThreadCount(max(2, min(6, self.pool.maxThreadCount())))
        except Exception:
            pass
        self.reader = ReaderController(
            app,
            self.config,
            self.ocr,
            self.chain,
            self.tts,
            notify=self._notify,
            open_settings=lambda: self.open_settings(TAB_READER),
            parent=self,
        )
        self.live = LiveController(
            app,
            self.config,
            self.chain,
            notify=self._notify,
            open_settings=lambda: self.open_settings(TAB_LIVE),
            parent=self,
        )
        self.hotkeys = HotkeyManager(app)
        self._hotkey_results: dict[str, bool] = {}
        self.tray = self._build_tray()
        self.reader.translated.connect(self._on_reader_translation)
        self.reader.running_changed.connect(lambda _running: self._sync_reader_action())
        self.live.running_changed.connect(lambda _running: self._sync_live_action())
        self.live.paused_changed.connect(lambda _paused: self._sync_live_action())
        self.live.locked_changed.connect(lambda _locked: self._sync_live_action())
        self.live.model_required.connect(self._on_live_model_required)
        self.live.subtitle_ready.connect(self._on_live_subtitle)
        self._sync_live_action()
        self.tts.started.connect(self._on_tts_started)
        self.tts.finished.connect(self._on_tts_finished)
        self.tts.failed.connect(self._on_tts_failed)
        self.pet: PetManager | None = None
        try:
            self.pet = PetManager(
                app,
                self.config,
                self.icon,
                open_settings=lambda: self.open_settings(TAB_PET),
                quit_app=self.quit,
                notify=self._notify,
                tts=self.tts,
            )
        except Exception:  # noqa: BLE001 - 电子宠物是附加功能，不能影响翻译
            log.exception("电子宠物初始化失败")
        self._register_hotkeys()
        self._log_startup()
        QtCore.QTimer.singleShot(2500, self.live.maybe_autostart)

    # ---------- 初始化 ----------
    def _build_ocr_engine(self) -> ocr_module.OCREngine:
        return ocr_module.OCREngine(
            min_score=float(self.config.get("ocr.min_score", 0.5) or 0.5),
            det_model=str(self.config.get("ocr.det_model", "") or ""),
            rec_model=str(self.config.get("ocr.rec_model", "") or ""),
        )

    def _build_tray(self) -> QtWidgets.QSystemTrayIcon:
        tray = QtWidgets.QSystemTrayIcon(self.icon, self)
        tray.setToolTip(APP_DISPLAY_NAME)
        menu = QtWidgets.QMenu()
        self.act_screenshot = menu.addAction("截图翻译")
        self.act_screenshot.triggered.connect(self.start_screenshot)
        self.act_selection = menu.addAction("划词翻译")
        self.act_selection.triggered.connect(self.start_selection)
        self.act_clipboard = menu.addAction("剪贴板翻译")
        self.act_clipboard.triggered.connect(self.start_clipboard)
        menu.addSeparator()
        self.act_pet = menu.addAction("显示电子宠物")
        self.act_pet.setCheckable(True)
        self.act_pet.setChecked(bool(self.config.get("pet.enabled", True)))
        self.act_pet.triggered.connect(self._toggle_pet)
        self.act_pet_settings = menu.addAction("电子宠物设置…")
        self.act_pet_settings.triggered.connect(lambda: self.open_settings(TAB_PET))
        menu.addSeparator()
        self.act_speak_last = menu.addAction("朗读上次译文")
        self.act_speak_last.setEnabled(False)
        self.act_speak_last.triggered.connect(lambda: self.speak_last_translation())
        self.act_stop_speak = menu.addAction("停止朗读")
        self.act_stop_speak.setEnabled(False)
        self.act_stop_speak.triggered.connect(lambda: self.tts.stop())
        self.act_speech_settings = menu.addAction("朗读设置…")
        self.act_speech_settings.triggered.connect(lambda: self.open_settings(TAB_SPEECH))
        menu.addSeparator()
        self.act_reader = menu.addAction("阅读模式（漫画/小说）")
        self.act_reader.setCheckable(True)
        self.act_reader.setChecked(False)
        self.act_reader.triggered.connect(lambda checked: self._toggle_reader(bool(checked)))
        self.act_reader_settings = menu.addAction("阅读模式设置…")
        self.act_reader_settings.triggered.connect(lambda: self.open_settings(TAB_READER))
        menu.addSeparator()
        self.act_live = menu.addAction("直播字幕（日语→简体中文）")
        self.act_live.setCheckable(True)
        self.act_live.setChecked(False)
        self.act_live.triggered.connect(lambda checked: self._toggle_live(bool(checked)))
        self.act_live_pause = menu.addAction("暂停直播字幕")
        self.act_live_pause.setCheckable(True)
        self.act_live_pause.setEnabled(False)
        self.act_live_pause.triggered.connect(lambda checked: self._toggle_live_pause(bool(checked)))
        self.act_live_edit = menu.addAction("调整字幕位置…")
        self.act_live_edit.setEnabled(False)
        self.act_live_edit.triggered.connect(self._toggle_live_edit)
        self.act_live_settings = menu.addAction("直播字幕设置…")
        self.act_live_settings.triggered.connect(lambda: self.open_settings(TAB_LIVE))
        menu.addSeparator()
        self.act_settings = menu.addAction("设置…")
        self.act_settings.triggered.connect(lambda: self.open_settings(TAB_GENERAL))
        self.act_history = menu.addAction("历史记录…")
        self.act_history.triggered.connect(lambda: self.open_settings(TAB_HISTORY))
        menu.addSeparator()
        self.act_quit = menu.addAction("退出")
        self.act_quit.triggered.connect(lambda: self.quit())
        menu.aboutToShow.connect(self._sync_menu_actions)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._menu = menu
        return tray

    def _register_hotkeys(self) -> None:
        mapping = {name: self.config.hotkey(name) for name in HOTKEY_LABELS}
        callbacks = {
            "screenshot": self.start_screenshot,
            "selection": self.start_selection,
            "clipboard": self.start_clipboard,
            "reader": self._hotkey_reader,
            "live": self._hotkey_live,
        }
        self._hotkey_results = self.hotkeys.register_all(mapping, callbacks)
        labels = {
            "screenshot": self.act_screenshot,
            "selection": self.act_selection,
            "clipboard": self.act_clipboard,
            "reader": self.act_reader,
            "live": self.act_live,
        }
        for name, action in labels.items():
            spec = self.hotkeys.active().get(name, mapping.get(name, ""))
            action.setText(f"{HOTKEY_LABELS[name]}\t{format_hotkey(spec)}" if spec else HOTKEY_LABELS[name])
        for name, ok in self._hotkey_results.items():
            if not ok:
                message = self.hotkeys.last_errors.get(name, "注册失败")
                log.warning("热键注册失败 %s: %s", name, message)
                self._notify(
                    "热键注册失败",
                    f"{HOTKEY_LABELS[name]}：{message}\n可在「设置 → 热键」中更换组合键。",
                )

    def _log_startup(self) -> None:
        log.info(
            "大肥译 %s 启动；热键=%s；引擎=%s",
            __version__,
            self.hotkeys.active(),
            self.chain.engine_names,
        )
        if not self.chain.engines:
            self._notify("未启用翻译引擎", "请打开设置，启用至少一个翻译引擎。")
        if self.tts.available:
            log.info(
                "朗读可用：声线来源 %d 个；默认声线=%s / %s",
                len(self.tts.provider_entries()),
                self.tts.default_summary(self.config.dst_lang),
                self.tts.default_summary("en"),
            )
            for problem in self.tts.packs.errors:
                log.warning("声线包加载失败：%s", problem)
        else:
            log.info("朗读不可用：未检测到系统语音 / 在线语音 / 声线包")
        log.info(
            "阅读模式：%s（热键 %s）",
            "就绪" if self.reader.available else "不可用",
            self.config.hotkey("reader"),
        )
        try:
            live_settings = self.live.settings
            log.info(
                "直播字幕：%s（模型 %s / %s，热键 %s）",
                "就绪" if self.live.model_installed else "待下载模型",
                live_settings.asr_model,
                live_settings.model_path,
                self.config.hotkey("live"),
            )
        except Exception:  # noqa: BLE001 - 直播配置异常不能影响启动
            log.exception("读取直播字幕配置失败")

    # ---------- 公共动作 ----------
    def start_screenshot(self) -> None:
        self._close_popup()
        if self._overlay is not None:
            try:
                self._overlay.close()
            except RuntimeError:
                pass
            self._overlay = None
        overlay = RegionOverlay()
        overlay.region_selected.connect(self._on_region_selected)
        overlay.destroyed.connect(lambda *_: self._on_overlay_closed())
        self._overlay = overlay
        overlay.show()
        log.info("截图遮罩已打开")

    def _on_overlay_closed(self) -> None:
        self._overlay = None

    def start_selection(self) -> None:
        self._close_popup()
        anchor = QtGui.QCursor.pos()
        QtWidgets.QApplication.setOverrideCursor(
            QtGui.QCursor(QtCore.Qt.CursorShape.WaitCursor)
        )
        try:
            raw_text, snapshot = clipboard.copy_selection()
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        text = prepare_source_text(raw_text or "")
        if not text:
            clipboard.restore_clipboard(snapshot)
            self._notify(
                "划词翻译",
                "未检测到选中文本。请先选中文字再按热键；部分游戏/应用可能拦截复制，"
                "可改用剪贴板翻译。",
            )
            log.info("划词翻译：未获取到选中文本")
            return
        src, dst = self.config.src_lang, self.config.dst_lang
        popup = self._new_popup("划词翻译", text, mode="selection", anchor=anchor)
        popup.set_stage("正在翻译…")
        task = _Task(self._make_text_work(text, src, dst, "selection"))
        task.restore_clipboard = snapshot
        task.clipboard_expected = (raw_text or "").strip()
        self._attach_task(task, popup)

    def start_clipboard(self) -> None:
        self._close_popup()
        raw_text = clipboard.read_text()
        text = prepare_source_text(raw_text)
        if not text:
            self._notify("剪贴板翻译", "剪贴板中没有可翻译的文本。")
            return
        anchor = QtGui.QCursor.pos()
        popup = self._new_popup("剪贴板翻译", text, mode="clipboard", anchor=anchor)
        popup.set_stage("正在翻译…")
        task = _Task(self._make_text_work(text, self.config.src_lang, self.config.dst_lang, "clipboard"))
        self._attach_task(task, popup)

    # ---------- 流程实现 ----------
    def _on_region_selected(self, image, rect) -> None:
        self._overlay = None
        if not isinstance(image, QtGui.QImage) or image.isNull():
            self._notify("截图失败", "未能获取选区图像，请重试。")
            return
        png = _qimage_to_png(image)
        thumbnail_png = _thumbnail_png(image)
        thumbnail = QtGui.QPixmap.fromImage(image)
        anchor = QtGui.QCursor.pos()
        popup = self._new_popup("截图翻译", "（正在识别…）", mode="screenshot", anchor=anchor, thumbnail=thumbnail)
        popup.set_stage("正在识别截图文字…")
        src, dst = popup.current_direction()
        task = _Task(self._make_ocr_work(png, src, dst, thumbnail_png))
        self._attach_task(task, popup)

    def _make_ocr_work(self, png: bytes, src: str, dst: str, thumbnail_png: bytes):
        def work(signals: _TaskSignals, task: _Task):
            signals.stage.emit(task, "正在识别截图文字…")
            raw_text = self.ocr.recognize(png, lang=src)
            text = prepare_source_text(raw_text)
            if not text.strip():
                raise ocr_module.OCRError("截图中没有识别到文字，请重新框选更准确的区域。")
            task.preview_source = text
            signals.stage.emit(task, "正在翻译…")
            started = _now()
            translated, engine = self.chain.translate(text, src, dst)
            return {
                "source": text,
                "translated": translated,
                "engine": engine,
                "elapsed": _now() - started,
                "mode": "screenshot",
                "src": src,
                "dst": dst,
                "thumbnail": thumbnail_png,
            }

        return work

    def _make_text_work(self, text: str, src: str, dst: str, mode: str):
        cleaned_text = prepare_source_text(text)

        def work(signals: _TaskSignals, task: _Task):
            signals.stage.emit(task, "正在翻译…")
            started = _now()
            translated, engine = self.chain.translate(cleaned_text, src, dst)
            return {
                "source": cleaned_text,
                "translated": translated,
                "engine": engine,
                "elapsed": _now() - started,
                "mode": mode,
                "src": src,
                "dst": dst,
                "thumbnail": None,
            }

        return work

    def _new_popup(
        self,
        title: str,
        source_text: str,
        *,
        mode: str,
        anchor: QtCore.QPoint,
        thumbnail: QtGui.QPixmap | None = None,
    ) -> ResultPopup:
        self._close_popup()
        if self.tts.speaking:
            self.tts.stop()
        if self._last_popup_size is not None:
            width = self._last_popup_size.width()
            height = self._last_popup_size.height()
        else:
            try:
                width = int(self.config.get("ui.popup_width", 620))
                height = int(self.config.get("ui.popup_height", 500))
            except (TypeError, ValueError):
                width, height = 620, 500
        popup = ResultPopup(
            mode_label=title,
            mode_key=mode,
            source_text=source_text,
            src=self.config.src_lang,
            dst=self.config.dst_lang,
            thumbnail=thumbnail,
            width=width,
            height=height,
            tts_available=self.tts.available,
        )
        popup.retry_requested.connect(lambda: self._retranslate(popup))
        popup.direction_changed.connect(
            lambda src, dst: self._retranslate(popup, src=src, dst=dst)
        )
        popup.settings_requested.connect(lambda: self.open_settings(TAB_ENGINE))
        popup.speak_requested.connect(self._speak)
        popup.stop_speak_requested.connect(self.tts.stop)
        popup.closed.connect(lambda: self._on_popup_closed(popup))
        self._popup = popup
        popup.show_at(anchor)
        return popup

    def _retranslate(self, popup: ResultPopup, *, src: str | None = None, dst: str | None = None) -> None:
        if popup is not self._popup:
            return
        if src is None or dst is None:
            src, dst = popup.current_direction()
        text = popup.source_view.toPlainText().strip()
        if not text or text.startswith("（正在"):
            popup.set_error("没有可翻译的文本。")
            return
        if self.tts.speaking:
            self.tts.stop()
        popup.set_stage("正在重新翻译…")
        mode = popup.mode_key or "selection"
        task = _Task(self._make_text_work(text, src, dst, mode))
        self._attach_task(task, popup)

    def _attach_task(self, task: _Task, popup: ResultPopup) -> None:
        task.popup = popup
        task.signals.stage.connect(self._on_task_stage)
        task.signals.finished.connect(self._on_task_finished)
        task.signals.failed.connect(self._on_task_failed)
        self._tasks.add(task)
        self.pool.start(task)

    def _on_task_stage(self, task: _Task, message: str) -> None:
        if task.popup is not None and task.popup is self._popup:
            task.popup.set_stage(message)

    def _on_task_finished(self, task: _Task, result: dict) -> None:
        try:
            popup = task.popup
            if popup is not None and popup is self._popup:
                translated = str(result.get("translated", ""))
                dst = str(result.get("dst", self.config.dst_lang))
                popup.set_source_text(str(result.get("source", "")))
                popup.set_result(
                    translated,
                    str(result.get("engine", "")),
                    result.get("elapsed"),
                )
                self._record_history(result)
                if translated.strip():
                    self._last_translation = (translated, dst)
                self._sync_speak_actions()
                if self.pet is not None:
                    try:
                        self.pet.on_translation_done(translated, dst)
                    except Exception:  # noqa: BLE001 - 宠物联动失败不影响翻译
                        log.exception("电子宠物联动失败")
                self._auto_read(translated, dst)
                log.info(
                    "翻译完成 mode=%s engine=%s chars=%d",
                    result.get("mode"),
                    result.get("engine"),
                    len(str(result.get("source", ""))),
                )
            else:
                log.info("任务完成但弹窗已关闭，丢弃结果")
        finally:
            self._finish_task(task)

    def _on_task_failed(self, task: _Task, message: str) -> None:
        try:
            popup = task.popup
            if popup is not None and popup is self._popup:
                if task.preview_source:
                    popup.set_source_text(task.preview_source)
                popup.set_error(message)
            log.warning("翻译失败：%s", message)
        finally:
            self._finish_task(task)

    def _finish_task(self, task: _Task) -> None:
        if task.restore_clipboard is not None:
            snapshot, task.restore_clipboard = task.restore_clipboard, None
            expected = task.clipboard_expected
            # 仅当剪贴板仍是本次划词复制的内容时才恢复，避免覆盖用户后来的复制
            if not expected or clipboard.read_text().strip() == expected:
                clipboard.restore_clipboard(snapshot)
        # 延迟释放，确保工作线程已经真正返回
        QtCore.QTimer.singleShot(0, lambda: self._tasks.discard(task))

    def _record_history(self, result: dict) -> None:
        if not bool(self.config.get("ui.save_history", True)):
            return
        try:
            self.history.add(
                str(result.get("mode", "")),
                str(result.get("src", "")),
                str(result.get("dst", "")),
                str(result.get("source", "")),
                str(result.get("translated", "")),
                str(result.get("engine", "")),
                result.get("thumbnail"),
            )
        except Exception:  # 历史写失败不影响翻译
            log.exception("写历史失败")

    def _speak(self, text: str, lang: str | None = None) -> None:
        """朗读指定文本（弹窗“朗读”、托盘与自动朗读共用）。"""
        payload = (text or "").strip()
        if not payload:
            return
        if lang is None:
            lang = self._popup.current_direction()[1] if self._popup else self.config.dst_lang
        if not self.tts.speak(payload, lang, interrupt=True, kind="translation"):
            log.info("朗读未启动（不可用或正在朗读）")

    def speak_last_translation(self) -> None:
        """托盘菜单：朗读最近一次译文。"""
        if self._last_translation is None:
            self._notify("朗读", "还没有可朗读的译文。")
            return
        payload, lang = self._last_translation
        self._speak(payload, lang)

    def _auto_read(self, text: str, lang: str) -> None:
        if not voice_service.should_auto_read(self.config, text):
            if bool(self.config.get("tts.auto_read", False)) and text.strip():
                log.info("译文超过自动朗读长度限制，已跳过（可手动朗读全文）")
            return
        self._speak(text, lang)

    def _on_tts_started(self, text: str, lang: str, seconds: float, kind: str) -> None:
        if kind in ("translation", "manual") and self._popup is not None:
            self._popup.set_speaking(True)
        self._sync_speak_actions()

    def _on_tts_finished(self) -> None:
        if self._popup is not None:
            self._popup.set_speaking(False)
        self._sync_speak_actions()

    def _on_tts_failed(self, message: str) -> None:
        log.warning("朗读失败：%s", message)
        if self._popup is not None:
            self._popup.set_speaking(False)
        self._sync_speak_actions()
        self._notify("朗读失败", message)

    def _sync_speak_actions(self) -> None:
        if not hasattr(self, "act_speak_last"):
            return
        available = bool(self.tts.available)
        self.act_speak_last.setEnabled(available and self._last_translation is not None)
        self.act_stop_speak.setEnabled(available and self.tts.speaking)

    # ---------- 弹窗/设置 ----------
    def _close_popup(self) -> None:
        popup = self._popup
        self._popup = None
        if popup is not None:
            try:
                popup.close()
            except RuntimeError:
                pass

    def _on_popup_closed(self, popup: ResultPopup) -> None:
        try:
            size = popup.size()
            if size.width() >= 520 and size.height() >= 360:
                self._last_popup_size = size
        except RuntimeError:
            pass
        if popup is self._popup:
            self._popup = None
        popup.deleteLater()

    def open_settings(self, tab_index: int = TAB_GENERAL) -> None:
        if self._settings is not None:
            self._settings.tabs.setCurrentIndex(tab_index)
            self._settings.raise_()
            self._settings.activateWindow()
            return
        dialog = SettingsDialog(
            self.config,
            self.history,
            pet=self.pet,
            tts=self.tts,
            reader=self.reader,
            live=self.live,
        )
        dialog.setWindowIcon(self.icon)
        dialog.saved.connect(self._on_settings_saved)
        dialog.finished.connect(self._on_settings_closed)
        self._settings = dialog
        dialog.tabs.setCurrentIndex(max(0, min(tab_index, dialog.tabs.count() - 1)))
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _on_settings_saved(self) -> None:
        self.chain = build_engine_chain(self.config)
        self.ocr = self._build_ocr_engine()
        self._register_hotkeys()
        self.tts.refresh_voices()
        if self.pet is not None:
            self.pet.apply_config()
            self._sync_pet_action()
        self.reader.apply_config(ocr=self.ocr, chain=self.chain)
        self.live.apply_config(self.chain)
        self._sync_reader_action()
        self._sync_live_action()
        self._sync_speak_actions()
        self._notify(
            "设置已保存",
            "翻译引擎、热键、朗读、阅读模式、直播字幕与电子宠物设置已更新。",
        )
        log.info("设置已保存；引擎=%s 热键=%s", self.chain.engine_names, self.hotkeys.active())

    def _sync_menu_actions(self) -> None:
        self._sync_pet_action()
        self._sync_speak_actions()
        self._sync_reader_action()
        self._sync_live_action()

    def _toggle_pet(self, checked: bool) -> None:
        if self.pet is None:
            self.act_pet.setChecked(bool(self.config.get("pet.enabled", True)))
            return
        self.pet.set_enabled(bool(checked))
        self._sync_pet_action()

    def _sync_pet_action(self) -> None:
        enabled = self.pet.enabled if self.pet is not None else bool(self.config.get("pet.enabled", True))
        self.act_pet.setChecked(enabled)
        self.act_pet.setText("隐藏电子宠物" if enabled else "显示电子宠物")

    def _hotkey_reader(self) -> None:
        """阅读模式热键：开启 / 关闭。"""
        self.reader.toggle()

    def _toggle_reader(self, checked: bool | None = None) -> None:
        if checked is None:
            self.reader.toggle()
        elif checked:
            self.reader.start()
        else:
            self.reader.stop()

    def _sync_reader_action(self) -> None:
        if not hasattr(self, "act_reader"):
            return
        running = bool(self.reader.running)
        self.act_reader.blockSignals(True)
        self.act_reader.setChecked(running)
        self.act_reader.setText(
            "退出阅读模式（漫画/小说）" if running else "阅读模式（漫画/小说）"
        )
        self.act_reader.blockSignals(False)

    def _on_reader_translation(self, result: dict) -> None:
        """阅读模式每翻一页：写历史、更新托盘朗读目标、同步宠物反应。"""
        self._record_history(result)
        translated = str(result.get("translated") or "")
        dst = str(result.get("dst") or self.config.dst_lang)
        if translated.strip():
            self._last_translation = (translated, dst)
        self._sync_speak_actions()
        if self.pet is not None:
            try:
                self.pet.on_translation_done(translated, dst)
            except Exception:  # noqa: BLE001 - 宠物联动失败不影响阅读模式
                log.exception("电子宠物联动失败")

    def _on_settings_closed(self) -> None:
        self._settings = None

    # ---------- 直播字幕 ----------
    def _hotkey_live(self) -> None:
        """直播字幕热键：开启 / 关闭。"""
        self.live.toggle()

    def _toggle_live(self, checked: bool | None = None) -> None:
        if checked is None:
            self.live.toggle()
        elif checked:
            self.live.start()
        else:
            self.live.stop()
        self._sync_live_action()

    def _toggle_live_pause(self, checked: bool) -> None:
        if checked:
            self.live.pause()
        else:
            self.live.resume()
        self._sync_live_action()

    def _toggle_live_edit(self) -> None:
        if self.live.window is not None and not self.live.window.locked:
            self.live.lock_subtitles()
        else:
            self.live.edit_subtitles()
        self._sync_live_action()

    def _sync_live_action(self) -> None:
        if not hasattr(self, "act_live"):
            return
        running = bool(self.live.running)
        paused = bool(self.live.paused)
        self.act_live.blockSignals(True)
        self.act_live.setChecked(running)
        direction = ""
        try:
            direction = f"（{langs.language_name(self.live.settings.src)}→{langs.language_name(self.live.settings.dst)}）"
        except Exception:  # noqa: BLE001
            direction = ""
        self.act_live.setText(("关闭直播字幕" if running else "直播字幕") + direction)
        self.act_live.blockSignals(False)
        self.act_live_pause.blockSignals(True)
        self.act_live_pause.setEnabled(running)
        self.act_live_pause.setChecked(paused and running)
        self.act_live_pause.setText("继续直播字幕" if paused else "暂停直播字幕")
        self.act_live_pause.blockSignals(False)
        editing = bool(self.live.window is not None and not self.live.window.locked)
        self.act_live_edit.setEnabled(True)
        self.act_live_edit.setText(
            "锁定字幕（恢复点击穿透）" if editing else "调整字幕位置…"
        )

    def _on_live_model_required(self, model_id: str, size_text: str) -> None:
        self._sync_live_action()
        self._notify(
            "直播字幕需要识别模型",
            f"请先在「设置 → 直播字幕」下载 {model_id} 模型（约 {size_text}），"
            "然后再开启直播字幕。",
        )
        self.open_settings(TAB_LIVE)

    def _on_live_subtitle(self, result: dict) -> None:
        translated = str(result.get("translated") or "")
        dst = str(result.get("dst") or self.config.dst_lang)
        if translated.strip():
            self._last_translation = (translated, dst)
        self._sync_speak_actions()

    # ---------- 其他 ----------
    def _on_tray_activated(self, reason) -> None:
        if reason == QtWidgets.QSystemTrayIcon.ActivationReason.DoubleClick:
            self.open_settings(TAB_GENERAL)

    def _notify(self, title: str, message: str) -> None:
        log.info("通知：%s - %s", title, message.replace("\n", " "))
        try:
            if self.tray.isVisible() and QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
                self.tray.showMessage(
                    title, message, QtWidgets.QSystemTrayIcon.MessageIcon.Information, 5000
                )
        except Exception:
            pass

    def quit(self, code: int = 0) -> None:
        log.info("大肥译退出")
        self._close_popup()
        try:
            self.tts.stop()
        except Exception:  # noqa: BLE001
            pass
        if self._overlay is not None:
            try:
                self._overlay.close()
            except RuntimeError:
                pass
            self._overlay = None
        if self._settings is not None:
            self._settings.close()
            self._settings = None
        if self.pet is not None:
            self.pet.shutdown()
        try:
            self.live.shutdown()
        except Exception:  # noqa: BLE001 - 退出时兜底
            log.exception("关闭直播字幕失败")
        try:
            self.reader.shutdown()
        except Exception:  # noqa: BLE001 - 退出时兜底
            log.exception("关闭阅读模式失败")
        try:
            self.tts.shutdown()
        except Exception:  # noqa: BLE001
            log.exception("关闭朗读服务失败")
        if self._last_popup_size is not None:
            self.config.set("ui.popup_width", self._last_popup_size.width())
            self.config.set("ui.popup_height", self._last_popup_size.height())
            try:
                self.config.save()
            except OSError:
                log.exception("保存弹窗尺寸失败")
        self.hotkeys.shutdown()
        self.tray.hide()
        self.app.exit(int(code or 0))


# ============================================================================
# 诊断 / 演示模式
# ============================================================================


def _render_ocr_test_image() -> QtGui.QImage:
    image = QtGui.QImage(1100, 340, QtGui.QImage.Format.Format_RGB32)
    image.fill(QtGui.QColor("white"))
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.RenderHint.TextAntialiasing)
    painter.setPen(QtGui.QColor("#111111"))
    painter.setFont(QtGui.QFont("Segoe UI", 22))
    lines = [
        "The quick brown fox jumps over the lazy dog.",
        "DaFeiYi screenshot translation test.",
        "OCR runs completely offline on this machine.",
    ]
    y = 70
    for line in lines:
        painter.drawText(48, y, line)
        y += 78
    painter.end()
    return image


def _run_capture_test(controller: DaFeiYi) -> None:
    exit_code = 0
    try:
        image = _render_ocr_test_image()
        out_dir = Path(__file__).resolve().parent.parent / "docs"
        out_dir.mkdir(parents=True, exist_ok=True)
        image_path = out_dir / "ocr_input.png"
        image.save(str(image_path))
        # 同时验证真实屏幕抓取能力
        screen = QtGui.QGuiApplication.primaryScreen()
        if screen is not None:
            grab = screen.grabWindow(0, 0, 0, min(900, screen.geometry().width() - 1), 200)
            grab.save(str(out_dir / "screen_grab.png"))
        text = prepare_source_text(controller.ocr.recognize(_qimage_to_png(image)))
        print("[OCR]")
        print(text)
        if not text.strip():
            raise RuntimeError("OCR 未识别到文字")
        translated, engine = controller.chain.translate(text, "en", "zh-CN")
        print("[TRANSLATED]")
        print(translated)
        print(f"[ENGINE] {engine}")
        print(f"[IMAGE] {image_path}")
    except Exception as exc:  # noqa: BLE001
        print(f"[CAPTURE_TEST_FAILED] {exc}")
        log.exception("capture-test 失败")
        exit_code = 1
    finally:
        controller.hotkeys.shutdown()
        controller.tray.hide()
        controller.app.exit(exit_code)


def _run_flow_test(controller: DaFeiYi) -> None:
    exit_code = 0
    try:
        text = "Hello world. This is a live translation test."
        translated, engine = controller.chain.translate(text, "en", "zh-CN")
        print(f"[TEXT] {text}")
        print(f"[ENGINE] {engine}")
        print(f"[TRANSLATED] {translated}")
        sink_path = user_data_dir() / "live_flow_test.jsonl"
        from .live import FileSink, LiveTranslatePipeline, NullTextSource

        pipeline = LiveTranslatePipeline(
            NullTextSource([text]), controller.chain, [FileSink(sink_path)], src="en", dst="zh-CN"
        )
        stats = pipeline.run()
        print(f"[LIVE_PIPELINE] {stats}")
        print(f"[LIVE_OUTPUT] {sink_path}")
    except Exception as exc:  # noqa: BLE001
        print(f"[FLOW_TEST_FAILED] {exc}")
        log.exception("flow-test 失败")
        exit_code = 1
    finally:
        controller.hotkeys.shutdown()
        controller.tray.hide()
        controller.app.exit(exit_code)


class _PetDemoBackdrop(QtWidgets.QWidget):
    """宠物演示截图用的浅色背景板，避免截到用户桌面内容。"""

    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setWindowTitle("DaFeiYi Pet Demo")
        self.resize(880, 640)

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        painter = QtGui.QPainter(self)
        gradient = QtGui.QLinearGradient(0, 0, self.width(), self.height())
        gradient.setColorAt(0.0, QtGui.QColor("#dce9f7"))
        gradient.setColorAt(0.55, QtGui.QColor("#eef4fb"))
        gradient.setColorAt(1.0, QtGui.QColor("#f7f1e8"))
        painter.fillRect(self.rect(), gradient)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QtGui.QColor("#4a6183"))
        title_font = QtGui.QFont("Microsoft YaHei UI", 16)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.drawText(40, 64, "大肥译 · 电子宠物")
        painter.setPen(QtGui.QColor("#7b8ea8"))
        hint_font = QtGui.QFont("Microsoft YaHei UI", 10)
        painter.setFont(hint_font)
        painter.drawText(40, 96, "点击摸摸头 · 双击打招呼 · 拖动换位置 · 滚轮调大小 · 右键更多")
        # 地面阴影，让宠物看起来站在桌面上
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QColor(90, 110, 140, 36))
        painter.drawEllipse(QtCore.QRectF(self.width() - 330, self.height() - 90, 260, 42))
        painter.end()


def _pet_demo_dir() -> Path:
    if getattr(sys, "frozen", False):
        path = user_data_dir() / "pet_demo"
    else:
        path = Path(__file__).resolve().parent.parent / "docs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _run_pet_demo(controller: DaFeiYi) -> None:
    """展示电子宠物各状态并截图，供验证/文档使用。"""
    out_dir = _pet_demo_dir()
    exit_code = 0
    backdrop: _PetDemoBackdrop | None = None
    original_pos: QtCore.QPoint | None = None
    try:
        pet = controller.pet
        if pet is None:
            raise RuntimeError("电子宠物未初始化")
        was_enabled = pet.enabled
        if not was_enabled:
            pet.set_enabled(True, persist=False)
        pet.apply_config()
        window = pet.window
        if window is None:
            raise RuntimeError("宠物窗口未创建")
        original_pos = window.pos()

        screen = QtGui.QGuiApplication.primaryScreen()
        if screen is None:
            raise RuntimeError("没有可用屏幕")
        area = screen.availableGeometry()
        backdrop = _PetDemoBackdrop()
        backdrop.move(
            area.center() - QtCore.QPoint(backdrop.width() // 2, backdrop.height() // 2)
        )
        backdrop.show()
        backdrop.raise_()

        window.move(
            backdrop.geometry().right() - window.width() - 46,
            backdrop.geometry().bottom() - window.height() - 22,
        )
        window.show()
        window.raise_()

        mask = window.mask()
        print(f"[PET] pack={window.pack.id} size={window.width()}x{window.height()}")
        print(
            "[PET_MASK] center_in_mask=%s corner_in_mask=%s"
            % (
                mask.contains(QtCore.QPoint(window.width() // 2, window.height() // 2)),
                mask.contains(QtCore.QPoint(2, 2)),
            )
        )
        shots: list[str] = []

        def capture(name: str) -> None:
            QtWidgets.QApplication.processEvents()
            region = backdrop.geometry()
            screen = QtGui.QGuiApplication.screenAt(region.center()) or screen
            geometry = screen.geometry()
            pixmap = screen.grabWindow(
                0,
                region.x() - geometry.x(),
                region.y() - geometry.y(),
                region.width(),
                region.height(),
            )
            path = out_dir / f"{name}.png"
            pixmap.save(str(path))
            shots.append(str(path))
            print(f"[PET_SHOT] {path}")

        def step_idle() -> None:
            capture("demo_pet_idle")
            pet.pat()

        def step_happy() -> None:
            capture("demo_pet_happy")
            pet.greet()

        def step_greet() -> None:
            capture("demo_pet_greet")
            pet.say(
                "翻译好啦～这是一段宠物朗读译文的演示气泡。",
                speak=False,
                duration_ms=6000,
            )

        def step_speak() -> None:
            capture("demo_pet_speak")
            QtCore.QTimer.singleShot(600, finish)

        def finish() -> None:
            nonlocal exit_code
            if backdrop is not None:
                backdrop.close()
            if original_pos is not None and window is not None:
                window.move(original_pos)
            if not was_enabled and pet is not None:
                pet.set_enabled(False, persist=False)
            print(f"[PET_DEMO_OK] shots={len(shots)}")
            QtCore.QTimer.singleShot(200, controller.quit)

        QtCore.QTimer.singleShot(500, step_idle)
        QtCore.QTimer.singleShot(900, step_happy)
        QtCore.QTimer.singleShot(1500, step_greet)
        QtCore.QTimer.singleShot(2300, step_speak)
    except Exception as exc:  # noqa: BLE001
        exit_code = 1
        print(f"[PET_DEMO_FAILED] {exc}")
        log.exception("pet-demo 失败")
        if backdrop is not None:
            backdrop.close()
        controller.quit()
    _ = exit_code


def _run_tts_test(controller: DaFeiYi) -> None:
    """实际发声的朗读诊断：列出声线、朗读一小段并等待完成。"""
    state = {"done": False}

    def finish(code: int, message: str) -> None:
        if state["done"]:
            return
        state["done"] = True
        log.info(message)
        print(message)
        controller.quit(code)

    lang = controller.config.dst_lang
    infos = tts_core.list_voice_infos()
    for info in infos:
        line = f"[TTS_VOICE] {info.name}"
        log.info(line)
        print(line)
    for provider_id, label, kind in controller.tts.provider_entries():
        print(f"[TTS_PROVIDER] {kind} | {provider_id} | {label}")
    summary = controller.tts.default_summary(lang)
    log.info("TTS 默认声线：%s（语言=%s）", summary, lang)
    print(f"[TTS_DEFAULT] {summary} ({lang})")
    print(f"[TTS_AVAILABLE] {controller.tts.available}")
    if not controller.tts.available:
        finish(1, "TTS_SPEAK_FAILED 没有可用的声线")
        return

    sample = (
        "你好，这是大肥译的朗读测试。"
        if lang.startswith("zh")
        else "Hello, this is the DaFeiYi speech test."
    )
    timer = QtCore.QTimer(controller)
    timer.setSingleShot(True)
    timer.timeout.connect(lambda: finish(1, "TTS_SPEAK_FAILED 朗读超时"))
    timer.start(20000)
    controller.tts.finished.connect(lambda: finish(0, "TTS_SPEAK_OK"))
    controller.tts.failed.connect(lambda message: finish(1, f"TTS_SPEAK_FAILED {message}"))
    if not controller.tts.speak(sample, lang, kind="test"):
        finish(1, "TTS_SPEAK_FAILED 无法启动朗读")


def _run_voice_list(controller: DaFeiYi) -> None:
    """列出所有可用声线：系统语音、在线音色与声线包。"""
    for info in controller.tts.voice_choices():
        print(f"[TTS_VOICE] {info.name}")
    for provider_id, label, kind in controller.tts.provider_entries():
        print(f"[VOICE_PROVIDER] {kind} | {provider_id} | {label}")
    for voice in controller.tts.edge_choices():
        print(f"[VOICE_EDGE] {voice.name} | {voice.label} | {voice.lang}")
    for pack in controller.tts.packs.packs:
        langs_text = "/".join(pack.langs) if pack.langs else "all"
        print(
            f"[VOICE_PACK] {pack.id} | {pack.type} | {pack.name} | "
            f"{langs_text} | {pack.summary()}"
        )
    for problem in controller.tts.packs.errors:
        print(f"[VOICE_PACK_ERROR] {problem}")
    controller.quit(0)


def _run_voice_test(controller: DaFeiYi, provider_id: str) -> None:
    """用指定声线朗读测试句（用于验证在线语音 / 声线包的打包版）。"""
    state = {"done": False}
    original_provider = str(controller.config.get("tts.provider", "system"))

    def finish(code: int, message: str) -> None:
        if state["done"]:
            return
        state["done"] = True
        # 诊断模式不改变用户设置：退出前恢复原来的声线来源
        controller.config.set("tts.provider", original_provider)
        log.info(message)
        print(message)
        controller.quit(code)

    lang = controller.config.dst_lang
    controller.config.set("tts.provider", provider_id)
    controller.tts.refresh_voices()
    resolved = controller.tts.resolve_for_lang(lang)
    print(f"[VOICE_KIND] {resolved.kind}")
    print(f"[VOICE_DEFAULT] {controller.tts.default_summary(lang)}")
    if resolved.fallback:
        finish(1, f"VOICE_TEST_FAILED {resolved.fallback}")
        return
    sample = (
        "你好，这是大肥译的声线测试。"
        if lang.startswith("zh")
        else "Hello, this is the DaFeiYi voice test."
    )
    timer = QtCore.QTimer(controller)
    timer.setSingleShot(True)
    timer.timeout.connect(lambda: finish(1, "VOICE_TEST_FAILED 朗读超时"))
    timer.start(45000)
    controller.tts.finished.connect(lambda: finish(0, "VOICE_TEST_OK"))
    controller.tts.failed.connect(
        lambda message: finish(1, f"VOICE_TEST_FAILED {message}")
    )
    if not controller.tts.speak(sample, lang, kind="test"):
        finish(1, "VOICE_TEST_FAILED 无法启动朗读")


def _run_reader_test(controller: DaFeiYi) -> None:
    """阅读模式端到端自检：对已保存区域翻页，等待自动 OCR + 翻译。"""
    report_dir = user_data_dir() / "reader_test"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / "report.json"
    screenshot_path = report_dir / "panel.png"
    frame_path = report_dir / "frame.png"
    state = {
        "done": False,
        "entries": 0,
        "shot": False,
        "frame_shot": False,
        "frame_visible": False,
        "frame_region": None,
        "last_engine": "",
    }
    started = time.monotonic()

    def finish(code: int, message: str) -> None:
        if state["done"]:
            return
        state["done"] = True
        payload = {
            "pass": code == 0,
            "entries": state["entries"],
            "engine": state["last_engine"],
            "message": message,
            "screenshot": str(screenshot_path) if state["shot"] else "",
            "frame_visible": bool(state["frame_visible"]),
            "frame_region": state["frame_region"],
            "frame_screenshot": str(frame_path) if state["frame_shot"] else "",
            "seconds": round(time.monotonic() - started, 1),
        }
        try:
            report_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            log.warning("写阅读模式测试报告失败", exc_info=True)
        log.info(message)
        print(message)
        controller.quit(code)

    def capture_frame() -> None:
        """截取捕获框所在屏幕区域，用于人工核对可视化捕获框。"""
        if state["frame_shot"]:
            return
        frame = controller.reader.frame
        if frame is None or not frame.isVisible():
            return
        state["frame_visible"] = True
        geometry = frame.geometry().adjusted(-10, -10, 10, 10)
        screen = QtGui.QGuiApplication.screenAt(geometry.center())
        if screen is None:
            screen = QtGui.QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.geometry()
        pixmap = screen.grabWindow(
            0,
            geometry.x() - geo.x(),
            geometry.y() - geo.y(),
            geometry.width(),
            geometry.height(),
        )
        state["frame_shot"] = bool(not pixmap.isNull() and pixmap.save(str(frame_path)))
        if state["frame_shot"]:
            log.info("阅读模式测试捕获框截图：%s", frame_path)

    def capture_panel() -> None:
        panel = controller.reader.panel
        if panel is not None and not state["shot"]:
            try:
                state["shot"] = bool(panel.grab().save(str(screenshot_path)))
            except RuntimeError:
                state["shot"] = False
            if state["shot"]:
                log.info("阅读模式测试面板截图：%s", screenshot_path)
        capture_frame()

    def on_translated(result: dict) -> None:
        state["entries"] += 1
        state["last_engine"] = str(result.get("engine") or "")
        log.info(
            "阅读模式测试收到第 %d 段译文（%s）",
            state["entries"],
            state["last_engine"],
        )
        if not state["shot"]:
            QtCore.QTimer.singleShot(300, capture_panel)

    def check_done() -> None:
        if state["done"]:
            return
        if state["entries"] >= 2:
            capture_panel()
            finish(0, f"READER_TEST_PASS entries={state['entries']}")
            return
        if time.monotonic() - started > 45:
            capture_panel()
            finish(
                1,
                "READER_TEST_FAILED "
                f"entries={state['entries']}（45 秒内未检测到至少 2 段新内容）",
            )

    if not controller.config.get("reader.region"):
        finish(1, "READER_TEST_FAILED 配置中没有 reader.region，无法自动测试")
        return
    controller.reader.translated.connect(on_translated)
    controller.reader.start()
    if not controller.reader.running:
        finish(1, "READER_TEST_FAILED 阅读模式未能启动（区域无效或 OCR 不可用）")
        return
    frame = controller.reader.frame
    if frame is not None:
        state["frame_visible"] = bool(frame.isVisible())
        rect = frame.region
        state["frame_region"] = [rect.x(), rect.y(), rect.width(), rect.height()]
        log.info(
            "阅读模式测试捕获框：visible=%s region=%s",
            state["frame_visible"],
            state["frame_region"],
        )
    log.info(
        "阅读模式测试开始 region=%s",
        controller.config.get("reader.region"),
    )
    timer = QtCore.QTimer(controller)
    timer.setInterval(1000)
    timer.timeout.connect(check_done)
    timer.start()


def _run_frame_test(controller: DaFeiYi) -> None:
    """真实桌面验证可视化捕获框：框内点击穿透、边框可拖动/缩放。"""
    from .reader.frame_probe import run_frame_probe

    result = run_frame_probe(controller.app)
    checks = result.get("checks") or {}
    for name, ok in checks.items():
        print(f"[{'OK' if ok else 'FAIL'}] {name}")
    log.info(
        "捕获框穿透/拖动测试：pass=%s checks=%s details=%s",
        result.get("pass"),
        checks,
        result.get("details"),
    )
    message = "FRAME_TEST_PASS" if result.get("pass") else "FRAME_TEST_FAILED"
    print(message)
    controller.quit(0 if result.get("pass") else 1)


def _run_demo(controller: DaFeiYi) -> None:
    out_dir = Path(__file__).resolve().parent.parent / "docs"
    out_dir.mkdir(parents=True, exist_ok=True)
    anchor = QtGui.QGuiApplication.primaryScreen().availableGeometry().center()
    popup = controller._new_popup(
        "截图翻译",
        "The quick brown fox jumps over the lazy dog. "
        "This is a preview of the DaFeiYi translation popup.",
        mode="screenshot",
        anchor=anchor,
    )
    popup.set_result(
        "敏捷的棕色狐狸跳过了懒狗。这是大肥译翻译结果弹窗的预览效果。",
        "MyMemory（免费）",
        0.8,
    )

    def capture_popup() -> None:
        path = out_dir / "demo_popup.png"
        popup.grab().save(str(path))
        print(f"[DEMO_POPUP] {path}")
        controller._close_popup()
        QtCore.QTimer.singleShot(300, capture_settings)

    def capture_settings() -> None:
        controller.open_settings(TAB_GENERAL)
        dialog = controller._settings
        if dialog is None:
            controller.quit()
            return

        def grab_settings() -> None:
            path = out_dir / "demo_settings.png"
            dialog.grab().save(str(path))
            print(f"[DEMO_SETTINGS] {path}")
            dialog.close()
            controller.quit()

        QtCore.QTimer.singleShot(600, grab_settings)

    QtCore.QTimer.singleShot(700, capture_popup)


# ============================================================================
# 入口
# ============================================================================


def _live_test_dir() -> Path:
    path = Path.cwd() / "live_test"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _live_has_cjk(text: str) -> bool:
    import re

    return bool(re.search(r"[\u4e00-\u9fff]", str(text or "")))


def _write_live_report(name: str, text: str) -> Path:
    path = _live_test_dir() / name
    try:
        path.write_text(text, encoding="utf-8")
    except OSError:
        log.exception("写入直播字幕报告失败：%s", path)
    return path


def _run_live_models(controller: "DaFeiYi") -> None:
    from .live.models import MODEL_IDS, MODEL_SPECS, model_status

    settings = controller.live.settings
    lines = ["直播字幕识别模型（faster-whisper / CTranslate2）", ""]
    for model_id in MODEL_IDS:
        spec = MODEL_SPECS[model_id]
        status = model_status(spec, settings.asr_model_dir)
        mark = "已下载" if status["installed"] else "未下载"
        lines.append(
            f"{model_id:10s} {mark:4s} 约 {spec.size_text:10s} "
            f"{status['dir']}  {spec.label}"
        )
    text = "\n".join(lines)
    path = _write_live_report("models.txt", text)
    print(text)
    print(f"[LIVE_MODELS] {path}")
    controller.quit(0)


def _run_live_file_test(controller: "DaFeiYi", audio_path: str) -> None:
    """对音频文件跑 VAD → ASR → 翻译，验证不依赖音频设备的完整链路。"""
    import time

    from .live.asr import FasterWhisperAsr, LiveTextFilter
    from .live.audio import read_audio_file
    from .live.subtitle_window import SubtitleWindow
    from .live.translator import build_live_chain
    from .live.vad import SileroVadSession, VadSegmenter

    out_dir = _live_test_dir()
    path = Path(audio_path)
    if not path.is_file():
        print(f"[LIVE_TEST] 音频文件不存在：{path}")
        controller.quit(2)
        return
    settings = controller.live.settings
    if not settings.model_installed:
        text = (
            f"识别模型 {settings.asr_model} 未下载。\n"
            f"请打开设置 → 直播字幕下载（预期目录：{settings.model_path}）。"
        )
        _write_live_report("live_test_report.txt", "LIVE_TEST_FAIL\n" + text)
        print("[LIVE_TEST] " + text.replace("\n", " "))
        controller.quit(2)
        return

    report: list[str] = [
        "LIVE_TEST",
        f"audio={path}",
        f"src={settings.src} dst={settings.dst} model={settings.asr_model}",
    ]
    window = SubtitleWindow(
        font_size=settings.subtitle_font_size,
        opacity=settings.subtitle_opacity,
        show_source=settings.show_source,
        show_previous=settings.show_previous,
        locked=True,
    )
    window.set_status("正在分析测试音频…", "loading")
    window.show()
    QtWidgets.QApplication.processEvents()

    try:
        audio, sample_rate = read_audio_file(path)
        duration = audio.size / float(sample_rate or 16000)
        report.append(f"duration={duration:.2f}s")
        t0 = time.monotonic()
        session = SileroVadSession()
        segmenter = VadSegmenter(
            session.probability,
            min_speech_ms=max(250, int(settings.min_segment_sec * 1000)),
            min_silence_ms=settings.vad_silence_ms,
            max_segment_sec=settings.max_segment_sec,
        )
        segments = segmenter.feed(audio) + segmenter.flush()
        report.append(f"vad_segments={len(segments)} ({time.monotonic() - t0:.2f}s)")
        if not segments:
            report.append("没有检测到人声（VAD 未切出语音段）")
            _finish_live_file_test(controller, window, out_dir, report, False)
            return

        asr = FasterWhisperAsr(
            settings.model_path,
            language=settings.src,
            device=settings.asr_device,
        )
        load_start = time.monotonic()
        asr.load()
        report.append(f"model_load={time.monotonic() - load_start:.2f}s")
        chain = build_live_chain(controller.config)
        if not chain.engines:
            report.append("没有启用翻译引擎")
            _finish_live_file_test(controller, window, out_dir, report, False)
            return
        text_filter = LiveTextFilter()
        rows: list[dict] = []
        for index, segment in enumerate(segments, start=1):
            asr_start = time.monotonic()
            result = asr.transcribe(segment.samples)
            asr_sec = time.monotonic() - asr_start
            text, reason = text_filter.evaluate(result)
            if not text:
                report.append(
                    f"segment{index}: filtered={reason} raw={result.text!r}"
                )
                continue
            trans_start = time.monotonic()
            try:
                translated, engine = chain.translate(text, settings.src, settings.dst)
            except Exception as exc:  # noqa: BLE001
                report.append(f"segment{index}: translate_error={exc}")
                window.push(text, "⚠ 翻译失败", "", asr_sec)
                QtWidgets.QApplication.processEvents()
                continue
            trans_sec = time.monotonic() - trans_start
            latency = asr_sec + trans_sec
            rows.append(
                {
                    "source": text,
                    "translated": translated,
                    "engine": engine,
                    "asr_sec": asr_sec,
                    "translate_sec": trans_sec,
                    "latency": latency,
                    "audio_sec": round(segment.duration, 2),
                }
            )
            report.append(
                f"segment{index}: audio={segment.duration:.2f}s asr={asr_sec:.2f}s "
                f"translate={trans_sec:.2f}s latency={latency:.2f}s engine={engine}"
            )
            report.append(f"  src={text}")
            report.append(f"  dst={translated}")
            window.push(text, translated, engine, latency)
            QtWidgets.QApplication.processEvents()
        report.append(f"translated={len(rows)}")
        ok = bool(rows) and any(_live_has_cjk(row["translated"]) for row in rows)
        _finish_live_file_test(controller, window, out_dir, report, ok)
    except Exception as exc:  # noqa: BLE001 - 诊断入口要给出明确失败原因
        log.exception("直播字幕离线测试失败")
        report.append(f"error={exc}")
        _finish_live_file_test(controller, window, out_dir, report, False)


def _finish_live_file_test(
    controller: "DaFeiYi",
    window,
    out_dir: Path,
    report: list[str],
    ok: bool,
) -> None:
    try:
        window.set_status("测试完成" if ok else "测试失败", "listening" if ok else "error")
        QtWidgets.QApplication.processEvents()
        shot = out_dir / "live_subtitle.png"
        window.grab().save(str(shot))
        report.append(f"screenshot={shot}")
    except Exception:  # noqa: BLE001
        log.exception("保存直播字幕截图失败")
    try:
        window.close()
    except Exception:  # noqa: BLE001
        pass
    report.append("LIVE_TEST_PASS" if ok else "LIVE_TEST_FAIL")
    text = "\n".join(report)
    path = _write_live_report("live_test_report.txt", text)
    print("LIVE_TEST_PASS" if ok else "LIVE_TEST_FAIL")
    print(f"[LIVE_TEST_REPORT] {path}")
    controller.quit(0 if ok else 1)


def _run_live_loopback_test(controller: "DaFeiYi", audio_path: str) -> None:
    """真实回环：播放 WAV，同时采集系统声音，等待中文字幕出现。"""
    import threading
    import time

    out_dir = _live_test_dir()
    path = Path(audio_path)
    settings = controller.live.settings
    report: list[str] = [
        "LIVE_LOOPBACK_TEST",
        f"audio={path}",
        f"src={settings.src} dst={settings.dst} model={settings.asr_model}",
    ]
    if not path.is_file() or path.suffix.lower() != ".wav":
        report.append("需要一个 .wav 文件（winsound 播放）")
        _finish_live_loopback(controller, out_dir, report, False)
        return
    if not settings.model_installed:
        report.append(f"模型未下载：{settings.model_path}")
        _finish_live_loopback(controller, out_dir, report, False)
        return

    state = {
        "finished": False,
        "started": False,
        "audio_started": 0.0,
        "audio_done": 0.0,
        "rows": [],
        "status": [],
    }

    def play_audio() -> None:
        try:
            import winsound

            state["audio_started"] = time.monotonic()
            winsound.PlaySound(str(path), winsound.SND_FILENAME)
            state["audio_done"] = time.monotonic()
        except Exception as exc:  # noqa: BLE001
            state["status"].append(f"播放测试音频失败：{exc}")
            log.exception("播放直播测试音频失败")

    def on_running(running: bool) -> None:
        if running and not state["started"]:
            state["started"] = True
            report.append(f"capture_started={time.monotonic():.2f}")
            threading.Thread(target=play_audio, daemon=True).start()

    def on_subtitle(result: dict) -> None:
        if state["finished"]:
            return
        row = {
            "source": str(result.get("source") or ""),
            "translated": str(result.get("translated") or ""),
            "engine": str(result.get("engine") or ""),
            "latency": float(result.get("latency") or 0.0),
        }
        state["rows"].append(row)
        report.append(
            f"subtitle latency={row['latency']:.2f}s engine={row['engine']}"
        )
        report.append(f"  src={row['source']}")
        report.append(f"  dst={row['translated']}")
        QtCore.QTimer.singleShot(700, lambda: finish("got_subtitle"))

    def on_status(text: str, level: str) -> None:
        state["status"].append(f"{level}:{text}")

    def finish(reason: str) -> None:
        if state["finished"]:
            return
        state["finished"] = True
        report.append(f"finish={reason}")
        window = controller.live.window
        if window is not None:
            try:
                window.set_status("测试完成", "listening")
                QtWidgets.QApplication.processEvents()
                shot = out_dir / "live_loopback.png"
                window.grab().save(str(shot))
                report.append(f"screenshot={shot}")
            except Exception:  # noqa: BLE001
                log.exception("保存回环测试截图失败")
        controller.live.stop()
        ok = bool(state["rows"]) and any(
            _live_has_cjk(row["translated"]) for row in state["rows"]
        )
        _finish_live_loopback(controller, out_dir, report, ok)

    controller.live.running_changed.connect(on_running)
    controller.live.subtitle_ready.connect(on_subtitle)
    controller.live.status_changed.connect(on_status)
    controller.live.start()
    QtCore.QTimer.singleShot(90000, lambda: finish("timeout"))
    QtCore.QTimer.singleShot(25000, lambda: finish("timeout_25s"))


def _finish_live_loopback(
    controller: "DaFeiYi", out_dir: Path, report: list[str], ok: bool
) -> None:
    try:
        shot = out_dir / "live_loopback.png"
        if not shot.exists():
            window = controller.live.window
            if window is not None and window.isVisible():
                window.grab().save(str(shot))
                report.append(f"screenshot={shot}")
    except Exception:  # noqa: BLE001
        log.exception("保存回环测试截图失败")
    report.append("LIVE_LOOPBACK_PASS" if ok else "LIVE_LOOPBACK_FAIL")
    path = _write_live_report("live_loopback_report.txt", "\n".join(report))
    print("LIVE_LOOPBACK_PASS" if ok else "LIVE_LOOPBACK_FAIL")
    print(f"[LIVE_LOOPBACK_REPORT] {path}")
    controller.quit(0 if ok else 1)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="大肥译（DaFeiYi）")
    parser.add_argument("--selftest", action="store_true", help="运行离线自检后退出")
    parser.add_argument("--smoke", action="store_true", help="GUI 冒烟测试：启动后自动退出")
    parser.add_argument("--demo", action="store_true", help="生成界面预览截图后退出")
    parser.add_argument(
        "--capture-test", action="store_true", dest="capture_test", help="OCR + 翻译流水线测试"
    )
    parser.add_argument(
        "--flow-test", action="store_true", dest="flow_test", help="在线翻译与直播管道测试"
    )
    parser.add_argument(
        "--pet-demo",
        action="store_true",
        dest="pet_demo",
        help="展示电子宠物各状态并截图后退出（用于验收/文档）",
    )
    parser.add_argument(
        "--tts-test",
        action="store_true",
        dest="tts_test",
        help="实际朗读一小段并退出（用于验证系统语音/打包版）",
    )
    parser.add_argument(
        "--voice-list",
        action="store_true",
        dest="voice_list",
        help="列出可用声线（系统语音 / 在线音色 / 声线包）后退出",
    )
    parser.add_argument(
        "--voice-test",
        metavar="ID",
        default=None,
        dest="voice_test",
        help="用指定声线朗读测试句后退出（ID：system / edge / 声线包 id）",
    )
    parser.add_argument(
        "--reader-test",
        action="store_true",
        dest="reader_test",
        help="阅读模式端到端自检：对配置里的监测区域翻页并等待自动翻译",
    )
    parser.add_argument(
        "--frame-test",
        action="store_true",
        dest="frame_test",
        help="验证阅读模式可视化捕获框：框内点击穿透、边框拖动/缩放（会短暂占用鼠标）",
    )
    parser.add_argument(
        "--live-test",
        metavar="AUDIO",
        default=None,
        dest="live_test",
        help="直播字幕离线自检：对 WAV/MP3 做 VAD+ASR+翻译并截图后退出",
    )
    parser.add_argument(
        "--live-loopback-test",
        metavar="AUDIO",
        default=None,
        dest="live_loopback_test",
        help="直播字幕真实回环自检：播放 WAV，同时采集系统声音并等待中文字幕",
    )
    parser.add_argument(
        "--live-models",
        action="store_true",
        dest="live_models",
        help="列出直播识别模型与下载状态后退出",
    )
    parser.add_argument("-c", "--config", default=None, help="指定配置文件路径（可启动多实例）")
    parser.add_argument(
        "--allow-multiple",
        action="store_true",
        dest="allow_multiple",
        help=argparse.SUPPRESS,
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    # 打包为 windowed exe 时 stdout/stderr 为 None，先兜底避免 print/logging 崩溃
    import os

    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    _setup_logging()
    if args.selftest:
        return run_selftest()
    _enable_dpi_awareness()
    try:
        QtGui.QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
            QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
    except Exception:
        pass
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_DISPLAY_NAME)
    app.setOrganizationName(ORG_NAME)
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(APP_QSS)

    first, _mutex = _single_instance()
    allow_multiple = bool(args.config) or bool(args.allow_multiple)
    if (
        not first
        and not allow_multiple
        and not (
            args.demo
            or args.capture_test
            or args.flow_test
            or args.smoke
            or args.pet_demo
            or args.tts_test
            or args.voice_list
            or args.voice_test
            or args.reader_test
            or args.frame_test
            or args.live_test
            or args.live_loopback_test
            or args.live_models
        )
    ):
        QtWidgets.QMessageBox.information(
            None, APP_DISPLAY_NAME, "大肥译已在运行，请在系统托盘中查看。"
        )
        return 0

    try:
        controller = DaFeiYi(app, config_path=args.config)
    except Exception as exc:  # noqa: BLE001 - 启动失败必须给用户明确提示
        log.exception("启动失败")
        QtWidgets.QMessageBox.critical(None, APP_DISPLAY_NAME, f"启动失败：{exc}")
        return 1
    app._dafeiyi_controller = controller  # type: ignore[attr-defined]
    app.aboutToQuit.connect(controller.hotkeys.shutdown)

    if args.demo:
        QtCore.QTimer.singleShot(400, lambda: _run_demo(controller))
    elif args.pet_demo:
        QtCore.QTimer.singleShot(600, lambda: _run_pet_demo(controller))
    elif args.tts_test:
        QtCore.QTimer.singleShot(400, lambda: _run_tts_test(controller))
    elif args.voice_list:
        QtCore.QTimer.singleShot(400, lambda: _run_voice_list(controller))
    elif args.voice_test:
        QtCore.QTimer.singleShot(
            400, lambda: _run_voice_test(controller, str(args.voice_test))
        )
    elif args.reader_test:
        QtCore.QTimer.singleShot(1000, lambda: _run_reader_test(controller))
    elif args.frame_test:
        QtCore.QTimer.singleShot(900, lambda: _run_frame_test(controller))
    elif args.live_models:
        QtCore.QTimer.singleShot(400, lambda: _run_live_models(controller))
    elif args.live_test:
        QtCore.QTimer.singleShot(
            600, lambda: _run_live_file_test(controller, str(args.live_test))
        )
    elif args.live_loopback_test:
        QtCore.QTimer.singleShot(
            900, lambda: _run_live_loopback_test(controller, str(args.live_loopback_test))
        )
    elif args.capture_test:
        QtCore.QTimer.singleShot(400, lambda: _run_capture_test(controller))
    elif args.flow_test:
        QtCore.QTimer.singleShot(400, lambda: _run_flow_test(controller))
    elif args.smoke:
        def smoke_done() -> None:
            log.info("SMOKE_OK hotkeys=%s engines=%s", controller.hotkeys.active(), controller.chain.engine_names)
            controller.quit()

        QtCore.QTimer.singleShot(2500, smoke_done)

    return app.exec()
