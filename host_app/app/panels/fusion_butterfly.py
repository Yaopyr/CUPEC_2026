"""蝶形图视图 — 单条中心线按峰分段，每段缺陷一张子图。

口径（不要过度解读）:
  - 只取一条中心扫描线（自动选基准噪声最小的一行，或手动指定 Y），
    不再把所有扫描行叠加到一张图里。
  - 分段边界取相邻峰中点，不是缺陷边界；段的起止不代表裂纹范围。
  - 每段以段首若干毫米的 BX/BZ 均值作为该段局部基准，只消掉本段基线偏移，
    不改幅值，也不等同于零场标定。
  - 阈值圆半径 R = k × max(noise_bx, noise_bz)，只表示噪声尺度，不是裂纹边界；
    默认关闭，勾选后才显示。
  - 环的形态/大小只能定性参考，不得据此反演裂纹长度/深度；沿 Y 扫描时
    BX 与扫描方向垂直，环可能不闭合，这是测量几何决定的，不是缺陷特征。
  - 视图异常必须在内部捕获并显示提示，绝不抛给融合页（否则会拖垮 2D 结果）。

本视图只用 numpy + pyqtgraph，不依赖 OpenGL / matplotlib（jet 色标手写）。

模块自检: PYTHONPATH=host_app python -c "import app.panels.fusion_butterfly"
"""

from __future__ import annotations

import math

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget,
)
from qfluentwidgets import CheckBox, ComboBox, DoubleSpinBox

from app.models.fusion_butterfly import (
    ButterflyData, ButterflySegment, build_butterfly,
)
from app.utils.logger import logger

MODE_ITEMS = ["自动", "手动"]
# 每行最多 3 张子图，色标独占最后一列
PLOT_COLS = 3
# 每个子图单元固定成正方形（列宽=行高），避免窗口变窄时各列宽窄不一；
# 尺寸取到能容纳两行标题（最长约 470px）且留出坐标轴边距。
CELL = 480
# 绘图区（ViewBox）本身也固定成正方形：等比例锁定后各子图的可见范围
# 才严格是 ±common_limit，同一尺寸的环在不同子图里视觉大小一致。
VIEWBOX = 380
# 闭合圆用 181 个点（含首尾同点），保证 max|cos| 恰为 1
CIRCLE_POINTS = 181
CIRCLE_COLOR = (30, 110, 220)
CURVE_COLOR = (185, 185, 185)
CBAR_WIDTH = 16
NO_RESULT_TEXT = "暂无融合结果：请先运行融合分析。"

# 手写 jet 色标（不依赖 matplotlib），按 |B| / color_upper 取色
JET = pg.ColorMap(
    [0.0, 0.125, 0.375, 0.625, 0.875, 1.0],
    [[0, 0, 131], [0, 60, 170], [5, 255, 255],
     [255, 255, 0], [250, 0, 0], [128, 0, 0]])


# ==================== 内部工具 ====================

def _grid_y(result) -> np.ndarray:
    """鸭子类型取 grid.y；缺失或非法时返回空数组。"""
    grid = getattr(result, "grid", None)
    y = getattr(grid, "y", None)
    if y is None:
        return np.empty(0, dtype=np.float64)
    try:
        return np.asarray(y, dtype=np.float64).ravel()
    except (TypeError, ValueError):
        return np.empty(0, dtype=np.float64)


def _finite_pair_mask(rel_bx: np.ndarray, rel_bz: np.ndarray) -> np.ndarray:
    return np.isfinite(rel_bx) & np.isfinite(rel_bz)


def _endpoint(segment: ButterflySegment, first: bool
              ) -> tuple[float, float] | None:
    """段内首个/末个有限采样点；整段无有限点时返回 None。"""
    mask = _finite_pair_mask(segment.rel_bx, segment.rel_bz)
    idx = np.flatnonzero(mask)
    if idx.size == 0:
        return None
    i = int(idx[0] if first else idx[-1])
    return float(segment.rel_bx[i]), float(segment.rel_bz[i])


def _colored_points(segment: ButterflySegment, color_upper: float):
    """按 |B|/color_upper 取 jet 颜色；非有限点先过滤，避免 NaN 传给 brush。"""
    mask = _finite_pair_mask(segment.rel_bx, segment.rel_bz)
    xs = np.asarray(segment.rel_bx, dtype=np.float64)[mask]
    ys = np.asarray(segment.rel_bz, dtype=np.float64)[mask]
    mags = np.asarray(segment.magnitude, dtype=np.float64)[mask]
    if xs.size == 0:
        return xs, ys, []
    upper = float(color_upper)
    if not (math.isfinite(upper) and upper > 0.0):
        upper = 1.0
    rgba = JET.map(np.clip(mags / upper, 0.0, 1.0))
    brushes = [tuple(int(c) for c in row) for row in rgba]
    return xs, ys, brushes


