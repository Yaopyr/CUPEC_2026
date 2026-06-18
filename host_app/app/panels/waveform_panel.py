"""波形面板：3 通道实时磁场曲线"""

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
    """3 通道实时波形 (B 随时间变化)"""

    BUFFER_SIZE = 300  # 30 秒 @100ms

    def __init__(self, parent=None):
        super().__init__(parent)
        self._chk = {}   # idx → QCheckBox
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
        self._buffers = {}

        for idx, color in SENSOR_COLORS.items():
            pen = pg.mkPen(color=color, width=1.5)
            self._curves[idx] = self._plot.plot([], [], pen=pen, name=f"SEN{idx}")
            self._buffers[idx] = np.full(self.BUFFER_SIZE, np.nan)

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
        """添加一组数据点"""
        data = {1: b1, 2: b2, 3: b3}
        pos = uptime_s % self.BUFFER_SIZE

        for idx, val in data.items():
            self._buffers[idx][pos] = val
            buf = self._buffers[idx]
            mask = ~np.isnan(buf)
            t = np.arange(self.BUFFER_SIZE) * 0.1
            self._curves[idx].setData(t[mask], buf[mask])

        # 自适应 Y 轴
        all_vals = [v for buf in self._buffers.values() for v in buf if not np.isnan(v)]
        if all_vals:
            lo, hi = min(all_vals), max(all_vals)
            pad = max((hi - lo) * 0.15, 0.5)
            self._plot.setYRange(lo - pad, hi + pad, padding=0)

        # 更新统计
        self._lbl_stats.setText(
            f"SEN1: {b1: .3f} Gs  |  SEN2: {b2: .3f} Gs  |  SEN3: {b3: .3f} Gs  |  "
            f"滤波: {'开' if filter_on else '关'}  |  T={uptime_s}s"
        )

    def clear(self):
        for idx in (1, 2, 3):
            self._buffers[idx] = np.full(self.BUFFER_SIZE, np.nan)
            self._curves[idx].setData([], [])
