"""阅读模式可视化捕获框的纯几何逻辑测试（不创建窗口）。"""
from __future__ import annotations

from PySide6 import QtCore

from app.reader import frame


DESKTOP = QtCore.QRect(0, 0, 1920, 1080)


def test_frame_outer_rect_adds_pad_around_region():
    region = QtCore.QRect(100, 200, 400, 300)
    outer = frame.frame_outer_rect(region)
    assert outer == QtCore.QRect(
        100 - frame.FRAME_PAD,
        200 - frame.FRAME_PAD,
        400 + frame.FRAME_PAD * 2,
        300 + frame.FRAME_PAD * 2,
    )
    assert frame.frame_outer_rect(QtCore.QRect()) == QtCore.QRect()


def test_frame_hit_test_inside_is_transparent_outside_is_none():
    region = QtCore.QRect(100, 100, 400, 300)
    assert frame.frame_hit_test(region, QtCore.QPoint(300, 250)) == frame.HIT_NONE
    assert frame.frame_hit_test(region, QtCore.QPoint(300, 100)) == frame.HIT_NONE
    assert frame.frame_hit_test(region, QtCore.QPoint(10, 10)) == frame.HIT_NONE
    assert frame.frame_hit_test(QtCore.QRect(), QtCore.QPoint(10, 10)) == frame.HIT_NONE


