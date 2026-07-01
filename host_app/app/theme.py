"""CUPEC 2026 主题配置。"""

from qfluentwidgets import setTheme, setThemeColor, Theme

# Material Blue — 科学仪器配色
THEME_COLOR = "#1976D2"
THEME_MODE = Theme.LIGHT


def apply_theme(app) -> None:
    """应用 Fluent 主题到 QApplication。"""
    setTheme(THEME_MODE)
    setThemeColor(THEME_COLOR)
