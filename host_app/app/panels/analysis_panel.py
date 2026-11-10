"""分析面板 — 统计/拟合质量指标卡 + 截面曲线 + 实时趋势（BZ/BX 各一图）。"""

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
        # 复用 PlotDataItem：原来每次刷新 plot.clear() 后重建整条曲线 + 上千个
        # 散点符号，pyqtgraph 场景重建是扫描中卡顿的主因。
        self._section_items: dict[int, tuple[pg.PlotDataItem, pg.PlotDataItem]] = {}
        self._trend_items: dict[int, pg.PlotDataItem] = {}
        self._section_label_dir: int = -1
        # 按图缓存刻度间距：BZ/BX 量级不同，共用一个值会让两张图的坐标轴
        # 每次刷新都互相覆盖并重建刻度。
        self._section_tick_step: dict[int, float] = {}
        # 扫描开始时固定截面横轴范围（X轴截面用 X 行程，Y轴截面用 Y 行程），
        # 否则第一行扫描时每来一列就扩一次横轴、重排一次坐标轴。
        self._x_extent: Optional[tuple[float, float]] = None
        self._y_extent: Optional[tuple[float, float]] = None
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
            # 数值位数会变（-123.456 / —）：固定宽度，避免每 1s 更新统计时
            # 整块指标卡重排。不能用 Ignored 策略代替——那会把 sizeHint 宽度
            # 归零，QGridLayout 据此把数值列压到几像素，标签再按最小宽度溢出
            # 单元格，右对齐的数字被卡片裁掉（表现为 BZ/BX 两列无显示）。
            min_w = val_b.fontMetrics().horizontalAdvance("-000000.000") + 6
            for val in (val_b, val_x):
                val.setFixedWidth(min_w)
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
        # qfluentwidgets 的 ComboBox 基于 QPushButton，sizeHint 随当前文本变化；
        # 扫描时文本从 "Y=0.0" 变成 "Y=150.0" 会让控件宽度和布局每行抖一次。
        self._section_pos.setFixedWidth(100)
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
        # 量程由下面显式设置（带滞回）；关掉 setData 触发的自动量程，
        # 否则每次刷新曲线都会重新缩放坐标轴并重排刻度。
        plot.getViewBox().disableAutoRange()
        return plot

    def _create_trend_group(self) -> QWidget:
        card, layout = create_card_section("实时趋势")

        self._trend_plot = pg.PlotWidget()
        self._trend_plot.setBackground("w")
        self._trend_plot.showGrid(x=True, y=True, alpha=0.3)
        self._trend_plot.setLabel("left", "BZ (Gs)")
        self._trend_plot.setLabel("bottom", "采样序号")
        self._trend_plot.getViewBox().disableAutoRange()
        layout.addWidget(self._trend_plot, 1)

        self._trend_plot_bx = pg.PlotWidget()
        self._trend_plot_bx.setBackground("w")
        self._trend_plot_bx.showGrid(x=True, y=True, alpha=0.3)
        self._trend_plot_bx.setLabel("left", "BX (Gs)")
        self._trend_plot_bx.setLabel("bottom", "采样序号")
        self._trend_plot_bx.getViewBox().disableAutoRange()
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

    @staticmethod
    def _set_text(label: QLabel, text: str) -> None:
        # QLabel.setText 会 updateGeometry；内容没变时跳过，扫描中大部分
        # 拟合质量标签其实一直显示 "—"。
        if label.text() != text:
            label.setText(text)

    def _fill_metric_card(self, labels, key_map: dict, stats_b: dict, stats_bx: dict) -> None:
        for stat_key, label_key in key_map.items():
            lb_b, lb_x = labels[label_key]
            self._set_text(lb_b, self._fmt(stats_b.get(stat_key)))
            self._set_text(lb_x, self._fmt(stats_bx.get(stat_key)))

    @staticmethod
    def _fit_y_range(plot, low: float, high: float, padding: float = 0.0) -> None:
        """带滞回的纵轴量程：当前视图已经覆盖目标范围时不重排坐标轴。"""
        if high - low < 1e-9:
            high = low + 0.1
        pad = (high - low) * padding
        lo, hi = low - pad, high + pad
        view = plot.viewRange()[1]
        span = view[1] - view[0]
        if view[0] <= lo and view[1] >= hi and span <= (hi - lo) * 2.5:
            return
        plot.setYRange(lo, hi, padding=0)

    @classmethod
    def _fit_trend(cls, plot, values: list[float]) -> None:
        n = len(values)
        if n == 0:
            return
        # 横轴只在数据超出当前视图时扩展（否则每 1s 都会 setXRange 重排）
        view_x = plot.viewRange()[0]
        if n - 1 > view_x[1] or view_x[1] - view_x[0] > max(10.0, (n - 1) * 2.5):
            plot.setXRange(0, max(1, n - 1), padding=0.02)
        arr = np.asarray(values, dtype=np.float64)
        finite = arr[np.isfinite(arr)]
        if finite.size:
            cls._fit_y_range(plot, float(finite.min()), float(finite.max()),
                             padding=0.1)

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

    def set_scan_extent(self, x0: float, x1: float,
                        y0: float, y1: float) -> None:
        """扫描开始时固定截面横轴范围，避免坐标逐点到达时反复重排。"""
        self._x_extent = (min(x0, x1), max(x0, x1))
        self._y_extent = (min(y0, y1), max(y0, y1))

    def _update_section_positions(self) -> None:
        dir_idx = self._section_dir.currentIndex()
        prev_dir = self._last_section_dir
        if self._section_pos.count() > 0:
            cur = self._section_pos.currentIndex()
            if cur >= 0:
                # 列表内容属于上一次的方向:切方向时若按新方向存,会把旧索引写进新方向的槽
                self._saved_section_idx[self._last_section_dir] = cur
        self._last_section_dir = dir_idx

        values = self._current_y if dir_idx == 0 else self._current_x
        n = len(values)
        current_count = self._section_pos.count()
        rebuild = (dir_idx != prev_dir) or (n < current_count)
        append_only = (dir_idx == prev_dir) and (n > current_count)

        self._section_pos.blockSignals(True)
        if rebuild:
            # 切方向/换新扫描时才整体重建
            self._section_pos.clear()
            for val in values:
                self._section_pos.addItem(
                    f"Y={val:.1f}" if dir_idx == 0 else f"X={val:.1f}")
        elif append_only:
            # 扫描中每完成一行只追加一个新条目，避免每 1s 清空重加整列
            for val in values[current_count:]:
                self._section_pos.addItem(
                    f"Y={val:.1f}" if dir_idx == 0 else f"X={val:.1f}")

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
        else:
            if idx >= self._current_grid.shape[1]:
                return
            x_vals = self._current_y
        if direction != self._section_label_dir:
            label = "X (mm)" if direction == 0 else "Y (mm)"
            self._section_plot.setLabel("bottom", label)
            self._section_plot_bx.setLabel("bottom", label)
            self._section_label_dir = direction

        self._draw_section(self._section_plot, self._current_grid,
                           self._current_grid_corrected, idx, direction, x_vals)
        self._draw_section(self._section_plot_bx, self._current_grid_bx,
                           self._current_grid_corrected_bx, idx, direction, x_vals)

    def _section_items_for(self, plot):
        """取得/创建该截面图的 (raw, corrected) 持久曲线对象。"""
        items = self._section_items.get(id(plot))
        if items is None:
            raw = pg.PlotDataItem(
                [], [],
                pen=pg.mkPen(color=(150, 150, 150), width=1,
                             style=Qt.PenStyle.DashLine),
            )
            corr = pg.PlotDataItem(
                [], [], pen=pg.mkPen(color=(25, 118, 210), width=2))
            plot.addItem(raw)
            plot.addItem(corr)
            raw.setVisible(False)
            corr.setVisible(False)
            items = (raw, corr)
            self._section_items[id(plot)] = items
        return items

    def _trend_item_for(self, plot, color):
        item = self._trend_items.get(id(plot))
        if item is None:
            item = pg.PlotDataItem([], [], pen=pg.mkPen(color=color, width=1.5))
            plot.addItem(item)
            self._trend_items[id(plot)] = item
        return item

    def _draw_section(self, plot, grid, grid_corrected, idx, direction, x_vals) -> None:
        """在单个截面上更新原始(灰虚线)/校正(蓝实线)曲线，不重建整个图。

        复用 PlotDataItem 并去掉散点符号；超过 800 点时等距抽稀，避免 pyqtgraph
        每次刷新重建几千个符号项 —— 这是扫描中截面曲线卡顿的主因。
        """
        raw_item, corr_item = self._section_items_for(plot)

        def _hide() -> None:
            raw_item.setData([], [])
            corr_item.setData([], [])
            raw_item.setVisible(False)
            corr_item.setVisible(False)

        if grid is None or grid.size == 0:
            _hide()
            return
        if direction == 0:
            profile = grid[idx, :]
        else:
            profile = grid[:, idx]

        valid = np.isfinite(profile)
        if not np.any(valid):
            _hide()
            return

        has_corrected = grid_corrected is not None and grid_corrected.size > 0
        profile_corr = None
        if has_corrected:
            if direction == 0:
                profile_corr = grid_corrected[idx, :]
            else:
                profile_corr = grid_corrected[:, idx]
            if not np.any(np.isfinite(profile_corr)):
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

        x_arr = np.asarray(x_vals)
        # 横轴范围：扫描开始即固定为整个行程（见 set_scan_extent），第一行数据
        # 逐列到达时曲线在固定坐标系里生长，不再每秒重排一次坐标轴。
        extent = self._x_extent if direction == 0 else self._y_extent
        if extent is not None:
            x_lo, x_hi = extent
        elif x_arr.size > 1:
            x_lo = float(np.nanmin(x_arr))
            x_hi = float(np.nanmax(x_arr))
        else:
            x_lo = x_hi = 0.0
        if x_hi > x_lo:
            view_x = plot.viewRange()[0]
            margin = max(0.5, (x_hi - x_lo) * 0.02)
            # 视图已经覆盖完整截面（含左右留白）就跳过，避免重复 setXRange
            # 强制坐标轴重排/重绘。
            if (view_x[0] > x_lo + margin
                    or view_x[1] < x_hi - margin):
                plot.setXRange(x_lo, x_hi, padding=0.02)
        x_draw = x_arr[valid]
        raw_draw = profile[valid]
        corr_draw = profile_corr[valid] if has_corrected else None

        max_points = 800
        if x_draw.size > max_points:
            pick = np.linspace(0, x_draw.size - 1, max_points).round().astype(int)
            x_draw = x_draw[pick]
            raw_draw = raw_draw[pick]
            if corr_draw is not None:
                corr_draw = corr_draw[pick]

        if has_corrected:
            corr_item.setData(x_draw, corr_draw)
            corr_item.setVisible(True)
            raw_item.setData(x_draw, raw_draw)
            raw_item.setVisible(True)
        else:
            corr_item.setData(x_draw, raw_draw)
            corr_item.setVisible(True)
            raw_item.setData([], [])
            raw_item.setVisible(False)

        self._fit_y_range(plot, y_low, y_high)
        if self._section_tick_step.get(id(plot)) != tick_step:
            plot.getAxis("left").setTickSpacing(major=tick_step, minor=tick_step / 2)
            self._section_tick_step[id(plot)] = tick_step

    def update_trend(self, values: list[float],
                     values_bx: Optional[list[float]] = None) -> None:
        item = self._trend_item_for(self._trend_plot, (76, 175, 80))
        if values:
            item.setData(list(range(len(values))), values)
            item.setVisible(True)
            self._fit_trend(self._trend_plot, values)
        else:
            item.setData([], [])
            item.setVisible(False)

        item_bx = self._trend_item_for(self._trend_plot_bx, (255, 152, 0))
        if values_bx:
            item_bx.setData(list(range(len(values_bx))), values_bx)
            item_bx.setVisible(True)
            self._fit_trend(self._trend_plot_bx, values_bx)
        else:
            item_bx.setData([], [])
            item_bx.setVisible(False)

    def clear(self) -> None:
        for lb_b, lb_x in self._stat_labels.values():
            lb_b.setText("—")
            lb_x.setText("—")
        for lb_b, lb_x in self._quality_labels.values():
            lb_b.setText("—")
            lb_x.setText("—")
        for raw_item, corr_item in self._section_items.values():
            raw_item.setData([], [])
            corr_item.setData([], [])
            raw_item.setVisible(False)
            corr_item.setVisible(False)
        for item in self._trend_items.values():
            item.setData([], [])
            item.setVisible(False)
        self._section_pos.blockSignals(True)
        self._section_pos.clear()
        self._section_pos.blockSignals(False)
        self._section_label_dir = -1
        self._section_tick_step.clear()
        self._x_extent = None
        self._y_extent = None
        self._current_x = np.array([])
        self._current_y = np.array([])
        self._current_grid = np.array([])
        self._current_grid_bx = np.array([])
        self._current_grid_corrected = None
        self._current_grid_corrected_bx = None
