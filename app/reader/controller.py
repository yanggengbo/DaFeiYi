"""漫画 / 小说阅读模式：持续监测一块屏幕区域，画面稳定后自动 OCR + 翻译。

工作方式：

1. 用户按 ``Ctrl+Alt+R``（可改）或点托盘菜单，框选漫画/小说的文字区域；
2. 定时（默认 0.8 秒）截取该区域并计算缩略灰度指纹；
3. 翻页 / 滚动导致画面变化时，等画面稳定（默认 0.7 秒）再抓一张干净截图；
4. 后台线程 OCR + 走翻译引擎链，结果追加到置顶的阅读翻译面板；
5. 同一段文字重复出现时自动跳过，避免反复翻译。
"""
from __future__ import annotations

import difflib
import logging
import re
import time
from dataclasses import dataclass, replace
from typing import Callable

from PySide6 import QtCore, QtGui, QtWidgets

from ..config import Config
from ..core import tts as tts_core
from ..core.overlay import RegionOverlay
from ..core.textproc import prepare_source_text
from .frame import CaptureFrame
from .panel import ReaderPanel

log = logging.getLogger("dafeiyi.reader")

SAMPLE_SIZE = 96
CHANGE_TOLERANCE = 18
SENSITIVITY_THRESHOLDS = {"low": 0.05, "medium": 0.02, "high": 0.008}
SENSITIVITY_LABELS = {
    "low": "低（画面变化明显才翻译）",
    "medium": "中（推荐）",
    "high": "高（轻微变化也翻译）",
}
SIMILARITY_SKIP = 0.92
AUTO_READ_LIMIT = 600
MIN_REGION_SIZE = 24
MIN_TEXT_CHARS = 2