def _safe_limit(value: float) -> float:
    """坐标范围兜底：非有限或 ≤0 时用 1.0。"""
    v = float(value)
    return v if math.isfinite(v) and v > 0.0 else 1.0


# ==================== 视图 ====================

class FusionButterflyView(QWidget):
    """蝶形图视图：每段缺陷一张子图（曲线 + |B| 着色散点 + 起终点 + 阈值圆）。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("FusionButterflyView")
        self._result = None
        self._data: ButterflyData | None = None
        self._selected_id: int | None = None
        self._plots: list[pg.PlotItem] = []
        self._curve_items: list[pg.PlotCurveItem] = []
        self._scatter_items: list[pg.ScatterPlotItem] = []
        self._circle_items: list[pg.PlotCurveItem] = []
        self._start_items: list[pg.ScatterPlotItem] = []
        self._end_items: list[pg.ScatterPlotItem] = []
        self._start_texts: list[pg.TextItem] = []
        self._end_texts: list[pg.TextItem] = []
        self._cbar = None
        self._cbar_dummy = None
        self._setup_ui()

    # ==================== 对外接口 ====================

    @property
    def data(self) -> ButterflyData | None:
        """最近一次构建的蝶形数据（未刷新或无结果时为 None）。"""
        return self._data

    def set_result(self, result) -> None:
        """喂入融合结果：同步 Y 轴范围后重绘。"""
        self._result = result
        self._selected_id = None
        self.refresh()

    def set_selected(self, hotspot_id) -> None:
        """v2 不再按热点联动：只记住 id，不重绘、不报错。"""
        self._selected_id = hotspot_id

    def refresh(self) -> None:
        """按当前结果与中心线设置重建蝶形数据并重绘；异常只降级为提示。"""
        try:
            self._sync_y_axis()
            self._refresh_body()
        except Exception as e:
            logger.exception("蝶形图绘制失败")
            self._data = None
            self._clear_plots()
            self._info_label.setText(
                f"蝶形图绘制失败：{e}（其他视图不受影响）")

    # ==================== UI ====================

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(4)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(QLabel("中心线"))
        self._mode_combo = ComboBox()
        self._mode_combo.setObjectName("fusionButterflyModeCombo")
        self._mode_combo.addItems(MODE_ITEMS)
        self._mode_combo.setToolTip(
            "自动：选基准噪声最小的扫描行；手动：按右侧 Y 指定一行")
        bar.addWidget(self._mode_combo)

        bar.addWidget(QLabel("Y"))
        self._y_spin = DoubleSpinBox()
        self._y_spin.setObjectName("fusionButterflyYSpin")
        self._y_spin.setDecimals(1)
        self._y_spin.setSingleStep(1.0)
        self._y_spin.setSuffix(" mm")
        self._y_spin.setSymbolVisible(False)
        self._y_spin.setRange(0.0, 0.0)
        self._y_spin.setEnabled(False)
        self._y_spin.setToolTip("手动中心线的 Y 坐标（取最近的一行）")
        bar.addWidget(self._y_spin)

        self._circle_cb = CheckBox("阈值圆")
        self._circle_cb.setObjectName("fusionButterflyCircleCheck")
        self._circle_cb.setChecked(False)
        self._circle_cb.setToolTip(
            "显示噪声阈值圆 R = k × max(噪声BX, 噪声BZ)；\n"
            "只表示噪声尺度，不是裂纹边界。默认关闭。")
        bar.addWidget(self._circle_cb)
        bar.addStretch(1)
        root.addLayout(bar)

        self._glw = pg.GraphicsLayoutWidget()
        self._glw.setObjectName("fusionButterflyPlotArea")
        self._glw.setBackground("w")
        # 子图单元尺寸固定，窗口变窄时用滚动条而不是挤压各列
        self._scroll = QScrollArea()
        self._scroll.setObjectName("fusionButterflyScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidget(self._glw)
        root.addWidget(self._scroll, 1)

        self._info_label = QLabel(NO_RESULT_TEXT)
        self._info_label.setObjectName("fusionButterflyInfoLabel")
        self._info_label.setWordWrap(True)
        self._info_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self._info_label.setStyleSheet(
            "color:#444; background:#F7F7F7; border:1px solid #E0E0E0;"
            "padding:4px 8px;")
        root.addWidget(self._info_label)

        self._mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self._y_spin.valueChanged.connect(self._on_y_changed)
        self._circle_cb.toggled.connect(lambda _checked: self._update_circles())

    # ==================== 工具栏联动 ====================

    def _on_mode_changed(self, _index: int) -> None:
        manual = self._mode_combo.currentIndex() == 1
        self._y_spin.setEnabled(manual)
        if (manual and self._data is not None
                and math.isfinite(self._data.wave_y_mm)):
            # 切到手动时以当前中心线为起点，避免跳到一个无关的 Y
            self._y_spin.blockSignals(True)
            self._y_spin.setValue(float(self._data.wave_y_mm))
            self._y_spin.blockSignals(False)
        self.refresh()

    def _on_y_changed(self, _value: float) -> None:
        if self._mode_combo.currentIndex() == 1:
            self.refresh()

    def _sync_y_axis(self) -> None:
        """Y 微调框范围取 grid.y；没有 Y 轴时连「手动」一起禁用。"""
        y = _grid_y(self._result)
        y = y[np.isfinite(y)]
        self._mode_combo.blockSignals(True)
        self._y_spin.blockSignals(True)
        if y.size == 0:
            # 没有 Y 轴就没有「手动选行」：强制回自动并禁用下拉，
            # 否则切到手动会拿 0.0 去取最近行，信息条还会写「手动」。
            self._mode_combo.setCurrentIndex(0)
            self._mode_combo.setEnabled(False)
            self._y_spin.setRange(0.0, 0.0)
            self._y_spin.setEnabled(False)
        else:
            self._mode_combo.setEnabled(True)
            lo, hi = float(np.min(y)), float(np.max(y))
            self._y_spin.setRange(lo, hi)
            if not (lo <= self._y_spin.value() <= hi):
                self._y_spin.setValue(0.5 * (lo + hi))
            self._y_spin.setEnabled(self._mode_combo.currentIndex() == 1)
        self._y_spin.blockSignals(False)
        self._mode_combo.blockSignals(False)

    # ==================== 绘制 ====================

    def _refresh_body(self) -> None:
        if self._result is None:
            self._data = None
            self._clear_plots()
            self._info_label.setText(NO_RESULT_TEXT)
            return

        manual = self._mode_combo.currentIndex() == 1
        y_mm = float(self._y_spin.value()) if (
            manual and self._y_spin.isEnabled()) else None
        data = build_butterfly(self._result, y_mm=y_mm)
        self._data = data
        self._draw(data)
        self._info_label.setText(self._info_text(data))

    def _draw(self, data: ButterflyData) -> None:
        self._clear_plots()
        if not data.segments:
            return
        rows = (len(data.segments) + PLOT_COLS - 1) // PLOT_COLS
        cols = min(len(data.segments), PLOT_COLS)
        for i, segment in enumerate(data.segments):
            row, col = divmod(i, PLOT_COLS)
            plot = self._glw.addPlot(row=row, col=col)
            self._plots.append(plot)
            self._setup_plot(plot, segment, data)
        self._add_colorbar(data, cols, rows)
        self._fix_cell_sizes(rows, cols)
        self._update_circles()

    def _setup_plot(self, plot: pg.PlotItem, segment: ButterflySegment,
                    data: ButterflyData) -> None:
        limit = _safe_limit(data.common_limit)
        plot.setTitle(
            f"{segment.label}（Y = {data.wave_y_mm:.1f} mm）"
            f"<br>(BX0,BZ0)=({segment.origin_bx:.3g},"
            f"{segment.origin_bz:.3g}) Gs")
        plot.setLabel("bottom", "Bx0（Gs）")
        plot.setLabel("left", "Bz0（Gs）")
        plot.showGrid(x=True, y=True, alpha=0.3)
        # 标题文本会撑宽列/行，让固定单元格尺寸失效
        plot.setMinimumWidth(0)
        plot.setMinimumHeight(0)
        # 等比例：蝶形环的形态只在 1:1 尺度下才有意义。
        # ViewBox 固定成正方形，可见范围才严格是 ±limit，各子图完全一致。
        plot.setAspectLocked(True)
        viewbox = plot.getViewBox()
        viewbox.setFixedWidth(VIEWBOX)
        viewbox.setFixedHeight(VIEWBOX)
        plot.setXRange(-limit, limit, padding=0)
        plot.setYRange(-limit, limit, padding=0)

        curve = pg.PlotCurveItem(
            connect="finite", pen=pg.mkPen(CURVE_COLOR, width=1.0))
        curve.setData(segment.rel_bx, segment.rel_bz)
        plot.addItem(curve)
        self._curve_items.append(curve)

        xs, ys, brushes = _colored_points(segment, data.color_upper)
        scatter = pg.ScatterPlotItem(size=5, pen=None)
        scatter.setData(xs, ys, brush=brushes)
        plot.addItem(scatter)
        self._scatter_items.append(scatter)

        circle = pg.PlotCurveItem(
            pen=pg.mkPen(CIRCLE_COLOR, width=1.4,
                         style=Qt.PenStyle.DashLine))
        self._set_circle_data(circle, data.radius)
        plot.addItem(circle)
        self._circle_items.append(circle)

        self._add_endpoints(plot, segment, limit)

    def _add_endpoints(self, plot: pg.PlotItem, segment: ButterflySegment,
                       limit: float) -> None:
        """段首/段尾各一个标记（圆=起点、方=终点）与文字说明。"""
        offset = 0.04 * limit
        specs = (
            (True, "o", "起点", 1.0, self._start_items, self._start_texts),
            (False, "s", "终点", -1.0, self._end_items, self._end_texts),
        )
        for first, symbol, text, direction, items, texts in specs:
            point = _endpoint(segment, first)
            marker = pg.ScatterPlotItem(
                symbol=symbol, size=9, brush="w", pen="k")
            if point is not None:
                marker.setData([point[0]], [point[1]])
            plot.addItem(marker)
            items.append(marker)

            label = pg.TextItem(
                text, color="k",
                anchor=(0.5, 1.0) if direction > 0 else (0.5, 0.0))
            if point is not None:
                label.setPos(point[0], point[1] + direction * offset)
            plot.addItem(label)
            texts.append(label)

    def _add_colorbar(self, data: ButterflyData, col: int, rows: int) -> None:
        """色标放在最后一列并跨满所有行，4~6 段时也占满整列高度。"""
        upper = _safe_limit(data.color_upper)
        cbar = pg.ColorBarItem(
            values=(0.0, upper), colorMap=JET, label="|B|（Gs）",
            width=CBAR_WIDTH, interactive=False)
        dummy = pg.ImageItem()
        dummy.setImage(np.zeros((2, 2), dtype=np.float64))
        cbar.setImageItem(dummy)
        self._glw.addItem(cbar, row=0, col=col, rowspan=rows)
        self._cbar = cbar
        self._cbar_dummy = dummy

    def _fix_cell_sizes(self, rows: int, cols: int) -> None:
        """把每个子图单元固定成正方形，并同步重排一次。

        只设固定宽高还不够：ViewBox 的几何要等布局激活后才更新，
        第二行起的子图会沿用旧几何、可见范围与第一行不一致。
        这里主动 activate 一次，保证（含离屏测试）所有子图范围一致。
        """
        layout = self._glw.ci.layout
        for col in range(cols):
            layout.setColumnFixedWidth(col, CELL)
        for row in range(rows):
            layout.setRowFixedHeight(row, CELL)
        layout.activate()
        # 让滚动区按整张网格的大小出滚动条，而不是挤压单元格
        size = self._glw.ci.geometry().size()
        self._glw.setMinimumSize(
            int(math.ceil(size.width())), int(math.ceil(size.height())))

    def _set_circle_data(self, item: pg.PlotCurveItem, radius: float) -> None:
        """阈值圆：181 个点闭合；半径不可用（≤0）时清空。"""
        r = float(radius)
        if math.isfinite(r) and r > 0.0:
            theta = np.linspace(0.0, 2.0 * np.pi, CIRCLE_POINTS)
            item.setData(r * np.cos(theta), r * np.sin(theta))
        else:
            item.setData([], [])

    def _update_circles(self) -> None:
        data = self._data
        visible = bool(
            self._circle_cb.isChecked() and data is not None
            and math.isfinite(data.radius) and data.radius > 0.0)
        for item in self._circle_items:
            item.setVisible(visible)

    def _clear_plots(self) -> None:
        self._plots.clear()
        self._curve_items.clear()
        self._scatter_items.clear()
        self._circle_items.clear()
        self._start_items.clear()
        self._end_items.clear()
        self._start_texts.clear()
        self._end_texts.clear()
        self._cbar = None
        self._cbar_dummy = None
        self._glw.clear()
        # 清空后不能再保留整张网格的最小尺寸，否则空图仍撑出滚动条
        self._glw.setMinimumSize(0, 0)

    def _info_text(self, data: ButterflyData) -> str:
        mode = "自动" if data.auto_selected else "手动"
        if math.isfinite(data.wave_y_mm):
            lines = [f"中心线 Y={data.wave_y_mm:.1f} mm（{mode}）"]
        else:
            # 自动选线失败时 wave_y_mm 是 NaN，不能把 "nan" 显示给用户
            lines = [f"中心线 Y=—（{mode}）"]
        lines.append(f"R={data.radius:.4g} Gs（k={data.k:.3g}）")
        lines.append(f"共 {len(data.segments)} 段")
        for segment in data.segments:
            lines.append(
                f"伤{segment.index} 峰位 X={segment.peak_x_mm:.1f} mm")
        if data.note:
            lines.append(data.note)
        return "\n".join(lines)
