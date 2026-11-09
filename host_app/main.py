import sys
import os

os.environ["QT_LOGGING_RULES"] = "qt.qpa.fonts.warning=false"

from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication

from app.theme import apply_theme
from app.main_window import MainWindow
from app.utils.log_buffer import install as install_log_buffer
from app.utils.logger import logger


def main() -> None:
    # 必须在第一条日志之前安装：左栏“运行日志”要从程序启动（含启动横幅）开始记录
    install_log_buffer()

    logger.info("=" * 50)
    logger.info("CUPEC 2026 Controller Starting...")
    logger.info("=" * 50)

    app = QApplication(sys.argv)
    app.setApplicationName("CUPEC 2026 Controller")
    app.setOrganizationName("CUPEC")
    apply_theme(app)
    logger.info("Fluent theme applied")

    window = MainWindow()

    # 初始位置居中：show 前按最终尺寸定位。布局最小高度约束（minimumSizeHint）
    # 在 show 时才生效，若按 resize 尺寸居中，show 后窗口会变高并下跳。
    screen = app.primaryScreen()
    if screen is not None:
        sz = window.size().expandedTo(window.minimumSizeHint())
        window.move(screen.availableGeometry().center()
                    - QPoint(sz.width() // 2, sz.height() // 2))

    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
