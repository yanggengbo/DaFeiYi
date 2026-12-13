"""电子宠物行为状态机（纯逻辑，不依赖 Qt，便于单元测试）。

状态：
    idle   待机（呼吸、偶尔转头/看背面、到时间睡觉）
    happy  被摸头/开心（爱心特效）
    greet  打招呼（转身动画，双击触发）
    drag   被拖动（跟随鼠标，倾斜）
    speak  朗读/说话（气泡 + 音符特效）
    sleep  睡觉（背面形象 + Zzz）
    wake   被叫醒的短动画

状态切换全部由本类负责；界面只根据 :meth:`PetBehavior.state`、
:meth:`PetBehavior.look` 和 :meth:`PetBehavior.remaining` 决定画哪一帧。
"""
from __future__ import annotations

import random
import time
from typing import Callable

IDLE = "idle"
HAPPY = "happy"
GREET = "greet"
DRAG = "drag"
SPEAK = "speak"
SLEEP = "sleep"
WAKE = "wake"

_TRANSIENT_STATES = {HAPPY, GREET, WAKE, SPEAK}


class PetBehavior:
    """宠物行为状态机。``clock`` 可注入，方便测试中快进时间。"""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
        idle_sleep_seconds: float = 300.0,
        happy_duration: float = 1.5,
        greet_duration: float = 1.8,
        wake_duration: float = 0.9,
        land_duration: float = 0.8,
    ):
        self.clock = clock
        self.rng = rng or random.Random()
        self.idle_sleep_seconds = max(0.0, float(idle_sleep_seconds))
        self.happy_duration = max(0.2, float(happy_duration))
        self.greet_duration = max(0.2, float(greet_duration))
        self.wake_duration = max(0.2, float(wake_duration))
        self.land_duration = max(0.1, float(land_duration))

        now = self.clock()
        self.state = IDLE
        self.state_until = 0.0
        self.look = "front"  # front / side / back
        self.look_until = 0.0
        self.next_look_at = now + self.rng.uniform(8.0, 20.0)
        self.last_interaction = now
        self.idle_since = now

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    @property
    def sleeping(self) -> bool:
        return self.state == SLEEP

    @property
    def dragging(self) -> bool:
        return self.state == DRAG

    def remaining(self, now: float | None = None) -> float:
        """当前短暂状态的剩余秒数；idle/drag/sleep 返回 0。"""
        if self.state not in _TRANSIENT_STATES:
            return 0.0
        return max(0.0, self.state_until - (self.clock() if now is None else now))

    # ------------------------------------------------------------------
    # 状态推进
    # ------------------------------------------------------------------
    def update(self, now: float | None = None) -> str:
        """按当前时间推进状态机，返回最新状态名。"""
        now = self.clock() if now is None else now
        if self.state in _TRANSIENT_STATES:
            if now >= self.state_until:
                self._enter_idle(now)
        elif self.state == IDLE:
            if self.look != "front" and now >= self.look_until:
                self.look = "front"
            if self.look == "front" and now >= self.next_look_at:
                if self.rng.random() < 0.8:
                    self.look = self.rng.choice(("side", "side", "back"))
                    self.look_until = now + self.rng.uniform(1.3, 2.6)
                self.next_look_at = now + self.rng.uniform(8.0, 20.0)
            if (
                self.idle_sleep_seconds > 0
                and now - self.last_interaction >= self.idle_sleep_seconds
            ):
                self._enter_sleep(now)
        return self.state

    def _enter(self, state: str, now: float, duration: float) -> None:
        self.state = state
        self.state_until = now + duration
        self.look = "front"
        self.look_until = 0.0

    def _enter_idle(self, now: float) -> None:
        self.state = IDLE
        self.state_until = 0.0
        self.idle_since = now
        self.look = "front"
        self.look_until = 0.0
        self.next_look_at = now + self.rng.uniform(8.0, 20.0)

    def _enter_sleep(self, now: float) -> None:
        self.state = SLEEP
        self.state_until = 0.0
        self.look = "front"
        self.look_until = 0.0
        self.idle_since = now

    # ------------------------------------------------------------------
    # 交互
    # ------------------------------------------------------------------
    def pat(self) -> str:
        """摸头。返回动作：pat / wake / ignored（拖动中）。"""
        now = self.clock()
        self.last_interaction = now
        if self.state == DRAG:
            return "ignored"
        if self.state == SLEEP:
            self._enter(WAKE, now, self.wake_duration)
            return "wake"
        self._enter(HAPPY, now, self.happy_duration)
        return "pat"

    def celebrate(self) -> str:
        """翻译完成等事件触发的开心反应（比摸头短一点）。"""
        now = self.clock()
        self.last_interaction = now
        if self.state == DRAG:
            return "ignored"
        if self.state == SLEEP:
            self._enter(WAKE, now, self.wake_duration)
            return "wake"
        self._enter(HAPPY, now, min(self.happy_duration, 1.2))
        return "cheer"

    def greet(self, duration: float | None = None) -> str:
        """双击打招呼：播放转身动画。返回 greet / wake / ignored。"""
        now = self.clock()
        self.last_interaction = now
        if self.state == DRAG:
            return "ignored"
        if self.state == SLEEP:
            self._enter(WAKE, now, self.wake_duration)
            return "wake"
        self._enter(GREET, now, self.greet_duration if duration is None else max(0.4, duration))
        return "greet"

    def drag_begin(self) -> None:
        now = self.clock()
        self.last_interaction = now
        self.state = DRAG
        self.state_until = 0.0
        self.look = "front"
        self.look_until = 0.0

    def drag_end(self) -> None:
        now = self.clock()
        self.last_interaction = now
        self._enter(HAPPY, now, self.land_duration)

    def speak(self, seconds: float) -> None:
        """开始朗读/说话；期间保持 speak 状态。"""
        now = self.clock()
        self.last_interaction = now
        if self.state == DRAG:
            return
        self._enter(SPEAK, now, max(0.8, float(seconds)))

    def speak_stop(self) -> None:
        """提前结束说话/朗读（用户点“停止”或语音失败时）。"""
        if self.state != SPEAK:
            return
        self._enter_idle(self.clock())

    def wake(self) -> bool:
        """主动叫醒；返回是否从睡眠中醒来。"""
        if self.state != SLEEP:
            return False
        now = self.clock()
        self.last_interaction = now
        self._enter(WAKE, now, self.wake_duration)
        return True

    def note_activity(self) -> None:
        """记录一次互动，重置入睡倒计时（不改变当前动画状态）。"""
        self.last_interaction = self.clock()
