import socket
import threading
import time
from typing import Optional

from PyQt6.QtCore import QObject

from app.communication.base import BaseComm, CommunicationError
from app.utils.logger import logger


class WifiComm(BaseComm):
    """WiFi TCP 客户端，连接局域网中的 ESP32 (STA 模式)"""

    DEFAULT_PORT = 8888
    DEFAULT_HOSTS = ["192.168.1.100", "192.168.4.1"]
    READ_TIMEOUT = 0.05
    RECONNECT_DELAY_S = 3.0
    MAX_RECONNECT_ATTEMPTS = 5

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._running: bool = False
        self._host: str = ""
        self._port: int = self.DEFAULT_PORT
        self._reconnect_count: int = 0
        self._send_lock = threading.Lock()

    def connect(self, **kwargs) -> None:
        host = kwargs.get("host", "")
        port = kwargs.get("port", self.DEFAULT_PORT)
        if not host:
            raise CommunicationError("No host specified")
        self._host = host
        self._port = int(port)
        self._reconnect_count = 0
        self._start_connection()

    def _start_connection(self) -> None:
        try:
            self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self._sock.settimeout(5.0)
            self._sock.connect((self._host, self._port))
            self._sock.settimeout(self.READ_TIMEOUT)
            self._running = True
            self._set_connected(True)
            self._reconnect_count = 0
            logger.info(f"WiFi connected: {self._host}:{self._port}")

            self._thread = threading.Thread(target=self._read_loop, daemon=True)
            self._thread.start()
        except (socket.timeout, ConnectionRefusedError, OSError) as e:
            logger.error(f"WiFi connect failed: {e}")
            self.error_occurred.emit(f"WiFi 连接失败: {e}")
            self._try_reconnect()
        except Exception as e:
            logger.error(f"WiFi unexpected error: {e}")
            self.error_occurred.emit(f"WiFi 异常: {e}")

    def _try_reconnect(self) -> None:
        if self._reconnect_count >= self.MAX_RECONNECT_ATTEMPTS:
            logger.error("Max WiFi reconnect attempts reached")
            return
        self._reconnect_count += 1
        logger.info(f"WiFi reconnect {self._reconnect_count}/{self.MAX_RECONNECT_ATTEMPTS}")
        time.sleep(self.RECONNECT_DELAY_S)
        self._start_connection()

    def _read_loop(self) -> None:
        buf = ""
        pending_lines: list[str] = []
        while self._running and self._sock:
            try:
                data = self._sock.recv(4096)
                if not data:
                    self._handle_disconnect()
                    break
                buf += data.decode("utf-8", errors="replace")
                while "\n" in buf or "\r" in buf:
                    for i, ch in enumerate(buf):
                        if ch in ("\n", "\r"):
                            line = buf[:i].strip()
                            buf = buf[i + 1:]
                            if line:
                                pending_lines.append(line)
                            break
            except socket.timeout:
                pass
            except (ConnectionResetError, ConnectionAbortedError, OSError) as e:
                logger.error(f"WiFi read error: {e}")
                self._handle_disconnect()
                break

            for line in pending_lines:
                self.data_received.emit(line)
            pending_lines.clear()

    def _handle_disconnect(self) -> None:
        was_connected = self._connected
        self._running = False
        self._set_connected(False)
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None
        if was_connected:
            logger.warning("WiFi disconnected")
            self.error_occurred.emit("WiFi 连接已断开")

    def disconnect(self) -> None:
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None
        self._set_connected(False)
        logger.info("WiFi disconnected by user")

    def send(self, data: str) -> None:
        if not self._sock:
            raise CommunicationError("WiFi not connected")
        try:
            with self._send_lock:
                self._sock.sendall((data + "\n").encode("utf-8"))
            logger.debug(f"WiFi sent: {data}")
        except (OSError, ConnectionError) as e:
            logger.error(f"WiFi send failed: {e}")
            raise CommunicationError(f"发送失败: {e}")

    @staticmethod
    def list_devices() -> list[dict]:
        # WiFi 模式下不需要扫描设备，用户手动输入 IP
        return []
