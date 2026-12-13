"""把电子宠物接入主程序：配置、托盘联动、翻译完成反应、朗读状态联动。"""
from __future__ import annotations

import logging
import random
import re
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from .. import APP_DISPLAY_NAME
from ..config import Config
from ..core import tts
from ..voice import TtsController
from .behavior import PetBehavior
from .pack import (
    BUILTIN_PACK_ID,
    PetPack,
    PetPackError,
    find_pack,
)
from .widget import PetWindow

log = logging.getLogger("dafeiyi.pet")

# 自定义形象包没写台词时的默认台词
_FALLBACK_LINES: dict[str, tuple[str, ...]] = {
    "pat": ("嘿嘿，好舒服～", "摸摸头，开心！", "再摸摸嘛～"),
    "wake": ("唔…醒啦～", "刚才梦到好多鱼～"),
    "greet": ("你好呀～", "今天也要加油哦！", "需要翻译就叫我～"),
    "sleep": ("困了，先睡一会儿…", "Zzz…"),
    "translate": ("翻译好啦～", "译文出来咯！", "搞定了，快看看～"),
}
BUBBLE_TEXT_LIMIT = 140
SCALE_MIN, SCALE_MAX = 0.6, 2.0


class PetManager(QtCore.QObject):
    """电子宠物的生命周期与对外接口。"""

    def __init__(
        self,
        app: QtWidgets.QApplication,
        config: Config,
        icon: QtGui.QIcon | None = None,
        *,
        open_settings=None,
        quit_app=None,
        notify=None,
        tts: TtsController | None = None,
        parent: QtCore.QObject | None = None,
    ):
        super().__init__(parent)
        self.app = app
        self.config = config
        self.icon = icon
        self._open_settings = open_settings
        self._quit_app = quit_app
        self._notify = notify
        self._tts = tts
        self._window: PetWindow | None = None
        self._behavior: PetBehavior | None = None
        self._pack: PetPack | None = None
        self._last_translation: tuple[str, str] | None = None
        self._rng = random.Random()
        self._save_timer = QtCore.QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(600)
        self._save_timer.timeout.connect(self._save_config)
        if self._tts is not None:
            self._tts.started.connect(self._on_speech_started)
            self._tts.finished.connect(self._on_speech_finished)
            self._tts.failed.connect(self._on_speech_failed)
        self._apply_config(silent=True)

    # ------------------------------------------------------------------
    # 配置与生命周期
    # ------------------------------------------------------------------
    def _pet(self, key: str, default=None):
        value = self.config.get(f"pet.{key}", default)
        return default if value is None and default is not None else value

    @property
    def enabled(self) -> bool:
        return bool(self._pet("enabled", True))

    @property
    def visible(self) -> bool:
        return self._window is not None and self._window.isVisible()

    @property
    def window(self) -> PetWindow | None:
        return self._window

    @property
    def behavior(self) -> PetBehavior | None:
        return self._behavior

    @property
    def pack(self) -> PetPack | None:
        return self._pack

    def _effective_scale(self, pack: PetPack) -> float:
        try:
            user_scale = float(self._pet("scale", 1.0))
        except (TypeError, ValueError):
            user_scale = 1.0
        user_scale = max(SCALE_MIN, min(SCALE_MAX, user_scale))
        return max(0.3, min(3.0, user_scale * pack.default_scale))

    def _load_active_pack(self) -> PetPack:
        pack_id = str(self._pet("pack", BUILTIN_PACK_ID) or BUILTIN_PACK_ID)
        try:
            return find_pack(pack_id)
        except PetPackError as exc:
            log.warning("形象包不可用（%s）：%s，回退内置形象", pack_id, exc)
            self.config.set("pet.pack", BUILTIN_PACK_ID)
            if self._notify is not None:
                self._notify("电子宠物", f"形象包不可用，已回退内置形象：{exc}")
            return find_pack(BUILTIN_PACK_ID)

    def _apply_config(self, *, silent: bool = False) -> None:
        """根据当前配置创建/更新/隐藏宠物窗口。"""
        if not self.enabled:
            self._hide_window()
            return
        try:
            pack = self._load_active_pack()
            effective = self._effective_scale(pack)
            always_on_top = bool(self._pet("always_on_top", True))
            bubble_enabled = bool(self._pet("bubble", True))
            sleep_seconds = float(self._pet("idle_sleep_seconds", 300) or 0)
            if self._window is None:
                behavior = PetBehavior(idle_sleep_seconds=sleep_seconds, rng=self._rng)
                window = PetWindow(
                    pack,
                    behavior,
                    scale=effective,
                    always_on_top=always_on_top,
                    bubble_enabled=bubble_enabled,
                )
                self._connect_window(window)
                window.move(window.clamp_position(self._restore_position(window)))
                self._behavior = behavior
                self._window = window
                self._pack = pack
                log.info(
                    "电子宠物已创建 pack=%s scale=%.2f size=%dx%d",
                    pack.id,
                    effective,
                    window.width(),
                    window.height(),
                )
            else:
                window = self._window
                if pack.id != (self._pack.id if self._pack else ""):
                    window.set_pack(pack)
                    self._pack = pack
                window.set_always_on_top(always_on_top)
                window.set_bubble_enabled(bubble_enabled)
                window.set_scale(effective)
                if self._behavior is not None:
                    self._behavior.idle_sleep_seconds = max(0.0, sleep_seconds)
            self._window.show()
            self._window.raise_()
        except Exception as exc:  # noqa: BLE001 - 宠物失败不能影响翻译主功能
            log.exception("电子宠物启动失败")
            if not silent and self._notify is not None:
                self._notify("电子宠物", f"电子宠物启动失败：{exc}")
            self._hide_window()

    def _restore_position(self, window: PetWindow) -> QtCore.QPoint:
        saved = None
        try:
            x = self._pet("pos_x", None)
            y = self._pet("pos_y", None)
            if x is not None and y is not None:
                saved = QtCore.QPoint(int(x), int(y))
        except (TypeError, ValueError):
            saved = None
        if saved is not None:
            probe = saved + QtCore.QPoint(window.width() // 2, window.height() // 2)
            if QtGui.QGuiApplication.screenAt(probe) is not None:
                return window.clamp_position(saved)
            log.info("保存的宠物位置不在任何屏幕内，使用默认位置")
        return window.default_position()

    def _connect_window(self, window: PetWindow) -> None:
        window.pat_requested.connect(self.pat)
        window.greet_requested.connect(self.greet)
        window.menu_requested.connect(self._show_menu)
        window.position_changed.connect(self._on_position_changed)
        window.scale_requested.connect(self._on_wheel_scale)

    def _hide_window(self) -> None:
        if self._window is not None:
            self._window.hide()

    def apply_config(self) -> None:
        """设置保存后调用，应用开关/形象/大小/声线等。"""
        self._apply_config()
        if self.enabled and self._window is not None and self._behavior is not None:
            self._behavior.note_activity()

    def shutdown(self) -> None:
        """退出前保存位置并关闭窗口。"""
        if self._window is not None:
            try:
                pos = self._window.pos()
                self.config.set("pet.pos_x", pos.x())
                self.config.set("pet.pos_y", pos.y())
                self._window.hide()
            except RuntimeError:
                pass
        try:
            self.config.save()
        except OSError:
            log.exception("保存宠物位置失败")

    # ------------------------------------------------------------------
    # 显示 / 隐藏 / 大小
    # ------------------------------------------------------------------
    def set_enabled(self, enabled: bool, *, persist: bool = True) -> None:
        enabled = bool(enabled)
        self.config.set("pet.enabled", enabled)
        self._apply_config()
        if persist:
            self._schedule_save()

    def toggle(self) -> bool:
        enabled = not self.enabled
        self.set_enabled(enabled)
        return enabled

    def set_always_on_top(self, enabled: bool, *, persist: bool = True) -> None:
        self.config.set("pet.always_on_top", bool(enabled))
        if self._window is not None:
            self._window.set_always_on_top(bool(enabled))
        if persist:
            self._schedule_save()

    def _on_wheel_scale(self, direction: int) -> None:
        try:
            scale = float(self._pet("scale", 1.0))
        except (TypeError, ValueError):
            scale = 1.0
        scale = max(SCALE_MIN, min(SCALE_MAX, scale + 0.05 * (1 if direction > 0 else -1)))
        self.config.set("pet.scale", round(scale, 2))
        if self._window is not None and self._pack is not None:
            self._window.set_scale(self._effective_scale(self._pack))
            self._window.show_bubble(f"大小 {int(round(scale * 100))}%", 1200)
        self._schedule_save()

    def _on_position_changed(self, position: QtCore.QPoint) -> None:
        self.config.set("pet.pos_x", position.x())
        self.config.set("pet.pos_y", position.y())
        self._schedule_save()

    def _schedule_save(self) -> None:
        self._save_timer.start()

    def _save_config(self) -> None:
        try:
            self.config.save()
        except OSError:
            log.exception("保存电子宠物配置失败")

    # ------------------------------------------------------------------
    # 互动
    # ------------------------------------------------------------------
    def _line(self, key: str) -> str:
        if self._pack is not None:
            line = self._pack.line(key, self._rng)
            if line:
                return line
        values = _FALLBACK_LINES.get(key) or ()
        return self._rng.choice(values) if values else ""

    def _maybe_voice_line(self, line: str, lang: str = "zh-CN") -> None:
        if not line or not bool(self._pet("interaction_voice", False)):
            return
        if self._tts is None or not self._tts.available:
            return
        # 互动台词不打断正在朗读的译文
        self._tts.speak(line, lang, interrupt=False, kind="interaction")

    # ---------- 朗读状态联动 ----------
    def _on_speech_started(self, text: str, lang: str, seconds: float, kind: str) -> None:
        if self._window is None or not self._window.isVisible() or self._behavior is None:
            return
        self._behavior.note_activity()
        self._behavior.speak(seconds)
        if kind in ("translation", "manual"):
            bubble_text = re.sub(r"\s+", " ", text or "").strip()
            if len(bubble_text) > BUBBLE_TEXT_LIMIT:
                bubble_text = bubble_text[: BUBBLE_TEXT_LIMIT - 1] + "…"
            if bubble_text:
                self._window.show_bubble(
                    bubble_text, max(1200, int((seconds + 1.2) * 1000))
                )

    def _on_speech_finished(self) -> None:
        if self._behavior is not None:
            self._behavior.speak_stop()

    def _on_speech_failed(self, message: str) -> None:
        if message:
            log.warning("朗读失败：%s", message)
        self._on_speech_finished()

    def pat(self) -> None:
        if not self.visible or self._window is None or self._behavior is None:
            return
        action = self._behavior.pat()
        if action == "wake":
            line = self._line("wake")
            self._window.show_bubble(line, 2600)
            self._maybe_voice_line(line)
        elif action == "pat":
            line = self._line("pat")
            self._window.show_bubble(line, 2600)
            self._maybe_voice_line(line)

    def greet(self) -> None:
        if not self.visible or self._window is None or self._behavior is None:
            return
        duration = None
        if self._window.pack.has_clip("turn"):
            duration = self._window.pack.clip("turn").duration
        action = self._behavior.greet(duration)
        if action == "wake":
            line = self._line("wake")
            self._window.show_bubble(line, 2600)
            self._maybe_voice_line(line)
        elif action == "greet":
            line = self._line("greet")
            self._window.show_bubble(line, 3200)
            self._maybe_voice_line(line)

    def say(
        self,
        text: str,
        *,
        speak: bool = False,
        lang: str = "zh-CN",
        duration_ms: int | None = None,
    ) -> None:
        """宠物说一句话（气泡）；speak=True 时同时用当前声线朗读。"""
        payload = (text or "").strip()
        if not payload:
            return
        if speak and self._tts is not None:
            self._tts.speak(payload, lang, kind="pet")
        if self._window is None or not self._window.isVisible():
            return
        bubble_text = re.sub(r"\s+", " ", payload).strip()
        if len(bubble_text) > BUBBLE_TEXT_LIMIT:
            bubble_text = bubble_text[: BUBBLE_TEXT_LIMIT - 1] + "…"
        if duration_ms is None:
            duration_ms = int((tts.estimate_seconds(payload) + 1.2) * 1000) if speak else 3000
        self._window.show_bubble(bubble_text, max(1200, duration_ms))

    def on_translation_done(self, translated: str, lang: str = "zh-CN") -> None:
        """翻译完成后由主程序调用：只做视觉反应，朗读由主程序统一负责。"""
        payload = (translated or "").strip()
        if not payload:
            return
        self._last_translation = (payload, lang)
        if not self.visible or self._behavior is None or self._window is None:
            return
        self._behavior.note_activity()
        if bool(self._pet("translate_reaction", True)):
            self._behavior.celebrate()
            line = self._line("translate")
            self._window.show_bubble(line, 2600)

    def speak_translation(self, text: str | None = None, lang: str | None = None) -> None:
        """朗读最近一次译文（宠物右键菜单）。"""
        if text:
            payload, target_lang = text, (lang or "zh-CN")
        elif self._last_translation is not None:
            payload, target_lang = self._last_translation
        else:
            return
        if self._tts is None or not payload:
            return
        self._tts.speak(payload, target_lang, kind="manual")

    # ------------------------------------------------------------------
    # 右键菜单
    # ------------------------------------------------------------------
    def _show_menu(self, global_pos: QtCore.QPoint) -> None:
        menu = QtWidgets.QMenu()
        if self.icon is not None:
            menu.setWindowIcon(self.icon)
        menu.addAction("摸摸头", self.pat)
        menu.addAction("打个招呼", self.greet)
        speak_action = menu.addAction("读一遍上次译文")
        speak_action.setEnabled(self._last_translation is not None)
        speak_action.triggered.connect(lambda: self.speak_translation())
        menu.addSeparator()
        size_menu = menu.addMenu("大小")
        current = float(self._pet("scale", 1.0) or 1.0)
        for label, value in (("小", 0.75), ("标准", 1.0), ("大", 1.25), ("特大", 1.5)):
            action = size_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(abs(current - value) < 0.02)
            action.triggered.connect(lambda _checked=False, v=value: self.set_scale(v))
        menu.addSeparator()
        menu.addAction("电子宠物设置…", self._request_settings)
        menu.addAction("隐藏电子宠物", lambda: self.set_enabled(False))
        menu.addSeparator()
        menu.addAction(f"退出 {APP_DISPLAY_NAME}", self._request_quit)
        anchor = self._menu_anchor(menu, global_pos)
        try:
            menu.exec(anchor)
        finally:
            menu.deleteLater()

    def _menu_anchor(self, menu: QtWidgets.QMenu, cursor_pos: QtCore.QPoint) -> QtCore.QPoint:
        """把菜单放在宠物旁边而不是鼠标位置，避免置顶的宠物挡住菜单。"""
        window = self._window
        if window is None:
            return cursor_pos
        try:
            menu.ensurePolished()
            size = menu.sizeHint()
            rect = window.frameGeometry()
            screen = QtGui.QGuiApplication.screenAt(rect.center()) or QtGui.QGuiApplication.primaryScreen()
            available = (
                screen.availableGeometry() if screen is not None else QtCore.QRect(0, 0, 1920, 1080)
            )
            gap = 8
            candidates = [
                QtCore.QPoint(rect.right() + gap, rect.top() + 4),
                QtCore.QPoint(rect.left() - size.width() - gap, rect.top() + 4),
                QtCore.QPoint(rect.left(), rect.bottom() + gap),
                QtCore.QPoint(rect.left(), rect.top() - size.height() - gap),
            ]
            for point in candidates:
                if (
                    point.x() >= available.left() + 4
                    and point.y() >= available.top() + 4
                    and point.x() + size.width() <= available.right() - 4
                    and point.y() + size.height() <= available.bottom() - 4
                ):
                    return point
            # 都放不下时退回鼠标位置并夹紧到屏幕内
            x = max(available.left() + 4, min(cursor_pos.x(), available.right() - size.width() - 4))
            y = max(available.top() + 4, min(cursor_pos.y(), available.bottom() - size.height() - 4))
            return QtCore.QPoint(x, y)
        except Exception:  # noqa: BLE001 - 计算失败时退回鼠标位置
            return cursor_pos

    def set_scale(self, scale: float) -> None:
        scale = max(SCALE_MIN, min(SCALE_MAX, float(scale)))
        self.config.set("pet.scale", round(scale, 2))
        if self._window is not None and self._pack is not None:
            self._window.set_scale(self._effective_scale(self._pack))
        self._schedule_save()

    def _request_settings(self) -> None:
        if callable(self._open_settings):
            self._open_settings()

    def _request_quit(self) -> None:
        if callable(self._quit_app):
            self._quit_app()

    # ------------------------------------------------------------------
    # 形象包（设置页使用）
    # ------------------------------------------------------------------
    def install_pack(self, source: str | Path, *, replace: bool = True) -> PetPack:
        from .pack import install_pack

        pack = install_pack(source, replace=replace)
        log.info("已安装宠物形象包：%s", pack.id)
        return pack

    def remove_pack(self, pack_id: str) -> None:
        from .pack import remove_pack

        remove_pack(pack_id)
        if str(self._pet("pack", BUILTIN_PACK_ID) or "") == pack_id:
            self.config.set("pet.pack", BUILTIN_PACK_ID)
            self._schedule_save()
        log.info("已删除宠物形象包：%s", pack_id)

    def refresh_pack(self) -> None:
        """外部改动形象包后重新加载（设置页导入/删除后调用）。"""
        if not self.enabled:
            return
        try:
            pack = self._load_active_pack()
            self._pack = pack
            if self._window is not None:
                self._window.set_pack(pack)
                self._window.set_scale(self._effective_scale(pack))
        except Exception:  # noqa: BLE001
            log.exception("刷新形象包失败")
