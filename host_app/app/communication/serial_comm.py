import threading
import time
from typing import Optional

import serial
import serial.tools.list_ports

from PyQt6.QtCore import QObject

from app.communication.base import BaseComm, CommunicationError
from app.utils.logger import logger


class SerialComm(BaseComm):
    BAUD_RATE = 115200
    READ_TIMEOUT = 0.05
    RECONNECT_DELAY_S = 2.0
    MAX_RECONNECT_ATTEMPTS = 5

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._serial: Optional[serial.Serial] = None
        self._thread: Optional[threading.Thread] = None
        self._running: bool = False
        self._port: str = ""
        self._reconnect_count: int = 0
        self._io_lock = threading.Lock()  # 保护 _serial 访问 + I/O，防止 TOCTOU 竞态

    def connect(self, **kwargs) -> None:
        port = kwargs.get("port", "")
        baud = kwargs.get("baud", self.BAUD_RATE)
        if not port:
            raise CommunicationError("No serial port specified")
        self._port = port
        self._reconnect_count = 0
        # 在后台线程中执行连接，避免阻塞 GUI
        threading.Thread(target=self._start_connection, args=(port, baud), daemon=True).start()

    def _start_connection(self, port: str, baud: int) -> None:
        try:
            self._serial = serial.Serial(
                port=port,
                baudrate=baud,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=self.READ_TIMEOUT,
            )
            self._running = True
            self._set_connected(True)
            self._reconnect_count = 0
            logger.info(f"Serial connected: {port} @ {baud}")

            self._thread = threading.Thread(target=self._read_loop, daemon=True)
            self._thread.start()
        except serial.SerialException as e:
            logger.error(f"Serial open failed: {e}")
            self.error_occurred.emit(f"串口打开失败: {e}")
            self._try_reconnect(port, baud)
        except Exception as e:
            logger.error(f"Serial unexpected error: {e}")
            self.error_occurred.emit(f"串口异常: {e}")

    def _try_reconnect(self, port: str, baud: int) -> None:
        if self._reconnect_count >= self.MAX_RECONNECT_ATTEMPTS:
            logger.error("Max reconnect attempts reached, giving up")
            self._running = False
            self.error_occurred.emit("串口重连失败，已达最大尝试次数")
            return
        self._reconnect_count += 1
        logger.info(f"Reconnect attempt {self._reconnect_count}/{self.MAX_RECONNECT_ATTEMPTS}")
        time.sleep(self.RECONNECT_DELAY_S)
        self._start_connection(port, baud)

    def _read_loop(self) -> None:
        buf = ""
        pending_lines: list[str] = []
        while self._running:
            should_disconnect = False
            with self._io_lock:
                if not self._serial or not self._serial.is_open:
                    break
                try:
                    if self._serial.in_waiting:
                        data = self._serial.read(self._serial.in_waiting).decode(
                            "utf-8", errors="replace"
                        )
                        buf += data
                        while "\n" in buf or "\r" in buf:
                            line, buf = BaseComm.split_line(buf)
                            if line:
                                pending_lines.append(line)
                except serial.SerialException as e:
                    logger.error(f"Serial read error: {e}")
                    should_disconnect = True
                except Exception as e:
                    logger.error(f"Serial read unexpected: {e}")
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

            time.sleep(0.01)

    def _handle_disconnect(self) -> None:
        was_connected = self._connected
        self._running = False
        self._set_connected(False)
        with self._io_lock:
            if self._serial:
                try:
                    self._serial.close()
                except Exception:
                    pass
                self._serial = None
        if was_connected:
            logger.warning("Serial disconnected")
            self.error_occurred.emit("串口连接已断开")

    def disconnect(self) -> None:
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        with self._io_lock:
            if self._serial and self._serial.is_open:
                try:
                    self._serial.close()
                except Exception:
                    pass
            self._serial = None
        self._set_connected(False)
        logger.info("Serial disconnected by user")

    def send(self, data: str) -> None:
        try:
            with self._io_lock:
                if not self._serial or not self._serial.is_open:
                    raise CommunicationError("Serial not connected")
                self._serial.write((data + "\n").encode("utf-8"))
                self._serial.flush()
            logger.debug(f"Serial sent: {data}")
        except serial.SerialException as e:
            logger.error(f"Serial send failed: {e}")
            raise CommunicationError(f"发送失败: {e}")

    @staticmethod
    def list_devices() -> list[str]:
        ports = serial.tools.list_ports.comports()
        return [p.device for p in sorted(ports)]
