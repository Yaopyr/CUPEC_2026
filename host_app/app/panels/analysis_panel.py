from typing import Optional
import numpy as np

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QSplitter,
)
from PyQt6.QtCore import Qt

import pyqtgraph as pg
from qfluentwidgets import ComboBox

from app.widgets import create_card_section
from app.utils.logger import logger


class AnalysisPanel(QWidget):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._scan_points: list = []
        self._saved_section_idx: dict[int, int] = {0: 0, 1: 0}
        self._current_grid = np.array([])
        self._current_grid_corrected: Optional[np.ndarray] = None
        self._current_x = np.array([])
        self._current_y = np.array([])
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(0)

        # 横向分布：指标面板 | 截面曲线 | 实时趋势
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(2)

        # 左侧：统计指标 + 拟合质量（纵向堆叠）
        metrics_widget = QWidget()
        metrics_layout = QVBoxLayout(metrics_widget)
        metrics_layout.setContentsMargins(0, 0, 0, 0)
        metrics_layout.setSpacing(6)
        metrics_layout.addWidget(self._create_stats_group())
        metrics_layout.addWidget(self._create_quality_group())
        metrics_layout.addStretch()
        splitter.addWidget(metrics_widget)

        # 中间：截面曲线
        splitter.addWidget(self._create_section_group())

        # 右侧：实时趋势
        splitter.addWidget(self._create_trend_group())

        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        splitter.setStretchFactor(2, 2)

        layout.addWidget(splitter)

    def _create_stats_group(self) -> QWidget:
        card, layout = create_card_section("统计指标")

        labels = ["点数", "最小值(Gs)", "最大值(Gs)", "平均值(Gs)",
                   "标准差", "峰峰值(Gs)", "中位数(Gs)"]
        self._stat_labels: dict[str, QLabel] = {}
        for name in labels:
            row = QHBoxLayout()
            row.setSpacing(4)
            lb = QLabel(name)
            row.addWidget(lb)
            val = QLabel("—")
            val.setAlignment(Qt.AlignmentFlag.AlignRight)
            row.addWidget(val, 1)
            layout.addLayout(row)
            self._stat_labels[name] = val

        return card

    def _create_quality_group(self) -> QWidget:
        card, layout = create_card_section("拟合质量")

        quality_labels = ["R²", "残差RMS(Gs)", "降权比", "迭代次数"]
        self._quality_labels: dict[str, QLabel] = {}
        for name in quality_labels:
            row = QHBoxLayout()
            row.setSpacing(4)
            lb = QLabel(name)
            row.addWidget(lb)
            val = QLabel("—")
            val.setAlignment(Qt.AlignmentFlag.AlignRight)
            row.addWidget(val, 1)
            layout.addLayout(row)
            self._quality_labels[name] = val

        return card

    def _create_section_group(self) -> QWidget:
        card, layout = create_card_section("截面曲线")

        ctrl = QHBoxLayout()
        ctrl.addWidget(QLabel("方向:"))
        self._section_dir = ComboBox()
        self._section_dir.addItems(["X轴截面", "Y轴截面"])
        self._section_dir.currentIndexChanged.connect(self._update_section)
        ctrl.addWidget(self._section_dir)

        ctrl.addWidget(QLabel("位置:"))
        self._section_pos = ComboBox()
        self._section_pos.currentIndexChanged.connect(self._update_section)
        ctrl.addWidget(self._section_pos)
        layout.addLayout(ctrl)

        self._section_plot = pg.PlotWidget()
        self._section_plot.setBackground("w")
        self._section_plot.showGrid(x=True, y=True, alpha=0.3)
        self._section_plot.setLabel("left", "磁场 (Gs)")
        self._section_plot.setLabel("bottom", "位置 (mm)")
        layout.addWidget(self._section_plot, 1)

        return card

    def _create_trend_group(self) -> QWidget:
        card, layout = create_card_section("实时趋势")

        self._trend_plot = pg.PlotWidget()
        self._trend_plot.setBackground("w")
        self._trend_plot.showGrid(x=True, y=True, alpha=0.3)
        self._trend_plot.setLabel("left", "磁场 (Gs)")
        self._trend_plot.setLabel("bottom", "采样序号")
        layout.addWidget(self._trend_plot, 1)

        return card

    def update_stats(self, stats: dict) -> None:
        key_map = {
            "count": "点数",
            "min": "最小值(Gs)",
            "max": "最大值(Gs)",
            "mean": "平均值(Gs)",
            "std": "标准差",
            "p2p": "峰峰值(Gs)",
            "median": "中位数(Gs)",
        }
        for stat_key, label_key in key_map.items():
            val = stats.get(stat_key, "—")
            if isinstance(val, float):
                self._stat_labels[label_key].setText(f"{val:.3f}")
            elif val is None:
                self._stat_labels[label_key].setText("—")
            else:
                self._stat_labels[label_key].setText(str(val))

        quality_map = {
            "r_squared": "R²",
            "rms_residual": "残差RMS(Gs)",
            "downweighted": "降权比",
            "fit_iterations": "迭代次数",
        }
        for stat_key, label_key in quality_map.items():
            val = stats.get(stat_key, "—")
            if isinstance(val, float):
                self._quality_labels[label_key].setText(f"{val:.3f}")
            elif val is None:
                self._quality_labels[label_key].setText("—")
            else:
                self._quality_labels[label_key].setText(str(val))

    def update_scan_data(
        self, x: np.ndarray, y: np.ndarray, grid: np.ndarray,
        grid_corrected: Optional[np.ndarray] = None,
    ) -> None:
        if x.size == 0 or y.size == 0:
            return

        self._current_x = x
        self._current_y = y
        self._current_grid = grid
        self._current_grid_corrected = grid_corrected
        self._update_section_positions()

    def _update_section_positions(self) -> None:
        dir_idx = self._section_dir.currentIndex()
        if self._section_pos.count() > 0:
            cur = self._section_pos.currentIndex()
            if cur >= 0:
                self._saved_section_idx[dir_idx] = cur

        self._section_pos.blockSignals(True)
        self._section_pos.clear()
        if dir_idx == 0:
            for val in self._current_y:
                self._section_pos.addItem(f"Y={val:.1f}")
        else:
            for val in self._current_x:
                self._section_pos.addItem(f"X={val:.1f}")

        saved = self._saved_section_idx.get(dir_idx, 0)
        if saved < self._section_pos.count():
            self._section_pos.setCurrentIndex(saved)
        self._section_pos.blockSignals(False)
        self._update_section()

    def _update_section(self) -> None:
        if self._current_grid.size == 0:
            return
        idx = self._section_pos.currentIndex()
        if idx < 0:
            return

        self._section_plot.clear()
        direction = self._section_dir.currentIndex()
        if direction == 0:
            if idx < self._current_grid.shape[0]:
                profile = self._current_grid[idx, :]
                x_vals = self._current_x
                self._section_plot.setLabel("bottom", "X (mm)")
            else:
                return
        else:
            if idx < self._current_grid.shape[1]:
                profile = self._current_grid[:, idx]
                x_vals = self._current_y
                self._section_plot.setLabel("bottom", "Y (mm)")
            else:
                return

        has_corrected = (
            self._current_grid_corrected is not None
            and self._current_grid_corrected.size > 0
        )
        if has_corrected:
            if direction == 0:
                profile_corr = self._current_grid_corrected[idx, :]
            else:
                profile_corr = self._current_grid_corrected[:, idx]
        else:
            profile_corr = None

        valid = ~np.isnan(profile)
        if np.any(valid):
            y_data = profile[valid]

            if has_corrected and profile_corr is not None:
                valid_corr = ~np.isnan(profile_corr)
                if np.any(valid_corr):
                    y_display = profile_corr[valid_corr]
                else:
                    y_display = y_data
            else:
                y_display = y_data

            vmin, vmax = float(np.min(y_display)), float(np.max(y_display))
            data_range = vmax - vmin
            if data_range < 1e-9:
                data_range = 0.1

            padding = data_range * 0.15
            y_low = vmin - padding
            y_high = vmax + padding

            raw_tick = data_range / 7.0
            exp = 10 ** np.floor(np.log10(raw_tick))
            mantissa = raw_tick / exp
            if mantissa < 1.5:
                tick_step = exp
            elif mantissa < 3.5:
                tick_step = 2 * exp
            elif mantissa < 7.5:
                tick_step = 5 * exp
            else:
                tick_step = 10 * exp

            y_low = np.floor(y_low / tick_step) * tick_step
            y_high = np.ceil(y_high / tick_step) * tick_step

            self._section_plot.setYRange(y_low, y_high)
            self._section_plot.getAxis("left").setTickSpacing(major=tick_step, minor=tick_step / 2)

            if has_corrected and profile_corr is not None:
                if np.any(~np.isnan(profile_corr)):
                    self._section_plot.plot(
                        x_vals[valid], profile_corr[valid],
                        pen=pg.mkPen(color=(25, 118, 210), width=2),
                        symbol="o", symbolSize=5, symbolBrush=(25, 118, 210),
                    )
                    self._section_plot.plot(
                        x_vals[valid], profile[valid],
                        pen=pg.mkPen(color=(150, 150, 150), width=1, style=Qt.PenStyle.DashLine),
                        symbol="x", symbolSize=3, symbolBrush=(150, 150, 150),
                    )
            else:
                self._section_plot.plot(
                    x_vals[valid], profile[valid],
                    pen=pg.mkPen(color=(25, 118, 210), width=2),
                    symbol="o", symbolSize=5, symbolBrush=(25, 118, 210),
                )

    def update_trend(self, values: list[float]) -> None:
        self._trend_plot.clear()
        if not values:
            return
        xs = list(range(len(values)))
        self._trend_plot.plot(
            xs, values,
            pen=pg.mkPen(color=(76, 175, 80), width=1.5),
        )

    def clear(self) -> None:
        for lb in self._stat_labels.values():
            lb.setText("—")
        for lb in self._quality_labels.values():
            lb.setText("—")
        self._section_plot.clear()
        self._trend_plot.clear()
        self._current_grid_corrected = None
