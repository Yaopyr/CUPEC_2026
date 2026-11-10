"""串口通道 — pyserial 后台线程收发，带写超时保护、重连与幂等命令重发。"""

import threading
import time
from typing import Optional

import serial
import serial.tools.list_ports

from PyQt6.QtCore import QObject

from app.communication.base import BaseComm, CommunicationError
from app.utils.logger import logger


def format_port_label(device: str, description: Optional[str]) -> str:
    """串口下拉的显示文本：“设备名 — 描述”；无描述时只显示设备名。"""
    desc = (description or "").strip()
    if not desc or desc.lower() == "n/a":
        return device
    return f"{device} — {desc}"


class SerialComm(BaseComm):
    BAUD_RATE = 115200
    READ_TIMEOUT = 0.05
    WRITE_TIMEOUT = 0.5  # 单条命令的写超时(s)。115200 下 40 字节约 3.5ms;0.5s 足以跨过
                         # 固件一次总线事务(最坏 ~150ms 应答窗口)导致的短暂不取数据
    WRITE_ATTEMPTS = 2   # 写超时后重试次数(中间补一个换行终结可能的半行)
    WRITE_RETRY_DELAY_S = 0.3
    # 只有这些命令写超时后可以安全重发。scan/home/move 是相对/状态型命令:
    # 超时可能只送出前缀(固件对截断 JSON 很宽容),补换行后已执行一次,
    # 再重发就会执行两次(移动翻倍 / 启动两次扫描)。
    IDEMPOTENT_PREFIXES = ('{"cmd":"stop"', '{"cmd":"config"', '{"cmd":"defect"')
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
                    # 必须设写超时。pyserial 默认 write_timeout=None →
                    # Windows 下 WriteTotalTimeoutConstant 为 0(=无限等待),
                    # 一旦 ESP32 一时不取走 USB CDC 数据(比如它在忙着刷扫描数据),
                    # GUI 线程的 write() 就永不返回,而且 _io_lock 一直被占着,
                    # 读线程和 disconnect() 也一起卡死 —— 表现就是点一下按钮整个界面永久冻结。
                    write_timeout=self.WRITE_TIMEOUT,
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
        payload = (data + "\n").encode("utf-8")
        text = data.strip()
        idempotent = text.startswith(self.IDEMPOTENT_PREFIXES)
        attempts = self.WRITE_ATTEMPTS if idempotent else 1
        last_err: Optional[Exception] = None

        for attempt in range(attempts):
            try:
                with self._io_lock:
                    if not self._serial or not self._serial.is_open:
                        raise CommunicationError("Serial not connected")
                    self._serial.write(payload)
                    # 不调 flush():pyserial 的 flush() 是
                    #   while self.out_waiting: time.sleep(0.05)
                    # 的忙等循环,out_waiting 是驱动的发送队列深度 ——
                    # 设备端不取走数据时永远不为 0,配合这里持有的 _io_lock
                    # 会把 GUI 线程和读线程一起永久锁死。write() 返回即已交给驱动。
                logger.debug(f"Serial sent: {data}")
                return
            except serial.SerialTimeoutException as e:
                last_err = e
                logger.error(f"Serial send timeout (attempt {attempt + 1}/{attempts}): {e}")
                if idempotent:
                    # 可重复执行的命令:补一个换行终结半行后重试
                    self._flush_partial_line()
                    time.sleep(self.WRITE_RETRY_DELAY_S)
                else:
                    # 非幂等命令:半行可能已被固件执行,补发 stop 取消它,但不重发原命令
                    self._send_stop_best_effort()
                    raise CommunicationError(
                        "发送超时:命令可能只发送了一部分,已补发停止;"
                        "请确认设备状态后再重试。"
                        f"({e})"
                    )
            except serial.SerialException as e:
                logger.error(f"Serial send failed: {e}")
                raise CommunicationError(f"发送失败: {e}")

        raise CommunicationError(
            "发送超时:设备未及时取走数据。"
            "若刚连上串口,多半是板子正在启动(打开串口会复位板子,setup 要等驱动器约 2 秒 + 自检,"
            "期间不取 USB 数据)——等几秒再点一次即可;若一直如此再查设备是否卡住。"
            f"({last_err})"
        )

    def _send_stop_best_effort(self) -> None:
        """写超时后终结可能残留的半行,并补发 stop 取消已执行的部分命令。"""
        try:
            with self._io_lock:
                if self._serial and self._serial.is_open:
                    self._serial.write(b'\n{"cmd":"stop"}\n')
        except Exception:
            pass

    def _flush_partial_line(self) -> None:
        """吃掉可能残留的半行命令(仅用于写超时之后)"""
        try:
            with self._io_lock:
                if self._serial and self._serial.is_open:
                    self._serial.write(b"\n")
        except Exception:
            pass

    @staticmethod
    def list_devices() -> list[tuple[str, str]]:
        """返回 [(设备名, 显示文本)]；连接时仍只用设备名。"""
        ports = serial.tools.list_ports.comports()
        return [(p.device, format_port_label(p.device, p.description))
                for p in sorted(ports)]
