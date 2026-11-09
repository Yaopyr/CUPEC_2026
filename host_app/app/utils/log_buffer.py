"""运行日志的内存环形缓冲。

串口读线程等后台线程也会写日志，因此这里只保存纯文本行、自带锁，
界面侧用 QTimer 轮询取增量（Qt 控件不允许跨线程直接操作）。

注意：install() 只挂到项目 logger（CUPEC_Controller），第三方库的日志
（pyqtgraph、urllib3 等）不会进面板。
"""

import logging
import threading
from collections import deque


class LogBuffer:
    """定长日志行缓冲：只保留最近 capacity 行，并记录累计写入行数。"""

    def __init__(self, capacity: int = 20000) -> None:
        self._lines: deque[str] = deque(maxlen=capacity)
        self._lock = threading.Lock()
        self._total = 0  # 累计写入行数（含已被丢弃的），同时充当增量游标

    def append(self, text: str) -> None:
        with self._lock:
            self._lines.append(text)
            self._total += 1

    def snapshot(self) -> list[str]:
        with self._lock:
            return list(self._lines)

    def since(self, cursor: int) -> tuple[list[str], int]:
        """返回 cursor 之后的新行与新的游标。

        游标早于被丢弃区间（行已被环形缓冲覆盖）时返回当前全部，
        不会抛 IndexError，界面也不会漏显。
        """
        with self._lock:
            total = self._total
            if cursor >= total:
                return [], total
            start = total - len(self._lines)  # 现存最早一行的累计序号
            if cursor < start:
                cursor = start
            return list(self._lines)[cursor - start:], total

    @property
    def total(self) -> int:
        with self._lock:
            return self._total


class LogBufferHandler(logging.Handler):
    """把格式化后的日志行写入 LogBuffer 的 logging handler。"""

    def __init__(self, buffer: LogBuffer, level: int = logging.NOTSET) -> None:
        super().__init__(level)
        self._buffer = buffer

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._buffer.append(self.format(record))
        except Exception:
            self.handleError(record)


log_buffer = LogBuffer()


def install(level: int = logging.INFO) -> LogBuffer:
    """给项目 logger 安装界面日志 handler（重复调用不会重复安装）。"""
    from app.utils.logger import logger

    for handler in logger.handlers:
        if isinstance(handler, LogBufferHandler):
            return log_buffer

    handler = LogBufferHandler(log_buffer)
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S"))
    logger.addHandler(handler)
    return log_buffer
