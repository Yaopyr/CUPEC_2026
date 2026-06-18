"""极坐标面板：螺旋扫描磁场分布 + 异常标注"""

import math
import numpy as np

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QCheckBox, QComboBox
)
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPainter, QPen, QColor, QFont, QPainterPath

import pyqtgraph as pg

from app.utils.protocol import ScanPoint


SENSOR_COLORS_Q = {
    1: QColor(231, 76, 60),     # 红
    2: QColor(46, 204, 113),    # 绿
    3: QColor(52, 152, 219),    # 蓝
}


class PolarPanel(QWidget):
    """极坐标图 - QPainter 自绘

    角度: 0-360° (极角)
    半径: 丝杆位置 0-180mm
    标注: 落差 >37Gs 处用圆圈标记
    """

    ANOMALY_THRESHOLD = 37.0
    MARGIN = 60

    # 深色主题配色
    DARK_BG = QColor(25, 25, 35)
    DARK_GRID = QColor(60, 60, 80)
    DARK_TEXT = QColor(200, 200, 220)
    # 浅色主题配色
    LIGHT_BG = QColor(255, 255, 255)
    LIGHT_GRID = QColor(200, 200, 210)
    LIGHT_TEXT = QColor(50, 50, 60)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(400, 400)

        self._scan_points: list[ScanPoint] = []
        self._anomalies: dict = {1: [], 2: [], 3: []}
        self._screw_positions: list[float] = []
        self._max_screw_mm = 180.0
        self._active_sensors = {1: True, 2: True, 3: True}
        self._show_anomalies = True
        self._dark_theme = True  # 默认深色

        # 当前配色（深色默认）
        self._bg_color = QColor(self.DARK_BG)
        self._grid_color = QColor(self.DARK_GRID)
        self._text_color = QColor(self.DARK_TEXT)

        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        ctrl = QHBoxLayout()
        ctrl.addWidget(QLabel("极坐标图"))

        for name, idx in [("SEN1", 1), ("SEN2", 2), ("SEN3", 3)]:
            chk = QCheckBox(name)
            chk.setChecked(True)
            chk.setStyleSheet(f"color:{SENSOR_COLORS_Q[idx].name()}; font-weight:bold")
            chk.toggled.connect(lambda v, i=idx: self._toggle_sensor(i, v))
            ctrl.addWidget(chk)

        chk_anom = QCheckBox("标注异常")
        chk_anom.setChecked(True)
        chk_anom.toggled.connect(self._toggle_anomalies)
        ctrl.addWidget(chk_anom)
        ctrl.addStretch()

        self._lbl_info = QLabel("等待数据...")
        self._lbl_info.setStyleSheet("font-family: Consolas; font-size: 10px;")
        ctrl.addWidget(self._lbl_info)
        layout.addLayout(ctrl)

        # 绘图区域
        self._canvas = _PolarCanvas(self)
        layout.addWidget(self._canvas, 1)

    def _toggle_sensor(self, idx, visible):
        self._active_sensors[idx] = visible
        self._canvas.update()

    def _toggle_anomalies(self, visible):
        self._show_anomalies = visible
        self._canvas.update()

    def set_scan_data(self, points: list[ScanPoint]):
        self._scan_points = points
        self._screw_positions = sorted(set(p.screw_mm for p in points))
        if self._screw_positions:
            self._max_screw_mm = max(self._screw_positions) + 10
        self._detect_anomalies()
        self._canvas.update()
        self._lbl_info.setText(f"共 {len(points)} 个采样点")

    def add_point(self, pt: ScanPoint):
        self._scan_points.append(pt)
        if pt.screw_mm not in self._screw_positions:
            self._screw_positions.append(pt.screw_mm)
        self._max_screw_mm = max(self._max_screw_mm, pt.screw_mm + 10)
        self._canvas.update()
        self._lbl_info.setText(f"共 {len(self._scan_points)} 个采样点")

    def _detect_anomalies(self):
        """检测每个传感器的异常点（按丝杆位置分组，组内比较相邻角度差值）"""
        self._anomalies = {1: [], 2: [], 3: []}
        if len(self._scan_points) < 2:
            return

        # 按 screw_mm 分组，组内按 angle 排序
        groups: dict[float, list[ScanPoint]] = {}
        for pt in self._scan_points:
            key = round(pt.screw_mm, 1)  # 四舍五入到 0.1mm 避免浮点误差
            groups.setdefault(key, []).append(pt)

        for screw_mm, pts in groups.items():
            pts.sort(key=lambda p: p.angle)
            for idx in (1, 2, 3):
                prev_val = getattr(pts[0], f'b{idx}')
                for pt in pts[1:]:
                    val = getattr(pt, f'b{idx}')
                    delta = abs(val - prev_val)
                    if delta > self.ANOMALY_THRESHOLD:
                        self._anomalies[idx].append((pt.angle, pt.screw_mm, delta))
                    prev_val = val

    def set_dark_theme(self, dark: bool):
        """切换深浅色主题"""
        self._dark_theme = dark
        if dark:
            self._bg_color = QColor(self.DARK_BG)
            self._grid_color = QColor(self.DARK_GRID)
            self._text_color = QColor(self.DARK_TEXT)
        else:
            self._bg_color = QColor(self.LIGHT_BG)
            self._grid_color = QColor(self.LIGHT_GRID)
            self._text_color = QColor(self.LIGHT_TEXT)
        self._canvas.update()

    def clear(self):
        self._scan_points.clear()
        self._anomalies = {1: [], 2: [], 3: []}
        self._screw_positions.clear()
        self._max_screw_mm = 180.0
        self._canvas.update()
        self._lbl_info.setText("等待数据...")


