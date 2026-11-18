import os
import sys

os.environ["QT_LOGGING_RULES"] = "qt.qpa.fonts.warning=false"

from PyQt6.QtWidgets import QApplication, QWidget

from app.utils.log_buffer import install as install_log_buffer
from app.utils.logger import logger


def _center_window(window: QWidget) -> None:
    """按主屏可用区域居中，尺寸不小于窗口最小尺寸、也不超出可用区域。"""
    screen = QApplication.primaryScreen()
    if screen is None:
        return
    available = screen.availableGeometry()
    minimum = window.minimumSize()
    width = max(minimum.width(), min(window.width(), available.width()))
    height = max(minimum.height(), min(window.height(), available.height()))
    window.resize(width, height)
    window.move(
        available.center().x() - width // 2,
        available.center().y() - height // 2,
    )


def main() -> None:
    logger.info("=" * 50)
    logger.info("CUPEC 2026 Controller Starting...")
    logger.info("=" * 50)

    # 必须在导入窗口模块前挂上日志缓冲，启动期的日志才能进日志面板
    install_log_buffer()

    from app.ui.main_window import MainWindow
    from app.ui.theme import apply_theme

    app = QApplication(sys.argv)
    app.setApplicationName("CUPEC 2026 Controller")
    app.setOrganizationName("CUPEC")

    apply_theme(app)

    window = MainWindow()
    _center_window(window)
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
