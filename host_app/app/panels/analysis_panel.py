from typing import Optional, Callable
import numpy as np

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox, QLabel, QComboBox, QGridLayout,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
    QPushButton, QMessageBox, QCheckBox,
)
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QFont

import pyqtgraph as pg

from app.utils.protocol import ScanPoint, DefectRecord
from app.utils.logger import logger
from app.core.config_manager import Config, ConfigManager


class AnalysisPanel(QWidget):
    # 形态分类中文映射 (类常量, 避免每次更新重建)
    SHAPE_CN = {
        "axial": "轴向划痕",
        "patch": "点蚀/凹坑",
        "point": "点状缺陷",
        "circumferential": "周向划痕",
    }

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._scan_points: list[ScanPoint] = []
        self._request_cb: Optional[Callable] = None
        self._calibrate_cb: Optional[Callable] = None
        self._config_mgr = ConfigManager()
        cfg = self._config_mgr.load_config()
        self._saved_section_idx: dict[int, int] = cfg.saved_section_idx
        # 实时刷新节流：500ms 定时器，避免逐点重绘
        self._dirty = False
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(500)
        self._refresh_timer.timeout.connect(self._on_refresh_tick)
        self._setup_ui()
        self._sensor_sel.setCurrentIndex(cfg.sensor_index)
        self._section_dir.setCurrentIndex(cfg.section_dir_index)
        self._sensor_sel.currentIndexChanged.connect(self._save_config)
        self._section_dir.currentIndexChanged.connect(self._save_config)

    def set_request_callback(self, cb: Callable) -> None:
        """设置截面请求回调 cb(sensor_idx, screw_target)"""
        self._request_cb = cb

    def set_calibrate_callback(self, cb: Callable) -> None:
        """设置传感器标定回调 cb() -> dict"""
        self._calibrate_cb = cb

    @property
    def current_sensor(self) -> int:
        """当前选中的传感器索引 (1-based)"""
        return self._sensor_sel.currentIndex() + 1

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

        # 传感器标定
        calib_row = QHBoxLayout()
        self._btn_calibrate = QPushButton("传感器标定")
        self._btn_calibrate.setToolTip("基于归一化互相关自动计算 SEN2/SEN3 角度偏移")
        self._btn_calibrate.clicked.connect(self._on_calibrate)
        calib_row.addWidget(self._btn_calibrate)
        self._calib_label = QLabel("SEN2: 240.0°  SEN3: 120.0°")
        self._calib_label.setStyleSheet("font-size: 10px; color: #888;")
        calib_row.addWidget(self._calib_label, 1)
        layout.addLayout(calib_row)

        layout.addWidget(self._create_defect_group())
        layout.addWidget(self._create_section_group())
        layout.addStretch()

    def _create_defect_group(self) -> QGroupBox:
        g = QGroupBox("缺陷检测 (3传感器交叉验证)")
        g.setFont(self._section_font())
        layout = QVBoxLayout(g)
        layout.setSpacing(4)

        # 缺陷数量 + 置信度摘要
        self._defect_summary = QLabel("未检测")
        self._defect_summary.setStyleSheet("font-size: 10px; color: #888;")
        layout.addWidget(self._defect_summary)

        # 缺陷列表表格 (8 列)
        self._defect_table = QTableWidget(0, 8)
        self._defect_table.setHorizontalHeaderLabels(
            ["范围(L)", "跨度(mm)", "范围(A)", "跨度(°)", "形态", "峰值(Gs)", "确认", "置信"]
        )
        self._defect_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._defect_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._defect_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._defect_table.setMaximumHeight(250)
        self._defect_table.verticalHeader().setVisible(False)
        layout.addWidget(self._defect_table)

        return g

    def update_defects(self, defects: list[DefectRecord]) -> None:
        if not defects:
            self._defect_summary.setText("未检测到缺陷")
            self._defect_summary.setStyleSheet("font-size: 10px; color: #888;")
            self._defect_table.setRowCount(0)
            return

        high = sum(1 for d in defects if d.confidence == "high")
        mid = sum(1 for d in defects if d.confidence == "medium")
        low = sum(1 for d in defects if d.confidence == "low")
        self._defect_summary.setText(
            f"共 {len(defects)} 个缺陷 | "
            f"高置信 {high}  | 中置信 {mid}  | 低置信 {low}"
        )
        self._defect_summary.setStyleSheet("font-size: 10px; color: #333;")

        self._defect_table.setRowCount(len(defects))

        for i, d in enumerate(defects):
            # 列0: 丝杆范围 (如 "10~12")
            if d.span_mm > 0:
                self._defect_table.setItem(i, 0, QTableWidgetItem(
                    f"{d.screw_start_mm:.0f}~{d.screw_end_mm:.0f}"))
            else:
                self._defect_table.setItem(i, 0, QTableWidgetItem(f"{d.screw_mm:.0f}"))
            # 列1: 丝杆跨度
            self._defect_table.setItem(i, 1, QTableWidgetItem(f"{d.span_mm:.1f}"))
            # 列2: 角度范围 (如 "43~47")
            if d.span_deg > 0:
                self._defect_table.setItem(i, 2, QTableWidgetItem(
                    f"{d.angle_start_deg:.0f}~{d.angle_end_deg:.0f}"))
            else:
                self._defect_table.setItem(i, 2, QTableWidgetItem(f"{d.angle_deg:.0f}"))
            # 列3: 角度跨度
            self._defect_table.setItem(i, 3, QTableWidgetItem(f"{d.span_deg:.0f}"))
            # 列4: 形态
            self._defect_table.setItem(i, 4, QTableWidgetItem(
                self.SHAPE_CN.get(d.shape, d.shape)))
            # 列5: 峰值
            self._defect_table.setItem(i, 5, QTableWidgetItem(f"{d.max_gs:.3f}"))
            # 列6: 确认传感器
            sensors_str = "/".join(str(s) for s in d.confirming_sensors)
            self._defect_table.setItem(i, 6, QTableWidgetItem(
                f"{d.confirming}/3 [{sensors_str}]"))
            # 列7: 置信度 (颜色编码)
            conf_item = QTableWidgetItem(d.confidence.upper())
            if d.confidence == "high":
                conf_item.setForeground(Qt.GlobalColor.darkGreen)
            elif d.confidence == "medium":
                conf_item.setForeground(Qt.GlobalColor.darkYellow)
            else:
                conf_item.setForeground(Qt.GlobalColor.red)
            self._defect_table.setItem(i, 7, conf_item)

    def _on_calibrate(self):
        """点击标定按钮 → 触发异步标定（结果由 set_calibration_result 投递）"""
        if self._calibrate_cb is None:
            return
        if not self._scan_points:
            QMessageBox.information(self, "无数据", "请先完成一次扫描再标定")
            return

        # 触发异步标定（回调立即返回占位值）
        placeholder = self._calibrate_cb()
        if placeholder:
            q2 = placeholder.get("quality", {}).get(2, 0)
            if q2 < 0:
                # quality=-1 表示异步模式：显示"计算中"
                self._calib_label.setText("SEN2: 计算中...  SEN3: 计算中...")
                self._calib_label.setStyleSheet("font-size: 10px; color: #F57C00;")
                return

        # 同步模式（无数据等异常情况回退）
        offsets = placeholder.get("offsets", {})
        self._show_calibration_result(placeholder)

    def set_calibration_result(self, result: dict):
        """接收异步标定结果并显示"""
        self._show_calibration_result(result)

    def _show_calibration_result(self, result: dict):
        """显示标定结果（UI 更新，仅主线程调用）"""
        offsets = result.get("offsets", {})
        quality = result.get("quality", {})
        o2 = offsets.get(2, 240.0)
        o3 = offsets.get(3, 120.0)
        q2 = quality.get(2, 0.0)
        q3 = quality.get(3, 0.0)

        def _quality_tag(q):
            if q >= 0.7: return "良好"
            elif q >= 0.4: return "一般"
            elif q >= 0.2: return "较差"
            else: return "无效"

        self._calib_label.setText(
            f"SEN2: {o2:.1f}° (q={q2:.2f})  SEN3: {o3:.1f}° (q={q3:.2f})")
        if q2 >= 0.2 and q3 >= 0.2:
            self._calib_label.setStyleSheet("font-size: 10px; color: #2E7D32;")
        else:
            self._calib_label.setStyleSheet("font-size: 10px; color: #C62828;")

        QMessageBox.information(self, "传感器标定结果",
            f"SEN2 角度偏移: {o2:.2f}°  (相关性: {q2:.3f} - {_quality_tag(q2)})\n"
            f"SEN3 角度偏移: {o3:.2f}°  (相关性: {q3:.3f} - {_quality_tag(q3)})\n\n"
            f"理论值: SEN2=240°, SEN3=120°\n"
            f"偏差: SEN2={o2-240:+.2f}°, SEN3={o3-120:+.2f}°\n\n"
            f"质量 <0.2 的传感器可能故障或信号过弱")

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
        # F5: 独立"移动到该位置"按钮，下拉框切换仅更新图像不触发移动
        self._btn_goto = QPushButton("移动到此")
        self._btn_goto.clicked.connect(self._on_goto_clicked)
        ctrl.addWidget(self._btn_goto, 1, 2)

        # 全部传感器开关：勾选时同图绘制 SEN1/2/3 三条曲线
        self._chk_all_sensors = QCheckBox("显示全部传感器")
        self._chk_all_sensors.setChecked(True)
        self._chk_all_sensors.toggled.connect(self._update_section_plot)
        ctrl.addWidget(self._chk_all_sensors, 2, 0, 1, 3)
        layout.addLayout(ctrl)

        self._section_plot = pg.PlotWidget()
        self._section_plot.setBackground("w")
        self._section_plot.showGrid(x=True, y=True, alpha=0.3)
        self._section_plot.setLabel("left", "磁场 (Gs)")
        self._section_plot.setLabel("bottom", "位置")
        self._section_plot.addLegend()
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

    def _refresh_stats(self):
        """从本地 scan_points 计算当前选中传感器的统计指标并更新 UI"""
        import numpy as np
        pts = self._scan_points
        if not pts:
            self.update_stats({"count": 0, "min": 0, "max": 0, "mean": 0, "std": 0, "p2p": 0})
            return
        s = self._sensor_sel.currentIndex() + 1
        vals = np.array([getattr(p, f'b{s}') for p in pts])
        vals = vals[~np.isnan(vals)]
        if len(vals) == 0:
            self.update_stats({"count": 0, "min": 0, "max": 0, "mean": 0, "std": 0, "p2p": 0})
            return
        self.update_stats({
            "count": int(len(vals)),
            "min": float(np.min(vals)),
            "max": float(np.max(vals)),
            "mean": float(np.mean(vals)),
            "std": float(np.std(vals)),
            "p2p": float(np.max(vals) - np.min(vals)),
        })

    def update_scan_data(self, points: list[ScanPoint]) -> None:
        self._refresh_timer.stop()
        self._dirty = False
        self._scan_points = points or []
        self._update_section_positions()
        self._refresh_stats()

    def add_point(self, pt: ScanPoint):
        """扫描中逐点追加 — 实时更新截面曲线"""
        self._scan_points.append(pt)
        self._dirty = True
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()

    def _on_refresh_tick(self):
        """定时器回调：增量更新截面位置下拉框 + 统计指标 + 重绘曲线"""
        if not self._dirty:
            return
        self._update_section_positions()
        self._refresh_stats()
        self._dirty = False

    def _update_section_positions(self):
        if not self._scan_points:
            return

        dir_idx = self._section_dir.currentIndex()
        # 按文本值（A=XX° / L=XXmm）保存选中项，避免索引在数据增长时错位
        saved_text = self._section_pos.currentText() if self._section_pos.count() > 0 else ""

        self._section_pos.blockSignals(True)
        self._section_pos.clear()

        if dir_idx == 0:  # 按丝杆位置
            positions = sorted(set(round(p.screw_mm, 1) for p in self._scan_points))
            for pos in positions:
                self._section_pos.addItem(f"L={pos:.1f}mm")
        else:  # 按角度
            angles = sorted(set(int(round(p.angle)) for p in self._scan_points))
            for ang in angles:
                self._section_pos.addItem(f"A={ang}°")

        # 按文本值恢复：有匹配文本时精确还原，无匹配时用保存的索引兜底
        if saved_text:
            found = self._section_pos.findText(saved_text)
            if found >= 0:
                self._section_pos.setCurrentIndex(found)
            else:
                saved = self._saved_section_idx.get(dir_idx, 0)
                if saved < self._section_pos.count():
                    self._section_pos.setCurrentIndex(saved)
        else:
            saved = self._saved_section_idx.get(dir_idx, 0)
            if saved < self._section_pos.count():
                self._section_pos.setCurrentIndex(saved)
        self._section_pos.blockSignals(False)
        # 保存当前选中索引（供配置持久化和文本没匹配时兜底）
        cur = self._section_pos.currentIndex()
        if cur >= 0:
            self._saved_section_idx[dir_idx] = cur
        self._update_section_plot()

    def _on_section_changed(self, idx: int):
        # F5: 下拉框切换仅更新截面图像，不触发电机移动
        self._update_section_plot()

    def _on_goto_clicked(self):
        """用户点击"移动到此"按钮 → 请求设备移动到当前选中的丝杆位置"""
        if self._request_cb is None:
            return
        if self._section_dir.currentIndex() == 0 and self._scan_points:
            pos_text = self._section_pos.currentText()
            import re
            m = re.search(r'L=([\d.]+)', pos_text)
            if m:
                sensor_idx = self._sensor_sel.currentIndex() + 1
                self._request_cb(sensor_idx, float(m.group(1)))

    def _update_section_plot(self):
        if not self._scan_points:
            return

        self._section_plot.clear()
        sel_idx = self._section_pos.currentIndex()
        if sel_idx < 0:
            return

        # 勾选"显示全部传感器"时绘制 SEN1/2/3 三条曲线，否则仅绘制下拉框选中传感器
        if self._chk_all_sensors.isChecked():
            sensors_to_draw = [1, 2, 3]
        else:
            sensors_to_draw = [self._sensor_sel.currentIndex() + 1]

        # 三传感器配色（与极坐标图一致：红/绿/蓝）
        SENSOR_COLORS = {1: (231, 76, 60), 2: (46, 204, 113), 3: (52, 152, 219)}
        SENSOR_NAMES = {1: "SEN1", 2: "SEN2", 3: "SEN3"}

        dir_idx = self._section_dir.currentIndex()

        for sensor_idx in sensors_to_draw:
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
                m = re.search(r'A=(\d+)', ang_text)
                if m:
                    target_angle = int(m.group(1))
                    for p in self._scan_points:
                        if int(round(p.angle)) == target_angle:
                            val = getattr(p, f'b{sensor_idx}')
                            points.append((p.screw_mm, val))
                    self._section_plot.setLabel("bottom", "丝杆位置 (mm)")

            if points:
                points.sort(key=lambda x: x[0])
                xs = [x[0] for x in points]
                ys = [x[1] for x in points]
                color = SENSOR_COLORS[sensor_idx]
                self._section_plot.plot(
                    xs, ys,
                    pen=pg.mkPen(color=color, width=2),
                    symbol="o", symbolSize=5, symbolBrush=color,
                    name=SENSOR_NAMES[sensor_idx],
                )

        # 固定 x 轴范围（防止模拟回放时横坐标随数据增长而跳动）
        if self._scan_points and dir_idx == 0:
            # 按丝杆位置：x = 角度, 始终固定 0~360
            self._section_plot.setXRange(0, 360, padding=0.02)
        # 按角度：x = 丝杆位置, 用 auto-range 随数据增长自动扩展

    def clear(self) -> None:
        self._refresh_timer.stop()
        self._dirty = False
        for lb in self._stat_labels.values():
            lb.setText("—")
        self._section_plot.clear()
        self._scan_points = []
        self._defect_table.setRowCount(0)
        self._defect_summary.setText("未检测")
        self._defect_summary.setStyleSheet("font-size: 10px; color: #888;")

    def _save_config(self) -> None:
        cfg = Config(
            saved_section_idx=self._saved_section_idx,
            sensor_index=self._sensor_sel.currentIndex(),
            section_dir_index=self._section_dir.currentIndex(),
        )
        self._config_mgr.save_config(cfg)
        self._refresh_stats()

    @staticmethod
    def _section_font() -> QFont:
        f = QFont()
        f.setBold(True)
        f.setPointSize(10)
        return f
