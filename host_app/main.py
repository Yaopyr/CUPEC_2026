import sys
import os

os.environ["QT_LOGGING_RULES"] = "qt.qpa.fonts.warning=false"

from PyQt6.QtWidgets import QApplication

from app.main_window import MainWindow
from app.utils.logger import logger


def main() -> None:
    logger.info("=" * 50)
    logger.info("CUPEC 2026 Controller Starting...")
    logger.info("=" * 50)

    app = QApplication(sys.argv)
    app.setApplicationName("CUPEC 2026 Controller")
    app.setOrganizationName("CUPEC")

    window = MainWindow()
    window.setStyleSheet(MainWindow.QSS_LIGHT)  # 启动时应用浅色主题
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