def _clamp_int(value, low: int, high: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _rect_to_value(rect: QtCore.QRect | None) -> list[int] | None:
    if rect is None or rect.width() <= 0 or rect.height() <= 0:
        return None
    return [rect.x(), rect.y(), rect.width(), rect.height()]


def _rect_from_value(value) -> QtCore.QRect | None:
    if isinstance(value, dict):
        try:
            value = [value.get("x"), value.get("y"), value.get("w"), value.get("h")]
        except AttributeError:
            return None
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        x, y, w, h = (int(item) for item in value)
    except (TypeError, ValueError):
        return None
    if w < MIN_REGION_SIZE or h < 16:
        return None
    return QtCore.QRect(x, y, w, h)


def _virtual_desktop() -> QtCore.QRect:
    union = QtCore.QRect()
    for screen in QtGui.QGuiApplication.screens():
        union = union.united(screen.geometry())
    return union if not union.isEmpty() else QtCore.QRect(0, 0, 1280, 720)


def _clamp_region(rect: QtCore.QRect | None) -> QtCore.QRect | None:
    if rect is None:
        return None
    clamped = rect.normalized().intersected(_virtual_desktop())
    if clamped.width() < MIN_REGION_SIZE or clamped.height() < 16:
        return None
    return clamped


def frame_signature(image: QtGui.QImage | None) -> bytes:
    """把画面缩成 48×48 灰度指纹，用于快速比较画面是否变化。"""
    if image is None or image.isNull():
        return b""
    scaled = image.convertToFormat(QtGui.QImage.Format.Format_Grayscale8).scaled(
        SAMPLE_SIZE,
        SAMPLE_SIZE,
        QtCore.Qt.AspectRatioMode.IgnoreAspectRatio,
        QtCore.Qt.TransformationMode.SmoothTransformation,
    )
    bits = scaled.constBits()
    try:
        return bytes(bits)
    except TypeError:  # pragma: no cover - 兼容不同的 PySide6 绑定
        return bytes(bits.tobytes())


def frame_difference(previous: bytes, current: bytes) -> float:
    """两个指纹中“明显变化”的像素比例（0~1）；样本缺失时视为整屏变化。

    用变化像素占比而不是全图平均差，能灵敏地捕捉漫画/小说这种大留白页面上
    局部文字的变化（平均差会被大片空白稀释）。
    """
    if not previous or not current or len(previous) != len(current):
        return 1.0
    changed = 0
    for old, new in zip(previous, current):
        if abs(old - new) > CHANGE_TOLERANCE:
            changed += 1
    return changed / len(previous)


def _normalize_ocr_text(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


def texts_similar(previous: str, current: str) -> bool:
    """判断两段 OCR 文本是否基本相同（用于跳过重复翻译）。"""
    old = _normalize_ocr_text(previous)
    new = _normalize_ocr_text(current)
    if not old or not new:
        return False
    if old == new:
        return True
    if abs(len(old) - len(new)) / max(len(old), len(new)) > 0.5:
        return False
    return difflib.SequenceMatcher(None, old, new).ratio() >= SIMILARITY_SKIP


def _image_to_png(image: QtGui.QImage) -> bytes:
    buffer = QtCore.QBuffer()
    buffer.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


@dataclass(frozen=True)
class ReaderSettings:
    """阅读模式配置（从 ``reader`` 配置段解析）。"""

    region: QtCore.QRect | None = None
    interval_ms: int = 800
    settle_ms: int = 700
    sensitivity: str = "medium"
    auto_read: bool = False
    auto_scroll: bool = True
    newest_on_top: bool = False
    show_frame: bool = True
    keep_entries: int = 30
    panel_geometry: QtCore.QRect | None = None

    @classmethod
    def from_config(cls, config: Config) -> "ReaderSettings":
        sensitivity = str(config.get("reader.sensitivity", "medium") or "medium").lower()
        if sensitivity not in SENSITIVITY_THRESHOLDS:
            sensitivity = "medium"
        return cls(
            region=_rect_from_value(config.get("reader.region")),
            interval_ms=_clamp_int(config.get("reader.interval_ms"), 300, 3000, 800),
            settle_ms=_clamp_int(config.get("reader.settle_ms"), 200, 2000, 700),
            sensitivity=sensitivity,
            auto_read=bool(config.get("reader.auto_read", False)),
            auto_scroll=bool(config.get("reader.auto_scroll", True)),
            newest_on_top=bool(config.get("reader.newest_on_top", False)),
            show_frame=bool(config.get("reader.show_frame", True)),
            keep_entries=_clamp_int(config.get("reader.keep_entries"), 5, 100, 30),
            panel_geometry=_rect_from_value(config.get("reader.panel_geometry")),
        )


class _ReaderTaskSignals(QtCore.QObject):
    finished = QtCore.Signal(dict)
    failed = QtCore.Signal(str)


class _ReaderTask(QtCore.QRunnable):
    """后台 OCR + 翻译任务。"""

    def __init__(
        self,
        png: bytes,
        src: str,
        dst: str,
        ocr,
        chain,
        generation: int,
    ):
        super().__init__()
        self.signals = _ReaderTaskSignals()
        self.generation = generation
        self._png = png
        self._src = src
        self._dst = dst
        self._ocr = ocr
        self._chain = chain

    def run(self) -> None:  # noqa: D102 - QRunnable 接口
        try:
            raw = self._ocr.recognize(self._png, lang=self._src)
            text = prepare_source_text(raw or "")
            if len(re.sub(r"\s+", "", text)) < MIN_TEXT_CHARS:
                raise ValueError("画面中没有识别到文字")
            translated, engine = self._chain.translate(text, self._src, self._dst)
            if not translated.strip():
                raise ValueError("翻译结果为空")
            self.signals.finished.emit(
                {
                    "source": text,
                    "translated": translated,
                    "engine": engine,
                    "src": self._src,
                    "dst": self._dst,
                    "mode": "reader",
                    "thumbnail": None,
                }
            )
        except Exception as exc:  # noqa: BLE001 - 失败信息要回到界面
            self.signals.failed.emit(str(exc) or exc.__class__.__name__)


class ReaderController(QtCore.QObject):
    """阅读模式的区域监测、翻译队列与面板联动。"""

    translated = QtCore.Signal(dict)
    running_changed = QtCore.Signal(bool)

    def __init__(
        self,
        app: QtWidgets.QApplication,
        config: Config,
        ocr,
        chain,
        tts=None,
        *,
        notify: Callable[[str, str], None] | None = None,
        open_settings: Callable[[], None] | None = None,
        parent: QtCore.QObject | None = None,
    ):
        super().__init__(parent)
        self.app = app
        self.config = config
        self._ocr = ocr
        self._chain = chain
        self._tts = tts
        self._notify = notify
        self._open_settings = open_settings
        self._settings = ReaderSettings.from_config(config)
        self._region: QtCore.QRect | None = None
        self._panel: ReaderPanel | None = None
        self._frame: CaptureFrame | None = None
        self._overlay: RegionOverlay | None = None
        self._running = False
        self._paused = False
        self._selecting = False
        self._pending_autostart = False
        self._shutting_down = False
        self._dirty = False
        self._in_tick = False
        self._prev_sig = b""
        self._last_change = 0.0
        self._generation = 0
        self._busy = False
        self._pending = False
        self._last_source = ""
        self._seen = 0
        self._fail_count = 0
        self._last_error = ""
        self._status_text = ""
        self._tasks: set[_ReaderTask] = set()
        self._pool = QtCore.QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._timer = QtCore.QTimer(self)
        self._timer.setTimerType(QtCore.Qt.TimerType.CoarseTimer)
        self._timer.timeout.connect(self._on_tick)
        self._save_timer = QtCore.QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(600)
        self._save_timer.timeout.connect(self._save_state)

    # ------------------------------------------------------------------
    # 查询与生命周期
    # ------------------------------------------------------------------
    @property
    def available(self) -> bool:
        return self._ocr is not None and self._chain is not None

    @property
    def running(self) -> bool:
        return self._running

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def translation_count(self) -> int:
        return self._seen

    @property
    def region(self) -> QtCore.QRect | None:
        return self._region

    @property
    def panel(self) -> ReaderPanel | None:
        return self._panel

    @property
    def frame(self) -> CaptureFrame | None:
        """可视化捕获框（未开启过阅读模式时为 None）。"""
        return self._frame

    @property
    def frame_visible(self) -> bool:
        return bool(
            self._frame is not None
            and self._frame.isVisible()
            and self._running
        )

    def start(self, region: QtCore.QRect | None = None, *, reselect: bool = False) -> None:
        """开启阅读模式；没有保存过区域时会先让用户框选。"""
        if not self.available:
            self._notify_safe("阅读模式", "OCR 或翻译引擎不可用，无法开始阅读模式。")
            return
        if self._running:
            self._raise_panel()
            return
        self._settings = ReaderSettings.from_config(self.config)
        target = _clamp_region(region) if region is not None else _clamp_region(self._settings.region)
        if reselect or target is None:
            self._pending_autostart = True
            self.select_region()
            return
        self._start_monitor(target)

    def stop(self) -> None:
        """停止监测并隐藏面板（已翻译内容保留，重新开启后继续显示）。"""
        if not self._running and self._panel is None:
            return
        self._running = False
        self._paused = False
        self._generation += 1
        self._timer.stop()
        self._dirty = False
        self._prev_sig = b""
        self._hide_frame()
        if self._panel is not None:
            self._panel.set_paused(False)
            self._panel.hide()
        self._save_state()
        self.running_changed.emit(False)
        log.info("阅读模式已停止")

    def toggle(self) -> None:
        if self._running:
            self.stop()
        else:
            self.start()

    def select_region(self) -> None:
        """弹出框选遮罩，重新选择监测区域。"""
        if self._selecting or self._overlay is not None:
            return
        if not self.available:
            self._notify_safe("阅读模式", "OCR 或翻译引擎不可用，无法开始阅读模式。")
            return
        self._selecting = True
        if self._running:
            self._timer.stop()
            if self._panel is not None:
                self._panel.set_status("请框选要持续监测的阅读区域…")
        self._hide_frame()
        overlay = RegionOverlay(
            hint_text="拖动框选要持续监测的阅读区域（漫画 / 小说文字区）    Enter 确认    Esc 取消",
            title="大肥译 阅读模式",
        )
        overlay.region_selected.connect(self._on_region_selected)
        overlay.cancelled.connect(self._on_region_cancelled)
        overlay.destroyed.connect(lambda *_: setattr(self, "_overlay", None))
        self._overlay = overlay
        overlay.show()
        log.info("阅读模式：等待框选监测区域")

    def apply_config(
        self,
        *,
        ocr=None,
        chain=None,
    ) -> None:
        """设置保存后刷新 OCR / 翻译引擎链与检测参数。

        阅读模式是长驻对象，如果一直持有创建时的引擎链，用户在设置里切换引擎后
        仍会继续用旧引擎（例如 MyMemory 额度已尽却还在请求它），所以这里必须
        同步主程序重建后的 OCR 与 chain。
        """
        if ocr is not None:
            self._ocr = ocr
        if chain is not None:
            self._chain = chain
        self._settings = ReaderSettings.from_config(self.config)
        if self._panel is not None:
            self._panel.set_keep_entries(self._settings.keep_entries)
            self._panel.set_auto_scroll(self._settings.auto_scroll)
            self._panel.set_newest_on_top(
                self._settings.newest_on_top, scroll=False
            )
            self._panel.set_frame_visible(self._settings.show_frame)
        if chain is not None:
            log.info(
                "阅读模式已切换到新引擎链：%s",
                getattr(chain, "engine_names", chain),
            )
        if self._running:
            self._timer.setInterval(self._settings.interval_ms)
            self._sync_frame_visibility()
            if self._frame is not None:
                self._frame.set_paused(self._paused)
            if not self._paused:
                self._timer.start()
                self._prev_sig = b""
                self._set_status("设置已更新，监测中：等待画面变化…")

    def shutdown(self) -> None:
        self._shutting_down = True
        self._timer.stop()
        self._generation += 1
        self._save_state()
        if self._overlay is not None:
            try:
                self._overlay.close()
            except RuntimeError:
                pass
            self._overlay = None
        if self._panel is not None:
            try:
                self._panel.close_requested.disconnect()
            except (RuntimeError, TypeError):
                pass
            self._panel.hide()
            self._panel.deleteLater()
            self._panel = None
        if self._frame is not None:
            try:
                self._frame.hide()
                self._frame.close()
                self._frame.deleteLater()
            except RuntimeError:
                pass
            self._frame = None
        self._pool.clear()

    # ------------------------------------------------------------------
    # 面板
    # ------------------------------------------------------------------
    def _ensure_panel(self) -> ReaderPanel:
        if self._panel is not None:
            return self._panel
        geometry = self._settings.panel_geometry
        if geometry is None and self._region is not None:
            geometry = self._default_panel_geometry(self._region)
        panel = ReaderPanel(
            keep_entries=self._settings.keep_entries,
            geometry=geometry,
            tts_available=bool(self._tts is not None and self._tts.available),
            auto_scroll=self._settings.auto_scroll,
            newest_on_top=self._settings.newest_on_top,
            frame_visible=self._settings.show_frame,
        )
        panel.close_requested.connect(self.stop)
        panel.reselect_requested.connect(self.select_region)
        panel.frame_visibility_changed.connect(self.set_frame_visible)
        panel.paused_changed.connect(self._on_paused)
        panel.order_changed.connect(self._on_order_changed)
        panel.settings_requested.connect(self._open_settings_safe)
        panel.speak_requested.connect(self._speak_latest)
        panel.cleared.connect(self._on_cleared)
        panel.geometry_changed.connect(self._on_panel_geometry)
        self._panel = panel
        return panel

    def _raise_panel(self) -> None:
        panel = self._panel
        if panel is not None:
            panel.show()
            panel.raise_()
            panel.activateWindow()
        frame = self._frame
        if frame is not None and frame.isVisible():
            frame.refresh()

    def _default_panel_geometry(self, region: QtCore.QRect) -> QtCore.QRect:
        screen = QtGui.QGuiApplication.screenAt(region.center())
        if screen is None:
            screen = QtGui.QGuiApplication.primaryScreen()
        avail = screen.availableGeometry()
        width = min(440, max(360, avail.width() // 4))
        height = min(640, max(420, avail.height() - 80))
        candidates = [
            QtCore.QRect(avail.right() - width - 16, avail.top() + 48, width, height),
            QtCore.QRect(avail.left() + 16, avail.top() + 48, width, height),
            QtCore.QRect(avail.left() + 16, avail.bottom() - height - 16, width, height),
        ]
        for candidate in candidates:
            if not candidate.intersects(region):
                return candidate
        return candidates[0]

    def _panel_intersects(self, region: QtCore.QRect) -> bool:
        panel = self._panel
        if panel is None or not panel.isVisible():
            return False
        return panel.frameGeometry().intersects(region)

    def _on_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        if self._panel is not None:
            self._panel.set_paused(self._paused)
        if self._frame is not None:
            self._frame.set_paused(self._paused)
            self._frame.set_active(self._running and not self._paused)
        if not self._running:
            return
        if self._paused:
            self._timer.stop()
            self._set_status("已暂停（点「继续」恢复自动翻译）")
        else:
            self._prev_sig = b""
            self._dirty = False
            self._timer.start()
            self._set_status("监测中：等待画面变化…")
        log.info("阅读模式%s", "暂停" if self._paused else "继续")

    def _on_order_changed(self, newest_on_top: bool) -> None:
        """面板上切换正/倒序后保存到配置。"""
        self._settings = replace(
            self._settings, newest_on_top=bool(newest_on_top)
        )
        self.config.set("reader.newest_on_top", bool(newest_on_top))
        self._save_timer.start()

    def _on_panel_geometry(self, rect: QtCore.QRect) -> None:
        self._settings = replace(self._settings, panel_geometry=rect)
        self._save_timer.start()

    def _open_settings_safe(self) -> None:
        if self._open_settings is not None:
            try:
                self._open_settings()
            except Exception:  # noqa: BLE001
                log.exception("打开阅读模式设置失败")

    # ------------------------------------------------------------------
    # 可视化捕获框
    # ------------------------------------------------------------------
    def _ensure_frame(self) -> CaptureFrame:
        if self._frame is not None:
            return self._frame
        frame = CaptureFrame()
        frame.region_changed.connect(self._on_frame_region_changed)
        frame.adjusting_changed.connect(self._on_frame_adjusting)
        frame.visibility_changed.connect(self.set_frame_visible)
        frame.reselect_requested.connect(self.select_region)
        frame.close_requested.connect(self.stop)
        self._frame = frame
        return frame

    def set_frame_visible(self, visible: bool) -> None:
        """显示/隐藏可视化捕获框（面板按钮、右键菜单、设置页共用）。"""
        visible = bool(visible)
        self._settings = replace(self._settings, show_frame=visible)
        self.config.set("reader.show_frame", visible)
        self._save_timer.start()
        if self._panel is not None:
            self._panel.set_frame_visible(visible)
        self._sync_frame_visibility()
        if self._running:
            self._set_status(
                "已显示捕获框：蓝框内就是正在翻译的画面，拖边框可移动"
                if visible
                else "已隐藏捕获框；点面板「捕获框」或设置可重新显示"
            )
        log.info("阅读模式捕获框：%s", "显示" if visible else "隐藏")

    def _sync_frame_visibility(self) -> None:
        """按当前状态同步捕获框：运行且未隐藏时显示，否则隐藏。"""
        frame = self._frame
        if frame is None or self._region is None:
            return
        frame.set_region(self._region)
        frame.set_count(self._seen)
        frame.set_paused(self._paused)
        frame.set_active(self._running and not self._paused)
        should_show = bool(self._running and self._settings.show_frame)
        if should_show:
            frame.show()
            frame.refresh()
        else:
            frame.hide()

    def _hide_frame(self) -> None:
        if self._frame is not None:
            self._frame.set_active(False)
            self._frame.hide()

    def _on_frame_adjusting(self, adjusting: bool) -> None:
        """拖动/缩放捕获框时暂停检测，松手后翻译新画面。"""
        if not self._running:
            return
        if adjusting:
            self._timer.stop()
            self._set_status("正在调整捕获区（松手后自动翻译新画面）")
            log.info("阅读模式：开始调整捕获区")
            return
        self._prev_sig = b""
        self._dirty = True
        self._last_change = time.monotonic()
        if self._paused:
            self._set_status("已暂停：捕获区已更新，点「继续」恢复自动翻译")
        else:
            self._timer.setInterval(self._settings.interval_ms)
            self._timer.start()
            self._set_status("捕获区已调整，等待画面稳定…")
        log.info("阅读模式：捕获区调整结束 region=%s", self._region)

    def _on_frame_region_changed(self, region) -> None:
        rect = _clamp_region(region if isinstance(region, QtCore.QRect) else None)
        if rect is None:
            return
        self._region = rect
        self._settings = replace(self._settings, region=rect)
        self._save_region()
        if self._frame is not None:
            self._frame.set_region(rect)
        if self._panel is not None:
            self._panel.set_status(
                "已暂停：捕获区已更新"
                if self._paused
                else "监测区域已更新，等待画面稳定…"
            )
        log.info("阅读模式：捕获框调整后新区域 region=%s", rect)

    # ------------------------------------------------------------------
    # 监测
    # ------------------------------------------------------------------
    def _start_monitor(self, region: QtCore.QRect) -> None:
        self._region = region
        self._running = True
        self._paused = False
        self._pending_autostart = False
        self._generation += 1
        self._dirty = False
        self._prev_sig = b""
        self._last_change = 0.0
        self._fail_count = 0
        self._last_error = ""
        panel = self._ensure_panel()
        panel.set_keep_entries(self._settings.keep_entries)
        panel.set_auto_scroll(self._settings.auto_scroll)
        panel.set_newest_on_top(self._settings.newest_on_top, scroll=False)
        panel.set_frame_visible(self._settings.show_frame)
        self._seen = panel.entry_count
        panel.set_paused(False)
        panel.show()
        panel.raise_()
        if not self._visible_on_screen(panel.geometry()):
            panel.setGeometry(self._default_panel_geometry(region))
        if panel.frameGeometry().intersects(region):
            status = "监测中（面板与监测区域重叠，抓图时会临时隐藏面板）"
        else:
            status = "监测中：等待画面变化…"
        self._set_status(status)
        self._ensure_frame()
        self._sync_frame_visibility()
        self._save_region()
        self._timer.setInterval(self._settings.interval_ms)
        self._timer.start()
        self.running_changed.emit(True)
        self._notify_safe(
            "阅读模式已开启",
            "蓝框标出正在翻译的区域，框内可以直接点击/滚动；"
            "拖动蓝框边框可移动，拖四角可缩放。再按热键可关闭。",
        )
        log.info(
            "阅读模式启动 region=%s interval=%dms sensitivity=%s",
            region,
            self._settings.interval_ms,
            self._settings.sensitivity,
        )

    def _visible_on_screen(self, rect: QtCore.QRect) -> bool:
        for screen in QtGui.QGuiApplication.screens():
            if screen.availableGeometry().intersects(rect):
                return True
        return False

    def _save_region(self) -> None:
        if self._region is not None:
            self.config.set("reader.region", _rect_to_value(self._region))
            self._save_timer.start()

    def _save_state(self) -> None:
        settings = self._settings
        self.config.set("reader.interval_ms", int(settings.interval_ms))
        self.config.set("reader.settle_ms", int(settings.settle_ms))
        self.config.set("reader.sensitivity", settings.sensitivity)
        self.config.set("reader.auto_read", bool(settings.auto_read))
        self.config.set("reader.auto_scroll", bool(settings.auto_scroll))
        self.config.set("reader.newest_on_top", bool(settings.newest_on_top))
        self.config.set("reader.show_frame", bool(settings.show_frame))
        self.config.set("reader.keep_entries", int(settings.keep_entries))
        if self._region is not None:
            self.config.set("reader.region", _rect_to_value(self._region))
        if self._panel is not None:
            self.config.set("reader.panel_geometry", _rect_to_value(self._panel.geometry()))
        try:
            self.config.save()
        except OSError:
            log.warning("保存阅读模式设置失败", exc_info=True)

    # ------------------------------------------------------------------
    # 框选回调
    # ------------------------------------------------------------------
    def _on_region_selected(self, image, rect) -> None:
        self._overlay = None
        self._selecting = False
        region = _clamp_region(rect if isinstance(rect, QtCore.QRect) else None)
        if region is None:
            self._notify_safe("阅读模式", "选区太小，请重新框选更大一点的阅读区域。")
            if self._running:
                self._timer.start()
            return
        self._region = region
        self._settings = replace(self._settings, region=region)
        self._save_region()
        if self._running:
            self._dirty = False
            self._prev_sig = b""
            if self._panel is not None:
                self._panel.set_status("监测中：等待画面变化…")
            self._sync_frame_visibility()
            if not self._paused:
                self._timer.start()
            log.info("阅读模式：监测区域已更新 region=%s", region)
            return
        self._start_monitor(region)

    def _on_region_cancelled(self) -> None:
        self._overlay = None
        self._selecting = False
        if self._running:
            self._sync_frame_visibility()
            if not self._paused:
                self._timer.start()
            self._set_status("已取消框选，继续监测原区域")
            return
        if self._pending_autostart:
            self._pending_autostart = False
            self._notify_safe("阅读模式", "已取消框选，阅读模式未启动。")

    # ------------------------------------------------------------------
    # 画面检测
    # ------------------------------------------------------------------
    def _grab_region(self, rect: QtCore.QRect) -> QtGui.QImage | None:
        screens = [
            screen
            for screen in QtGui.QGuiApplication.screens()
            if screen.geometry().intersects(rect)
        ]
        if not screens:
            return None
        if len(screens) == 1:
            screen = screens[0]
            geo = screen.geometry()
            pixmap = screen.grabWindow(
                0,
                rect.x() - geo.x(),
                rect.y() - geo.y(),
                rect.width(),
                rect.height(),
            )
            if pixmap.isNull():
                return None
            image = pixmap.toImage()
            return None if image.isNull() else image.convertToFormat(
                QtGui.QImage.Format.Format_RGB32
            )
        return self._compose_across_screens(screens, rect)

    def _compose_across_screens(
        self,
        screens: list[QtGui.QScreen],
        rect: QtCore.QRect,
    ) -> QtGui.QImage | None:
        dpr = max(screen.devicePixelRatio() for screen in screens)
        canvas = QtGui.QImage(
            max(1, int(round(rect.width() * dpr))),
            max(1, int(round(rect.height() * dpr))),
            QtGui.QImage.Format.Format_RGB32,
        )
        canvas.fill(QtGui.QColor("#000000"))
        painter = QtGui.QPainter(canvas)
        painted = False
        for screen in screens:
            geo = screen.geometry()
            overlap = geo.intersected(rect)
            if overlap.isEmpty():
                continue
            pixmap = screen.grabWindow(0)
            if pixmap.isNull():
                continue
            scale_x = pixmap.width() / max(geo.width(), 1)
            scale_y = pixmap.height() / max(geo.height(), 1)
            source = QtCore.QRectF(
                (overlap.x() - geo.x()) * scale_x,
                (overlap.y() - geo.y()) * scale_y,
                overlap.width() * scale_x,
                overlap.height() * scale_y,
            )
            target = QtCore.QRectF(
                (overlap.x() - rect.x()) * dpr,
                (overlap.y() - rect.y()) * dpr,
                overlap.width() * dpr,
                overlap.height() * dpr,
            )
            painter.drawPixmap(target, pixmap, source)
            painted = True
        painter.end()
        return canvas if painted else None

    def _masked_signature(self, image: QtGui.QImage) -> bytes:
        masked = image
        if self._region is not None and self._panel_intersects(self._region):
            overlap = self._panel.frameGeometry().intersected(self._region)  # type: ignore[union-attr]
            if not overlap.isEmpty():
                masked = image.copy()
                sx = image.width() / max(1, self._region.width())
                sy = image.height() / max(1, self._region.height())
                local = QtCore.QRect(
                    int((overlap.x() - self._region.x()) * sx),
                    int((overlap.y() - self._region.y()) * sy),
                    max(1, int(overlap.width() * sx)),
                    max(1, int(overlap.height() * sy)),
                )
                painter = QtGui.QPainter(masked)
                painter.fillRect(local, QtGui.QColor(0, 0, 0))
                painter.end()
        return frame_signature(masked)

    def _on_tick(self) -> None:
        if (
            self._in_tick
            or self._busy
            or self._paused
            or not self._running
            or self._region is None
        ):
            return
        self._in_tick = True
        try:
            image = self._grab_region(self._region)
            if image is None:
                self._set_status("无法截取屏幕区域，请检查显示器状态")
                return
            signature = self._masked_signature(image)
            difference = frame_difference(self._prev_sig, signature)
            self._prev_sig = signature
            now = time.monotonic()
            threshold = SENSITIVITY_THRESHOLDS[self._settings.sensitivity]
            if difference >= threshold:
                self._last_change = now
                if not self._dirty:
                    self._set_status("画面变化中，等待稳定…")
                self._dirty = True
                return
            if self._dirty and (now - self._last_change) * 1000.0 >= self._settings.settle_ms:
                self._dirty = False
                self._process()
        finally:
            self._in_tick = False

    # ------------------------------------------------------------------
    # 识别 / 翻译
    # ------------------------------------------------------------------
    def _capture_clean(self) -> QtGui.QImage | None:
        if self._region is None:
            return None
        hidden = False
        panel = self._panel
        if panel is not None and self._panel_intersects(self._region):
            panel.setVisible(False)
            hidden = True
            QtWidgets.QApplication.processEvents(
                QtCore.QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents
            )
        try:
            return self._grab_region(self._region)
        finally:
            if hidden and panel is not None:
                panel.setVisible(True)

    def _process(self) -> None:
        if self._busy:
            self._pending = True
            return
        image = self._capture_clean()
        if image is None or image.isNull():
            self._set_status("抓图失败，稍后重试")
            return
        self._busy = True
        self._set_status("正在识别并翻译…")
        generation = self._generation
        task = _ReaderTask(
            _image_to_png(image),
            self.config.src_lang,
            self.config.dst_lang,
            self._ocr,
            self._chain,
            generation,
        )
        task.signals.finished.connect(
            lambda result, current=task: self._on_task_finished(current, result)
        )
        task.signals.failed.connect(
            lambda message, current=task: self._on_task_failed(current, message)
        )
        self._tasks.add(task)
        self._pool.start(task)

    def _on_task_finished(self, task: _ReaderTask, result: dict) -> None:
        self._tasks.discard(task)
        self._busy = False
        if not self._running or task.generation != self._generation:
            return
        source = str(result.get("source") or "")
        if texts_similar(self._last_source, source):
            self._set_status("画面内容未变化，已跳过")
            self._drain_pending()
            return
        self._last_source = source
        self._seen += 1
        result["mode"] = "reader"
        panel = self._ensure_panel()
        panel.add_entry(self._seen, result)
        self._set_status(f"已翻译第 {self._seen} 段（{result.get('engine') or '未知引擎'}）")
        if self._frame is not None:
            self._frame.set_count(self._seen)
        log.info(
            "阅读模式翻译完成 #%d engine=%s chars=%d",
            self._seen,
            result.get("engine"),
            len(source),
        )
        self.translated.emit(result)
        if self._settings.auto_read:
            self._auto_read(result)
        self._drain_pending()

    def _on_task_failed(self, task: _ReaderTask, message: str) -> None:
        self._tasks.discard(task)
        self._busy = False
        if not self._running or task.generation != self._generation:
            return
        self._fail_count += 1
        text = message.strip() or "识别或翻译失败"
        self._set_status(f"失败：{text}")
        log.warning("阅读模式处理失败：%s", text)
        if text != self._last_error:
            self._last_error = text
            self._notify_safe("阅读模式", f"这一段翻译失败：{text}")
        self._drain_pending()

    def _drain_pending(self) -> None:
        if self._pending and self._running and not self._paused:
            self._pending = False
            QtCore.QTimer.singleShot(120, self._process)

    # ------------------------------------------------------------------
    # 其它操作
    # ------------------------------------------------------------------
    def _auto_read(self, result: dict) -> None:
        if self._tts is None:
            return
        text = str(result.get("translated") or "").strip()
        if not text:
            return
        if len(tts_core.prepare_text(text)) > AUTO_READ_LIMIT:
            self._set_status("译文超过 600 字，未自动朗读")
            return
        self._tts.speak(text, str(result.get("dst") or self.config.dst_lang), kind="reader")

    def _speak_latest(self) -> None:
        panel = self._panel
        result = panel.latest_result() if panel is not None else None
        if not result:
            self._set_status("还没有可朗读的译文。")
            return
        if self._tts is None or not self._tts.available:
            self._set_status("当前没有可用的声线。")
            return
        self._tts.speak(
            str(result.get("translated") or ""),
            str(result.get("dst") or self.config.dst_lang),
            kind="reader",
        )

    def _on_cleared(self) -> None:
        self._last_source = ""
        self._seen = 0
        if self._frame is not None:
            self._frame.set_count(0)

    def _set_status(self, text: str) -> None:
        self._status_text = text
        panel = self._panel
        if panel is not None:
            panel.set_status(text)
        if self._frame is not None:
            self._frame.set_status(text)

    def _notify_safe(self, title: str, message: str) -> None:
        if self._notify is None:
            return
        try:
            self._notify(title, message)
        except Exception:  # noqa: BLE001 - 通知失败不能影响监测
            log.exception("阅读模式通知失败")
