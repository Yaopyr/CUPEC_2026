import sys
import os

os.environ["QT_LOGGING_RULES"] = "qt.qpa.fonts.warning=false"

from PyQt6.QtWidgets import QApplication
from qt_material import apply_stylesheet, list_themes

from app.main_window import MainWindow
from app.utils.logger import logger


# qt-material 主题色定义（用于按钮 class 属性）
THEME_EXTRA = {
    "font_family": "Microsoft YaHei",
}

# 可用主题列表: dark_amber, dark_blue, dark_cyan, dark_lightgreen,
#   dark_pink, dark_purple, dark_red, dark_teal, dark_yellow,
#   light_amber, light_blue, light_cyan, light_cyan_500, light_lightgreen,
#   light_pink, light_purple, light_red, light_teal, light_yellow
THEME = "light_blue.xml"


def main() -> None:
    logger.info("=" * 50)
    logger.info("CUPEC 2026 Controller Starting...")
    logger.info("=" * 50)

    app = QApplication(sys.argv)
    app.setApplicationName("CUPEC 2026 Controller")
    app.setOrganizationName("CUPEC")

    apply_stylesheet(app, theme=THEME, invert_secondary=True, extra=THEME_EXTRA)
    logger.info(f"Applied qt-material theme: {THEME}")

    # 追加在 qt-material 主题之上的自定义样式
    # — QComboBox 弹出列表在 light 主题下文字颜色与背景同化，显式修复
    app.setStyleSheet(app.styleSheet() + """
        QLabel[status="connected"] {
            color: #2E7D32; font-weight: bold; padding: 6px 12px;
            border: 2px solid #4CAF50; border-radius: 6px;
            background: #E8F5E9;
        }
        QLabel[status="disconnected"] {
            color: #757575; font-weight: bold; padding: 6px 12px;
            border: 2px solid #BDBDBD; border-radius: 6px;
            background: #F5F5F5;
        }
        QComboBox QAbstractItemView {
            color: #212121;
            selection-background-color: #1976D2;
            selection-color: #FFFFFF;
        }
    """)

    window = MainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
