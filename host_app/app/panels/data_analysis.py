"""可视化数据分析面板 — CSV 导入 + pyqtgraph 图表。

侧边栏 + 主内容区布局：
  左侧: AnalysisSidebar (数据源 / 图表类型 / 轴映射 / 颜色映射 / 数据统计)
  右侧: 图表区 (QStackedWidget)
  底部: 状态栏
"""

from typing import Optional
import csv
from pathlib import Path

import numpy as np

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QFileDialog, QStackedWidget, QScrollArea, QSizePolicy,
)
from PyQt6.QtCore import Qt

import pyqtgraph as pg
from pyqtgraph.opengl import (
    GLViewWidget, GLSurfacePlotItem, GLGridItem, GLAxisItem,
)
from PyQt6.QtGui import QVector3D, QFontMetrics

from qfluentwidgets import (
    PushButton, ComboBox, BodyLabel, CardWidget, DoubleSpinBox,
    FluentWindow,
)

from app.notifications import notify_warning, notify_error
from app.widgets import create_card_section
from app.utils.logger import logger

PLOT_SCATTER = "散点图"
PLOT_HEATMAP_2D = "2D 热度图"
PLOT_HEATMAP = "3D 热度图"
PLOT_TYPES = [PLOT_SCATTER, PLOT_HEATMAP_2D, PLOT_HEATMAP]

# 各图表类型的默认轴映射（列名不存在时回退：X→首列，其余→末列）
# 键为侧边栏控件属性名（x_col/y_col/z_col/color_col），非 "x"/"y"/"z"/"color" —
# 后者会被 getattr 解析成 QWidget 的坐标方法。
_AXIS_DEFAULTS = {
    PLOT_SCATTER: {"x_col": "X", "y_col": "B_corrected"},
    PLOT_HEATMAP_2D: {"x_col": "X", "y_col": "Y", "color_col": "B_corrected"},
    PLOT_HEATMAP: {"x_col": "X", "y_col": "Y", "z_col": "B_corrected", "color_col": "B_corrected"},
}

BLUE = (25, 118, 210)
BLUE_SEMI = (25, 118, 210, 180)

SIDEBAR_WIDTH = 280


# ═══════════════════════════════════════════════════════════════
# 左侧边栏
# ═══════════════════════════════════════════════════════════════

