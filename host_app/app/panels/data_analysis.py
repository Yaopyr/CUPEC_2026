"""可视化数据分析面板 — CSV 导入 + pyqtgraph 图表。

侧边栏 + 主内容区布局：
  左侧: AnalysisSidebar (数据源 / 基线校正 / 数据统计 / 缺陷列表)
  右侧: 一列 3 行图表卡片（散点图 / 2D 热度图 / 3D 热度图），每行 BZ/BX 双窗格、各带配置栏
  底部: 状态栏
"""

from typing import Optional
import csv
from pathlib import Path

import numpy as np

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QFileDialog, QScrollArea, QSizePolicy,
    QGraphicsEllipseItem, QGraphicsRectItem, QGraphicsPathItem,
)
from PyQt6.QtCore import Qt

import pyqtgraph as pg
from pyqtgraph.opengl import (
    GLViewWidget, GLSurfacePlotItem, GLGridItem, GLAxisItem,
)
from PyQt6.QtGui import QPainter, QVector3D, QFontMetrics, QPainterPath

from qfluentwidgets import (
    PushButton, ComboBox, BodyLabel, CardWidget, DoubleSpinBox,
    CheckBox, FluentWindow,
)

from app.notifications import notify_warning, notify_error
from app.widgets import create_card_section
from app.utils.logger import logger
from app.models.baseline import BaselineCorrector
from app.models.defect_detector import Defect, detect_defects

PLOT_SCATTER = "散点图"
PLOT_HEATMAP_2D = "2D 热度图"
PLOT_HEATMAP = "3D 热度图"

# 各图表的默认轴映射（列名不存在时回退：X→首列，其余→末列）
# 键为界面控件属性名（_sc_x/_hm_y 等），非 "x"/"y"/"z"/"color" —
# 后者会被 getattr 解析成 QWidget 的坐标方法。
# ⚠ 第二窗格控件名保持 "_x" 后缀（_sc2_x 而非 _sc_x2）：_apply_defaults 用
#   endswith("_x") 决定缺列时回退首列还是末列，命名反了会静默回退错列。
# prefer 可为候选元组：逐个尝试（新分量列不存在时精确回退到旧列，兼容旧 5 列 CSV）
_SCATTER_DEFAULTS = {"_sc_x": "X", "_sc_y": ("BZ_corrected", "B_corrected"),
                     "_sc2_x": "X",
                     "_sc2_y": ("BX_corrected", "BZ_corrected", "B_corrected")}
_HEATMAP_2D_DEFAULTS = {"_hm_x": "X", "_hm_y": "Y",
                        "_hm_c": ("BZ_corrected", "B_corrected"),
                        "_hm2_x": "X", "_hm2_y": "Y",
                        "_hm2_c": ("BX_corrected", "BZ_corrected", "B_corrected")}
_HEATMAP_3D_DEFAULTS = {"_gl_x": "X", "_gl_y": "Y",
                        "_gl_z": ("BZ_corrected", "B_corrected"),
                        "_gl_c": ("BZ_corrected", "B_corrected"),
                        "_gl2_x": "X", "_gl2_y": "Y",
                        "_gl2_z": ("BX_corrected", "BZ_corrected", "B_corrected"),
                        "_gl2_c": ("BX_corrected", "BZ_corrected", "B_corrected")}

BLUE = (25, 118, 210)
BLUE_SEMI = (25, 118, 210, 180)

SIDEBAR_WIDTH = 280

# 逐点校正的唯一坐标网格上限:外部 CSV 可能是稀疏点云,唯一 x×y 过大时不拟合,
# 直接保留原值,避免分配巨型网格导致内存爆炸
_MAX_BASELINE_GRID_CELLS = 1_000_000


# ═══════════════════════════════════════════════════════════════
# 左侧边栏
# ═══════════════════════════════════════════════════════════════

class AnalysisSidebar(QWidget):
    """数据分析左侧边栏 — 数据源 / 基线校正 / 数据统计 / 缺陷列表 4 张卡片。"""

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
        layout.addWidget(self._create_baseline_card())
        layout.addWidget(self._create_stats_card())
        layout.addWidget(self._create_defects_card())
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

    # ── 卡片 2: 基线校正 ──

    def _create_baseline_card(self) -> CardWidget:
        card, layout = create_card_section("基线校正")

        self.baseline_cb = CheckBox("启用")
        self.baseline_cb.setToolTip(
            "在本页内存中重算 BZ_corrected/BX_corrected（旧 CSV 为 B_corrected），不改写 CSV 文件")
        layout.addWidget(self.baseline_cb)

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(QLabel("阶数:"))
        self.baseline_order_combo = ComboBox()
        self.baseline_order_combo.addItems(["1", "2", "3", "4"])
        self.baseline_order_combo.setCurrentText("3")
        self.baseline_order_combo.setToolTip(
            "多项式阶数: 1=平面 2=二次曲面 3=三次曲面(默认) 4=四次曲面")
        row.addWidget(self.baseline_order_combo)
        self.baseline_robust_cb = CheckBox("鲁棒")
        self.baseline_robust_cb.setChecked(True)
        self.baseline_robust_cb.setToolTip(
            "鲁棒迭代加权: 自动识别伤信号区域并降低其对基线拟合的影响")
        row.addWidget(self.baseline_robust_cb)
        row.addStretch()
        layout.addLayout(row)
        return card

    # ── 卡片 3: 数据统计 ──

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

    # ── 卡片 4: 缺陷列表 ──

    def _create_defects_card(self) -> CardWidget:
        card, layout = create_card_section("缺陷列表")
        self._defects_label = BodyLabel("未检测")
        self._defects_label.setWordWrap(True)
        layout.addWidget(self._defects_label)
        return card

    def set_defects(self, defects_bz: Optional[list[Defect]],
                    defects_bx: Optional[list[Defect]]) -> None:
        """更新 BZ/BX 两组缺陷列表。None=该窗格未评估，[]=已评估但无缺陷。"""
        lines = ["【BZ】", *self._format_defects(defects_bz),
                 "", "【BX】", *self._format_defects(defects_bx)]
        self._defects_label.setText("\n".join(lines))

    @staticmethod
    def _format_defects(defects: Optional[list[Defect]]) -> list[str]:
        if defects is None:
            return ["未检测（标注未开启）"]
        if not defects:
            return ["未检测到缺陷"]
        lines = []
        for d in defects:
            num = chr(0x2460 + d.id - 1) if d.id <= 20 else str(d.id)  # ①..⑳
            if d.kind == "圆形孔":
                size_s = f"Ø{d.size_mm[0]:.1f}mm"
            else:
                size_s = f"{d.size_mm[0]:.1f}×{d.size_mm[1]:.1f}mm"
            lines.append(f"{num} {d.kind} {size_s}  ({d.x_mm:.1f},{d.y_mm:.1f})mm  "
                         f"FWHM {d.fwhm_mm:.1f}mm  峰值 {d.b_peak:.2f}Gs")
        return lines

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


