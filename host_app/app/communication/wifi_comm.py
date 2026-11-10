"""WiFi 通道 — TCP 客户端连接局域网中的 ESP32（STA 模式），后台线程收发与重连。"""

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
        self._conn_generation: int = 0  # 连接代际:disconnect/重复connect使旧连接线程失效
        self._io_lock = threading.Lock()  # 保护 _sock 访问 + I/O，防止 TOCTOU 竞态

    def connect(self, **kwargs) -> None:
        host = kwargs.get("host", "")
        port = kwargs.get("port", self.DEFAULT_PORT)
        if not host:
            raise CommunicationError("No host specified")
        self._host = host
        self._port = int(port)
        self._reconnect_count = 0
        self._conn_generation += 1
        self._running = True
        # 在后台线程中执行连接，避免阻塞 GUI
        threading.Thread(
            target=self._start_connection, args=(self._conn_generation,), daemon=True
        ).start()

    def _start_connection(self, gen: int) -> None:
        for attempt in range(self.MAX_RECONNECT_ATTEMPTS + 1):
            # 用户已断开或发起了新连接 → 直接退出，防止僵尸连接
            if not self._running or gen != self._conn_generation:
                return
            if attempt > 0:
                logger.info(f"WiFi reconnect {attempt}/{self.MAX_RECONNECT_ATTEMPTS}")
                time.sleep(self.RECONNECT_DELAY_S)
                if not self._running or gen != self._conn_generation:
                    return

            # 清理上次尝试的残留 socket
            self._cleanup_resource()

            try:
                self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self._sock.settimeout(5.0)
                self._sock.connect((self._host, self._port))
                self._sock.settimeout(self.READ_TIMEOUT)
                # 连接期间用户可能已断开/重连 → 立即释放，不置连接状态
                if not self._running or gen != self._conn_generation:
                    self._cleanup_resource()
                    return
                self._set_connected(True)
                self._reconnect_count = 0
                logger.info(f"WiFi connected: {self._host}:{self._port}")

                self._thread = threading.Thread(target=self._read_loop, daemon=True)
                self._thread.start()
                return
            except (socket.timeout, ConnectionRefusedError, OSError) as e:
                logger.error(f"WiFi connect failed: {e}")
                self.error_occurred.emit(f"WiFi 连接失败: {e}")
                # continue loop
            except Exception as e:
                logger.error(f"WiFi unexpected error: {e}")
                self.error_occurred.emit(f"WiFi 异常: {e}")
                # continue loop

        # 所有尝试均耗尽
        logger.error("Max WiFi reconnect attempts reached, giving up")
        self._running = False
        self.error_occurred.emit("WiFi 重连失败，已达最大尝试次数")

    def _cleanup_resource(self) -> None:
        """关闭并释放 socket（线程安全）"""
        with self._io_lock:
            if self._sock:
                try:
                    self._sock.close()
                except Exception:
                    pass
                self._sock = None

    def _read_loop(self) -> None:
        buf = ""
        pending_lines: list[str] = []
        while self._running:
            # 在锁内捕获 socket 引用，防止 TOCTOU 竞态（disconnect 可能在锁内将 _sock 置空）
            with self._io_lock:
                sock = self._sock
            if sock is None:
                break

            should_disconnect = False
            try:
                data = sock.recv(4096)
                if not data:
                    should_disconnect = True
                else:
                    buf += data.decode("utf-8", errors="replace")
                    while "\n" in buf or "\r" in buf:
                        line, buf = BaseComm.split_line(buf)
                        if line:
                            pending_lines.append(line)
            except socket.timeout:
                pass
            except (ConnectionResetError, ConnectionAbortedError, OSError) as e:
                logger.error(f"WiFi read error: {e}")
                should_disconnect = True

            if should_disconnect:
                # 先处理已缓冲的数据，再断开
                for line in pending_lines:
                    self.data_received.emit(line)
                pending_lines.clear()
                self._handle_disconnect()
                break

            for line in pending_lines:
                self.data_received.emit(line)
            pending_lines.clear()

    def _handle_disconnect(self) -> None:
        was_connected = self._connected
        self._running = False
        self._set_connected(False)
        with self._io_lock:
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
        self._conn_generation += 1  # 使正在重试的连接线程退出
        # 先置断开状态再关闭资源:读线程醒来看 _running=False 直接退出,
        # 无需 join(GUI 线程最长冻结 2s);锁保证 close 与 I/O 不并发
        self._set_connected(False)
        with self._io_lock:
            if self._sock:
                try:
                    self._sock.close()
                except Exception:
                    pass
                self._sock = None
        logger.info("WiFi disconnected by user")

    def send(self, data: str) -> None:
        try:
            with self._io_lock:
                if not self._sock:
                    raise CommunicationError("WiFi not connected")
                self._sock.sendall((data + "\n").encode("utf-8"))
            logger.debug(f"WiFi sent: {data}")
        except (OSError, ConnectionError) as e:
            logger.error(f"WiFi send failed: {e}")
            raise CommunicationError(f"发送失败: {e}")

    @staticmethod
    def list_devices() -> list[dict]:
        # WiFi 模式下不需要扫描设备，用户手动输入 IP
        return []
