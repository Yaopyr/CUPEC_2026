"""统一的通知（InfoBar）辅助函数 — 替代 QMessageBox。

InfoBar 是非模态浮动通知，用户体验优于阻塞式对话框。"""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QWidget
from qfluentwidgets import InfoBar, InfoBarPosition


def _show(bar_method, parent: QWidget, title: str, content: str,
          duration: int) -> None:
    bar_method(
        title=title,
        content=content,
        orient=Qt.Orientation.Horizontal,
        isClosable=True,
        position=InfoBarPosition.TOP_RIGHT,
        duration=duration,
        parent=parent,
    )


def notify_error(parent: QWidget, title: str, content: str,
                 duration: int = 5000) -> None:
    _show(InfoBar.error, parent, title, content, duration)


def notify_warning(parent: QWidget, title: str, content: str,
                   duration: int = 5000) -> None:
    _show(InfoBar.warning, parent, title, content, duration)


def notify_info(parent: QWidget, title: str, content: str,
                duration: int = 3000) -> None:
    _show(InfoBar.info, parent, title, content, duration)


def notify_success(parent: QWidget, title: str, content: str,
                   duration: int = 3000) -> None:
    _show(InfoBar.success, parent, title, content, duration)
