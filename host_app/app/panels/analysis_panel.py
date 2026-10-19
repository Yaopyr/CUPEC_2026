from typing import Optional
import numpy as np

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QSplitter,
)
from PyQt6.QtCore import Qt

import pyqtgraph as pg
from qfluentwidgets import ComboBox

from app.widgets import create_card_section


class AnalysisPanel(QWidget):
    """双传感器分析面板:统计/拟合质量每行两值(BZ|BX);
    截面曲线与实时趋势各上下两图(两分量量级不同,各有独立纵轴)。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._saved_section_idx: dict[int, int] = {0: 0, 1: 0}
        self._last_section_dir = 0   # 下拉框当前内容对应的方向(切方向时用于正确保存旧索引)
        self._follow_latest = False  # 扫描中位置下拉自动跟随最新切片
        self._current_x = np.array([])
        self._current_y = np.array([])
        self._current_grid = np.array([])            # BZ(主)
        self._current_grid_bx = np.array([])         # BX(新)
        self._current_grid_corrected: Optional[np.ndarray] = None
        self._current_grid_corrected_bx: Optional[np.ndarray] = None
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(0)

        # 横向分布：指标面板 | 截面曲线(双图) | 实时趋势(双图)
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

    def _create_metric_card(self, title: str, names: list[str]):
        """三列指标卡:项目 | BZ(主) | BX(新)。返回 (card, {名称: (值标签B, 值标签BX)})。"""
        card, layout = create_card_section(title)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(2)

        grid.addWidget(QLabel(""), 0, 0)
        for col, tag in ((1, "BZ"), (2, "BX")):
            head = QLabel(tag)
            head.setAlignment(Qt.AlignmentFlag.AlignRight)
            grid.addWidget(head, 0, col)

        labels: dict[str, tuple[QLabel, QLabel]] = {}
        for r, name in enumerate(names, start=1):
            grid.addWidget(QLabel(name), r, 0)
            val_b = QLabel("—")
            val_b.setAlignment(Qt.AlignmentFlag.AlignRight)
            val_x = QLabel("—")
            val_x.setAlignment(Qt.AlignmentFlag.AlignRight)
            grid.addWidget(val_b, r, 1)
            grid.addWidget(val_x, r, 2)
            labels[name] = (val_b, val_x)

        grid.setColumnStretch(0, 1)
        layout.addLayout(grid)
        return card, labels

    def _create_stats_group(self) -> QWidget:
        card, self._stat_labels = self._create_metric_card(
            "统计指标",
            ["点数", "最小值(Gs)", "最大值(Gs)", "平均值(Gs)",
             "标准差", "峰峰值(Gs)", "中位数(Gs)"],
        )
        return card

    def _create_quality_group(self) -> QWidget:
        card, self._quality_labels = self._create_metric_card(
            "拟合质量",
            ["R²", "残差RMS(Gs)", "降权比", "迭代次数"],
        )
        return card

    def _create_section_group(self) -> QWidget:
        card, layout = create_card_section("截面曲线")

        ctrl = QHBoxLayout()
        ctrl.addWidget(QLabel("方向:"))
        self._section_dir = ComboBox()
        self._section_dir.addItems(["X轴截面", "Y轴截面"])
        self._section_dir.currentIndexChanged.connect(self._update_section_positions)
        ctrl.addWidget(self._section_dir)

        ctrl.addWidget(QLabel("位置:"))
        self._section_pos = ComboBox()
        self._section_pos.currentIndexChanged.connect(self._update_section)
        ctrl.addWidget(self._section_pos)
        layout.addLayout(ctrl)

        # 上下两图共用方向/位置选择(同一切片对比两分量)
        self._section_plot = self._make_section_plot("BZ (Gs)")
        layout.addWidget(self._section_plot, 1)
        self._section_plot_bx = self._make_section_plot("BX (Gs)")
        layout.addWidget(self._section_plot_bx, 1)

        return card

    @staticmethod
    def _make_section_plot(left_label: str) -> pg.PlotWidget:
        plot = pg.PlotWidget()
        plot.setBackground("w")
        plot.showGrid(x=True, y=True, alpha=0.3)
        plot.setLabel("left", left_label)
        plot.setLabel("bottom", "位置 (mm)")
        return plot

    def _create_trend_group(self) -> QWidget:
        card, layout = create_card_section("实时趋势")

        self._trend_plot = pg.PlotWidget()
        self._trend_plot.setBackground("w")
        self._trend_plot.showGrid(x=True, y=True, alpha=0.3)
        self._trend_plot.setLabel("left", "BZ (Gs)")
        self._trend_plot.setLabel("bottom", "采样序号")
        layout.addWidget(self._trend_plot, 1)

        self._trend_plot_bx = pg.PlotWidget()
        self._trend_plot_bx.setBackground("w")
        self._trend_plot_bx.showGrid(x=True, y=True, alpha=0.3)
        self._trend_plot_bx.setLabel("left", "BX (Gs)")
        self._trend_plot_bx.setLabel("bottom", "采样序号")
        layout.addWidget(self._trend_plot_bx, 1)

        return card

    # ==================== 数据更新 ====================

    @staticmethod
    def _fmt(val) -> str:
        if isinstance(val, float):
            return f"{val:.3f}"
        if val is None:
            return "—"
        return str(val)

    def _fill_metric_card(self, labels, key_map: dict, stats_b: dict, stats_bx: dict) -> None:
        for stat_key, label_key in key_map.items():
            lb_b, lb_x = labels[label_key]
            lb_b.setText(self._fmt(stats_b.get(stat_key)))
            lb_x.setText(self._fmt(stats_bx.get(stat_key)))

    def update_stats(self, stats_b: dict, stats_bx: Optional[dict] = None) -> None:
        """stats_b/stats_bx 为两通道的统计+拟合质量字典(同一 dict 里带 r_squared 等键)。"""
        if stats_bx is None:
            stats_bx = {}
        self._fill_metric_card(self._stat_labels, {
            "count": "点数",
            "min": "最小值(Gs)",
            "max": "最大值(Gs)",
            "mean": "平均值(Gs)",
            "std": "标准差",
            "p2p": "峰峰值(Gs)",
            "median": "中位数(Gs)",
        }, stats_b, stats_bx)
        self._fill_metric_card(self._quality_labels, {
            "r_squared": "R²",
            "rms_residual": "残差RMS(Gs)",
            "downweighted": "降权比",
            "fit_iterations": "迭代次数",
        }, stats_b, stats_bx)

    def update_scan_data(
        self, x: np.ndarray, y: np.ndarray,
        grid: np.ndarray, grid_bx: Optional[np.ndarray] = None,
        corrected_b: Optional[np.ndarray] = None,
        corrected_bx: Optional[np.ndarray] = None,
    ) -> None:
        if x.size == 0 or y.size == 0:
            return

        self._current_x = x
        self._current_y = y
        self._current_grid = grid
        self._current_grid_bx = grid_bx if grid_bx is not None else np.array([])
        self._current_grid_corrected = corrected_b
        self._current_grid_corrected_bx = corrected_bx
        self._update_section_positions()

    def set_follow_latest(self, follow: bool) -> None:
        """扫描期间自动选中最新切片;扫描结束后关闭,允许手动浏览。"""
        self._follow_latest = follow

    def _update_section_positions(self) -> None:
        dir_idx = self._section_dir.currentIndex()
        if self._section_pos.count() > 0:
            cur = self._section_pos.currentIndex()
            if cur >= 0:
                # 列表内容属于上一次的方向:切方向时若按新方向存,会把旧索引写进新方向的槽
                self._saved_section_idx[self._last_section_dir] = cur
        self._last_section_dir = dir_idx

        self._section_pos.blockSignals(True)
        self._section_pos.clear()
        if dir_idx == 0:
            for val in self._current_y:
                self._section_pos.addItem(f"Y={val:.1f}")
        else:
            for val in self._current_x:
                self._section_pos.addItem(f"X={val:.1f}")

        if self._follow_latest and self._section_pos.count() > 0:
            saved = self._section_pos.count() - 1
            self._saved_section_idx[dir_idx] = saved
        else:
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

        direction = self._section_dir.currentIndex()
        if direction == 0:
            if idx >= self._current_grid.shape[0]:
                return
            x_vals = self._current_x
            self._section_plot.setLabel("bottom", "X (mm)")
            self._section_plot_bx.setLabel("bottom", "X (mm)")
        else:
            if idx >= self._current_grid.shape[1]:
                return
            x_vals = self._current_y
            self._section_plot.setLabel("bottom", "Y (mm)")
            self._section_plot_bx.setLabel("bottom", "Y (mm)")

        self._draw_section(self._section_plot, self._current_grid,
                           self._current_grid_corrected, idx, direction, x_vals)
        self._draw_section(self._section_plot_bx, self._current_grid_bx,
                           self._current_grid_corrected_bx, idx, direction, x_vals)

    def _draw_section(self, plot, grid, grid_corrected, idx, direction, x_vals) -> None:
        """在单个截面上绘制原始(灰虚线)+校正(蓝实线),并设 nice-tick 纵轴范围。"""
        plot.clear()
        if grid is None or grid.size == 0:
            return
        if direction == 0:
            profile = grid[idx, :]
        else:
            profile = grid[:, idx]

        valid = ~np.isnan(profile)
        if not np.any(valid):
            return

        has_corrected = grid_corrected is not None and grid_corrected.size > 0
        profile_corr = None
        if has_corrected:
            if direction == 0:
                profile_corr = grid_corrected[idx, :]
            else:
                profile_corr = grid_corrected[:, idx]
            if not np.any(~np.isnan(profile_corr)):
                has_corrected = False
                profile_corr = None

        y_display = profile_corr[valid] if has_corrected else profile[valid]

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

        plot.setYRange(y_low, y_high)
        plot.getAxis("left").setTickSpacing(major=tick_step, minor=tick_step / 2)

        if has_corrected:
            plot.plot(
                x_vals[valid], profile_corr[valid],
                pen=pg.mkPen(color=(25, 118, 210), width=2),
                symbol="o", symbolSize=5, symbolBrush=(25, 118, 210),
            )
            plot.plot(
                x_vals[valid], profile[valid],
                pen=pg.mkPen(color=(150, 150, 150), width=1, style=Qt.PenStyle.DashLine),
                symbol="x", symbolSize=3, symbolBrush=(150, 150, 150),
            )
        else:
            plot.plot(
                x_vals[valid], profile[valid],
                pen=pg.mkPen(color=(25, 118, 210), width=2),
                symbol="o", symbolSize=5, symbolBrush=(25, 118, 210),
            )

    def update_trend(self, values: list[float],
                     values_bx: Optional[list[float]] = None) -> None:
        self._trend_plot.clear()
        if values:
            xs = list(range(len(values)))
            self._trend_plot.plot(
                xs, values,
                pen=pg.mkPen(color=(76, 175, 80), width=1.5),
            )

        self._trend_plot_bx.clear()
        if values_bx:
            xs_bx = list(range(len(values_bx)))
            self._trend_plot_bx.plot(
                xs_bx, values_bx,
                pen=pg.mkPen(color=(255, 152, 0), width=1.5),
            )

    def clear(self) -> None:
        for lb_b, lb_x in self._stat_labels.values():
            lb_b.setText("—")
            lb_x.setText("—")
        for lb_b, lb_x in self._quality_labels.values():
            lb_b.setText("—")
            lb_x.setText("—")
        self._section_plot.clear()
        self._section_plot_bx.clear()
        self._trend_plot.clear()
        self._trend_plot_bx.clear()
        self._current_grid_corrected = None
        self._current_grid_corrected_bx = None
