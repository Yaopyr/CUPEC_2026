"""应用入口 — 安装运行日志缓冲、应用 Fluent 浅色主题并显示主窗口。"""

import sys
import os

os.environ["QT_LOGGING_RULES"] = "qt.qpa.fonts.warning=false"

from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication

from app.utils.log_buffer import install as install_log_buffer
from app.utils.logger import logger

# 在导入窗口等重模块之前安装：保证导入期日志也能进左栏“运行日志”
install_log_buffer()

from app.theme import apply_theme
from app.main_window import MainWindow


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

    # 初始位置居中：show 前按最终尺寸定位。布局最小高度约束（minimumSizeHint）
    # 在 show 时才生效，若按 resize 尺寸居中，show 后窗口会变高并下跳。
    screen = app.primaryScreen()
    if screen is not None:
        avail = screen.availableGeometry()
        # 小屏（1280×720）上默认 1400×850 会超出屏幕，按可用区域收缩
        sz = window.size().expandedTo(window.minimumSizeHint()).boundedTo(avail.size())
        window.resize(sz)
        window.move(avail.center() - QPoint(sz.width() // 2, sz.height() // 2))

    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
