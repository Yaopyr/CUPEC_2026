"""底部状态栏：左侧消息 + 右侧连接状态。"""

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QWidget


class StatusBar(QWidget):
    """自定义状态栏 — 替代 QStatusBar，兼容 FluentWindow。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 3, 12, 3)
        layout.setSpacing(16)

        self._msg_label = QLabel("")
        layout.addWidget(self._msg_label, 1)

        self._conn_label = QLabel("未连接")
        layout.addWidget(self._conn_label)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(lambda: self._msg_label.setText(""))

    def show_message(self, msg: str, timeout: int = 0) -> None:
        # 先停旧计时器：上一条消息的超时不能清掉刚设置的新消息
        self._timer.stop()
        self._msg_label.setText(msg)
        if timeout > 0:
            self._timer.start(timeout)

    def set_connection_text(self, text: str) -> None:
        self._conn_label.setText(text)

    @property
    def message_text(self) -> str:
        return self._msg_label.text()

    @property
    def connection_text(self) -> str:
        return self._conn_label.text()
