import sys
import os

os.environ["QT_LOGGING_RULES"] = "qt.qpa.fonts.warning=false"

from PyQt6.QtWidgets import QApplication

from app.theme import apply_theme
from app.main_window import MainWindow
from app.utils.logger import logger


def main() -> None:
    logger.info("=" * 50)
    logger.info("CUPEC 2026 Controller Starting...")
    logger.info("=" * 50)

    app = QApplication(sys.argv)
    app.setApplicationName("CUPEC 2026 Controller")
    app.setOrganizationName("CUPEC")

    apply_theme(app)
    logger.info("Fluent theme applied")

    window = MainWindow()
    window.show()

    # 初始位置居中（show 后 frameGeometry 含窗口边框，居中准确）
    screen = app.primaryScreen()
    if screen is not None:
        window.move(screen.availableGeometry().center()
                    - window.frameGeometry().center())

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
