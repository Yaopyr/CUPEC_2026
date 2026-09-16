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
        self._conn_generation: int = 0  # 连接代际:disconnect/重复connect使旧连接线程失效
        self._io_lock = threading.Lock()  # 保护 _serial 访问 + I/O，防止 TOCTOU 竞态

    def connect(self, **kwargs) -> None:
        port = kwargs.get("port", "")
        baud = kwargs.get("baud", self.BAUD_RATE)
        if not port:
            raise CommunicationError("No serial port specified")
        self._port = port
        self._reconnect_count = 0
        self._conn_generation += 1
        self._running = True
        # 在后台线程中执行连接，避免阻塞 GUI
        threading.Thread(
            target=self._start_connection,
            args=(port, baud, self._conn_generation),
            daemon=True,
        ).start()

    def _start_connection(self, port: str, baud: int, gen: int) -> None:
        for attempt in range(self.MAX_RECONNECT_ATTEMPTS + 1):
            # 用户已断开或发起了新连接 → 直接退出，防止僵尸连接
            if not self._running or gen != self._conn_generation:
                return
            if attempt > 0:
                logger.info(f"Reconnect attempt {attempt}/{self.MAX_RECONNECT_ATTEMPTS}")
                time.sleep(self.RECONNECT_DELAY_S)
                if not self._running or gen != self._conn_generation:
                    return

            # 清理上次尝试的残留串口
            self._cleanup_resource()

            try:
                self._serial = serial.Serial(
                    port=port,
                    baudrate=baud,
                    bytesize=serial.EIGHTBITS,
                    parity=serial.PARITY_NONE,
                    stopbits=serial.STOPBITS_ONE,
                    timeout=self.READ_TIMEOUT,
                )
                # 打开串口期间用户可能已断开/重连 → 立即释放，不置连接状态
                if not self._running or gen != self._conn_generation:
                    self._cleanup_resource()
                    return
                self._set_connected(True)
                self._reconnect_count = 0
                logger.info(f"Serial connected: {port} @ {baud}")

                self._thread = threading.Thread(target=self._read_loop, daemon=True)
                self._thread.start()
                return
            except serial.SerialException as e:
                logger.error(f"Serial open failed: {e}")
                self.error_occurred.emit(f"串口打开失败: {e}")
                # continue loop
            except Exception as e:
                logger.error(f"Serial unexpected error: {e}")
                self.error_occurred.emit(f"串口异常: {e}")
                # continue loop

        # 所有尝试均耗尽
        logger.error("Max reconnect attempts reached, giving up")
        self._running = False
        self.error_occurred.emit("串口重连失败，已达最大尝试次数")

    def _cleanup_resource(self) -> None:
        """关闭并释放串口（线程安全）"""
        with self._io_lock:
            if self._serial:
                try:
                    if self._serial.is_open:
                        self._serial.close()
                except Exception:
                    pass
                self._serial = None

    def _read_loop(self) -> None:
        buf = ""
        pending_lines: list[str] = []
        while self._running:
            with self._io_lock:
                ser = self._serial
                if ser is None or not ser.is_open:
                    break

            should_disconnect = False
            try:
                with self._io_lock:
                    if ser.in_waiting:
                        data = ser.read(ser.in_waiting).decode(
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
        self._conn_generation += 1  # 使正在重试的连接线程退出
        # 先置断开状态再关闭资源:读线程醒来看 _running=False 直接退出,
        # 无需 join(GUI 线程最长冻结 2s);锁保证 close 与 I/O 不并发
        self._set_connected(False)
        with self._io_lock:
            if self._serial and self._serial.is_open:
                try:
                    self._serial.close()
                except Exception:
                    pass
            self._serial = None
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
