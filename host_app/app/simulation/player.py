"""CSV 模拟回放器：逐点回放 ScanPoint，走与真实测量相同的分发路径"""

from PyQt6.QtCore import QObject, QTimer, pyqtSignal


class SimulationPlayer(QObject):
    """QTimer 逐点回放 ScanPoint 列表

    基准 1x = 400 点/秒（对齐真实扫描节奏，全程 32424 点约 81 秒）。
    高倍速通过每 tick 批量发射多点实现，避免亚毫秒定时器；
    低倍速（<100 点/秒）通过小数累加器保证点率精确。
    """

    point_emitted = pyqtSignal(object)   # ScanPoint
    finished = pyqtSignal()              # 回放完成
    progress = pyqtSignal(int, int)      # current, total

    BASE_RATE = 400.0    # 1x 基准点率（点/秒）
    TICK_MS = 10         # 固定 tick 周期

    def __init__(self, points: list, speed: float = 1.0):
        super().__init__()
        self._points = points
        self._index = 0
        self._speed = max(0.05, float(speed))
        self._carry = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(self.TICK_MS)
        self._timer.timeout.connect(self._tick)

    def start(self):
        """启动回放"""
        self._index = 0
        self._carry = 0.0
        self._timer.start()

    def stop(self):
        """停止回放"""
        self._timer.stop()

    def set_speed(self, speed: float):
        """运行中实时调整倍速"""
        self._speed = max(0.05, float(speed))

    def _tick(self):
        """每 tick 按倍速批量发射扫描点，完成后发射 finished"""
        total = len(self._points)
        # 小数点率累加：低倍速时多个 tick 才发射 1 点，保证点率精确
        self._carry += self.BASE_RATE * self._speed * self.TICK_MS / 1000.0
        chunk = int(self._carry)
        self._carry -= chunk

        for _ in range(chunk):
            if self._index >= total:
                self._timer.stop()
                self.progress.emit(total, total)
                self.finished.emit()
                return
            self.point_emitted.emit(self._points[self._index])
            self._index += 1
        self.progress.emit(self._index, total)

    @property
    def is_running(self):
        return self._timer.isActive()
