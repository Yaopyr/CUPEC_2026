"""蝶形图视图 — 把 (BX−BX0, BZ−BZ0) 轨迹画成蝶形环，附噪声阈值圆。

口径（不要过度解读）:
  - 每条轨迹对应一条扫描行/列，行与行之间不连线；只用于展示，不参与检测。
  - 阈值圆半径 R = k × max(noise_bx, noise_bz)，只表示噪声尺度，不是裂纹边界。
  - 环的形态/大小只能定性参考，不得据此反演裂纹长度/深度。
  - 视图异常必须在内部捕获并显示提示，绝不抛给融合页（否则会拖垮 2D 结果）。

本视图只用 numpy + pyqtgraph，不依赖 OpenGL。

模块自检: PYTHONPATH=host_app python -c "import app.panels.fusion_butterfly"
"""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import ComboBox

from app.models.fusion_butterfly import ButterflyData, build_butterfly
from app.utils.logger import logger

DIRECTION_ITEMS = ["沿 X（每行一条）", "沿 Y（每列一条）"]
CIRCLE_COLOR = (30, 110, 220)
SELECTED_COLOR = (220, 60, 60)
NORMAL_WIDTH = 1.0
SELECTED_WIDTH = 2.4
# 闭合圆用 181 个点（含首尾同点），保证 max|cos| 恰为 1
CIRCLE_POINTS = 181
CBAR_WIDTH = 120
NO_RESULT_TEXT = "暂无融合结果：请先运行融合分析。"

VIRIDIS = pg.colormap.get("viridis")


def _colormap_color(cmap, t: float) -> tuple[int, int, int]:
    """按 0–1 归一化位置取色，统一转成 0–255 的 RGB 元组。"""
    rgba = np.asarray(cmap.map(np.asarray([float(np.clip(t, 0.0, 1.0))])))[0]
    values = np.asarray(rgba[:3], dtype=float)
    if values.size and float(np.max(values)) <= 1.5:
        values = values * 255.0
    return tuple(int(round(float(v))) for v in np.clip(values, 0.0, 255.0))


def _finite_max(values: np.ndarray) -> float:
    """数组有限值的绝对值最大者；没有有限值时返回 0。"""
    arr = np.asarray(values, dtype=np.float64)
    arr = np.abs(arr[np.isfinite(arr)])
    return float(np.max(arr)) if arr.size else 0.0


# ==================== 视图 ====================