def test_frame_hit_test_ring_edges_and_corners():
    region = QtCore.QRect(100, 100, 400, 300)
    pad = frame.FRAME_PAD
    # 边框环中间（离内外边缘都远）→ 移动
    assert (
        frame.frame_hit_test(region, QtCore.QPoint(300, 100 - pad // 2)) == frame.HIT_MOVE
    )
    assert (
        frame.frame_hit_test(region, QtCore.QPoint(100 - pad // 2, 250)) == frame.HIT_MOVE
    )
    # 四条边（靠近外沿）→ 单向缩放
    assert frame.frame_hit_test(region, QtCore.QPoint(300, 100 - pad + 2)) & frame.HIT_TOP
    assert (
        frame.frame_hit_test(region, QtCore.QPoint(300, 400 + pad - 2)) & frame.HIT_BOTTOM
    )
    assert frame.frame_hit_test(region, QtCore.QPoint(100 - pad + 2, 250)) & frame.HIT_LEFT
    assert (
        frame.frame_hit_test(region, QtCore.QPoint(500 + pad - 2, 250)) & frame.HIT_RIGHT
    )
    # 四个角 → 双向缩放
    assert (
        frame.frame_hit_test(region, QtCore.QPoint(100 - 6, 100 - 6))
        == frame.HIT_LEFT | frame.HIT_TOP
    )
    assert (
        frame.frame_hit_test(region, QtCore.QPoint(500 + 6, 100 - 6))
        == frame.HIT_RIGHT | frame.HIT_TOP
    )
    assert (
        frame.frame_hit_test(region, QtCore.QPoint(100 - 6, 400 + 6))
        == frame.HIT_LEFT | frame.HIT_BOTTOM
    )
    assert (
        frame.frame_hit_test(region, QtCore.QPoint(500 + 6, 400 + 6))
        == frame.HIT_RIGHT | frame.HIT_BOTTOM
    )


def test_cursor_for_flags():
    assert frame.cursor_for_flags(frame.HIT_NONE) == QtCore.Qt.CursorShape.ArrowCursor
    assert frame.cursor_for_flags(frame.HIT_MOVE) == QtCore.Qt.CursorShape.SizeAllCursor
    assert (
        frame.cursor_for_flags(frame.HIT_LEFT) == QtCore.Qt.CursorShape.SizeHorCursor
    )
    assert (
        frame.cursor_for_flags(frame.HIT_BOTTOM) == QtCore.Qt.CursorShape.SizeVerCursor
    )
    assert (
        frame.cursor_for_flags(frame.HIT_LEFT | frame.HIT_TOP)
        == QtCore.Qt.CursorShape.SizeFDiagCursor
    )
    assert (
        frame.cursor_for_flags(frame.HIT_RIGHT | frame.HIT_TOP)
        == QtCore.Qt.CursorShape.SizeBDiagCursor
    )
    assert (
        frame.cursor_for_flags(frame.HIT_LEFT | frame.HIT_BOTTOM)
        == QtCore.Qt.CursorShape.SizeBDiagCursor
    )
    assert (
        frame.cursor_for_flags(frame.HIT_RIGHT | frame.HIT_BOTTOM)
        == QtCore.Qt.CursorShape.SizeFDiagCursor
    )


def test_move_region_keeps_region_on_desktop():
    region = QtCore.QRect(100, 100, 400, 300)
    moved = frame.move_region(region, QtCore.QPoint(50, -60), DESKTOP)
    assert moved.topLeft() == QtCore.QPoint(150, 40)
    assert moved.size() == region.size()
    # 往左上角拖出屏幕 → 贴边
    moved = frame.move_region(region, QtCore.QPoint(-500, -500), DESKTOP)
    assert moved.topLeft() == QtCore.QPoint(0, 0)
    assert moved.size() == region.size()
    # 往右下角拖出屏幕 → 右下角贴边
    moved = frame.move_region(region, QtCore.QPoint(5000, 5000), DESKTOP)
    assert moved.right() == DESKTOP.right()
    assert moved.bottom() == DESKTOP.bottom()
    assert moved.size() == region.size()


def test_resize_region_edges():
    region = QtCore.QRect(100, 100, 400, 300)
    # 左边界往左拉大
    resized = frame.resize_region(region, frame.HIT_LEFT, QtCore.QPoint(-50, 0), DESKTOP)
    assert resized.left() == 50
    assert resized.right() == 499
    assert resized.size() == QtCore.QSize(450, 300)
    # 右边界往右拉大
    resized = frame.resize_region(region, frame.HIT_RIGHT, QtCore.QPoint(80, 0), DESKTOP)
    assert resized.right() == 579
    assert resized.left() == 100
    # 上边界
    resized = frame.resize_region(region, frame.HIT_TOP, QtCore.QPoint(0, 40), DESKTOP)
    assert resized.top() == 140
    # 下边界
    resized = frame.resize_region(region, frame.HIT_BOTTOM, QtCore.QPoint(0, 60), DESKTOP)
    assert resized.bottom() == 459
    # 角同时缩放
    resized = frame.resize_region(
        region, frame.HIT_LEFT | frame.HIT_TOP, QtCore.QPoint(-20, -10), DESKTOP
    )
    assert resized.topLeft() == QtCore.QPoint(80, 90)
    assert resized.size() == QtCore.QSize(420, 310)


def test_resize_region_enforces_min_size_and_screen_bounds():
    region = QtCore.QRect(100, 100, 200, 150)
    # 往右下缩到极小 → 限制为最小尺寸，且固定那个没拖的角
    resized = frame.resize_region(
        region, frame.HIT_LEFT | frame.HIT_TOP, QtCore.QPoint(5000, 5000), DESKTOP
    )
    assert resized.width() == frame.MIN_FRAME_WIDTH
    assert resized.height() == frame.MIN_FRAME_HEIGHT
    assert resized.right() == region.right()
    assert resized.bottom() == region.bottom()
    # 往左拉出屏幕 → 左边界贴屏幕左边
    resized = frame.resize_region(region, frame.HIT_LEFT, QtCore.QPoint(-1000, 0), DESKTOP)
    assert resized.left() == DESKTOP.left()
    # 右边界拉出屏幕
    resized = frame.resize_region(region, frame.HIT_RIGHT, QtCore.QPoint(5000, 0), DESKTOP)
    assert resized.right() == DESKTOP.right()
    # 已经是小区域时继续缩小，不应反而被“弹大”，但最低到绝对下限
    tiny = QtCore.QRect(200, 200, 50, 40)
    resized = frame.resize_region(tiny, frame.HIT_LEFT, QtCore.QPoint(4, 0), DESKTOP)
    assert resized.width() == 46
    resized = frame.resize_region(tiny, frame.HIT_LEFT, QtCore.QPoint(1000, 0), DESKTOP)
    assert resized.width() == frame.MIN_ABS_FRAME_WIDTH


def test_region_after_drag_dispatches_by_flags():
    region = QtCore.QRect(200, 200, 300, 200)
    moved = frame.region_after_drag(
        region, frame.HIT_MOVE, QtCore.QPoint(30, 40), DESKTOP
    )
    assert moved.topLeft() == QtCore.QPoint(230, 240)
    resized = frame.region_after_drag(
        region, frame.HIT_RIGHT | frame.HIT_BOTTOM, QtCore.QPoint(50, 50), DESKTOP
    )
    assert resized.size() == QtCore.QSize(350, 250)
    unchanged = frame.region_after_drag(region, frame.HIT_NONE, QtCore.QPoint(9, 9), DESKTOP)
    assert unchanged == region
