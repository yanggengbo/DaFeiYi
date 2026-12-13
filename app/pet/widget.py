"""电子宠物窗口：2D 精灵绘制、待机动画、拖动、点击互动、右键菜单。"""
from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass

import cv2
import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from .behavior import (
    DRAG,
    GREET,
    HAPPY,
    IDLE,
    SLEEP,
    SPEAK,
    WAKE,
    PetBehavior,
)
from .bubble import SpeechBubble
from .pack import PetClip, PetPack


@dataclass
class _Particle:
    glyph: str
    x: float
    y: float
    vx: float
    vy: float
    life: float
    age: float
    size: int
    color: QtGui.QColor


class PetWindow(QtWidgets.QWidget):
    """置顶、无边框、透明背景的宠物窗口。"""

    pat_requested = QtCore.Signal()
    greet_requested = QtCore.Signal()
    menu_requested = QtCore.Signal(QtCore.QPoint)
    position_changed = QtCore.Signal(QtCore.QPoint)
    scale_requested = QtCore.Signal(int)  # 滚轮 +1/-1

    def __init__(
        self,
        pack: PetPack,
        behavior: PetBehavior,
        *,
        scale: float = 1.0,
        always_on_top: bool = True,
        bubble_enabled: bool = True,
    ):
        super().__init__(None)
        self.pack = pack
        self.behavior = behavior
        self._scale = max(0.3, min(3.0, float(scale)))
        self._always_on_top = bool(always_on_top)
        self._bubble_enabled = bool(bubble_enabled)
        self._base_flags = (
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.Tool
            | QtCore.Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self._apply_window_flags()
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowTitle("DaFeiYiPet")
        self.setCursor(QtCore.Qt.CursorShape.OpenHandCursor)

        self._pixmaps: dict[tuple[str, int, float], QtGui.QPixmap] = {}
        self._mask_scale = -1.0
        self._mask_dpr = -1.0
        self._dpr = self.devicePixelRatioF()
        self._now = time.monotonic()
        self._last_tick = self._now
        self._state_started = self._now
        self._prev_state = behavior.state
        self._clip_name = ""
        self._clip_started = self._now
        self._clip_frame = -1
        self._particles: list[_Particle] = []
        self._rng = random.Random()
        self._fx_accum = 0.0

        self._press_global: QtCore.QPoint | None = None
        self._drag_offset = QtCore.QPoint()
        self._dragging = False
        self._ignore_release = False
        self._drag_tilt = 0.0
        self._drag_vx = 0.0
        self._last_move_time = 0.0
        self._last_move_x = 0.0

        self._click_timer = QtCore.QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(230)
        self._click_timer.timeout.connect(self._emit_pat)

        self._bubble = SpeechBubble()
        self._bubble.set_name(pack.name)
        self.set_bubble_enabled(bubble_enabled)

        self._timer = QtCore.QTimer(self)
        self._timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

        self._apply_canvas_size()
        self._rebuild_mask()

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------
    @property
    def scale(self) -> float:
        return self._scale

    @property
    def bubble_enabled(self) -> bool:
        return self._bubble_enabled

    def _apply_window_flags(self) -> None:
        flags = self._base_flags
        if self._always_on_top:
            flags |= QtCore.Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)

    def _apply_canvas_size(self) -> None:
        width = max(64, int(round(self.pack.canvas_width * self._scale)))
        height = max(64, int(round(self.pack.canvas_height * self._scale)))
        self.resize(width, height)

    def set_scale(self, scale: float) -> None:
        """改变显示大小，保持脚底中心位置不动。"""
        new_scale = max(0.3, min(3.0, float(scale)))
        if abs(new_scale - self._scale) < 1e-3:
            return
        old_bottom = self.pos() + QtCore.QPoint(self.width() // 2, self.height())
        self._scale = new_scale
        self._pixmaps.clear()
        self._apply_canvas_size()
        new_pos = old_bottom - QtCore.QPoint(self.width() // 2, self.height())
        self.move(self.clamp_position(new_pos))
        self._rebuild_mask()
        self.update()

    def set_always_on_top(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._always_on_top:
            return
        self._always_on_top = enabled
        was_visible = self.isVisible()
        self.setWindowFlags(self.windowFlags())
        self._apply_window_flags()
        if was_visible:
            self.show()
            self.raise_()

    def set_bubble_enabled(self, enabled: bool) -> None:
        self._bubble_enabled = bool(enabled)
        if not self._bubble_enabled:
            self._bubble.hide_now()

    def set_pack(self, pack: PetPack) -> None:
        self.pack = pack
        self._pixmaps.clear()
        self._clip_name = ""
        self._clip_frame = -1
        self._particles.clear()
        self._bubble.set_name(pack.name)
        self._apply_canvas_size()
        self._rebuild_mask()
        self.update()

    # ------------------------------------------------------------------
    # 气泡
    # ------------------------------------------------------------------
    def show_bubble(self, text: str, duration_ms: int = 3000) -> None:
        if not self._bubble_enabled or not text.strip():
            return
        self._bubble.set_name(self.pack.name)
        self._bubble.show_text(text, self.head_anchor_global(), duration_ms=duration_ms)

    def hide_bubble(self) -> None:
        self._bubble.hide_now()

    def head_anchor_global(self) -> QtCore.QPoint:
        return self.mapToGlobal(
            QtCore.QPoint(self.width() // 2, max(8, int(self.height() * 0.185)))
        )

    # ------------------------------------------------------------------
    # 位置
    # ------------------------------------------------------------------
    def clamp_position(self, position: QtCore.QPoint) -> QtCore.QPoint:
        center = position + QtCore.QPoint(self.width() // 2, self.height() // 2)
        screen = QtGui.QGuiApplication.screenAt(center)
        if screen is None:
            screen = QtGui.QGuiApplication.primaryScreen()
        if screen is None:
            return position
        area = screen.availableGeometry()
        width, height = self.width(), self.height()
        x = max(area.left() - int(width * 0.25), min(position.x(), area.right() - int(width * 0.75)))
        y = max(area.top() - int(height * 0.2), min(position.y(), area.bottom() - int(height * 0.75)))
        return QtCore.QPoint(x, y)

    def default_position(self) -> QtCore.QPoint:
        screen = QtGui.QGuiApplication.primaryScreen()
        if screen is None:
            return QtCore.QPoint(80, 80)
        area = screen.availableGeometry()
        return QtCore.QPoint(
            area.right() - self.width() - 40,
            area.bottom() - self.height() - 48,
        )

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def showEvent(self, event: QtGui.QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        self._last_tick = time.monotonic()
        self._timer.start()
        self._rebuild_mask()

    def hideEvent(self, event: QtGui.QHideEvent) -> None:  # noqa: N802
        self._timer.stop()
        self._bubble.hide_now()
        super().hideEvent(event)

    def moveEvent(self, event: QtGui.QMoveEvent) -> None:  # noqa: N802
        if self._bubble.is_showing():
            self._bubble.follow(self.head_anchor_global())
        super().moveEvent(event)

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:  # noqa: N802
        self._timer.stop()
        self._bubble.close()
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # 渲染
    # ------------------------------------------------------------------
    def _total_scale(self) -> float:
        return self._scale

    def _frame_pixmap(self, clip: PetClip, index: int) -> QtGui.QPixmap:
        dpr = self.devicePixelRatioF()
        key = (clip.name, index, round(dpr * 100))
        cached = self._pixmaps.get(key)
        if cached is not None:
            return cached
        frame = clip.frames[index % len(clip.frames)]
        pixmap = QtGui.QPixmap(str(frame.path))
        if pixmap.isNull():
            raise RuntimeError(f"无法读取宠物图片：{frame.path}")
        width = max(1, int(round(self.pack.canvas_width * self._scale * dpr)))
        height = max(1, int(round(self.pack.canvas_height * self._scale * dpr)))
        pixmap = pixmap.scaled(
            width,
            height,
            QtCore.Qt.AspectRatioMode.IgnoreAspectRatio,
            QtCore.Qt.TransformationMode.SmoothTransformation,
        )
        pixmap.setDevicePixelRatio(dpr)
        self._pixmaps[key] = pixmap
        return pixmap

    def _resolve_clip(self) -> str:
        state = self.behavior.state
        if state == IDLE:
            if self.behavior.look == "side" and self.pack.has_clip("idle_side"):
                return "idle_side"
            if self.behavior.look == "back" and self.pack.has_clip("idle_back"):
                return "idle_back"
            return "idle"
        if state == HAPPY:
            return "happy" if self.pack.has_clip("happy") else "idle"
        if state == GREET:
            if self.pack.has_clip("turn"):
                return "turn"
            return "greet" if self.pack.has_clip("greet") else "idle"
        if state == DRAG:
            return "drag" if self.pack.has_clip("drag") else "idle"
        if state == SLEEP:
            return "sleep" if self.pack.has_clip("sleep") else "idle"
        if state == SPEAK:
            return "speak" if self.pack.has_clip("speak") else "idle"
        return "idle"

    def _frame_index(self, clip: PetClip, now: float) -> int:
        if len(clip.frames) <= 1:
            return 0
        offset = max(0.0, now - self._clip_started)
        index = int(offset * clip.fps)
        if clip.loop:
            return index % len(clip.frames)
        return min(len(clip.frames) - 1, index)

    def _motion(self, now: float) -> tuple[float, float, float, float]:
        """返回 (上下浮动px, 旋转角度, 横向缩放, 纵向缩放)。"""
        state = self.behavior.state
        elapsed = max(0.0, now - self._state_started)
        scale = self._scale
        bob = 0.0
        tilt = 0.0
        sx = 1.0
        sy = 1.0
        if state == IDLE:
            bob = math.sin(now * 2 * math.pi / 3.6) * 3.0 * scale
            tilt = math.sin(now * 2 * math.pi / 7.2) * 1.1
            sy = 1.0 + math.sin(now * 2 * math.pi / 3.6) * 0.008
            sx = 1.0 - math.sin(now * 2 * math.pi / 3.6) * 0.004
        elif state == SLEEP:
            bob = math.sin(now * 2 * math.pi / 5.2) * 1.6 * scale
            sy = 1.0 + math.sin(now * 2 * math.pi / 5.2) * 0.012
            tilt = math.sin(now * 2 * math.pi / 9.0) * 0.7
        elif state == HAPPY:
            decay = max(0.0, 1.0 - elapsed / 1.6)
            bob = -abs(math.sin(elapsed * 9.0)) * 9.0 * scale * decay
            tilt = math.sin(elapsed * 13.0) * 3.0 * decay
            sy = 1.0 + abs(math.sin(elapsed * 9.0)) * 0.03 * decay
        elif state == DRAG:
            tilt = self._drag_tilt
            bob = math.sin(now * 14.0) * 1.2 * scale
        elif state == SPEAK:
            tilt = math.sin(elapsed * 5.0) * 2.2
            bob = math.sin(elapsed * 5.0) * 2.0 * scale
            sy = 1.0 + math.sin(elapsed * 5.0) * 0.006
        elif state == GREET:
            bob = -abs(math.sin(elapsed * 6.0)) * 4.0 * scale
            tilt = math.sin(elapsed * 6.0) * 2.0
        elif state == WAKE:
            tilt = math.sin(elapsed * 28.0) * 4.5 * max(0.0, 1.0 - elapsed / 0.9)
            bob = -3.0 * scale * max(0.0, 1.0 - elapsed / 0.9)
        return bob, tilt, sx, sy

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
        now = self._now
        clip_name = self._resolve_clip()
        clip = self.pack.clip(clip_name)
        index = self._frame_index(clip, now)
        try:
            pixmap = self._frame_pixmap(clip, index)
        except Exception:
            painter.end()
            return
        frame = clip.frames[index % len(clip.frames)]
        bob, tilt, sx, sy = self._motion(now)
        painter.save()
        painter.translate(self.width() / 2.0, float(self.height()))
        painter.rotate(tilt)
        painter.scale(sx, sy)
        painter.translate(0.0, bob)
        offset_x = frame.offset_x * self._scale
        offset_y = frame.offset_y * self._scale
        painter.drawPixmap(
            QtCore.QPointF(-self.width() / 2.0 + offset_x, -float(self.height()) + offset_y),
            pixmap,
        )
        painter.restore()
        self._paint_particles(painter, now)
        painter.end()

    def _paint_particles(self, painter: QtGui.QPainter, now: float) -> None:
        painter.setRenderHint(QtGui.QPainter.RenderHint.TextAntialiasing, True)
        for particle in self._particles:
            progress = min(1.0, particle.age / max(0.01, particle.life))
            color = QtGui.QColor(particle.color)
            color.setAlphaF(max(0.0, 1.0 - progress) ** 0.9)
            painter.setPen(color)
            font = QtGui.QFont(self.font())
            font.setPixelSize(max(9, int(particle.size * self._scale)))
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(QtCore.QPointF(particle.x, particle.y), particle.glyph)

    # ------------------------------------------------------------------
    # 主循环
    # ------------------------------------------------------------------
    def _tick(self) -> None:
        now = time.monotonic()
        dt = max(0.0, min(0.2, now - self._last_tick))
        self._last_tick = now
        self._now = now
        dpr = self.devicePixelRatioF()
        if abs(dpr - self._dpr) > 0.01:
            self._dpr = dpr
            self._pixmaps.clear()
            self._rebuild_mask()
        state = self.behavior.update(now)
        if state != self._prev_state:
            self._on_state_changed(state)
            self._prev_state = state
        clip_name = self._resolve_clip()
        if clip_name != self._clip_name:
            self._clip_name = clip_name
            self._clip_started = now
            self._clip_frame = -1
        self._update_particles(dt)
        self._maybe_spawn_fx(now, state, dt)
        self.update()

    def _on_state_changed(self, state: str) -> None:
        self._state_started = self._now
        self._fx_accum = 0.0
        if state == HAPPY:
            self._spawn_hearts(2)
        elif state == WAKE:
            self._spawn_bang()
        elif state == GREET:
            self._spawn_notes(2)
        elif state == DRAG:
            self._spawn_bang()
        elif state == SLEEP:
            self._spawn_zzz()

    def _maybe_spawn_fx(self, now: float, state: str, dt: float) -> None:
        if state in (HAPPY, GREET, SPEAK, SLEEP):
            self._fx_accum += dt
        if state == HAPPY:
            elapsed = now - self._state_started
            if elapsed < 1.0 and self._fx_accum >= 0.22:
                self._fx_accum = 0.0
                self._spawn_hearts(1)
        elif state == GREET:
            if self._fx_accum >= 0.32:
                self._fx_accum = 0.0
                self._spawn_notes(1)
        elif state == SPEAK:
            if self._fx_accum >= 0.6:
                self._fx_accum = 0.0
                self._spawn_notes(1)
        elif state == SLEEP:
            if self._fx_accum >= 1.5:
                self._fx_accum = 0.0
                self._spawn_zzz()

    def _update_particles(self, dt: float) -> None:
        if not self._particles or dt <= 0:
            return
        alive: list[_Particle] = []
        for particle in self._particles:
            particle.age += dt
            particle.x += particle.vx * dt
            particle.y += particle.vy * dt
            if particle.age < particle.life:
                alive.append(particle)
        self._particles = alive[-60:]

    def _head_point(self) -> tuple[float, float]:
        return self.width() * 0.5, self.height() * 0.3

    def _spawn_hearts(self, count: int) -> None:
        hx, hy = self._head_point()
        for _ in range(count):
            self._particles.append(
                _Particle(
                    glyph=self._rng.choice(("♥", "♡")),
                    x=hx + self._rng.uniform(-46, 46) * self._scale,
                    y=hy + self._rng.uniform(-14, 16) * self._scale,
                    vx=self._rng.uniform(-16, 16) * self._scale,
                    vy=self._rng.uniform(-52, -28) * self._scale,
                    life=self._rng.uniform(1.0, 1.7),
                    age=0.0,
                    size=self._rng.randint(12, 20),
                    color=QtGui.QColor(self._rng.choice(("#ff7fa8", "#ff9ac1", "#ffb3d1"))),
                )
            )

    def _spawn_notes(self, count: int) -> None:
        hx, hy = self._head_point()
        for _ in range(count):
            self._particles.append(
                _Particle(
                    glyph=self._rng.choice(("♪", "♫", "♬")),
                    x=hx + self._rng.uniform(-40, 52) * self._scale,
                    y=hy + self._rng.uniform(-10, 20) * self._scale,
                    vx=self._rng.uniform(-10, 24) * self._scale,
                    vy=self._rng.uniform(-48, -26) * self._scale,
                    life=self._rng.uniform(1.1, 1.9),
                    age=0.0,
                    size=self._rng.randint(11, 17),
                    color=QtGui.QColor(self._rng.choice(("#6fa8ff", "#79c7ff", "#9b8bff"))),
                )
            )

    def _spawn_zzz(self) -> None:
        head_x, head_y = self._head_point()
        self._particles.append(
            _Particle(
                glyph="Z",
                x=head_x + self._rng.uniform(52, 78) * self._scale,
                y=head_y - self._rng.uniform(0, 10) * self._scale,
                vx=self._rng.uniform(-6, 2) * self._scale,
                vy=self._rng.uniform(-22, -14) * self._scale,
                life=self._rng.uniform(1.6, 2.4),
                age=0.0,
                size=self._rng.randint(12, 20),
                color=QtGui.QColor("#8aa7e8"),
            )
        )

    def _spawn_bang(self) -> None:
        head_x, head_y = self._head_point()
        self._particles.append(
            _Particle(
                glyph="!",
                x=head_x + 58 * self._scale,
                y=head_y - 6 * self._scale,
                vx=0.0,
                vy=-14.0 * self._scale,
                life=0.7,
                age=0.0,
                size=22,
                color=QtGui.QColor("#ffb347"),
            )
        )

    # ------------------------------------------------------------------
    # 点击 / 拖动
    # ------------------------------------------------------------------
    def _emit_pat(self) -> None:
        self.pat_requested.emit()

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            self._dragging = False
            self._ignore_release = False
            self._last_move_time = time.monotonic()
            self._last_move_x = event.globalPosition().toPoint().x()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if self._press_global is None or not (
            event.buttons() & QtCore.Qt.MouseButton.LeftButton
        ):
            return
        global_pos = event.globalPosition().toPoint()
        delta = global_pos - self._press_global
        if not self._dragging and delta.manhattanLength() > 6:
            self._dragging = True
            self._click_timer.stop()
            self.hide_bubble()
            self.behavior.drag_begin()
            self._drag_offset = self._press_global - self.pos()
            self.setCursor(QtCore.Qt.CursorShape.ClosedHandCursor)
            self._last_move_time = time.monotonic()
            self._last_move_x = global_pos.x()
        if self._dragging:
            self.move(self.clamp_position(global_pos - self._drag_offset))
            now = time.monotonic()
            elapsed = now - self._last_move_time
            if elapsed > 0.01:
                vx = (global_pos.x() - self._last_move_x) / elapsed
                self._drag_vx = self._drag_vx * 0.6 + vx * 0.4
                target = max(-14.0, min(14.0, -self._drag_vx * 0.02))
                self._drag_tilt += (target - self._drag_tilt) * 0.35
                self._last_move_time = now
                self._last_move_x = global_pos.x()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() != QtCore.Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        was_dragging = self._dragging
        ignore = self._ignore_release
        self._press_global = None
        self._dragging = False
        self._ignore_release = False
        self._drag_tilt = 0.0
        self._drag_vx = 0.0
        self.setCursor(QtCore.Qt.CursorShape.OpenHandCursor)
        if was_dragging:
            self.behavior.drag_end()
            self.position_changed.emit(self.pos())
        elif not ignore:
            # 延迟一点再触发摸头，避免和双击打招呼冲突
            self._click_timer.start()
        event.accept()

    def mouseDoubleClickEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._click_timer.stop()
            self._ignore_release = True
            self.greet_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event: QtGui.QContextMenuEvent) -> None:  # noqa: N802
        event.accept()
        self.menu_requested.emit(event.globalPos())

    def wheelEvent(self, event: QtGui.QWheelEvent) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if delta:
            self.scale_requested.emit(1 if delta > 0 else -1)
            event.accept()
            return
        super().wheelEvent(event)

    # ------------------------------------------------------------------
    # 点击穿透遮罩：只有精灵轮廓附近接收鼠标
    # ------------------------------------------------------------------
    def _rebuild_mask(self) -> None:
        width, height = self.width(), self.height()
        if width < 8 or height < 8:
            return
        union: np.ndarray | None = None
        try:
            for clip in self.pack.clips.values():
                for frame in clip.frames:
                    image = cv2.imread(str(frame.path), cv2.IMREAD_UNCHANGED)
                    if image is None:
                        continue
                    alpha = (
                        image[:, :, 3]
                        if image.ndim == 3 and image.shape[2] == 4
                        else np.full(image.shape[:2], 255, np.uint8)
                    )
                    resized = cv2.resize(alpha, (width, height), interpolation=cv2.INTER_AREA)
                    if frame.offset_x or frame.offset_y:
                        resized = self._shift_alpha(
                            resized,
                            int(round(frame.offset_x * self._scale)),
                            int(round(frame.offset_y * self._scale)),
                        )
                    union = resized if union is None else np.maximum(union, resized)
        except Exception:
            self.clearMask()
            return
        if union is None:
            self.clearMask()
            return
        # 膨胀 12px，覆盖呼吸/旋转/浮动带来的轮廓变化，避免绘制被裁切
        kernel = np.ones((25, 25), np.uint8)
        union = cv2.dilate(union, kernel)
        union = np.where(union > 12, 255, 0).astype(np.uint8)
        rgba = np.zeros((height, width, 4), dtype=np.uint8)
        rgba[:, :, 3] = union
        qimage = QtGui.QImage(
            rgba.data, width, height, width * 4, QtGui.QImage.Format.Format_RGBA8888
        ).copy()
        bitmap = QtGui.QPixmap.fromImage(qimage).mask()
        self.setMask(QtGui.QRegion(bitmap))
        self._mask_scale = self._scale
        self._mask_dpr = self.devicePixelRatioF()

    @staticmethod
    def _shift_alpha(alpha: np.ndarray, dx: int, dy: int) -> np.ndarray:
        height, width = alpha.shape
        result = np.zeros_like(alpha)
        src_x0, src_x1 = max(0, -dx), min(width, width - dx)
        src_y0, src_y1 = max(0, -dy), min(height, height - dy)
        if src_x1 <= src_x0 or src_y1 <= src_y0:
            return result
        result[src_y0 + dy : src_y1 + dy, src_x0 + dx : src_x1 + dx] = alpha[
            src_y0:src_y1, src_x0:src_x1
        ]
        return result