class AnalysisSidebar(QWidget):
    """数据分析左侧边栏 — 5 张卡片按功能分组。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedWidth(SIDEBAR_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)

        layout.addWidget(self._create_source_card())
        layout.addWidget(self._create_plot_type_card())
        layout.addWidget(self._create_axis_card())
        layout.addWidget(self._create_color_card())
        layout.addWidget(self._create_stats_card())
        layout.addStretch()

        scroll.setWidget(container)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

    # ── 卡片 1: 数据源 ──

    def _create_source_card(self) -> CardWidget:
        card, layout = create_card_section("数据源")

        self.import_btn = PushButton("导入 CSV")
        layout.addWidget(self.import_btn)

        self.file_info_label = BodyLabel("")
        self.file_info_label.setVisible(False)
        layout.addWidget(self.file_info_label)

        self.path_label = BodyLabel("")
        self.path_label.setWordWrap(True)
        self.path_label.setVisible(False)
        layout.addWidget(self.path_label)

        return card

    # ── 卡片 2: 图表类型 ──

    def _create_plot_type_card(self) -> CardWidget:
        card, layout = create_card_section("图表类型")

        self.plot_type_combo = ComboBox()
        self.plot_type_combo.addItems(PLOT_TYPES)
        layout.addWidget(self.plot_type_combo)

        return card

    # ── 卡片 3: 轴映射 ──

    def _create_axis_card(self) -> CardWidget:
        card, layout = create_card_section("轴映射")

        grid = QGridLayout()
        grid.setSpacing(4)

        grid.addWidget(QLabel("X 轴:"), 0, 0)
        self.x_col = ComboBox()
        grid.addWidget(self.x_col, 0, 1)

        grid.addWidget(QLabel("Y 轴:"), 1, 0)
        self.y_col = ComboBox()
        grid.addWidget(self.y_col, 1, 1)

        grid.addWidget(QLabel("Z 轴:"), 2, 0)
        self.z_col = ComboBox()
        self.z_col.setToolTip("仅 3D 热度图可用")
        grid.addWidget(self.z_col, 2, 1)

        grid.addWidget(QLabel("颜色:"), 3, 0)
        self.color_col = ComboBox()
        self.color_col.setToolTip("仅热度图可用")
        grid.addWidget(self.color_col, 3, 1)

        layout.addLayout(grid)
        return card

    # ── 卡片 4: 颜色映射 ──

    def _create_color_card(self) -> CardWidget:
        card, layout = create_card_section("颜色映射")

        grid = QGridLayout()
        grid.setSpacing(4)

        grid.addWidget(QLabel("下限:"), 0, 0)
        self.cmin_spin = DoubleSpinBox()
        self.cmin_spin.setRange(-99999, 99999)
        self.cmin_spin.setDecimals(3)
        self.cmin_spin.setToolTip("仅 3D 热度图可用")
        grid.addWidget(self.cmin_spin, 0, 1)

        grid.addWidget(QLabel("上限:"), 1, 0)
        self.cmax_spin = DoubleSpinBox()
        self.cmax_spin.setRange(-99999, 99999)
        self.cmax_spin.setDecimals(3)
        self.cmax_spin.setToolTip("仅 3D 热度图可用")
        grid.addWidget(self.cmax_spin, 1, 1)

        layout.addLayout(grid)

        self.render_3d_btn = PushButton("渲染 3D")
        self.render_3d_btn.setToolTip("仅 3D 热度图可用")
        layout.addWidget(self.render_3d_btn)

        return card

    # ── 卡片 5: 数据统计 ──

    def _create_stats_card(self) -> CardWidget:
        card, layout = create_card_section("数据统计")

        self.stats_col_combo = ComboBox()
        self.stats_col_combo.setPlaceholderText("选择列...")
        layout.addWidget(self.stats_col_combo)

        self._stats_grid = QGridLayout()
        self._stats_grid.setSpacing(2)
        stat_names = ["计数", "最小值", "最大值", "平均值", "标准差", "中位数"]
        self._stat_value_labels: dict[str, QLabel] = {}
        for i, name in enumerate(stat_names):
            self._stats_grid.addWidget(QLabel(name + ":"), i, 0)
            val = QLabel("—")
            val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self._stats_grid.addWidget(val, i, 1)
            self._stat_value_labels[name] = val

        layout.addLayout(self._stats_grid)
        return card

    def update_stat_values(self, values: dict[str, str]) -> None:
        """更新统计卡片中的数值。"""
        for name, label in self._stat_value_labels.items():
            label.setText(values.get(name, "—"))

    def update_file_info(self, path: str, n_rows: int, n_cols: int) -> None:
        """更新文件信息显示。"""
        self.file_info_label.setText(f"{n_rows} 行 × {n_cols} 列")
        self.file_info_label.setVisible(True)

        fm = QFontMetrics(self.path_label.font())
        elided = fm.elidedText(path, Qt.TextElideMode.ElideLeft, SIDEBAR_WIDTH - 30)
        self.path_label.setText(elided)
        self.path_label.setToolTip(path)
        self.path_label.setVisible(True)

    def set_controls_for_plot_type(self, plot_type: str) -> None:
        """根据图表类型启用/禁用相关控件（不隐藏，避免布局跳动）。"""
        is_2d_hm = plot_type == PLOT_HEATMAP_2D
        is_3d = plot_type == PLOT_HEATMAP

        self.z_col.setEnabled(is_3d)
        self.color_col.setEnabled(is_2d_hm or is_3d)
        self.cmin_spin.setEnabled(is_3d)
        self.cmax_spin.setEnabled(is_3d)
        self.render_3d_btn.setEnabled(is_3d)


# ═══════════════════════════════════════════════════════════════
# 主界面
# ═══════════════════════════════════════════════════════════════

class DataAnalysisInterface(QWidget):
    """数据分析页面 — 侧边栏 + 图表区 + 可折叠数据表。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("DataAnalysisInterface")

        self._columns: dict[str, np.ndarray] = {}
        self._file_path: str = ""

        self._setup_ui()

    # ── UI 布局 ──

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # ── 主体：侧边栏 + 右面板 ──
        content = QHBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(0)

        self._sidebar = AnalysisSidebar(self)
        content.addWidget(self._sidebar)

        # 右侧：图表 + 数据表
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(8, 8, 8, 8)
        right_layout.setSpacing(6)

        # 图表堆栈
        self._plot_stack = QStackedWidget()

        self._simple_plot = pg.PlotWidget()
        self._simple_plot.setBackground("w")
        self._plot_stack.addWidget(self._simple_plot)           # page 0: 2D 基础图表

        self._gl_container = QWidget()                          # page 1: 3D 曲面（动态替换）
        self._plot_stack.addWidget(self._gl_container)

        self._hm_container = QWidget()                          # page 2: 2D 热度图（动态替换）
        self._plot_stack.addWidget(self._hm_container)

        right_layout.addWidget(self._plot_stack, 1)

        content.addWidget(right, 1)
        layout.addLayout(content, 1)

        # ── 底部状态栏 ──
        status = QWidget()
        status.setFixedHeight(28)
        status.setStyleSheet(
            "background: #F5F5F5; border-top: 1px solid #E0E0E0;"
        )
        status_layout = QHBoxLayout(status)
        status_layout.setContentsMargins(8, 2, 12, 2)
        status_layout.setSpacing(8)

        self._status_path_label = QLabel("请导入 CSV 文件开始分析")
        status_layout.addWidget(self._status_path_label, 1)

        self._status_info_label = QLabel("")
        status_layout.addWidget(self._status_info_label)

        layout.addWidget(status)

        # ── 信号连接 ──
        self._sidebar.import_btn.clicked.connect(self._on_import_csv)
        self._sidebar.plot_type_combo.currentTextChanged.connect(
            self._on_plot_type_changed
        )
        self._sidebar.x_col.currentTextChanged.connect(self._on_params_changed)
        self._sidebar.y_col.currentTextChanged.connect(self._on_params_changed)
        self._sidebar.z_col.currentTextChanged.connect(self._on_3d_params_changed)
        self._sidebar.color_col.currentTextChanged.connect(self._on_3d_params_changed)
        self._sidebar.cmin_spin.valueChanged.connect(self._on_3d_params_changed)
        self._sidebar.cmax_spin.valueChanged.connect(self._on_3d_params_changed)
        self._sidebar.render_3d_btn.clicked.connect(self._on_render_3d)
        self._sidebar.stats_col_combo.currentTextChanged.connect(
            self._update_stats_card
        )

    # ── CSV 导入 ──

    def _on_import_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "导入CSV数据", str(Path.home()),
            "CSV文件 (*.csv);;所有文件 (*)",
        )
        if not path:
            return

        try:
            rows = []
            with open(path, "r", encoding="utf-8") as f:
                reader = csv.reader(f)
                headers = next(reader)
                headers = [h.strip() for h in headers]
                for row in reader:
                    rows.append([v.strip() for v in row])
            logger.info(f"CSV loaded: {path} ({len(rows)} rows, {len(headers)} cols)")
        except Exception as e:
            notify_error(self, "导入失败", f"无法读取文件: {e}")
            logger.error(f"CSV import failed: {e}")
            return

        if len(rows) == 0:
            notify_warning(self, "无数据", "CSV 文件中没有数据行")
            return

        self._columns.clear()
        for ci, h in enumerate(headers):
            col_vals = []
            for row in rows:
                if ci < len(row):
                    try:
                        col_vals.append(float(row[ci]))
                    except ValueError:
                        col_vals.append(np.nan)
                else:
                    col_vals.append(np.nan)
            self._columns[h] = np.array(col_vals, dtype=np.float64)
        self._file_path = path

        self._populate_column_selectors(headers)

        # 更新侧边栏文件信息
        self._sidebar.update_file_info(path, len(rows), len(headers))

        # 更新状态栏
        self._status_path_label.setText(path)
        self._status_info_label.setText(f"{len(rows)} 行 × {len(headers)} 列")

        self._render_plot()

    def _populate_column_selectors(self, headers: list[str]) -> None:
        for cb in (self._sidebar.x_col, self._sidebar.y_col,
                    self._sidebar.z_col, self._sidebar.color_col,
                    self._sidebar.stats_col_combo):
            cb.blockSignals(True)
            cb.clear()
            cb.addItems(headers)
            cb.blockSignals(False)

        self._sidebar.plot_type_combo.setCurrentText(PLOT_SCATTER)
        self._on_plot_type_changed(PLOT_SCATTER)
        # 图表类型未变化时 setCurrentText 不触发信号，需显式应用默认映射
        self._apply_axis_defaults()

    def _column_index(self, headers: list[str], prefer: str) -> int:
        """精确列名优先，其次按去单位基础名匹配（X(mm)→X）；找不到返回 -1。"""
        if prefer in self._columns:
            return headers.index(prefer)
        for i, h in enumerate(headers):
            if h.split("(")[0].strip() == prefer:
                return i
        return -1

    def _apply_axis_defaults(self) -> None:
        """按当前图表类型设置默认轴映射；列不存在时回退：X→首列，其余→末列。"""
        if not self._columns:
            return

        headers = list(self._columns.keys())
        defaults = _AXIS_DEFAULTS[self._sidebar.plot_type_combo.currentText()]
        for combo_name, prefer in defaults.items():
            combo = getattr(self._sidebar, combo_name)
            idx = self._column_index(headers, prefer)
            if idx < 0:
                idx = 0 if combo_name == "x_col" else len(headers) - 1
            combo.blockSignals(True)
            combo.setCurrentIndex(idx)
            combo.blockSignals(False)

    # ── 图表类型切换 ──

    def _on_params_changed(self, _text: str = "") -> None:
        """2D 图表参数变更自动重新渲染（含 2D 热度图）。3D 不自动渲染。"""
        if self._sidebar.plot_type_combo.currentText() == PLOT_HEATMAP:
            return
        self._render_plot()

    def _on_3d_params_changed(self, _value=None) -> None:
        """3D 参数变更：自动更新颜色阈值建议值，但不自动渲染。"""
        self._update_3d_thresholds()

    def _on_plot_type_changed(self, plot_type: str) -> None:
        self._sidebar.set_controls_for_plot_type(plot_type)

        # 切换到该图表类型时应用其默认轴映射
        if self._columns:
            self._apply_axis_defaults()

        # 3D 模式需关闭 Mica 效果，避免 GLViewWidget 的 OpenGL
        # 合成器与透明背景冲突导致导航栏/标题栏变黑。
        # 注意：关掉后不再重新开启 — GLViewWidget 一旦在本窗口创建过，
        # Qt 的 OpenGL 合成路径就永久生效，再开 Mica 会再次黑屏。
        if plot_type == PLOT_HEATMAP:
            self._toggle_mica(False)

        if plot_type != PLOT_HEATMAP:
            self._render_plot()
        elif self._columns:
            self._update_3d_thresholds()
            self._plot_stack.setCurrentIndex(1)

    def _on_render_3d(self) -> None:
        """渲染按钮回调。"""
        if not self._columns:
            notify_warning(self, "无数据", "请先导入 CSV 文件")
            return
        self._render_plot()

    def _toggle_mica(self, enabled: bool) -> None:
        """启用/禁用 FluentWindow 的 Mica 半透明效果。

        GLViewWidget 的 OpenGL 合成器与 Mica 透明背景冲突，
        会导致导航栏和标题栏变黑，因此进入 3D 模式时需关闭 Mica。
        """
        window = self.window()
        if isinstance(window, FluentWindow):
            try:
                window.setMicaEffectEnabled(enabled)
            except Exception:
                pass  # 部分平台/版本可能不支持

    def _update_3d_thresholds(self) -> None:
        """根据当前选择的颜色列，自动更新阈值建议值。"""
        if not self._columns:
            return

        c_key = self._sidebar.color_col.currentText()
        if not c_key or c_key not in self._columns:
            return

        raw = self._columns[c_key]
        valid = raw[np.isfinite(raw)]
        if len(valid) == 0:
            return

        lo = float(np.percentile(valid, 2))
        hi = float(np.percentile(valid, 98))
        if hi - lo < 1e-9:
            hi = lo + 1.0

        self._sidebar.cmin_spin.blockSignals(True)
        self._sidebar.cmin_spin.setValue(round(lo, 3))
        self._sidebar.cmin_spin.blockSignals(False)

        self._sidebar.cmax_spin.blockSignals(True)
        self._sidebar.cmax_spin.setValue(round(hi, 3))
        self._sidebar.cmax_spin.blockSignals(False)

    # ── 统计卡片 ──

    def _update_stats_card(self, _text: str = "") -> None:
        """计算选中列的统计值并更新侧边栏统计卡片。"""
        if not self._columns:
            return

        col_name = self._sidebar.stats_col_combo.currentText()
        if not col_name or col_name not in self._columns:
            return

        data = self._columns[col_name]
        valid = data[np.isfinite(data)]

        if len(valid) == 0:
            self._sidebar.update_stat_values({})
            return

        self._sidebar.update_stat_values({
            "计数": str(len(valid)),
            "最小值": f"{float(np.min(valid)):.4f}",
            "最大值": f"{float(np.max(valid)):.4f}",
            "平均值": f"{float(np.mean(valid)):.4f}",
            "标准差": f"{float(np.std(valid)):.4f}",
            "中位数": f"{float(np.median(valid)):.4f}",
        })

    # ── 渲染调度 ──

    def _render_plot(self) -> None:
        if not self._columns:
            return

        plot_type = self._sidebar.plot_type_combo.currentText()
        x_key = self._sidebar.x_col.currentText()
        y_key = self._sidebar.y_col.currentText()
        z_key = self._sidebar.z_col.currentText()
        c_key = self._sidebar.color_col.currentText()

        if not x_key or not y_key:
            return
        if x_key not in self._columns or y_key not in self._columns:
            return

        x = self._columns[x_key]
        y = self._columns[y_key]
        valid = ~np.isnan(x) & ~np.isnan(y)
        xv, yv = x[valid], y[valid]

        if len(xv) == 0:
            return

        if plot_type == PLOT_HEATMAP:
            self._render_3d_surface(xv, yv, z_key, c_key, valid, x_key, y_key)
        elif plot_type == PLOT_HEATMAP_2D:
            self._render_2d_heatmap(xv, yv, c_key, valid, x_key, y_key)
        else:
            self._render_scatter(xv, yv, x_key, y_key)

        # 更新统计卡片（渲染使用的 Y 列）
        if self._sidebar.stats_col_combo.currentText() == y_key:
            self._update_stats_card()

    # ── 2D 基础图表 ──

    def _render_scatter(self, xv: np.ndarray, yv: np.ndarray,
                         x_key: str, y_key: str) -> None:
        self._plot_stack.setCurrentIndex(0)
        plot = self._simple_plot
        plot.clear()
        plot.setLabel("bottom", x_key)
        plot.setLabel("left", y_key)
        plot.showGrid(x=True, y=True, alpha=0.3)
        plot.setAspectLocked(False)

        sp = pg.ScatterPlotItem(xv, yv, size=6, pen=None,
                                brush=pg.mkBrush(*BLUE_SEMI))
        plot.addItem(sp)
        plot.autoRange()

    # ── 2D 热度图 ──

    def _render_2d_heatmap(self, xv: np.ndarray, yv: np.ndarray,
                            c_key: str, valid: np.ndarray,
                            x_key: str, y_key: str) -> None:
        if c_key and c_key in self._columns:
            cv = self._columns[c_key][valid]
        else:
            cv = yv.copy()

        xr = np.round(xv, 6)
        yr = np.round(yv, 6)
        xu = np.unique(xr)
        yu = np.unique(yr)
        is_grid = (len(xu) * len(yu) == len(xv) and len(xu) > 1 and len(yu) > 1)

        if is_grid:
            grid = cv.reshape(len(yu), len(xu))
            x_axis, y_axis = xu, yu
        else:
            n_x = min(200, max(30, int(np.sqrt(len(xv)))))
            n_y = min(200, max(30, n_x))
            xi = np.linspace(xv.min(), xv.max(), n_x)
            yi = np.linspace(yv.min(), yv.max(), n_y)
            grid = _interpolate_grid(xv, yv, cv, xi, yi)
            x_axis, y_axis = xi, yi

        ny, nx = grid.shape
        grid_clean = np.where(np.isnan(grid), 0.0, grid)
        vmin, vmax = float(np.nanmin(grid)), float(np.nanmax(grid))
        if vmax - vmin < 1e-9:
            vmax = vmin + 1.0

        dx = float(np.mean(np.diff(x_axis))) if len(x_axis) > 1 else 1.0
        dy = float(np.mean(np.diff(y_axis))) if len(y_axis) > 1 else 1.0
        rect = (float(x_axis[0]) - dx / 2, float(y_axis[0]) - dy / 2,
                float(x_axis[-1]) - float(x_axis[0]) + dx,
                float(y_axis[-1]) - float(y_axis[0]) + dy)

        logger.info(f"2D heatmap: {ny}×{nx}, values [{vmin:.3f}, {vmax:.3f}]")

        # 替换 page 2
        old = self._plot_stack.widget(2)
        if old is not None:
            old.deleteLater()

        glw = pg.GraphicsLayoutWidget()
        glw.setBackground("w")

        plot = glw.addPlot(row=0, col=0)
        plot.setLabel("bottom", x_key)
        plot.setLabel("left", y_key)
        plot.showGrid(x=True, y=True, alpha=0.3)
        plot.setAspectLocked(True)

        img = pg.ImageItem()
        img.setOpts(axisOrder="row-major")
        img.setImage(np.flipud(grid_clean), rect=rect)
        img.setColorMap(pg.colormap.get("inferno"))
        img.setLevels((vmin, vmax))
        plot.addItem(img)

        colorbar = pg.ColorBarItem(
            values=(vmin, vmax), colorMap=pg.colormap.get("inferno"),
            label=c_key if c_key else "值", width=16,
        )
        colorbar.setImageItem(img)
        glw.addItem(colorbar, row=0, col=1)

        plot.autoRange()

        self._plot_stack.insertWidget(2, glw)
        self._plot_stack.setCurrentIndex(2)

    # ── 3D 曲面热度图（内嵌） ──

    def _render_3d_surface(self, xv: np.ndarray, yv: np.ndarray,
                            z_key: str, c_key: str, valid: np.ndarray,
                            x_key: str, y_key: str) -> None:
        if z_key and z_key in self._columns:
            zv = self._columns[z_key][valid]
        else:
            zv = yv.copy()

        if c_key and c_key in self._columns:
            cv = self._columns[c_key][valid]
        else:
            cv = zv.copy()

        xr = np.round(xv, 6)
        yr = np.round(yv, 6)
        xu = np.unique(xr)
        yu = np.unique(yr)
        is_grid = (len(xu) * len(yu) == len(xv) and len(xu) > 1 and len(yu) > 1)

        if is_grid:
            z_grid = zv.reshape(len(yu), len(xu))
            c_grid = cv.reshape(len(yu), len(xu))
            x_axis, y_axis = xu, yu
        else:
            n_x = min(100, max(30, int(np.sqrt(len(xv)))))
            n_y = min(100, max(30, n_x))
            xi = np.linspace(xv.min(), xv.max(), n_x)
            yi = np.linspace(yv.min(), yv.max(), n_y)
            z_grid = _interpolate_grid(xv, yv, zv, xi, yi)
            c_grid = _interpolate_grid(xv, yv, cv, xi, yi)
            x_axis, y_axis = xi, yi

        z_nan = np.isnan(z_grid)
        z_clean = np.where(z_nan, 0.0, z_grid)
        z_surf = z_clean.T

        z_min, z_max = float(np.nanmin(z_grid)), float(np.nanmax(z_grid))

        c_nan = np.isnan(c_grid)
        c_clean = np.where(c_nan, 0.0, c_grid)
        vmin = self._sidebar.cmin_spin.value()
        vmax = self._sidebar.cmax_spin.value()
        if vmax - vmin < 1e-9:
            vmax = vmin + 1.0

        logger.info(f"3D surface: z [{z_min:.3f},{z_max:.3f}], c [{vmin:.3f},{vmax:.3f}]")

        cmap = pg.colormap.get("inferno")
        normed = np.clip((c_clean - vmin) / (vmax - vmin), 0.0, 1.0)
        colors = cmap.map(normed.T.flatten())
        colors[c_nan.T.flatten()] = (1.0, 1.0, 1.0, 0)

        # ── 替换 page 1（内嵌）──
        old = self._plot_stack.widget(1)
        if old is not None:
            old.deleteLater()

        # 防御：确保 GLViewWidget 创建前 Mica 已关闭
        self._toggle_mica(False)

        container = QWidget()
        container_layout = QHBoxLayout(container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(4)

        glw = GLViewWidget()
        glw.setBackgroundColor((255, 255, 255, 255))

        cb_glw = pg.GraphicsLayoutWidget()
        cb_glw.setMaximumWidth(60)

        container_layout.addWidget(glw, 1)
        container_layout.addWidget(cb_glw, 0)

        # 3D 曲面
        surface = GLSurfacePlotItem(
            x=x_axis, y=y_axis, z=z_surf,
            colors=colors,
            shader="shaded",
            computeNormals=True,
            smooth=False,
        )
        glw.addItem(surface)

        x_range = float(x_axis[-1]) - float(x_axis[0])
        y_range = float(y_axis[-1]) - float(y_axis[0])
        gs = max(x_range, y_range)

        gl_grid = GLGridItem()
        gl_grid.setSize(gs * 1.2, gs * 1.2, 0)
        gl_grid.setSpacing(gs / 10, gs / 10, 0)
        gl_grid.translate(float(x_axis[0]) + x_range / 2,
                          float(y_axis[0]) + y_range / 2, float(z_min))
        glw.addItem(gl_grid)

        axis_size = gs * 1.2
        axes = GLAxisItem(
            size=QVector3D(axis_size, axis_size,
                           max(axis_size, float(z_max - z_min) * 1.2))
        )
        axes.translate(float(x_axis[0]), float(y_axis[0]), float(z_min))
        glw.addItem(axes)

        # 相机对准轴线交汇点（与 axes.translate 目标一致），保证轴示意图居中
        glw.setCameraPosition(
            pos=QVector3D(float(x_axis[0]), float(y_axis[0]), float(z_min)),
            distance=gs * 2.5, elevation=35, azimuth=45,
        )

        # 颜色条
        dummy_img = pg.ImageItem()
        dummy_img.setImage(np.flipud(c_clean))
        dummy_img.setLevels((vmin, vmax))
        colorbar = pg.ColorBarItem(
            values=(vmin, vmax), colorMap=pg.colormap.get("inferno"),
            label=c_key if c_key else "值", width=16,
        )
        colorbar.setImageItem(dummy_img)
        cb_glw.addItem(colorbar)

        self._plot_stack.insertWidget(1, container)
        self._plot_stack.setCurrentIndex(1)


# ═══════════════════════════════════════════════════════════════
# IDW 插值（模块级工具函数）
# ═══════════════════════════════════════════════════════════════

def _interpolate_grid(x: np.ndarray, y: np.ndarray, z: np.ndarray,
                      xi: np.ndarray, yi: np.ndarray) -> np.ndarray:
    """散乱点 → 规则网格的 IDW（反距离加权）插值。纯 numpy。"""
    ny, nx = len(yi), len(xi)
    result = np.full((ny, nx), np.nan, dtype=np.float64)

    for j, y0 in enumerate(yi):
        for i, x0 in enumerate(xi):
            d2 = (x - x0) ** 2 + (y - y0) ** 2
            idx = np.argpartition(d2, min(4, len(d2) - 1))[:4]
            nearest_z = z[idx]
            nearest_d2 = d2[idx]

            max_dist2 = ((xi[1] - xi[0]) * 2) ** 2 if len(xi) > 1 else 1.0
            close = nearest_d2 < max_dist2
            if not np.any(close):
                continue

            nz = nearest_z[close]
            nd2 = nearest_d2[close]
            if np.any(nd2 < 1e-20):
                result[j, i] = nz[nd2 < 1e-20][0]
            else:
                weights = 1.0 / nd2
                result[j, i] = np.sum(nz * weights) / np.sum(weights)

    return result
