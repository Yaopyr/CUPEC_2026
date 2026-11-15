"""极坐标面板：螺旋扫描磁场分布 + 异常标注"""

import math
import numpy as np

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QCheckBox, QComboBox,
    QDoubleSpinBox
)
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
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

    新设计（极径=磁场值）：
    角度: 0-360° (极角)
    极径: 磁场值 (Gs)
    同心圆: 磁场值刻度（动态）
    参考圆: 丝杆位置（文字标签）
    丝杆下拉框: 筛选显示哪个丝杆位置的磁场数据
    """

    ANOMALY_THRESHOLD = 2.0        # 默认阈值：高出局部基线 2Gs 即视为异常
    LOCAL_HALF_WINDOW = 10         # 局部基线窗口：±10 个邻点（1°采样下 ≈ ±10°）
    MARGIN = 60
    # 三传感器物理间隔（通道更换后）：SEN1=0°, SEN2=+240°, SEN3=+120°
    # 注意：这是物理默认值，模拟导入会用实例级 _sensor_offsets 覆盖，勿直接改类变量
    SENSOR_ANGLE_OFFSETS = {1: 0.0, 2: 240.0, 3: 120.0}

    # 线程安全信号：B1 修复 — GUI 操作必须回到 GUI 线程
    _sig_combo_update = pyqtSignal()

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
        self._defects: list = []          # 交叉验证确认的缺陷列表
        self._show_defects = True
        # 实例级传感器偏移：默认物理值，模拟导入可覆盖（类变量 SENSOR_ANGLE_OFFSETS 保持默认）
        self._sensor_offsets: dict = dict(self.SENSOR_ANGLE_OFFSETS)
        
        # ── 丝杆位置（用于筛选数据） ──
        self._screw_positions: set[float] = set()
        self._selected_screw_mm = 0.0          # 当前选中的丝杆位置
        self._grouped_screw_keys: list[float] = []  # 分组后的丝杆位置列表
        self._scan_step = 10.0       # 圈间距(mm)，从数据推断
        
        # ── 磁场值范围（极径） ──
        self._max_gs = 10.0          # 磁场值范围上限 (Gs)，动态更新
        self._view_range_gs = 10.0   # 视图范围(Gs)：初始10Gs，自动扩张
        self._max_rings = 10         # 同心圆圈数（磁场刻度）
        
        # ── 其他参数 ──
        self._zoom = 1.0             # 极坐标缩放倍数（>1=放大, <1=缩小）
        self._active_sensors = {1: True, 2: True, 3: True}
        self._show_anomalies = True
        self._threshold = self.ANOMALY_THRESHOLD
        self._dark_theme = True
        self._anomaly_enabled = True  # 局部基线偏移法异常检测

        # 刷新节流：500ms 定时器，避免逐点重绘 400次/秒
        self._dirty = False
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(500)
        self._refresh_timer.timeout.connect(self._on_refresh_tick)

        # 当前配色（深色默认）
        self._bg_color = QColor(self.DARK_BG)
        self._grid_color = QColor(self.DARK_GRID)
        self._text_color = QColor(self.DARK_TEXT)

        self._build_ui()
        self._sig_combo_update.connect(self._update_screw_combo)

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

        chk_def = QCheckBox("缺陷")
        chk_def.setChecked(self._show_defects)
        chk_def.toggled.connect(self._toggle_defects)
        ctrl.addWidget(chk_def)

        ctrl.addWidget(QLabel("阈值:"))
        self._sp_threshold = QDoubleSpinBox()
        self._sp_threshold.setRange(0.1, 999.0)
        self._sp_threshold.setValue(self.ANOMALY_THRESHOLD)
        self._sp_threshold.setSuffix(" Gs")
        self._sp_threshold.setDecimals(1)
        self._sp_threshold.setSingleStep(0.5)
        self._sp_threshold.setMaximumWidth(60)
        self._sp_threshold.valueChanged.connect(self._on_threshold_changed)
        ctrl.addWidget(self._sp_threshold)

        ctrl.addWidget(QLabel("  丝杆:"))
        self._cmb_screw = QComboBox()
        self._cmb_screw.setMinimumWidth(50)
        self._cmb_screw.currentIndexChanged.connect(self._on_screw_selected)
        ctrl.addWidget(self._cmb_screw)

        ctrl.addWidget(QLabel(" 缩放:"))
        self._sp_zoom = QDoubleSpinBox()
        self._sp_zoom.setRange(0.1, 10.0)
        self._sp_zoom.setValue(self._zoom)
        self._sp_zoom.setSuffix("x")
        self._sp_zoom.setDecimals(1)
        self._sp_zoom.setSingleStep(0.1)
        self._sp_zoom.setMaximumWidth(60)
        self._sp_zoom.valueChanged.connect(self._on_zoom_changed)
        ctrl.addWidget(self._sp_zoom)

        ctrl.addStretch()

        self._lbl_info = QLabel("等待数据...")
        self._lbl_info.setStyleSheet("font-size: 10px;")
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

    def _toggle_defects(self, visible):
        self._show_defects = visible
        self._canvas.update()

    def _on_threshold_changed(self, val):
        self._threshold = float(val)
        if self._anomaly_enabled and self._scan_points:
            self._detect_anomalies()
            self._canvas.update()

    def set_defects(self, defects: list):
        """设置交叉验证确认的缺陷列表（扫描完成后调用）"""
        self._defects = defects or []
        self._canvas.update()

    def set_sensor_offsets(self, offsets: dict):
        """模拟导入时设置实例级传感器偏移（只影响当前面板，不改类变量）"""
        if offsets:
            self._sensor_offsets = dict(self.SENSOR_ANGLE_OFFSETS)
            self._sensor_offsets.update({int(k): float(v) for k, v in offsets.items()})

    def reset_sensor_offsets(self):
        """恢复物理默认偏移（真实扫描启动时调用）"""
        self._sensor_offsets = dict(self.SENSOR_ANGLE_OFFSETS)

    def _on_screw_selected(self, idx):
        if 0 <= idx < len(self._grouped_screw_keys):
            self._selected_screw_mm = self._grouped_screw_keys[idx]
            self._canvas.update()

    def _on_zoom_changed(self, val):
        self._zoom = float(val)
        self._canvas.update()

    def _update_view_range(self):
        """根据磁场值范围动态更新视图范围（极径=磁场值Gs）"""
        if self._max_gs > 0:
            self._max_rings = 10           # 固定10圈磁场刻度
            self._view_range_gs = self._max_gs * 1.1  # 10% 视觉余量
        else:
            self._max_rings = 10
            self._view_range_gs = 10.0

    def _update_screw_combo(self):
        """根据已有数据更新丝杆位置下拉框（分组去重），同时推断扫描步距"""
        if len(self._scan_points) < 30:
            return

        pts_snap = list(self._scan_points)  # 线程安全快照
        unique_pos = sorted(set(p.screw_mm for p in pts_snap))
        if len(unique_pos) < 2:
            scan_step = 10.0
        else:
            diffs = [unique_pos[i + 1] - unique_pos[i] for i in range(len(unique_pos) - 1)]
            diffs = [d for d in diffs if d > 0.05]
            scan_step = float(np.median(diffs)) if diffs else 10.0

        self._scan_step = scan_step  # 供丝杆筛选容差使用

        new_keys = sorted(set(
            round(p.screw_mm / scan_step) * scan_step for p in pts_snap))

        if new_keys == self._grouped_screw_keys:
            return

        old_selected = self._selected_screw_mm
        self._grouped_screw_keys = new_keys
        self._cmb_screw.blockSignals(True)
        self._cmb_screw.clear()
        for key in new_keys:
            self._cmb_screw.addItem(f"{key:.0f} mm", key)
        if new_keys:
            if old_selected in new_keys:
                idx = new_keys.index(old_selected)
            else:
                idx = len(new_keys) // 2
            self._cmb_screw.setCurrentIndex(idx)
            self._selected_screw_mm = new_keys[idx]
        self._cmb_screw.blockSignals(False)
        self._canvas.update()

    def set_scan_data(self, points: list[ScanPoint]):
        """扫描完成后全量加载：停止定时器 + 更新下拉框 + 重绘"""
        self._scan_points = points
        self._screw_positions = {p.screw_mm for p in points}
        # 从全部数据点计算磁场值范围（绝对值，极径=|B|）(生成器, O(1) 额外空间)
        self._max_gs = max(
            (max(abs(pt.b1), abs(pt.b2), abs(pt.b3)) for pt in points),
            default=10.0,
        )
        self._update_view_range()
        self._refresh_timer.stop()
        self._dirty = False
        self._update_screw_combo()
        if self._anomaly_enabled:
            self._detect_anomalies()
        self._canvas.update()
        self._lbl_info.setText(f"共 {len(points)} 个采样点")

    def add_point(self, pt: ScanPoint):
        """扫描中逐点追加 — 跟踪磁场值范围动态扩张"""
        # 在 append 前检测新丝杆位置，用于 emit 触发判断
        is_new_screw = pt.screw_mm not in self._screw_positions
        self._scan_points.append(pt)
        self._screw_positions.add(pt.screw_mm)
        # 跟踪磁场值最大值，超出当前视图范围时自动扩张
        max_b = max(abs(pt.b1), abs(pt.b2), abs(pt.b3))
        if max_b > self._max_gs:
            self._max_gs = max_b
            self._update_view_range()
        self._dirty = True
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()
        # 首个30点后发信号到 GUI 线程推断步距并更新下拉框；后续仅在出现新丝杆位置时触发
        if len(self._scan_points) >= 30 and (
            len(self._scan_points) == 30 or is_new_screw
        ):
            self._sig_combo_update.emit()

    def _on_refresh_tick(self):
        """定时器回调"""
        if not self._dirty:
            return
        # 实时阶段不做全量异常检测：_detect_anomalies() 为 O(n)（每点×3通道×多次
        # numpy 小数组操作），随扫描点数增长会突破 500ms 定时周期，长期占用 GUI 主线程，
        # 导致串口 data_received 信号无法被处理（表现为扫描数据读不出来）。
        # 异常标注改由扫描完成后的 set_scan_data() 统一计算一次。
        self._canvas.update()
        self._lbl_info.setText(f"共 {len(self._scan_points)} 个采样点")
        self._dirty = False

    def _detect_anomalies(self):
        """局部基线偏移法：每个点与周围邻点的中位数比较，差值 > 阈值即异常

        原理:
          正常区域  [5.0, 5.1, 5.0, 5.2,  12.0,  5.1, 4.9]
                         ←—— 邻点中位数 = 5.05 ——→
          |12.0 - 5.05| = 6.95 > 阈值 → 标记为异常

        窗口: ±10 邻点（1° 采样下约 ±10° 范围）
        噪声免疫: 正常波动 0.1Gs << 阈值 2Gs，不会误报
        """
        self._anomalies = {1: [], 2: [], 3: []}
        hw = self.LOCAL_HALF_WINDOW
        pts = list(self._scan_points)  # B2: 线程安全快照
        n = len(pts)
        if n < 2 * hw + 3:
            return

        # ── 按丝杆位置分组（使用已推断的扫描步距） ──
        groups: dict[float, list[ScanPoint]] = {}
        scan_step = self._scan_step if self._scan_step > 0 else 10.0
        for pt in pts:
            key = round(pt.screw_mm / scan_step) * scan_step
            groups.setdefault(key, []).append(pt)

        for screw_mm, pts in groups.items():
            pts.sort(key=lambda p: p.angle)
            gsize = len(pts)
            if gsize < 2 * hw + 3:
                continue

            # ── 每圈内每个传感器独立检测 ──
            for idx in (1, 2, 3):
                vals = np.array([getattr(p, f'b{idx}') for p in pts])

                # 循环填充：首尾各补 hw 个点，方便取邻域
                padded = np.concatenate([vals[-hw:], vals, vals[:hw]])
                # padded 的索引 hw .. hw+gsize-1 对应原 pts[0..gsize-1]
                # 邻域是 padded[i-hw : i+hw+1] 去掉中心点 = 2*hw 个邻点

                for i in range(gsize):
                    pi = hw + i
                    neighbors = np.concatenate(
                        [padded[pi - hw:pi], padded[pi + 1:pi + hw + 1]])
                    baseline = float(np.median(neighbors))
                    delta = abs(vals[i] - baseline)
                    if delta > self._threshold:
                        self._anomalies[idx].append(
                            (pts[i].angle, pts[i].screw_mm, delta, abs(vals[i])))

        # ── 合并相邻异常点（同一伤痕只保留峰值） ──
        MERGE_DEG = 3.0  # 合并阈值：角度差 ≤ 3° 视为同一伤痕
        for idx in (1, 2, 3):
            raw = sorted(self._anomalies[idx], key=lambda x: x[0])  # 按 angle 排序
            if not raw:
                continue
            merged = [raw[0]]
            for ang, screw, delta, bval in raw[1:]:
                last_ang, last_screw, last_delta, last_bval = merged[-1]
                # 同一圈（丝杆位置相近）且角度相邻 → 合并，保留 delta 大的
                if abs(screw - last_screw) < 1.0 and abs(ang - last_ang) <= MERGE_DEG:
                    if delta > last_delta:
                        merged[-1] = (ang, screw, delta, bval)
                else:
                    merged.append((ang, screw, delta, bval))
            self._anomalies[idx] = merged

    @staticmethod
    def _make_wave(ring_data, offset):
        """将 (raw_angle, b_val) 变换为物理角度 1° 网格上的插值波形（稳健版）"""
        try:
            if not ring_data:
                return np.zeros(360)
            ang = np.array([a for a, _ in ring_data], dtype=float)
            bv = np.array([b for _, b in ring_data], dtype=float)
            # 过滤 NaN/Inf
            mask = np.isfinite(ang) & np.isfinite(bv)
            if not mask.any():
                return np.zeros(360)
            ang, bv = ang[mask], bv[mask]
            phys = (ang + offset) % 360
            order = np.argsort(phys)
            phys_sorted, bv_sorted = phys[order], bv[order]
            # 去重取均值（CW/CCW 双圈产出同角度两点）
            unique_phys, inv = np.unique(phys_sorted, return_inverse=True)
            if len(unique_phys) < 2:
                return np.full(360, float(np.mean(bv_sorted)))
            bv_unique = np.array([np.mean(bv_sorted[inv == i])
                                  for i in range(len(unique_phys))])
            return np.interp(np.linspace(0, 359, 360), unique_phys, bv_unique,
                             period=360)
        except Exception:
            return np.zeros(360)

    @staticmethod
    def _find_best_offset(ref_wave, ring_data, base_offset, srch=0.5, step=0.1):
        """在 base_offset ± srch 范围内搜索使互相关最大的偏移量"""
        try:
            best_corr, best_off = -1.0, base_offset
            for d in np.arange(-srch, srch + step, step):
                test_wave = PolarPanel._make_wave(ring_data, base_offset + d)
                c = np.corrcoef(ref_wave, test_wave)[0, 1]
                if not np.isnan(c) and c > best_corr:
                    best_corr, best_off = c, base_offset + d
            return best_off
        except Exception:
            return base_offset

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
        self._defects.clear()
        self._screw_positions.clear()
        self._max_gs = 10.0           # 重置磁场值范围
        self._view_range_gs = 10.0    # 重置视图范围
        self._scan_step = 10.0        # 重置为默认值
        self._max_rings = 10          # 重置默认圈数
        self._selected_screw_mm = 0.0
        self._grouped_screw_keys.clear()
        self._cmb_screw.blockSignals(True)
        self._cmb_screw.clear()
        self._cmb_screw.blockSignals(False)
        self._refresh_timer.stop()
        self._dirty = False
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

        # ── 有效视图范围：_view_range_gs / zoom（极径=磁场值Gs） ──
        _eff = (p._view_range_gs / p._zoom) if (p._zoom > 0) else p._view_range_gs
        n_rings = p._max_rings  # 磁场刻度圈数（固定10圈）

        # ── 网格圆（奇数圈实线，偶数圈虚线） ──
        # 网格圈始终占满整个画布 (r*i/n_rings)，zoom 只影响每圈代表的 Gs 值
        for i in range(1, n_rings + 1):
            rr = r * i / n_rings
            if rr < 1:
                continue
            if i % 2 == 1:
                qp.setPen(QPen(p._grid_color, 1))
            else:
                dash_pen = QPen(p._grid_color, 1.2)
                dash_pen.setStyle(Qt.PenStyle.DashLine)
                dash_pen.setDashPattern([8, 5])
                qp.setPen(dash_pen)
            qp.drawEllipse(int(cx - rr), int(cy - rr), int(rr * 2), int(rr * 2))

        # ── 角度线 ──
        qp.setPen(QPen(p._grid_color, 0.8))
        for ang in range(0, 360, 30):
            rad = math.radians(ang - 90)
            x2 = cx + r * math.cos(rad)
            y2 = cy + r * math.sin(rad)
            qp.drawLine(int(cx), int(cy), int(x2), int(y2))

        # ── 角度刻度标签 ──
        font = QFont("Consolas", 8)
        qp.setFont(font)
        qp.setPen(p._text_color)
        for ang in range(0, 360, 30):
            rad = math.radians(ang - 90)
            x2 = cx + (r + 15) * math.cos(rad)
            y2 = cy + (r + 15) * math.sin(rad)
            qp.drawText(int(x2) - 15, int(y2) - 8, 30, 16,
                        Qt.AlignmentFlag.AlignCenter, f"{ang}°")

        # ── 半径标签（磁场值刻度：随 zoom 动态变化） ──
        if p._view_range_gs > 0:
            gs_step = _eff / n_rings  # zoom 放大时每圈代表更小的 Gs 值
            items = []
            for i in range(1, n_rings + 1):
                gs_val = i * gs_step
                rr = r * i / n_rings  # 与网格圈公式一致
                if rr < 3 or rr > r:
                    continue
                label = f"{gs_val:.1f} Gs" if gs_val < 10 else f"{gs_val:.0f} Gs"
                items.append((rr, label))
            # 交替上下偏移防止重叠
            last_ly = -999
            for i, (rr, label) in enumerate(items):
                lx = int(cx + rr + 4)
                ly = int(cy) + (6 if i % 2 == 0 else -10)
                if abs(ly - last_ly) < 14:
                    continue
                last_ly = ly
                qp.drawText(lx, ly, 50, 12, Qt.AlignmentFlag.AlignLeft, label)

        # ── 丝杆位置文字标签（顶角） ──
        selected_screw = p._selected_screw_mm
        if selected_screw <= 0 and p._screw_positions:
            selected_screw = min(p._screw_positions)
        if p._screw_positions:
            qp.setPen(p._text_color)
            qp.drawText(int(cx - 40), int(cy - r + 16), f"丝杆:{selected_screw:.0f}mm")

        # ── 波形曲线（极径=磁场值，极角=角度+传感器偏移） ──
        draw_waveform = bool(p._scan_points) and p._view_range_gs > 0 and bool(p._screw_positions)
        if draw_waveform:
            # 线程安全快照
            pts_snap = list(p._scan_points)
            scan_step_for_eps = p._scan_step if p._scan_step > 0 else 10.0
            eps = scan_step_for_eps * 0.45

            ring_data: dict[int, list[tuple[float, float]]] = {1: [], 2: [], 3: []}
            for pt in pts_snap:
                if abs(pt.screw_mm - selected_screw) > eps:
                    continue
                for idx in (1, 2, 3):
                    ring_data[idx].append((pt.angle, getattr(pt, f'b{idx}')))

            # ── 局部互相关微调：SEN2/SEN3 偏移在当前截面上与 SEN1 对齐 ──
            #     仅当基础相关性 > 0.7 时才执行微调，避免噪声数据产生异常偏移
            try:
                optimized_offsets = dict(p._sensor_offsets)
                if len(ring_data.get(1, [])) >= 10:
                    ref = self._make_wave(ring_data[1], optimized_offsets[1])
                    for idx in (2, 3):
                        if len(ring_data.get(idx, [])) >= 10:
                            test_wave = self._make_wave(ring_data[idx], optimized_offsets[idx])
                            base_corr = np.corrcoef(ref, test_wave)[0, 1]
                            if not np.isnan(base_corr) and base_corr > 0.7:
                                optimized_offsets[idx] = self._find_best_offset(
                                    ref, ring_data[idx], optimized_offsets[idx])
            except Exception:
                optimized_offsets = dict(p._sensor_offsets)

            for idx in (1, 2, 3):
                if not p._active_sensors.get(idx, False):
                    continue
                # M: 按 angle 排序后用 dict 去重保留首个，避免 set 随机丢弃同角度不同磁场值的点
                seen = {}
                for a, b in ring_data[idx]:
                    if a not in seen:
                        seen[a] = b
                pts_sorted = sorted(seen.items(), key=lambda x: x[0])
                if len(pts_sorted) < 2:
                    continue
                # H14: 追加闭合点（首点+360°,同磁场值），在极坐标中与首点完全重合，
                #      使曲线自然绕回起点闭合，避免 0°/360° 边界缺口
                ang_first, b_first = pts_sorted[0]
                pts_sorted.append((ang_first + 360.0, b_first))

                offset = optimized_offsets[idx]
                color = QColor(SENSOR_COLORS_Q[idx])
                pen = QPen(color, 1.5)
                qp.setPen(pen)

                path = QPainterPath()
                ang0, b0 = pts_sorted[0]
                rad0 = math.radians((ang0 + offset) % 360 - 90)
                rr0 = r * abs(b0) / _eff if _eff > 0 else 0
                path.moveTo(cx + rr0 * math.cos(rad0), cy + rr0 * math.sin(rad0))

                for ang, b_val in pts_sorted[1:]:
                    rad = math.radians((ang + offset) % 360 - 90)
                    rr = r * abs(b_val) / _eff if _eff > 0 else 0
                    path.lineTo(cx + rr * math.cos(rad), cy + rr * math.sin(rad))

                # H13: 不调用 closeSubpath()，避免极坐标首尾用直线穿越闭合产生虚假径向线
                qp.drawPath(path)

        # ── 异常标注（极径=异常点磁场值） ──
        if p._show_anomalies and p._view_range_gs > 0:
            for idx in (1, 2, 3):
                if not p._active_sensors.get(idx, False):
                    continue
                color = QColor(SENSOR_COLORS_Q[idx])
                pen = QPen(color, 2.5)
                qp.setPen(pen)

                scan_step_for_eps = p._scan_step if p._scan_step > 0 else 10.0
                eps = scan_step_for_eps * 0.45
                for (angle, screw_mm, delta, b_val) in p._anomalies[idx]:
                    if selected_screw > 0 and abs(screw_mm - selected_screw) > eps:
                        continue
                    offset = p._sensor_offsets[idx]
                    rad = math.radians((angle + offset) % 360 - 90)
                    # 极径 = 异常点的实际磁场值（取绝对值），与波形一致
                    rr = r * abs(b_val) / _eff if _eff > 0 else 0
                    if rr > r:
                        continue
                    px = cx + rr * math.cos(rad)
                    py = cy + rr * math.sin(rad)
                    radius = min(10, max(4, delta // 5))
                    qp.drawEllipse(int(px - radius), int(py - radius),
                                   int(radius * 2), int(radius * 2))

        # ── 缺陷标记（交叉验证确认） ──
        if p._show_defects and p._defects and p._view_range_gs > 0:
            scan_step_for_eps = p._scan_step if p._scan_step > 0 else 10.0
            eps = scan_step_for_eps * 0.45
            for d in p._defects:
                # 缺陷现在是区域, screw_mm 为中心位置, 需用跨度扩展筛选范围
                if selected_screw > 0:
                    half_span = d.span_mm / 2.0
                    if abs(d.screw_mm - selected_screw) > (eps + half_span + 0.5):
                        continue
                if d.confidence == "high":
                    color = QColor(0, 180, 0)
                elif d.confidence == "medium":
                    color = QColor(255, 165, 0)
                else:
                    color = QColor(200, 50, 50)

                pen = QPen(color, 2.5)
                qp.setPen(pen)
                rad = math.radians(d.angle_deg - 90)
                # 缺陷极径使用 DefectRecord.max_gs
                def_rr = d.max_gs
                if def_rr is not None and def_rr > 0:
                    rr = r * def_rr / _eff
                else:
                    rr = r * 0.5  # 默认画布中间位置
                if rr > r:
                    continue
                px = cx + rr * math.cos(rad)
                py = cy + rr * math.sin(rad)

                # 形态自适应标记: 有跨度的缺陷画弧线段, 点状画十字
                if d.span_deg > 2:
                    # 画角度跨度弧线: 直接用实际角度范围, 不以峰值角为中心对称展开
                    # Qt drawArc: 角度单位 1/16°, 起始角逆时针, spanAngle 为正值
                    # Qt drawArc: 0°=3点钟, 正值=逆时针; 极坐标: 0°=12点钟, 顺时针
                    # 转换: Qt_angle = 90 - polar_angle, 顺时针跨度 = 负 spanAngle
                    a_start_qt = int((90 - d.angle_start_deg) * 16)
                    span_qt = -int(d.span_deg * 16)
                    # 丝杆跨度: 沿径向画线段, 统一使用 rr (已处理 fallback)
                    if d.span_mm > 0:
                        # 固定像素偏移, 确保径向线可见 (每 mm 对应 ~6 像素)
                        pixel_off = max(d.span_mm * 3.0, 6.0)
                        rr1 = max(rr - pixel_off, 0.0)
                        rr2 = min(rr + pixel_off, r)
                    else:
                        rr1 = rr2 = rr
                    # 画弧线
                    arc_width = 3
                    qp.setPen(QPen(color, arc_width))
                    rect_x = int(cx - rr)
                    rect_y = int(cy - rr)
                    rect_w = int(rr * 2)
                    # 角度跨度弧
                    qp.drawArc(rect_x, rect_y, rect_w, rect_w,
                               a_start_qt, span_qt)
                    # 丝杆跨度径向线
                    if d.span_mm > 1:
                        qp.setPen(QPen(color, 2))
                        x1 = cx + rr1 * math.cos(rad)
                        y1 = cy + rr1 * math.sin(rad)
                        x2 = cx + rr2 * math.cos(rad)
                        y2 = cy + rr2 * math.sin(rad)
                        qp.drawLine(int(x1), int(y1), int(x2), int(y2))
                else:
                    # 点状缺陷: 十字标记
                    cross = 8
                    qp.drawLine(int(px - cross), int(py - cross),
                                int(px + cross), int(py + cross))
                    qp.drawLine(int(px + cross), int(py - cross),
                                int(px - cross), int(py + cross))

        qp.end()