# ═══════════════════════════════════════════════════════════════
# 主界面
# ═══════════════════════════════════════════════════════════════

class DataAnalysisInterface(QWidget):
    """数据分析页面 — 侧边栏（数据源/统计/缺陷列表）+ 右侧一列 3 行图表（每行 BZ/BX 双窗格、各带配置栏）。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("DataAnalysisInterface")

        self._csv_columns: dict[str, np.ndarray] = {}   # 磁盘 CSV 原始列(只读基准)
        self._columns: dict[str, np.ndarray] = {}       # 工作列(含页内派生校正列)
        self._file_path: str = ""
        self._defects_b: Optional[list[Defect]] = None
        self._defects_bx: Optional[list[Defect]] = None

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

        # 右侧：一列 3 行图表（散点图 / 2D 热度图 / 3D 热度图），每行 BZ/BX 双窗格、各带配置栏
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(8, 8, 8, 8)
        right_layout.setSpacing(6)

        # ── 行 1: 散点图（双窗格:左 BZ / 右 BX）──
        sc_card, sc_layout = create_card_section(PLOT_SCATTER)
        self._scatter_plot = pg.PlotWidget()
        self._scatter_plot.setBackground("w")
        self._scatter_plot.setTitle("BZ（主传感器）")
        self._scatter_plot_bx = pg.PlotWidget()
        self._scatter_plot_bx.setBackground("w")
        self._scatter_plot_bx.setTitle("BX（新传感器）")
        sc_body = QHBoxLayout()
        sc_body.setSpacing(8)
        sc_body.addWidget(self._scatter_plot, 1)

        self._sc_x = ComboBox()
        self._sc_y = ComboBox()
        sc_body.addWidget(self._create_config_panel(
            [("X 轴:", self._sc_x), ("Y 轴:", self._sc_y)],
            title="BZ（主传感器）"))

        sc_body.addWidget(self._scatter_plot_bx, 1)
        self._sc2_x = ComboBox()
        self._sc2_y = ComboBox()
        sc_body.addWidget(self._create_config_panel(
            [("X 轴:", self._sc2_x), ("Y 轴:", self._sc2_y)],
            title="BX（新传感器）"))
        sc_layout.addLayout(sc_body)
        right_layout.addWidget(sc_card, 1)

        # ── 行 2: 2D 热度图（双窗格;边界阈值共用）──
        hm_card, hm_layout = create_card_section(PLOT_HEATMAP_2D)
        self._hm_container = QWidget()
        self._hm_chart_layout = QVBoxLayout(self._hm_container)
        self._hm_chart_layout.setContentsMargins(0, 0, 0, 0)
        self._hm2_container = QWidget()
        self._hm2_chart_layout = QVBoxLayout(self._hm2_container)
        self._hm2_chart_layout.setContentsMargins(0, 0, 0, 0)
        hm_body = QHBoxLayout()
        hm_body.setSpacing(8)
        hm_body.addWidget(self._hm_container, 1)

        self._hm_x = ComboBox()
        self._hm_y = ComboBox()
        self._hm_c = ComboBox()
        self._hm_defects_cb = CheckBox("缺陷标注")  # 默认开启 → 热度图渲染即自动检测
        self._hm_defects_cb.setChecked(True)
        self._hm_boundary_cb = ComboBox()  # 边界等高线阈值: 自动/37%(缝)/53%(孔)
        self._hm_boundary_cb.addItems(["自动", "37%", "53%"])
        self._hm_boundary_cb.setCurrentText("自动")
        self._hm_boundary_cb.setToolTip("伤边界等高线阈值：自动=圆形孔用53%、裂缝/椭圆用37%")
        hm_body.addWidget(self._create_config_panel(
            [("X 轴:", self._hm_x), ("Y 轴:", self._hm_y), ("颜色:", self._hm_c),
             ("标注:", self._hm_defects_cb), ("边界:", self._hm_boundary_cb)],
            title="BZ（主传感器）"))

        # BX 窗格:独立配置(独立色阶/缺陷标注);缺陷列表按通道分组写侧边栏
        hm_body.addWidget(self._hm2_container, 1)
        self._hm2_x = ComboBox()
        self._hm2_y = ComboBox()
        self._hm2_c = ComboBox()
        self._hm2_defects_cb = CheckBox("缺陷标注")
        self._hm2_defects_cb.setChecked(True)
        hm_body.addWidget(self._create_config_panel(
            [("X 轴:", self._hm2_x), ("Y 轴:", self._hm2_y), ("颜色:", self._hm2_c),
             ("标注:", self._hm2_defects_cb)],
            title="BX（新传感器）"))
        hm_layout.addLayout(hm_body)
        right_layout.addWidget(hm_card, 1)

        # ── 行 3: 3D 热度图（双 GL 视口;"渲染 3D"一键渲两图）──
        gl_card, gl_layout = create_card_section(PLOT_HEATMAP)
        self._gl_container = QWidget()
        self._gl_chart_layout = QHBoxLayout(self._gl_container)
        self._gl_chart_layout.setContentsMargins(0, 0, 0, 0)
        self._gl_chart_layout.setSpacing(4)
        self._gl2_container = QWidget()
        self._gl2_chart_layout = QHBoxLayout(self._gl2_container)
        self._gl2_chart_layout.setContentsMargins(0, 0, 0, 0)
        self._gl2_chart_layout.setSpacing(4)
        gl_body = QHBoxLayout()
        gl_body.setSpacing(8)
        gl_body.addWidget(self._gl_container, 1)

        self._gl_x = ComboBox()
        self._gl_y = ComboBox()
        self._gl_z = ComboBox()
        self._gl_c = ComboBox()
        self._gl_cmin = DoubleSpinBox()
        self._gl_cmin.setRange(-99999, 99999)
        self._gl_cmin.setDecimals(3)
        self._gl_cmax = DoubleSpinBox()
        self._gl_cmax.setRange(-99999, 99999)
        self._gl_cmax.setDecimals(3)
        self._gl_render_btn = PushButton("渲染 3D")
        gl_body.addWidget(self._create_config_panel(
            [("X 轴:", self._gl_x), ("Y 轴:", self._gl_y),
             ("Z 轴:", self._gl_z), ("颜色:", self._gl_c),
             ("下限:", self._gl_cmin), ("上限:", self._gl_cmax)],
            footer=self._gl_render_btn, title="BZ（主传感器）"))

        # BX 窗格:独立 z/c/cmin/cmax(两分量量级不同,共用色标会冲淡其一)
        gl_body.addWidget(self._gl2_container, 1)
        self._gl2_x = ComboBox()
        self._gl2_y = ComboBox()
        self._gl2_z = ComboBox()
        self._gl2_c = ComboBox()
        self._gl2_cmin = DoubleSpinBox()
        self._gl2_cmin.setRange(-99999, 99999)
        self._gl2_cmin.setDecimals(3)
        self._gl2_cmax = DoubleSpinBox()
        self._gl2_cmax.setRange(-99999, 99999)
        self._gl2_cmax.setDecimals(3)
        gl_body.addWidget(self._create_config_panel(
            [("X 轴:", self._gl2_x), ("Y 轴:", self._gl2_y),
             ("Z 轴:", self._gl2_z), ("颜色:", self._gl2_c),
             ("下限:", self._gl2_cmin), ("上限:", self._gl2_cmax)],
            title="BX（新传感器）"))
        gl_layout.addLayout(gl_body)
        right_layout.addWidget(gl_card, 1)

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

        # ── 信号连接（用 lambda 吞掉信号参数,避免把文本/勾选态当 pane 传进渲染函数）──
        self._sidebar.import_btn.clicked.connect(self._on_import_csv)
        self._sc_x.currentTextChanged.connect(lambda _t: self._render_scatter("b"))
        self._sc_y.currentTextChanged.connect(lambda _t: self._render_scatter("b"))
        self._sc2_x.currentTextChanged.connect(lambda _t: self._render_scatter("bx"))
        self._sc2_y.currentTextChanged.connect(lambda _t: self._render_scatter("bx"))
        self._hm_x.currentTextChanged.connect(lambda _t: self._render_2d_heatmap("b"))
        self._hm_y.currentTextChanged.connect(lambda _t: self._render_2d_heatmap("b"))
        self._hm_c.currentTextChanged.connect(lambda _t: self._render_2d_heatmap("b"))
        self._hm_defects_cb.toggled.connect(lambda _t: self._render_2d_heatmap("b"))
        self._hm_boundary_cb.currentTextChanged.connect(self._on_boundary_changed)
        self._hm2_x.currentTextChanged.connect(lambda _t: self._render_2d_heatmap("bx"))
        self._hm2_y.currentTextChanged.connect(lambda _t: self._render_2d_heatmap("bx"))
        self._hm2_c.currentTextChanged.connect(lambda _t: self._render_2d_heatmap("bx"))
        self._hm2_defects_cb.toggled.connect(lambda _t: self._render_2d_heatmap("bx"))
        self._gl_z.currentTextChanged.connect(self._update_3d_thresholds)
        self._gl_c.currentTextChanged.connect(self._update_3d_thresholds)
        self._gl2_z.currentTextChanged.connect(self._update_3d_thresholds)
        self._gl2_c.currentTextChanged.connect(self._update_3d_thresholds)
        self._gl_render_btn.clicked.connect(self._render_3d_both)
        self._sidebar.stats_col_combo.currentTextChanged.connect(
            self._update_stats_card
        )
        self._sidebar.baseline_cb.toggled.connect(self._on_baseline_toggled)
        self._sidebar.baseline_order_combo.currentTextChanged.connect(
            self._on_baseline_params_changed
        )
        self._sidebar.baseline_robust_cb.toggled.connect(
            self._on_baseline_params_changed
        )

    # ── 图表行构建辅助 ──

    def _create_config_panel(self, fields: list[tuple[str, QWidget]],
                             footer: Optional[QWidget] = None,
                             title: Optional[str] = None) -> QWidget:
        """每图表的配置栏：可选通道标题 + 2 列网格（标签+控件），每行 1 个参数。"""
        panel = QWidget()
        panel.setFixedWidth(220)
        grid = QGridLayout(panel)
        grid.setContentsMargins(4, 4, 4, 4)
        grid.setSpacing(4)
        offset = 0
        if title:
            head = QLabel(title)
            font = head.font()
            font.setBold(True)
            head.setFont(font)
            grid.addWidget(head, 0, 0, 1, 2)
            offset = 1
        for i, (label_text, widget) in enumerate(fields):
            grid.addWidget(QLabel(label_text), i + offset, 0)
            grid.addWidget(widget, i + offset, 1)
        grid.setColumnStretch(1, 1)
        n_rows = len(fields) + offset
        if footer is not None:
            grid.addWidget(footer, n_rows, 0, 1, 2)
            n_rows += 1
        grid.setRowStretch(n_rows, 1)
        return panel

    @staticmethod
    def _clear_layout(layout) -> None:
        """清空布局并释放其中的控件（deleteLater）。"""
        while layout.count():
            item = layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()

    # ── CSV 导入 ──

    def _on_import_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "导入CSV数据", str(Path.home()),
            "CSV文件 (*.csv);;所有文件 (*)",
        )
        if not path:
            return
        self._load_csv(path)

    def _load_csv(self, path: str) -> bool:
        """读取 CSV 到 _csv_columns 并重建工作列;读失败时保持原状态。"""
        try:
            rows = []
            # utf-8-sig:Excel 另存的“CSV UTF-8”带 BOM，普通 utf-8 会把 \ufeff
            # 留在第一个表头里，导致 X 列找不到、基线校正静默跳过。
            with open(path, "r", encoding="utf-8-sig") as f:
                reader = csv.reader(f)
                headers = next(reader)
                headers = [h.lstrip("\ufeff").strip() for h in headers]
                for row in reader:
                    rows.append([v.strip() for v in row])
            logger.info(f"CSV loaded: {path} ({len(rows)} rows, {len(headers)} cols)")
        except Exception as e:
            notify_error(self, "导入失败", f"无法读取文件: {e}")
            logger.error(f"CSV import failed: {e}")
            return False

        if len(rows) == 0:
            notify_warning(self, "无数据", "CSV 文件中没有数据行")
            return False

        csv_columns: dict[str, np.ndarray] = {}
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
            csv_columns[h] = np.array(col_vals, dtype=np.float64)

        self._csv_columns = csv_columns
        self._file_path = path
        self._defects_b = None
        self._defects_bx = None
        self._sidebar.set_defects(None, None)

        self._rebuild_columns()
        self._populate_column_selectors(list(self._columns.keys()))
        # 下拉框重建时 blockSignals 吞掉了 currentTextChanged，必须显式刷新统计卡，
        # 否则卡片仍显示上一个文件的数字。
        self._update_stats_card()

        # 更新侧边栏文件信息
        self._sidebar.update_file_info(path, len(rows), len(headers))

        # 更新状态栏
        self._status_path_label.setText(path)
        self._status_info_label.setText(f"{len(rows)} 行 × {len(headers)} 列")

        self._update_3d_thresholds()
        self._render_scatter("b")
        self._render_scatter("bx")
        self._render_2d_heatmap("b")
        self._render_2d_heatmap("bx")
        self._render_3d_both()
        return True

    def _populate_column_selectors(self, headers: list[str]) -> None:
        for cb in (self._sc_x, self._sc_y, self._sc2_x, self._sc2_y,
                    self._hm_x, self._hm_y, self._hm_c,
                    self._hm2_x, self._hm2_y, self._hm2_c,
                    self._gl_x, self._gl_y, self._gl_z, self._gl_c,
                    self._gl2_x, self._gl2_y, self._gl2_z, self._gl2_c,
                    self._sidebar.stats_col_combo):
            cb.blockSignals(True)
            cb.clear()
            cb.addItems(headers)
            cb.blockSignals(False)

        self._apply_defaults(_SCATTER_DEFAULTS)
        self._apply_defaults(_HEATMAP_2D_DEFAULTS)
        self._apply_defaults(_HEATMAP_3D_DEFAULTS)

    def _column_index(self, headers: list[str], prefer) -> int:
        """精确列名优先，其次按去单位基础名匹配（X(mm)→X）；
        prefer 可为候选序列，逐个尝试（如 ("BZ_corrected","B_corrected") 兼容旧 CSV）；找不到返回 -1。"""
        candidates = prefer if isinstance(prefer, (tuple, list)) else (prefer,)
        for name in candidates:
            if name in self._columns:
                return headers.index(name)
            for i, h in enumerate(headers):
                if h.split("(")[0].strip() == name:
                    return i
        return -1

    def _apply_defaults(self, defaults: dict) -> None:
        """按默认轴映射设置下拉框；列不存在时回退：X→首列，其余→末列。"""
        if not self._columns:
            return

        headers = list(self._columns.keys())
        for combo_name, prefer in defaults.items():
            combo = getattr(self, combo_name)
            idx = self._column_index(headers, prefer)
            if idx < 0:
                idx = 0 if combo_name.endswith("_x") else len(headers) - 1
            combo.blockSignals(True)
            combo.setCurrentIndex(idx)
            combo.blockSignals(False)

    # ── 基线校正 ──

    def _find_header(self, base: str,
                     columns: Optional[dict] = None) -> Optional[str]:
        """按精确名或去单位基础名查找表头(B(Gs) → B)。"""
        cols = self._columns if columns is None else columns
        if base in cols:
            return base
        for h in cols:
            if h.split("(")[0].strip() == base:
                return h
        return None

    def _baseline_order(self) -> int:
        try:
            return int(self._sidebar.baseline_order_combo.currentText())
        except ValueError:
            return 3

    def _rebuild_columns(self) -> None:
        """从 CSV 原始列重建工作列;启用校正时重算 B/BX 的校正列。"""
        self._columns = dict(self._csv_columns)
        if not self._columns or not self._sidebar.baseline_cb.isChecked():
            return
        x_key = self._find_header("X", self._csv_columns)
        y_key = self._find_header("Y", self._csv_columns)
        if x_key is None or y_key is None:
            logger.warning("基线校正跳过: CSV 缺少 X/Y 列")
            return
        x = self._columns[x_key]
        y = self._columns[y_key]
        order = self._baseline_order()
        robust = self._sidebar.baseline_robust_cb.isChecked()
        corrector = BaselineCorrector(order=order, robust=robust)
        # 新格式 BZ/BZ_corrected;旧 CSV 回退 B/B_corrected
        for new_name, old_name, new_dst, old_dst in (
            ("BZ", "B", "BZ_corrected", "B_corrected"),
            ("BX", None, "BX_corrected", "BX_corrected"),
        ):
            src_key = self._find_header(new_name, self._csv_columns)
            dst_name = new_dst
            if src_key is None and old_name is not None:
                src_key = self._find_header(old_name, self._csv_columns)
                dst_name = old_dst
            if src_key is None:
                logger.warning(f"基线校正跳过 {new_dst}: CSV 缺少 {new_name} 列")
                continue
            # CSV 已有同名列则原地覆盖内存值,否则追加纯名派生列
            dst_key = self._find_header(dst_name, self._csv_columns) or dst_name
            self._columns[dst_key] = _correct_points(
                x, y, self._columns[src_key], corrector)
            logger.info(f"基线校正[{dst_key}]: order={order}, robust={robust}")

    def _on_baseline_toggled(self, _checked: bool = False) -> None:
        if not self._csv_columns:
            return
        stats_key = self._sidebar.stats_col_combo.currentText()
        self._rebuild_columns()
        # 列集合可能增减 → 重建下拉并重新应用默认映射,保证校正列被选中
        self._populate_column_selectors(list(self._columns.keys()))
        if stats_key in self._columns:
            cb = self._sidebar.stats_col_combo
            cb.blockSignals(True)
            cb.setCurrentText(stats_key)
            cb.blockSignals(False)
        self._refresh_views()

    def _on_baseline_params_changed(self, _value=None) -> None:
        if not self._csv_columns:
            return
        self._rebuild_columns()   # 列集合不变,无需重建下拉
        self._refresh_views()

    def _refresh_views(self) -> None:
        if not self._columns:
            return
        self._update_stats_card()
        self._update_3d_thresholds()
        for pane in ("b", "bx"):
            self._render_scatter(pane)
            self._render_2d_heatmap(pane)

    def _toggle_mica(self, enabled: bool) -> None:
        """启用/禁用 FluentWindow 的 Mica 半透明效果。

        GLViewWidget 的 OpenGL 合成器与 Mica 透明背景冲突，
        会导致导航栏和标题栏变黑，因此渲染 3D 时需关闭 Mica。
        """
        window = self.window()
        if isinstance(window, FluentWindow):
            try:
                window.setMicaEffectEnabled(enabled)
            except Exception:
                pass  # 部分平台/版本可能不支持

    def _update_3d_thresholds(self) -> None:
        """根据两窗格各自选择的颜色列，自动更新阈值建议值。"""
        if not self._columns:
            return

        for c_combo, lo_spin, hi_spin in (
            (self._gl_c, self._gl_cmin, self._gl_cmax),
            (self._gl2_c, self._gl2_cmin, self._gl2_cmax),
        ):
            c_key = c_combo.currentText()
            if not c_key or c_key not in self._columns:
                continue

            raw = self._columns[c_key]
            valid = raw[np.isfinite(raw)]
            if len(valid) == 0:
                continue

            lo = float(np.percentile(valid, 2))
            hi = float(np.percentile(valid, 98))
            if hi - lo < 1e-9:
                hi = lo + 1.0

            lo_spin.blockSignals(True)
            lo_spin.setValue(round(lo, 3))
            lo_spin.blockSignals(False)

            hi_spin.blockSignals(True)
            hi_spin.setValue(round(hi, 3))
            hi_spin.blockSignals(False)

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

    # ── 渲染：散点图 ──

    def _render_scatter(self, pane: str = "b") -> None:
        if not self._columns:
            return
        if pane == "bx":
            x_combo, y_combo, plot = self._sc2_x, self._sc2_y, self._scatter_plot_bx
        else:
            x_combo, y_combo, plot = self._sc_x, self._sc_y, self._scatter_plot
        x_key = x_combo.currentText()
        y_key = y_combo.currentText()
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

        plot.clear()
        plot.setLabel("bottom", x_key)
        plot.setLabel("left", y_key)
        plot.showGrid(x=True, y=True, alpha=0.3)
        plot.setAspectLocked(False)

        sp = pg.ScatterPlotItem(xv, yv, size=6, pen=None,
                                brush=pg.mkBrush(*BLUE_SEMI))
        plot.addItem(sp)
        plot.autoRange()

    # ── 渲染：2D 热度图 ──

    def _render_2d_heatmap(self, pane: str = "b") -> None:
        if not self._columns:
            return
        if pane == "bx":
            x_combo, y_combo, c_combo = self._hm2_x, self._hm2_y, self._hm2_c
            chart_layout = self._hm2_chart_layout
            defects_cb = self._hm2_defects_cb
        else:
            x_combo, y_combo, c_combo = self._hm_x, self._hm_y, self._hm_c
            chart_layout = self._hm_chart_layout
            defects_cb = self._hm_defects_cb
        x_key = x_combo.currentText()
        y_key = y_combo.currentText()
        c_key = c_combo.currentText()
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
            # 按坐标映射填格而非 reshape:外部 CSV 不保证"y 主序 x 升序"排列,
            # reshape 会在乱序输入时静默把点放错格子
            grid = np.full((len(yu), len(xu)), np.nan)
            x_idx = {v: i for i, v in enumerate(xu)}
            y_idx = {v: i for i, v in enumerate(yu)}
            for xi, yi, ci in zip(xr, yr, cv):
                grid[y_idx[yi], x_idx[xi]] = ci
            x_axis, y_axis = xu, yu
        else:
            n_x = min(200, max(30, int(np.sqrt(len(xv)))))
            n_y = min(200, max(30, n_x))
            xi = np.linspace(xv.min(), xv.max(), n_x)
            yi = np.linspace(yv.min(), yv.max(), n_y)
            grid = _interpolate_grid(xv, yv, cv, xi, yi)
            x_axis, y_axis = xi, yi

        ny, nx = grid.shape
        nan_mask = np.isnan(grid)
        # 整列 NaN(BX 未接/全程饱和)或单列/inf 时 vmin/vmax 可能是 nan/inf,
        # ColorBarItem(values=(nan/inf,...)) 会抛 ValueError;Qt 槽内未捕获异常
        # 会直接终止进程。这里先判有效值并显示空状态。
        valid_values = grid[np.isfinite(grid)]
        if valid_values.size == 0:
            self._clear_layout(chart_layout)
            hint = QLabel("该通道无有效数据（整列为 NaN 或坐标无法构成网格）")
            hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
            chart_layout.addWidget(hint)
            logger.info(f"2D heatmap[{pane}]: 无有限值,显示空状态")
            return
        grid_clean = np.where(nan_mask, 0.0, grid)
        vmin, vmax = float(valid_values.min()), float(valid_values.max())
        if vmax - vmin < 1e-9:
            vmax = vmin + 1.0

        # 统一重采样到 400×400：ImageItem 带 rect 时 Qt 以最近邻缩放
        # （SmoothPixmapTransform 对 item 自身 transform 无效），低分辨率
        # 网格呈水平色带；显示区约 230px，400 保证始终是缩小显示，
        # 大网格同步缩小避免最近邻混叠
        if grid_clean.shape != (400, 400):
            grid_clean = _resample_bilinear(grid_clean, 400, 400)
            # NaN 掩码同步重采样，供缺陷检测在 400×400 网格上排除无效点
            nan_mask = _resample_bilinear(nan_mask.astype(np.float64), 400, 400) > 0.5

        dx = float(np.mean(np.diff(x_axis))) if len(x_axis) > 1 else 1.0
        dy = float(np.mean(np.diff(y_axis))) if len(y_axis) > 1 else 1.0
        rect = (float(x_axis[0]) - dx / 2, float(y_axis[0]) - dy / 2,
                float(x_axis[-1]) - float(x_axis[0]) + dx,
                float(y_axis[-1]) - float(y_axis[0]) + dy)

        logger.info(f"2D heatmap[{pane}]: {grid_clean.shape[0]}×{grid_clean.shape[1]}"
                    f" (原始 {ny}×{nx}), values [{vmin:.3f}, {vmax:.3f}]")

        # 清空容器并重建
        self._clear_layout(chart_layout)

        glw = pg.GraphicsLayoutWidget()
        glw.setBackground("w")
        # drawImage 默认最近邻放大，低分辨率网格会呈像素块
        glw.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        plot = glw.addPlot(row=0, col=0)
        plot.setTitle("BX（新传感器）" if pane == "bx" else "BZ（主传感器）")
        plot.setLabel("bottom", x_key)
        plot.setLabel("left", y_key)
        plot.showGrid(x=True, y=True, alpha=0.3)
        plot.setAspectLocked(True)

        # 预生成 RGBA：绕过 ImageItem 的 uint8/256 级 LUT 量化（色带来源），
        # cmap.map 用 np.interp 对 LUT stop 线性插值，颜色过渡连续
        cmap = pg.colormap.get("inferno")
        normed = np.clip((grid_clean - vmin) / (vmax - vmin), 0.0, 1.0)
        rgba = cmap.map(normed).astype(np.uint8)
        img = pg.ImageItem()
        img.setOpts(axisOrder="row-major")
        # row-major 下数组行即数据 y（ImageItem 内部 (x,y)→(y,x) 变换，无翻转），
        # flipud 会令图像相对 mm 数据坐标垂直倒置，与叠加标注错位
        img.setImage(rgba, rect=rect)
        plot.addItem(img)

        # 颜色条绑定 dummy 图：ColorBarItem.setImageItem 会重设绑定图的
        # levels/LUT，把 RGBA 图按数据量纲重缩放，必须与显示图解耦
        colorbar = pg.ColorBarItem(
            values=(vmin, vmax), colorMap=cmap,
            label=c_key if c_key else "值", width=16,
        )
        dummy_img = pg.ImageItem()
        dummy_img.setImage(np.flipud(grid_clean))
        dummy_img.setLevels((vmin, vmax))
        colorbar.setImageItem(dummy_img)
        glw.addItem(colorbar, row=0, col=1)

        # ── 缺陷检测与标注（feng37/kong53 算法，跑在 400×400 重采样网格上） ──
        if defects_cb.isChecked():
            defects = detect_defects(
                grid_clean, rect, nan_mask=nan_mask,
                boundary=self._hm_boundary_cb.currentText(),
            )
            _annotate_defects(plot, defects)
            logger.info(f"缺陷检测[{pane}]: {len(defects)} 处")
            self._set_pane_defects(pane, defects)
        else:
            self._set_pane_defects(pane, None)

        plot.autoRange()

        chart_layout.addWidget(glw)

    def _set_pane_defects(self, pane: str,
                          defects: Optional[list[Defect]]) -> None:
        if pane == "bx":
            self._defects_bx = defects
        else:
            self._defects_b = defects
        self._sidebar.set_defects(self._defects_b, self._defects_bx)

    def _on_boundary_changed(self, _text: str = "") -> None:
        """边界阈值两窗格共用 → 两图都重算,避免 BX 标注/列表过期。"""
        self._render_2d_heatmap("b")
        self._render_2d_heatmap("bx")

    # ── 渲染：3D 曲面热度图（内嵌） ──

    def _render_3d_both(self) -> None:
        """"渲染 3D"按钮:一键渲染两窗格(空数据在这里只提示一次,避免双弹窗)。"""
        if not self._columns:
            notify_warning(self, "无数据", "请先导入 CSV 文件")
            return
        self._render_3d_surface("b")
        self._render_3d_surface("bx")

    def _render_3d_surface(self, pane: str = "b") -> None:
        if not self._columns:
            return
        if pane == "bx":
            x_combo, y_combo, z_combo, c_combo = (
                self._gl2_x, self._gl2_y, self._gl2_z, self._gl2_c)
            cmin_spin, cmax_spin = self._gl2_cmin, self._gl2_cmax
            chart_layout = self._gl2_chart_layout
        else:
            x_combo, y_combo, z_combo, c_combo = (
                self._gl_x, self._gl_y, self._gl_z, self._gl_c)
            cmin_spin, cmax_spin = self._gl_cmin, self._gl_cmax
            chart_layout = self._gl_chart_layout
        x_key = x_combo.currentText()
        y_key = y_combo.currentText()
        z_key = z_combo.currentText()
        c_key = c_combo.currentText()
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
            # 按坐标填格而不是 reshape:CSV 不保证 y 外层/x 升序,
            # 沿 Y 轴扫描导出的行序是 x 外层,reshape 会把整幅曲面静默错位。
            grid_shape = (len(yu), len(xu))
            z_grid = np.full(grid_shape, np.nan, dtype=np.float64)
            c_grid = np.full(grid_shape, np.nan, dtype=np.float64)
            x_pos = {v: i for i, v in enumerate(xu)}
            y_pos = {v: i for i, v in enumerate(yu)}
            for x_val, y_val, z_val, c_val in zip(xr, yr, zv, cv):
                row, col = y_pos[y_val], x_pos[x_val]
                z_grid[row, col] = z_val
                c_grid[row, col] = c_val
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
        z_valid = z_grid[np.isfinite(z_grid)]
        if z_valid.size == 0:
            self._clear_layout(chart_layout)
            hint = QLabel("该通道无有效数据（Z 列整列为 NaN）")
            hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
            chart_layout.addWidget(hint)
            logger.info(f"3D surface[{pane}]: 无有限值,显示空状态")
            return
        z_min, z_max = float(z_valid.min()), float(z_valid.max())

        # 重定心：表面 XY 居中于世界原点（底面贴 z=0），场景绕主体中心对称
        x0, y0, z0 = float(x_axis[0]), float(y_axis[0]), z_min
        x_range = float(x_axis[-1]) - float(x_axis[0])
        y_range = float(y_axis[-1]) - float(y_axis[0])
        z_surf = z_clean.T - z0

        c_nan = np.isnan(c_grid)
        c_clean = np.where(c_nan, 0.0, c_grid)
        vmin = cmin_spin.value()
        vmax = cmax_spin.value()
        if vmax - vmin < 1e-9:
            vmax = vmin + 1.0

        logger.info(f"3D surface[{pane}]: z [{z_min:.3f},{z_max:.3f}], c [{vmin:.3f},{vmax:.3f}]")

        cmap = pg.colormap.get("inferno")
        normed = np.clip((c_clean - vmin) / (vmax - vmin), 0.0, 1.0)
        colors = cmap.map(normed.T.flatten())
        colors[c_nan.T.flatten()] = (1.0, 1.0, 1.0, 0)

        # ── 清空容器并重建（内嵌）──
        self._clear_layout(chart_layout)

        # 3D 需关闭 Mica 效果，避免 GLViewWidget 的 OpenGL 合成器与
        # 透明背景冲突导致导航栏/标题栏变黑。
        # 注意：关掉后不再重新开启 — GLViewWidget 一旦在本窗口创建过，
        # Qt 的 OpenGL 合成路径就永久生效，再开 Mica 会再次黑屏。
        self._toggle_mica(False)

        glw = GLViewWidget()
        glw.setBackgroundColor((255, 255, 255, 255))

        cb_glw = pg.GraphicsLayoutWidget()
        cb_glw.setMaximumWidth(60)

        chart_layout.addWidget(glw, 1)
        chart_layout.addWidget(cb_glw, 0)

        # 3D 曲面
        surface = GLSurfacePlotItem(
            x=x_axis - x0 - x_range / 2, y=y_axis - y0 - y_range / 2, z=z_surf,
            colors=colors,
            shader="shaded",
            computeNormals=True,
            smooth=False,
        )
        glw.addItem(surface)

        gs = max(x_range, y_range)

        gl_grid = GLGridItem()
        gl_grid.setSize(gs * 1.2, gs * 1.2, 0)
        gl_grid.setSpacing(gs / 10, gs / 10, 0)
        gl_grid.translate(0, 0, 0)
        glw.addItem(gl_grid)

        axis_size = gs * 1.2
        axes = GLAxisItem(
            size=QVector3D(axis_size, axis_size,
                           max(axis_size, float(z_max - z_min) * 1.2))
        )
        axes.translate(-axis_size / 2, -axis_size / 2, 0)
        glw.addItem(axes)

        # 相机对准主体体中心
        glw.setCameraPosition(
            pos=QVector3D(0, 0, (z_max - z_min) / 2),
            distance=gs * 2.5, elevation=35, azimuth=-90,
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


# ═══════════════════════════════════════════════════════════════
# 基线校正（模块级工具函数）
# ═══════════════════════════════════════════════════════════════

def _correct_points(x: np.ndarray, y: np.ndarray, values: np.ndarray,
                    corrector: BaselineCorrector) -> np.ndarray:
    """逐点 2D 基线校正:唯一坐标网格拟合 + 每点映射回所在单元格。

    重复 (x,y) 在拟合时取均值;完成后每个输入行映射到其单元格的校正值
    (与 DataStore.get_corrected_point_values 同思路)。NaN 输入保持 NaN;
    有效点不足/拟合失败(基线全零)时原样返回,避免把重复点悄悄改成均值。
    """
    out = np.array(values, dtype=np.float64, copy=True)
    xr = np.round(x, 6)   # 与 _render_2d_heatmap 的坐标格键一致
    yr = np.round(y, 6)
    valid_xy = np.isfinite(xr) & np.isfinite(yr)
    ok = valid_xy & np.isfinite(out)
    if not ok.any():
        return out

    xu = np.unique(xr[valid_xy])
    yu = np.unique(yr[valid_xy])
    if xu.size == 0 or yu.size == 0:
        return out
    if xu.size * yu.size > _MAX_BASELINE_GRID_CELLS:
        logger.warning("基线校正跳过: 点云过于稀疏(唯一网格过大)")
        return out

    cols = np.searchsorted(xu, xr)
    rows = np.searchsorted(yu, yr)
    flat = rows[ok] * xu.size + cols[ok]
    n_cells = xu.size * yu.size
    sums = np.bincount(flat, weights=out[ok], minlength=n_cells)
    counts = np.bincount(flat, minlength=n_cells)
    grid = np.full(n_cells, np.nan)
    nz = counts > 0
    grid[nz] = sums[nz] / counts[nz]
    grid = grid.reshape(yu.size, xu.size)

    corrected, baseline, _metrics = corrector.correct_grid_2d_with_metrics(
        xu, yu, grid)
    if not np.any(baseline):
        # 有效点不足/拟合失败:校正器返回原网格 + 全零基线
        return out

    mapped = corrected.ravel()[flat]
    finite = np.isfinite(mapped)
    idx = np.flatnonzero(ok)
    out[idx[finite]] = mapped[finite]
    return out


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


def _resample_bilinear(grid: np.ndarray, ny_out: int, nx_out: int) -> np.ndarray:
    """双线性重采样到目标分辨率（索引空间；物理 rect 由调用方保持不变），支持放大与缩小。"""
    ny, nx = grid.shape
    yi = np.linspace(0, ny - 1, ny_out)
    xi = np.linspace(0, nx - 1, nx_out)
    y0 = np.floor(yi).astype(int); wy = (yi - y0)[:, None]
    x0 = np.floor(xi).astype(int); wx = xi - x0
    y1 = np.minimum(y0 + 1, ny - 1); x1 = np.minimum(x0 + 1, nx - 1)
    top = grid[y0][:, x0] * (1 - wx) + grid[y0][:, x1] * wx
    bottom = grid[y1][:, x0] * (1 - wx) + grid[y1][:, x1] * wx
    return top * (1 - wy) + bottom * wy


def _annotate_defects(plot: pg.PlotItem, defects: list[Defect]) -> None:
    """在 2D 热度图上叠加缺陷轮廓框 + 框顶序号（①..⑳，超过 20 用数字）。

    标注项随 GraphicsLayoutWidget 每次重建一起销毁，无需手动清理。
    """
    kind_color = {"圆形孔": (0, 229, 255), "裂缝": (255, 221, 0),
                  "椭圆形": (255, 0, 255)}  # 青/黄/品红, inferno 上高对比

    def add_outline(create_item) -> None:
        # 白 3px 光晕 + 彩色 1.5px 描边，空心
        for pen, width in (("w", 3), (kind_color[d.kind], 1.5)):
            item = create_item()
            item.setPen(pg.mkPen(pen, width=width))
            item.setBrush(pg.mkBrush(0, 0, 0, 0))
            plot.vb.addItem(item)

    for d in defects:
        if d.shape == "circle":
            cx, cy, r = d.shape_params
            add_outline(lambda: QGraphicsEllipseItem(cx - r, cy - r, 2 * r, 2 * r))
            num_pos = (cx, cy + r + 0.5)
        elif d.shape == "rect":
            x0, y0, w, h = d.shape_params
            add_outline(lambda: QGraphicsRectItem(x0, y0, w, h))
            num_pos = (x0 + w / 2, y0 + h + 0.5)
        else:  # polygon: 旋转椭圆采样点列，数据坐标精确，避免 Qt 旋转符号问题
            xs, ys = d.shape_params
            path = QPainterPath()
            path.moveTo(float(xs[0]), float(ys[0]))
            for x, y in zip(xs[1:], ys[1:]):
                path.lineTo(float(x), float(y))
            path.closeSubpath()
            add_outline(lambda: QGraphicsPathItem(path))
            num_pos = (float(xs.mean()), float(ys.max()) + 0.5)
        # 序号标注在框顶边上方 0.5mm（白字透明底）
        num = chr(0x2460 + d.id - 1) if d.id <= 20 else str(d.id)  # ①..⑳
        label = pg.TextItem(html=f"<b>{num}</b>", color="w", anchor=(0.5, 1))
        plot.addItem(label)
        label.setPos(*num_pos)


if __name__ == "__main__":
    # _correct_points 自检:线性漂移 + 负高斯伤;重复点/NaN/有效点不足分支
    xs = np.linspace(0, 100, 41)
    ys = np.linspace(0, 30, 21)
    XX, YY = np.meshgrid(xs, ys)
    defect = -3.0 * np.exp(-((XX - 50) ** 2 + (YY - 15) ** 2) / 8.0)
    field = 120 + 0.08 * XX - 0.05 * YY + defect
    x, y, v = XX.ravel(), YY.ravel(), field.ravel()

    out = _correct_points(x, y, v, BaselineCorrector(order=3, robust=True))
    bg = np.abs(defect.ravel()) < 0.05
    assert np.max(np.abs(out[bg])) < 0.05, np.max(np.abs(out[bg]))
    assert np.min(out) < -2.0, np.min(out)

    out2 = _correct_points(np.repeat(x, 2), np.repeat(y, 2), np.repeat(v, 2),
                           BaselineCorrector(order=3, robust=True))
    assert np.allclose(out2[::2], out, atol=1e-6)
    assert np.allclose(out2[::2], out2[1::2])

    v3 = v.copy()
    v3[0] = np.nan
    assert np.isnan(_correct_points(x, y, v3, BaselineCorrector())[0])
    assert np.allclose(
        _correct_points(x[:5], y[:5], v[:5], BaselineCorrector()), v[:5])
    print("_correct_points self-check OK")
