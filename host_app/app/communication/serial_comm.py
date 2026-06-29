import threading
import time
from typing import Optional

import serial
import serial.tools.list_ports

from PyQt6.QtCore import QObject, QTimer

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
        # F7: 重复连接保护 — 先断开旧连接
        if self._thread and self._thread.is_alive():
            self.disconnect()
        self._port = port
        self._reconnect_count = 0
        self._start_connection(port, baud)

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
        # F7: 异步重连，避免阻塞 GUI 线程
        QTimer.singleShot(int(self.RECONNECT_DELAY_S * 1000),
                          lambda: self._start_connection(port, baud))

    def _read_loop(self) -> None:
        buf = ""
        pending_lines: list[str] = []
        MAX_BUF_LEN = 65536  # F7: 缓冲区上限 64KB，防止乱码无限累积导致 OOM
        while self._running:
            with self._io_lock:
                ser = self._serial
                if ser is None or not ser.is_open:
                    break
            try:
                raw = ""
                with self._io_lock:
                    if ser.in_waiting:
                        raw = ser.read(ser.in_waiting).decode(
                            "utf-8", errors="replace"
                        )
                # 锁外解析 + 分线，避免长时间持锁阻塞 send()
                if raw:
                    buf += raw
                    # F7: 缓冲区超限清空，防止无换行符乱码无限累积
                    if len(buf) > MAX_BUF_LEN:
                        logger.warning(f"Serial buffer overflow ({len(buf)}B), clearing")
                        buf = ""
                    while "\n" in buf or "\r" in buf:
                        line, buf = BaseComm.split_line(buf)
                        if line:
                            pending_lines.append(line)
            except serial.SerialException as e:
                logger.error(f"Serial read error: {e}")
                self._handle_disconnect()
                break
            except Exception as e:
                logger.error(f"Serial read unexpected: {e}")

            for line in pending_lines:
                self.data_received.emit(line)
            pending_lines.clear()

            time.sleep(0.01)

    def _handle_disconnect(self) -> None:
        was_connected = self._connected
        self._running = False
        with self._io_lock:
            self._serial = None
        self._set_connected(False)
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