class FusionButterflyView(QWidget):
    """蝶形图视图：轨迹曲线 + 噪声阈值圆 + 色标 + 信息条。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("FusionButterflyView")
        self._result = None
        self._data: ButterflyData | None = None
        self._selected_id: int | None = None
        self._curve_items: list = []
        self._selected_item = None
        self._setup_ui()

    # ==================== 对外接口 ====================

    @property
    def data(self) -> ButterflyData | None:
        """最近一次构建的蝶形数据（未刷新或无结果时为 None）。"""
        return self._data

    def set_result(self, result) -> None:
        """喂入融合结果；只保存并重绘，选中状态由上游随后 set_selected 指定。"""
        self._result = result
        self._selected_id = None
        self.refresh()

    def set_selected(self, hotspot_id) -> None:
        """选中热点：只重建曲线项做高亮（≤60 条，直接重建足够快）。"""
        self._selected_id = None if hotspot_id is None else int(hotspot_id)
        if self._data is None:
            return
        try:
            self._draw_curves(self._data)
        except Exception as e:
            logger.exception("蝶形图高亮重建失败")
            self._clear_plot()
            self._info_label.setText(f"蝶形图绘制失败：{e}（其他视图不受影响）")

    def refresh(self) -> None:
        """按当前结果与方向重算蝶形数据并重绘；任何异常都只降级为提示。"""
        try:
            self._refresh_body()
        except Exception as e:
            logger.exception("蝶形图绘制失败")
            self._data = None
            self._clear_plot()
            self._info_label.setText(f"蝶形图绘制失败：{e}（其他视图不受影响）")

    # ==================== UI ====================

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(4)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(QLabel("轨迹方向"))
        self._dir_combo = ComboBox()
        self._dir_combo.setObjectName("fusionButterflyDirCombo")
        self._dir_combo.addItems(DIRECTION_ITEMS)
        self._dir_combo.setToolTip(
            "沿 X：固定 Y 取每行一条轨迹；沿 Y：固定 X 取每列一条轨迹")
        row.addWidget(self._dir_combo)
        row.addStretch(1)
        root.addLayout(row)

        self._plot = pg.PlotWidget()
        self._plot.setObjectName("fusionButterflyPlot")
        self._plot.setBackground("w")
        self._plot.showGrid(x=True, y=True, alpha=0.3)
        self._plot.setLabel("bottom", "BX − BX0 (Gs)")
        self._plot.setLabel("left", "BZ − BZ0 (Gs)")
        # 等比例：蝶形环的形态只在 1:1 尺度下才有意义
        self._plot.setAspectLocked(True)
        self._circle = pg.PlotCurveItem(
            pen=pg.mkPen(CIRCLE_COLOR, width=1.6,
                         style=Qt.PenStyle.DashLine))
        self._circle.setVisible(False)
        self._plot.addItem(self._circle)

        middle = QHBoxLayout()
        middle.setSpacing(4)
        middle.addWidget(self._plot, 1)

        self._cbar_glw = pg.GraphicsLayoutWidget()
        self._cbar_glw.setObjectName("fusionButterflyColorBar")
        self._cbar_glw.setBackground("w")
        self._cbar_glw.setFixedWidth(CBAR_WIDTH)
        self._cbar = pg.ColorBarItem(
            values=(0.0, 1.0), colorMap=VIRIDIS, label="Y (mm)", width=16,
            interactive=False)
        dummy = pg.ImageItem()
        dummy.setImage(np.zeros((2, 2), dtype=np.float64))
        self._cbar.setImageItem(dummy)
        self._cbar_glw.addItem(self._cbar, row=0, col=0)
        middle.addWidget(self._cbar_glw, 0)
        root.addLayout(middle, 1)

        self._info_label = QLabel(NO_RESULT_TEXT)
        self._info_label.setObjectName("fusionButterflyInfoLabel")
        self._info_label.setWordWrap(True)
        self._info_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self._info_label.setStyleSheet(
            "color:#444; background:#F7F7F7; border:1px solid #E0E0E0;"
            "padding:4px 8px;")
        root.addWidget(self._info_label)

        self._dir_combo.currentIndexChanged.connect(lambda _i: self.refresh())

    # ==================== 绘制 ====================

    def _refresh_body(self) -> None:
        if self._result is None:
            self._data = None
            self._clear_plot()
            self._info_label.setText(NO_RESULT_TEXT)
            return

        along_x = self._dir_combo.currentIndex() == 0
        data = build_butterfly(self._result, along_x=along_x)
        self._data = data
        self._draw_circle(data.radius)
        self._draw_curves(data)
        self._update_colorbar(data)
        self._set_ranges(data)
        self._info_label.setText(self._info_text(data))

    def _draw_circle(self, radius: float) -> None:
        """噪声阈值圆：181 个点闭合；半径不可用（≤0）时隐藏。"""
        if radius > 0.0:
            theta = np.linspace(0.0, 2.0 * np.pi, CIRCLE_POINTS)
            self._circle.setData(radius * np.cos(theta), radius * np.sin(theta))
            self._circle.setVisible(True)
            return
        self._circle.setData([], [])
        self._circle.setVisible(False)

    def _draw_curves(self, data: ButterflyData) -> None:
        """按固定坐标着色画轨迹；选中热点的曲线最后添加以保证置顶。"""
        self._remove_curve_items()
        coords = [float(c.coord_mm) for c in data.curves]
        lo, hi = (min(coords), max(coords)) if coords else (0.0, 1.0)
        span = hi - lo

        selected = []
        for curve in data.curves:
            if (self._selected_id is not None
                    and self._selected_id in curve.hotspot_ids):
                selected.append(curve)
                continue
            t = 0.5 if span <= 0.0 else (float(curve.coord_mm) - lo) / span
            item = pg.PlotCurveItem(
                connect="finite",
                pen=pg.mkPen(_colormap_color(VIRIDIS, t), width=NORMAL_WIDTH))
            item.setData(curve.bx, curve.bz)
            self._plot.addItem(item)
            self._curve_items.append(item)

        for curve in selected:
            item = pg.PlotCurveItem(
                connect="finite",
                pen=pg.mkPen(SELECTED_COLOR, width=SELECTED_WIDTH))
            item.setData(curve.bx, curve.bz)
            self._plot.addItem(item)
            self._curve_items.append(item)
            self._selected_item = item

    def _remove_curve_items(self) -> None:
        for item in self._curve_items:
            self._plot.removeItem(item)
        self._curve_items.clear()
        self._selected_item = None

    def _clear_plot(self) -> None:
        self._remove_curve_items()
        self._circle.setData([], [])
        self._circle.setVisible(False)

    def _set_ranges(self, data: ButterflyData) -> None:
        """横纵同范围：只按曲线 |BX|、|BZ| 的最大值再留 10% 余量。

        半径不参与取范围：某通道噪声尺度异常大时（例如 R=1e6），
        圆会把所有轨迹压成原点一个点；圆超出范围被裁掉是预期行为。
        曲线没有任何有限数据时才退回用半径，再不行用 1.0。
        """
        m = 0.0
        for curve in data.curves:
            m = max(m, _finite_max(curve.bx), _finite_max(curve.bz))
        if not (np.isfinite(m) and m > 0.0):
            m = float(data.radius) if np.isfinite(data.radius) else 0.0
        if not (np.isfinite(m) and m > 0.0):
            m = 1.0
        m *= 1.1
        self._plot.setXRange(-m, m, padding=0)
        self._plot.setYRange(-m, m, padding=0)

    def _update_colorbar(self, data: ButterflyData) -> None:
        coords = [float(c.coord_mm) for c in data.curves]
        lo, hi = (min(coords), max(coords)) if coords else (0.0, 1.0)
        if not (np.isfinite(lo) and np.isfinite(hi)) or hi <= lo:
            hi = lo + 1.0
        self._cbar.setColorMap(VIRIDIS)
        self._cbar.setLevels((lo, hi))
        self._cbar.axis.setLabel("Y (mm)" if data.along_x else "X (mm)")

    def _info_text(self, data: ButterflyData) -> str:
        lines = [
            f"BX0={data.bx0:.4g} Gs，BZ0={data.bz0:.4g} Gs，"
            f"阈值圆 R={data.radius:.4g} Gs（k={data.k:.3g}）",
            f"出圈点 {data.n_outside} 个（全图）；"
            f"显示 {data.n_drawn}/{data.n_total} 条轨迹",
        ]
        if data.note:
            lines.append(data.note)
        return "\n".join(lines)
