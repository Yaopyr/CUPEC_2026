"""波形面板：3 通道实时磁场曲线（滑动窗口，时间轴单调）"""

import time
import numpy as np

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QCheckBox
)

import pyqtgraph as pg


SENSOR_COLORS = {
    1: (231, 76, 60),     # 红
    2: (46, 204, 113),    # 绿
    3: (52, 152, 219),    # 蓝
}

SENSOR_LABELS = [
    (1, "SEN1", "#e74c3c"),
    (2, "SEN2", "#2ecc71"),
    (3, "SEN3", "#3498db"),
]


class WaveformPanel(QWidget):
    """3 通道实时波形 (B 随时间变化) — 滑动窗口显示最近 N 点"""

    BUFFER_SIZE = 12000  # E8: 30秒 @ 400Hz

    def __init__(self, parent=None):
        super().__init__(parent)
        self._chk = {}   # idx → QCheckBox
        self._append_count = 0     # 追加计数，用于节流 Y 轴
        self._t0: float | None = None  # 首个数据点的 wall-clock 时间，用于 offset
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        # 控制栏
        ctrl = QHBoxLayout()
        ctrl.addWidget(QLabel("实时波形 (3通道)"))

        for idx, name, color in SENSOR_LABELS:
            chk = QCheckBox(name)
            chk.setChecked(True)
            chk.setStyleSheet(f"color:{color}; font-weight:bold")
            # lambda 默认参数 i=idx 固定捕获当前 idx，避免闭包共享变量
            chk.toggled.connect(lambda checked, i=idx: self._on_toggle(i, checked))
            self._chk[idx] = chk
            ctrl.addWidget(chk)

        ctrl.addStretch()
        layout.addLayout(ctrl)

        # 绘图
        self._plot = pg.PlotWidget()
        self._plot.setLabel('left', '磁场强度', units='Gs')
        self._plot.setLabel('bottom', '时间', units='s')
        self._plot.showGrid(x=True, y=True, alpha=0.3)
        self._plot.setYRange(-10, 10, padding=0.1)

        self._curves = {}
        self._buffers: dict[int, list[float]] = {}     # E6: list 替代 numpy ring buffer
        self._times:   dict[int, list[float]] = {}

        for idx, color in SENSOR_COLORS.items():
            pen = pg.mkPen(color=color, width=1.5)
            self._curves[idx] = self._plot.plot([], [], pen=pen, name=f"SEN{idx}")
            self._buffers[idx] = []
            self._times[idx] = []

        layout.addWidget(self._plot, 1)

        # 状态行
        self._lbl_stats = QLabel("SEN1: --- Gs  |  SEN2: --- Gs  |  SEN3: --- Gs  |  滤波: 开")
        self._lbl_stats.setStyleSheet("font-family: Consolas; font-size: 11px; padding: 2px;")
        layout.addWidget(self._lbl_stats)

    def _on_toggle(self, idx: int, checked: bool):
        """单个通道可见性切换 (idx=1/2/3)"""
        if idx in self._curves:
            self._curves[idx].setVisible(checked)

    def append(self, b1, b2, b3, filter_on, uptime_s):
        """追加数据 — 使用 wall-clock 时间，不受数据速率变化影响"""
        data = {1: b1, 2: b2, 3: b3}
        self._append_count += 1

        # 首个数据点：记录起始时间作为 offset
        if self._t0 is None:
            self._t0 = time.monotonic()
        current_time = time.monotonic() - self._t0

        for idx, val in data.items():
            self._times[idx].append(current_time)
            self._buffers[idx].append(val)
            # 超限时裁掉最旧数据，保证时间轴始终单调递增
            if len(self._buffers[idx]) > self.BUFFER_SIZE:
                excess = len(self._buffers[idx]) - self.BUFFER_SIZE
                del self._times[idx][:excess]
                del self._buffers[idx][:excess]

        # H14: 批量 setData 节流 — 每 50 点更新一次绘图，而非逐点更新
        if self._append_count % 50 == 0 or self._append_count < 10:
            for idx in (1, 2, 3):
                self._curves[idx].setData(self._times[idx], self._buffers[idx])

        # 自适应 Y 轴：每 200 点节流一次（E6 优化，400Hz 时 ~0.5s 间隔）
        if self._append_count % 200 == 0:
            all_vals = [v for buf in self._buffers.values() for v in buf]
            if all_vals:
                lo, hi = min(all_vals), max(all_vals)
                pad = max((hi - lo) * 0.15, 0.5)
                self._plot.setYRange(lo - pad, hi + pad, padding=0)

        # 更新统计
        self._lbl_stats.setText(
            f"SEN1: {b1: .3f} Gs  |  SEN2: {b2: .3f} Gs  |  SEN3: {b3: .3f} Gs  |  "
            f"滤波: {'开' if filter_on else '关'}"
        )

    def clear(self):
        self._append_count = 0
        self._t0 = None
        for idx in (1, 2, 3):
            self._buffers[idx].clear()
            self._times[idx].clear()
            self._curves[idx].setData([], [])