class _PolarCanvas(QWidget):
    """极坐标 QPainter 画布"""

    def __init__(self, panel: PolarPanel):
        super().__init__(panel)
        self._panel = panel

    def paintEvent(self, event):
        p = self._panel
        w = self.width()
        h = self.height()
        cx = w / 2
        cy = h / 2
        r = min(cx, cy) - p.MARGIN

        qp = QPainter(self)
        qp.setRenderHint(QPainter.RenderHint.Antialiasing)
        qp.fillRect(self.rect(), p._bg_color)

        if r < 20:
            qp.end()
            return

        # ── 网格圆 ──
        qp.setPen(QPen(p._grid_color, 1, Qt.PenStyle.DotLine))
        num_rings = min(10, int(p._max_screw_mm / 20) + 1)
        for i in range(1, num_rings + 1):
            rr = r * i * 20 / p._max_screw_mm
            if rr < r:
                qp.drawEllipse(int(cx - rr), int(cy - rr), int(rr * 2), int(rr * 2))

        # ── 角度线 ──
        for ang in range(0, 360, 30):
            rad = math.radians(ang - 90)
            x2 = cx + r * math.cos(rad)
            y2 = cy + r * math.sin(rad)
            qp.drawLine(int(cx), int(cy), int(x2), int(y2))

        # ── 刻度标签 ──
        font = QFont("Consolas", 8)
        qp.setFont(font)
        qp.setPen(p._text_color)
        for ang in range(0, 360, 30):
            rad = math.radians(ang - 90)
            x2 = cx + (r + 15) * math.cos(rad)
            y2 = cy + (r + 15) * math.sin(rad)
            qp.drawText(int(x2) - 15, int(y2) - 8, 30, 16, Qt.AlignmentFlag.AlignCenter, f"{ang}°")

        # 半径标签
        for i in range(1, num_rings + 1):
            mm = i * 20
            rr = r * mm / p._max_screw_mm
            qp.drawText(int(cx - rr) - 25, int(cy) + 15, 50, 12,
                        Qt.AlignmentFlag.AlignRight, f"{mm}mm")

        # ── 数据点 ──
        if p._scan_points:
            for idx in (1, 2, 3):
                if not p._active_sensors.get(idx, False):
                    continue
                color = QColor(SENSOR_COLORS_Q[idx])  # 拷贝，避免修改共享 QColor 对象
                color.setAlpha(120)
                qp.setPen(QPen(color, 2))

                for pt in p._scan_points:
                    rad = math.radians(pt.angle - 90)
                    rr = (pt.screw_mm / p._max_screw_mm) * r if p._max_screw_mm > 0 else 0
                    px = cx + rr * math.cos(rad)
                    py = cy + rr * math.sin(rad)
                    qp.drawPoint(int(px), int(py))

        # ── 异常标注 ──
        if p._show_anomalies:
            for idx in (1, 2, 3):
                if not p._active_sensors.get(idx, False):
                    continue
                color = QColor(SENSOR_COLORS_Q[idx])
                pen = QPen(color, 2.5)
                qp.setPen(pen)

                for (angle, screw_mm, delta) in p._anomalies[idx]:
                    rad = math.radians(angle - 90)
                    rr = (screw_mm / p._max_screw_mm) * r if p._max_screw_mm > 0 else 0
                    px = cx + rr * math.cos(rad)
                    py = cy + rr * math.sin(rad)
                    radius = min(10, max(4, delta // 5))
                    qp.drawEllipse(int(px - radius), int(py - radius),
                                   int(radius * 2), int(radius * 2))

        qp.end()
