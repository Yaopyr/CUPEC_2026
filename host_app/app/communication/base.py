"""通信通道抽象基类 — 数据/连接/错误信号 + 按行切分的公共实现。"""

from typing import Any, Optional

from PyQt6.QtCore import QObject, pyqtSignal


class CommunicationError(Exception):
    pass


class BaseComm(QObject):
    data_received = pyqtSignal(str)
    connection_changed = pyqtSignal(bool)
    error_occurred = pyqtSignal(str)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._connected: bool = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    def connect(self, **kwargs: Any) -> None:
        raise NotImplementedError

    def disconnect(self) -> None:
        raise NotImplementedError

    def send(self, data: str) -> None:
        raise NotImplementedError

    @staticmethod
    def list_devices() -> list:
        raise NotImplementedError

    @staticmethod
    def split_line(buf: str) -> tuple[str, str]:
        """从缓冲区取出第一行（处理 \\n, \\r, \\r\\n），返回 (line, rest)。"""
        for i, ch in enumerate(buf):
            if ch == "\n":
                line = buf[:i].rstrip("\r").strip()
                return line, buf[i + 1:]
            if ch == "\r":
                if i + 1 < len(buf) and buf[i + 1] == "\n":
                    line = buf[:i].strip()
                    return line, buf[i + 2:]
                line = buf[:i].strip()
                return line, buf[i + 1:]
        return "", buf

    def _set_connected(self, connected: bool) -> None:
        if self._connected != connected:
            self._connected = connected
            self.connection_changed.emit(connected)
