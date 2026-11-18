"""CUPEC 2026 主题配置 — 强制浅色，不做深色适配。"""

from PyQt6.QtCore import Qt
from qfluentwidgets import setTheme, setThemeColor, Theme

# Material Blue — 科学仪器配色
THEME_COLOR = "#1976D2"
THEME_MODE = Theme.LIGHT


def force_light_color_scheme(app) -> bool:
    """把平台配色方案钉成浅色；返回是否成功调用（旧 Qt 无此 API 时返回 False）。

    qfluentwidgets 只负责自身控件；Qt 标准对话框、原生标题栏仍跟随系统。
    系统处于深色模式时，靠这一步避免弹出深色对话框。
    """
    hints = app.styleHints()
    setter = getattr(hints, "setColorScheme", None)
    if not callable(setter):
        return False
    setter(Qt.ColorScheme.Light)
    return True


def apply_theme(app) -> None:
    """应用 Fluent 主题到 QApplication，并强制浅色（不适配深色模式）。"""
    setTheme(THEME_MODE)
    setThemeColor(THEME_COLOR)
    force_light_color_scheme(app)
