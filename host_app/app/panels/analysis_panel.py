from typing import Optional, Callable
import numpy as np

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QGroupBox, QLabel, QComboBox, QGridLayout,
)
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont

import pyqtgraph as pg

from app.utils.protocol import ScanPoint
from app.utils.logger import logger


class AnalysisPanel(QWidget):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._scan_points: list[ScanPoint] = []
        self._request_cb: Optional[Callable] = None
        self._saved_section_idx: dict[int, int] = {0: 0, 1: 0}
        self._setup_ui()

    def set_request_callback(self, cb: Callable) -> None:
        """设置截面请求回调 cb(sensor_idx, screw_target)"""
        self._request_cb = cb

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)

        self._sensor_sel = QComboBox()
        self._sensor_sel.addItems(["SEN1", "SEN2", "SEN3"])
        sensor_row = QGridLayout()
        sensor_row.addWidget(QLabel("传感器:"), 0, 0)
        sensor_row.addWidget(self._sensor_sel, 0, 1)
        layout.addLayout(sensor_row)

        layout.addWidget(self._create_stats_group())
        layout.addWidget(self._create_section_group())
        layout.addStretch()

    def _create_stats_group(self) -> QGroupBox:
        g = QGroupBox("统计指标")
        g.setFont(self._section_font())
        gl = QGridLayout(g)
        gl.setSpacing(4)

        labels = ["点数", "最小值(Gs)", "最大值(Gs)", "平均值(Gs)",
                   "标准差", "峰峰值(Gs)"]
        self._stat_labels: dict[str, QLabel] = {}
        for i, name in enumerate(labels):
            row, col = i // 2, (i % 2) * 2
            lb = QLabel(name)
            lb.setStyleSheet("color: #555; font-size: 11px;")
            gl.addWidget(lb, row, col)

            val = QLabel("—")
            val.setAlignment(Qt.AlignmentFlag.AlignRight)
            val.setStyleSheet("font-weight: bold; color: #1976D2;")
            gl.addWidget(val, row, col + 1)
            self._stat_labels[name] = val

        return g

    def _create_section_group(self) -> QGroupBox:
        g = QGroupBox("截面曲线")
        g.setFont(self._section_font())
        layout = QVBoxLayout(g)
        layout.setSpacing(4)

        ctrl = QGridLayout()
        ctrl.addWidget(QLabel("截面方向:"), 0, 0)
        self._section_dir = QComboBox()
        self._section_dir.addItems(["按丝杆位置", "按角度"])
        self._section_dir.currentIndexChanged.connect(self._update_section_positions)
        ctrl.addWidget(self._section_dir, 0, 1)

        ctrl.addWidget(QLabel("位置:"), 1, 0)
        self._section_pos = QComboBox()
        self._section_pos.currentIndexChanged.connect(self._on_section_changed)
        ctrl.addWidget(self._section_pos, 1, 1)
        layout.addLayout(ctrl)

        self._section_plot = pg.PlotWidget()
        self._section_plot.setBackground("w")
        self._section_plot.showGrid(x=True, y=True, alpha=0.3)
        self._section_plot.setLabel("left", "磁场 (Gs)")
        self._section_plot.setLabel("bottom", "位置")
        layout.addWidget(self._section_plot, 1)

        return g

    def update_stats(self, stats: dict) -> None:
        key_map = {
            "count": "点数",
            "min": "最小值(Gs)",
            "max": "最大值(Gs)",
            "mean": "平均值(Gs)",
            "std": "标准差",
            "p2p": "峰峰值(Gs)",
        }
        for stat_key, label_key in key_map.items():
            val = stats.get(stat_key, "—")
            if isinstance(val, float):
                self._stat_labels[label_key].setText(f"{val:.3f}")
            else:
                self._stat_labels[label_key].setText(str(val))

    def update_scan_data(self, points: list[ScanPoint]) -> None:
        self._scan_points = points or []
        self._update_section_positions()

    def _update_section_positions(self):
        if not self._scan_points:
            return

        dir_idx = self._section_dir.currentIndex()
        if self._section_pos.count() > 0:
            cur = self._section_pos.currentIndex()
            if cur >= 0:
                self._saved_section_idx[dir_idx] = cur

        self._section_pos.blockSignals(True)
        self._section_pos.clear()

        if dir_idx == 0:  # 按丝杆位置
            positions = sorted(set(round(p.screw_mm, 1) for p in self._scan_points))
            for pos in positions:
                self._section_pos.addItem(f"L={pos:.1f}mm")
        else:  # 按角度
            angles = sorted(set(round(p.angle, 1) for p in self._scan_points))
            for ang in angles:
                self._section_pos.addItem(f"A={ang:.1f}°")

        saved = self._saved_section_idx.get(dir_idx, 0)
        if saved < self._section_pos.count():
            self._section_pos.setCurrentIndex(saved)
        self._section_pos.blockSignals(False)
        self._update_section_plot()

    def _on_section_changed(self, idx: int):
        if self._request_cb is not None and idx >= 0:
            sensor_idx = self._sensor_sel.currentIndex() + 1  # 1-based
            if self._section_dir.currentIndex() == 0 and self._scan_points:
                # 按丝杆位置 — 请求设备移动到该位置
                pos_text = self._section_pos.currentText()
                import re
                m = re.search(r'L=([\d.]+)', pos_text)
                if m:
                    self._request_cb(sensor_idx, float(m.group(1)))
        self._update_section_plot()

    def _update_section_plot(self):
        if not self._scan_points:
            return

        self._section_plot.clear()
        sel_idx = self._section_pos.currentIndex()
        if sel_idx < 0:
            return

        sensor_idx = self._sensor_sel.currentIndex() + 1
        dir_idx = self._section_dir.currentIndex()

        points: list[tuple[float, float]] = []
        if dir_idx == 0:  # 按丝杆位置 — 取该丝杆位置所有角度数据
            pos_text = self._section_pos.currentText()
            import re
            m = re.search(r'L=([\d.]+)', pos_text)
            if m:
                target_screw = float(m.group(1))
                for p in self._scan_points:
                    if abs(p.screw_mm - target_screw) < 1e-3:
                        val = getattr(p, f'b{sensor_idx}')
                        points.append((p.angle, val))
                self._section_plot.setLabel("bottom", "角度 (°)")
        else:  # 按角度
            ang_text = self._section_pos.currentText()
            import re
            m = re.search(r'A=([\d.]+)', ang_text)
            if m:
                target_angle = float(m.group(1))
                for p in self._scan_points:
                    if abs(p.angle - target_angle) < 1e-3:
                        val = getattr(p, f'b{sensor_idx}')
                        points.append((p.screw_mm, val))
                self._section_plot.setLabel("bottom", "丝杆位置 (mm)")

        if points:
            points.sort(key=lambda x: x[0])
            xs = [x[0] for x in points]
            ys = [x[1] for x in points]
            self._section_plot.plot(
                xs, ys,
                pen=pg.mkPen(color=(25, 118, 210), width=2),
                symbol="o", symbolSize=5, symbolBrush=(25, 118, 210),
            )

    def clear(self) -> None:
        for lb in self._stat_labels.values():
            lb.setText("—")
        self._section_plot.clear()
        self._scan_points = []

    @staticmethod
    def _section_font() -> QFont:
        f = QFont()
        f.setBold(True)
        f.setPointSize(10)
        return f
