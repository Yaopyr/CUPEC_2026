"""窗口最小尺寸与主题的回归测试。"""

from __future__ import annotations

from PyQt6.QtCore import Qt

from app.main_window import MIN_WINDOW_SIZE


def test_window_minimum_is_1280x720():
    assert (MIN_WINDOW_SIZE.width(), MIN_WINDOW_SIZE.height()) == (1280, 720)


def test_force_light_color_scheme_calls_platform_api():
    """不依赖真实 QApplication：用一个记录调用的桩验证确实设置了浅色。"""
    from app.theme import force_light_color_scheme

    class _Hints:
        def __init__(self) -> None:
            self.value = None

        def setColorScheme(self, value) -> None:
            self.value = value

    class _App:
        def __init__(self) -> None:
            self.hints = _Hints()

        def styleHints(self):
            return self.hints

    app = _App()
    assert force_light_color_scheme(app) is True
    assert app.hints.value == Qt.ColorScheme.Light


def test_force_light_color_scheme_tolerates_old_qt():
    from app.theme import force_light_color_scheme

    class _App:
        def styleHints(self):
            return object()

    assert force_light_color_scheme(_App()) is False


def test_prepare_gl_is_safe_without_gl(qapp):
    """窗口显示前预建 GL：离屏环境不建 GL，也不能抛异常。"""
    from app.panels.fusion_3d import Fusion3DView

    view = Fusion3DView()
    view.prepare_gl()
    assert not view.is_gl_available() or view._view is not None
