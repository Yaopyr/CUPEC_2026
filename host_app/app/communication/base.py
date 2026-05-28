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

    def _set_connected(self, connected: bool) -> None:
        if self._connected != connected:
            self._connected = connected
            self.connection_changed.emit(connected)
