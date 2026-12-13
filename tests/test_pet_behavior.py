"""电子宠物行为状态机测试。"""
from __future__ import annotations

import random

from app.pet import behavior


class FakeClock:
    def __init__(self, now: float = 0.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def make_behavior(clock: FakeClock, **kwargs) -> behavior.PetBehavior:
    params = {"clock": clock, "rng": random.Random(7), "idle_sleep_seconds": 300.0}
    params.update(kwargs)
    return behavior.PetBehavior(**params)


def test_idle_then_sleep_and_wake():
    clock = FakeClock(100.0)
    machine = make_behavior(clock, idle_sleep_seconds=20.0)
    assert machine.update() == behavior.IDLE
    clock.now += 10.0
    assert machine.update() == behavior.IDLE
    clock.now += 11.0
    assert machine.update() == behavior.SLEEP
    assert machine.sleeping is True
    assert machine.pat() == "wake"
    assert machine.update() == behavior.WAKE
    clock.now += 2.0
    assert machine.update() == behavior.IDLE


def test_pat_while_awake_then_back_to_idle():
    clock = FakeClock(0.0)
    machine = make_behavior(clock, happy_duration=1.5)
    assert machine.pat() == "pat"
    assert machine.state == behavior.HAPPY
    assert 1.3 <= machine.remaining() <= 1.5
    clock.now += 1.6
    assert machine.update() == behavior.IDLE


def test_greet_duration_override_and_drag():
    clock = FakeClock(0.0)
    machine = make_behavior(clock)
    assert machine.greet(duration=1.2) == "greet"
    assert machine.state == behavior.GREET
    assert machine.remaining() <= 1.2
    clock.now += 0.2
    machine.drag_begin()
    assert machine.update() == behavior.DRAG
    assert machine.dragging is True
    assert machine.pat() == "ignored"
    machine.drag_end()
    assert machine.state == behavior.HAPPY
    clock.now += 1.0
    assert machine.update() == behavior.IDLE


def test_speak_state_and_duration():
    clock = FakeClock(0.0)
    machine = make_behavior(clock)
    machine.speak(3.0)
    assert machine.update() == behavior.SPEAK
    assert 2.8 <= machine.remaining() <= 3.0
    clock.now += 3.5
    assert machine.update() == behavior.IDLE


def test_speak_stop_returns_to_idle():
    clock = FakeClock(0.0)
    machine = make_behavior(clock)
    machine.speak(5.0)
    assert machine.state == behavior.SPEAK
    machine.speak_stop()
    assert machine.state == behavior.IDLE
    # 非说话状态调用不应产生副作用
    machine.pat()
    assert machine.state == behavior.HAPPY
    machine.speak_stop()
    assert machine.state == behavior.HAPPY


def test_look_around_then_returns_front():
    clock = FakeClock(0.0)
    machine = make_behavior(clock)
    machine.next_look_at = 0.0
    machine.update()
    assert machine.look in {"side", "back"}
    clock.now += 3.0
    assert machine.update() == behavior.IDLE
    assert machine.look == "front"


def test_activity_resets_sleep_timer():
    clock = FakeClock(0.0)
    machine = make_behavior(clock, idle_sleep_seconds=10.0)
    clock.now = 9.0
    machine.note_activity()
    clock.now = 15.0
    assert machine.update() == behavior.IDLE
    clock.now = 20.0
    assert machine.update() == behavior.SLEEP


def test_celebrate_from_sleep_wakes():
    clock = FakeClock(0.0)
    machine = make_behavior(clock, idle_sleep_seconds=5.0)
    clock.now = 6.0
    machine.update()
    assert machine.state == behavior.SLEEP
    assert machine.celebrate() == "wake"
    assert machine.state == behavior.WAKE


def test_sleep_disabled():
    clock = FakeClock(0.0)
    machine = make_behavior(clock, idle_sleep_seconds=0.0)
    clock.now = 10000.0
    assert machine.update() == behavior.IDLE
