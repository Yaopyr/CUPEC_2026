"""融合分析页 — BX/BZ 交叉融合。

四 Tab（蝶形图 / 融合后 3D 模型 / 通道对比 / 融合总览）+ 顶部固定结论条 + 左侧参数/数据/导出。
算法口径见 app/models/fusion.py：联合异常是统计检测分数，|B_xz| 是 BZ/BX
两分量合成幅值（无 BY，不是三维矢量模），
热点面积是阈值分割出的异常区面积，通道贡献是能量占比——都不是“缺陷强度/尺寸/类型”。
热点表的 长×宽 与 深度 来自 FusionResult.geometry（信号等效尺寸 / 相对深度指数）；
深度标定由 3D 视图加载后回传本页，重跑 Stage B 让表格、导出与结论保持一致。
"""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Optional

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import Qt, QTimer, QEvent
from PyQt6.QtWidgets import (
    QApplication, QAbstractItemView, QFileDialog, QGraphicsEllipseItem,
    QGraphicsRectItem, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLayout,
    QScrollArea, QSizePolicy, QSplitter, QTabWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    BodyLabel, CheckBox, ComboBox, DoubleSpinBox, PushButton,
    PrimaryPushButton, SubtitleLabel,
)

from app.models.data_store import DataStore
from app.models.fusion import (
    MODE_JOINT, MODE_LABELS, MODE_MAG, FusionParams, FusionResult,
    analyze, export_grid_csv, export_hotspots_csv, prepare_features,
)
from app.models.fusion_geometry import DEPTH_CALIBRATED, profiles_at
from app.notifications import notify_error, notify_info, notify_success, notify_warning
from app.panels.fusion_3d import Fusion3DView, reversed_colormap
from app.panels.fusion_butterfly import FusionButterflyView
from app.utils.csv_io import read_csv_columns, resolve_field_columns
from app.utils.grid_utils import (
    grid_from_arrays, grid_rect, points_to_grid, resample_for_display,
)
from app.utils.logger import logger
from app.widgets import create_card_section

BLUE = (25, 118, 210)
ORANGE = (255, 152, 0)
INFERNO = pg.colormap.get("inferno")
# 空间热力图用反转色标：正常区（低值）亮、异常区（高值）暗
INFERNO_R = reversed_colormap(INFERNO)
# 自定义色标必须用 0-255（内置 inferno 也是这个量纲）；用 0-1 会被 astype(uint8)
# 压成 0/1，热力图看起来全黑。
DIVERGING = pg.ColorMap(
    [0.0, 0.5, 1.0],
    np.array([[33, 102, 172, 255],
              [255, 255, 255, 255],
              [178, 24, 43, 255]]))
SIDEBAR_WIDTH = 300


def _rgba(cmap, grid: np.ndarray, vmin: float, vmax: float) -> np.ndarray:
    if not np.isfinite(vmax - vmin) or vmax - vmin < 1e-12:
        vmax = vmin + 1.0
    normed = np.clip((grid - vmin) / (vmax - vmin), 0.0, 1.0)
    rgba = cmap.map(np.nan_to_num(normed, nan=0.0)).astype(np.uint8)
    rgba[~np.isfinite(grid)] = 0
    return rgba


def _nearest_index(axis: np.ndarray, value: float) -> int:
    """坐标轴上离 value 最近的格点下标（超出两端时夹到端点，空轴返回 0）。

    悬停读数用最近格：searchsorted 给的是上界，会让读数偏到右/上邻格。
    """
    arr = np.asarray(axis, dtype=np.float64).ravel()
    if arr.size == 0:
        return 0
    v = float(value)
    if not np.isfinite(v):
        return 0
    return int(np.clip(np.argmin(np.abs(arr - v)), 0, arr.size - 1))


def _make_image_plot(title: str, bar_label: str = "score", cmap=None,
                     bar_width: int = 16):
    glw = pg.GraphicsLayoutWidget()
    glw.setBackground("w")
    plot = glw.addPlot(row=0, col=0)
    plot.setTitle(title)
    plot.setLabel("bottom", "X (mm)")
    plot.setLabel("left", "Y (mm)")
    plot.showGrid(x=True, y=True, alpha=0.3)
    plot.setAspectLocked(True)
    img = pg.ImageItem()
    img.setOpts(axisOrder="row-major")
    plot.addItem(img)
    bar = pg.ColorBarItem(values=(0.0, 1.0), colorMap=cmap or INFERNO_R,
                          label=bar_label, width=bar_width)
    dummy = pg.ImageItem()
    dummy.setImage(np.zeros((2, 2), dtype=np.float64))
    bar.setImageItem(dummy)
    glw.addItem(bar, row=0, col=1)
    return glw, plot, img, bar


class FusionAnalysisInterface(QWidget):
    """BX/BZ 交叉融合分析页。"""

    def __init__(self, data_store: DataStore, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("FusionAnalysisInterface")
        self._data_store = data_store
        self._grid = None
        self._features = None
        self._result: Optional[FusionResult] = None
        self._selected_id: Optional[int] = None
        self._depth_cal = None
        self._stage_a_ms = 0.0
        self._source_label = ""
        self._file_info = ""
        self._score_overlays: list[tuple[str, object]] = []
        self._vector_overlays: list[object] = []
        self._busy = False
        self._disp = None

        self._timer_a = QTimer(self)
        self._timer_a.setSingleShot(True)
        self._timer_a.timeout.connect(self._run_stage_a)
        self._timer_b = QTimer(self)
        self._timer_b.setSingleShot(True)
        self._timer_b.timeout.connect(self._run_stage_b)

        self._setup_ui()
        self._data_store.scan_completed.connect(self._on_store_scan_completed)
        self._data_store.scan_cleared.connect(self._on_store_scan_changed)
        self._update_scan_state()
        self._set_data_enabled(False)
        self._set_result_enabled(False)

    # ==================== UI ====================

    def _setup_ui(self) -> None:
        # 整页放进滚动区：QTabWidget 的高度需求（融合总览的两张热力图 + 截面 +
        # 热点表）会经布局传导到顶层窗口，把窗口撑成竖长条；滚动区可隔断这个传导。
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._scroll = None
        self._container = None
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        container = QWidget()
        outer.addWidget(scroll)
        scroll.setWidget(container)
        self._scroll = scroll
        self._container = container
        scroll.installEventFilter(self)

        root = QVBoxLayout(container)
        # 不把布局最小尺寸写回容器，否则滚动区会按内容高度撑出滚动条
        root.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 顶部固定结论条
        concl_card, concl_layout = create_card_section("分析结论")
        row = QHBoxLayout()
        row.setSpacing(8)
        self._conclusion_label = QLabel(
            "导入 CSV 或使用当前扫描数据开始分析。")
        self._conclusion_label.setWordWrap(True)
        self._conclusion_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(self._conclusion_label, 1)
        self._copy_btn = PushButton("复制")
        self._copy_btn.setToolTip("复制结论文本到剪贴板")
        self._copy_btn.clicked.connect(self._on_copy_conclusion)
        row.addWidget(self._copy_btn, 0, Qt.AlignmentFlag.AlignTop)
        concl_layout.addLayout(row)
        root.addWidget(concl_card)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(2)
        split.addWidget(self._create_sidebar())
        split.addWidget(self._create_tabs())
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([SIDEBAR_WIDTH, 1000])
        root.addWidget(split, 1)

        self._status_label = QLabel("就绪")
        self._status_label.setStyleSheet(
            "background:#F5F5F5; border-top:1px solid #E0E0E0;"
            "padding:4px 10px; color:#555;")
        root.addWidget(self._status_label)

    def _create_sidebar(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setFixedWidth(SIDEBAR_WIDTH)

        container = QWidget()
        lay = QVBoxLayout(container)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(6)

        # 数据源 + 质量
        card, c = create_card_section("数据源 / 质量")
        self._import_btn = PrimaryPushButton("导入 CSV")
        self._import_btn.clicked.connect(self._on_import)
        c.addWidget(self._import_btn)
        self._live_btn = PushButton("使用当前扫描数据")
        self._live_btn.clicked.connect(self._on_use_live)
        self._live_btn.setToolTip("读取最近一轮扫描（只读快照，不会自动重绘）")
        c.addWidget(self._live_btn)
        self._file_label = BodyLabel("")
        self._file_label.setWordWrap(True)
        self._file_label.setVisible(False)
        c.addWidget(self._file_label)
        self._live_label = BodyLabel("")
        c.addWidget(self._live_label)
        self._quality_label = BodyLabel("")
        self._quality_label.setWordWrap(True)
        c.addWidget(self._quality_label)
        lay.addWidget(card)

        # 分析参数
        self._params_card, c = create_card_section("分析参数")
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self._baseline_cb = CheckBox("去背景")
        self._baseline_cb.setChecked(True)
        self._baseline_cb.setToolTip(
            "对 BZ/BX 各自拟合 2D 多项式曲面并相减；\n"
            "去掉磁铁/样品残余磁性造成的缓变背景。")
        grid.addWidget(self._baseline_cb, 0, 0, 1, 3)

        grid.addWidget(QLabel("阶数"), 1, 0)
        self._order_combo = ComboBox()
        self._order_combo.addItems(["1", "2", "3", "4"])
        self._order_combo.setCurrentText("3")
        self._order_combo.setToolTip("多项式阶数：1=平面 2=二次 3=三次(默认) 4=四次")
        grid.addWidget(self._order_combo, 1, 1)
        self._robust_cb = CheckBox("鲁棒")
        self._robust_cb.setChecked(True)
        self._robust_cb.setToolTip("Tukey 鲁棒加权，防止缺陷把背景拟合拉偏")
        grid.addWidget(self._robust_cb, 1, 2)

        grid.addWidget(QLabel("融合模式"), 2, 0)
        self._mode_combo = ComboBox()
        self._mode_combo.addItems(["联合异常（推荐）", "矢量幅值"])
        self._mode_combo.setToolTip(
            "联合异常：两通道各自按噪声标准化后取平方和开方，\n"
            "任一通道异常都会提高分数。\n"
            "矢量幅值：sqrt(BZ²+BX²)，去背景后的漏磁扰动幅值(Gs)。")
        grid.addWidget(self._mode_combo, 2, 1, 1, 2)

        grid.addWidget(QLabel("灵敏度 k"), 3, 0)
        self._k_spin = DoubleSpinBox()
        self._k_spin.setRange(2.0, 6.0)
        self._k_spin.setDecimals(1)
        self._k_spin.setSingleStep(0.1)
        self._k_spin.setValue(3.5)
        self._k_spin.setSymbolVisible(False)
        self._k_spin.setToolTip(
            "阈值 T = 中位数 + k×1.4826×MAD。k 越大越严格，热点越少。")
        grid.addWidget(self._k_spin, 3, 1, 1, 2)

        grid.addWidget(QLabel("最小面积"), 4, 0)
        self._min_area_spin = DoubleSpinBox()
        self._min_area_spin.setRange(0.5, 500.0)
        self._min_area_spin.setDecimals(1)
        self._min_area_spin.setSingleStep(0.5)
        self._min_area_spin.setValue(5.0)
        self._min_area_spin.setSuffix(" mm²")
        self._min_area_spin.setSymbolVisible(False)
        self._min_area_spin.setToolTip(
            "小于该面积的连通域不作为热点（默认 5mm²）。\n"
            "开启 3×3 平滑后噪声连通域会变大，建议提到 8mm² 以上。\n"
            "面积随 k/平滑/分辨率变化，不是缺陷实际尺寸。")
        grid.addWidget(self._min_area_spin, 4, 1, 1, 2)

        grid.addWidget(QLabel("边缘排除"), 5, 0)
        self._edge_spin = DoubleSpinBox()
        self._edge_spin.setRange(0.0, 10.0)
        self._edge_spin.setDecimals(1)
        self._edge_spin.setSingleStep(0.5)
        self._edge_spin.setValue(2.0)
        self._edge_spin.setSuffix(" mm")
        self._edge_spin.setSymbolVisible(False)
        self._edge_spin.setToolTip(
            "多项式拟合在边界容易振荡；默认排除扫描区四周 2mm，避免边缘伪热点。")
        grid.addWidget(self._edge_spin, 5, 1, 1, 2)

        self._advanced_cb = CheckBox("高级参数")
        self._advanced_cb.setToolTip("平滑 / 邻近热点合并")
        grid.addWidget(self._advanced_cb, 6, 0, 1, 3)
        self._advanced_widget = QWidget()
        adv = QGridLayout(self._advanced_widget)
        adv.setContentsMargins(12, 0, 0, 0)
        adv.setHorizontalSpacing(8)
        adv.setVerticalSpacing(6)
        self._smooth_cb = CheckBox("3×3 平滑")
        self._smooth_cb.setToolTip(
            "NaN 感知 3×3 均值，抑制单点噪声；会略微扩大异常区面积。默认关。")
        adv.addWidget(self._smooth_cb, 0, 0, 1, 2)
        adv.addWidget(QLabel("合并邻近"), 1, 0)
        self._merge_spin = DoubleSpinBox()
        self._merge_spin.setRange(0.0, 20.0)
        self._merge_spin.setDecimals(1)
        self._merge_spin.setSingleStep(0.5)
        self._merge_spin.setValue(0.0)
        self._merge_spin.setSuffix(" mm")
        self._merge_spin.setSymbolVisible(False)
        self._merge_spin.setToolTip(
            "0 = 不合并。开启后 bbox 间距不超过该值的分量合并为一个热点，"
            "可减少同一缺陷正/负瓣被列成两条。")
        adv.addWidget(self._merge_spin, 1, 1)
        self._advanced_widget.setVisible(False)
        grid.addWidget(self._advanced_widget, 7, 0, 1, 3)
        c.addLayout(grid)
        lay.addWidget(self._params_card)

        # 导出
        card, c = create_card_section("导出")
        self._export_grid_btn = PushButton("导出融合网格 CSV")
        self._export_grid_btn.clicked.connect(self._on_export_grid)
        c.addWidget(self._export_grid_btn)
        self._export_hot_btn = PushButton("导出热点 CSV")
        self._export_hot_btn.clicked.connect(self._on_export_hotspots)
        c.addWidget(self._export_hot_btn)
        self._export_png_btn = PushButton("导出融合图 PNG")
        self._export_png_btn.clicked.connect(self._on_export_png)
        c.addWidget(self._export_png_btn)
        lay.addWidget(card)

        lay.addStretch(1)
        scroll.setWidget(container)

        # 信号：基线参数 → Stage A；检测参数 → Stage B
        self._baseline_cb.toggled.connect(lambda _v: self._schedule_a())
        self._order_combo.currentTextChanged.connect(lambda _t: self._schedule_a())
        self._robust_cb.toggled.connect(lambda _v: self._schedule_a())
        self._mode_combo.currentIndexChanged.connect(lambda _i: self._schedule_b())
        self._k_spin.valueChanged.connect(lambda _v: self._schedule_b())
        self._min_area_spin.valueChanged.connect(lambda _v: self._schedule_b())
        self._edge_spin.valueChanged.connect(lambda _v: self._schedule_b())
        self._merge_spin.valueChanged.connect(lambda _v: self._schedule_b())
        self._smooth_cb.toggled.connect(self._on_smooth_toggled)
        self._advanced_cb.toggled.connect(self._advanced_widget.setVisible)
        return scroll

    def _create_tabs(self) -> QWidget:
        self._tabs = QTabWidget()
        self._butterfly = FusionButterflyView()
        self._tabs.addTab(self._butterfly, "蝶形图")
        self._view3d = Fusion3DView()
        self._view3d.calibration_changed.connect(self._on_calibration_changed)
        self._tabs.addTab(self._view3d, "融合后 3D 模型")
        self._tabs.addTab(self._create_compare_tab(), "通道对比")
        self._tabs.addTab(self._create_overview_tab(), "融合总览")
        return self._tabs

    def prepare_3d_gl(self) -> None:
        """在窗口显示前预创建 3D 的 GL 控件，避免显示后被撑大窗口。"""
        self._view3d.prepare_gl()

    def shutdown(self) -> None:
        """在 QApplication 退出前释放 OpenGL 资源。"""
        self._view3d.shutdown()

    def eventFilter(self, obj, event) -> bool:
        """把内容高度钉到视口高度：滚动区只用来隔断高度传导，不产生滚动条。"""
        if obj is self._scroll and event.type() == QEvent.Type.Resize:
            QTimer.singleShot(0, self._fit_container)
        return super().eventFilter(obj, event)

    def _fit_container(self) -> None:
        if self._scroll is not None and self._container is not None:
            self._container.setFixedHeight(self._scroll.viewport().height())

    def _create_overview_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(4)

        top = QSplitter(Qt.Orientation.Horizontal)
        top.setHandleWidth(2)
        self._score_glw, self._score_plot, self._score_img, self._score_bar = \
            _make_image_plot("融合分数", bar_label="score")
        self._hint_label = QLabel("导入 CSV 或使用当前扫描数据开始分析")
        self._hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint_label.setStyleSheet("color:#888; font-size:13px; background:transparent;")
        self._hint_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._score_holder = QWidget()
        hg = QGridLayout(self._score_holder)
        hg.setContentsMargins(0, 0, 0, 0)
        hg.addWidget(self._score_glw, 0, 0)
        hg.addWidget(self._hint_label, 0, 0, Qt.AlignmentFlag.AlignCenter)
        self._hint_label.raise_()
        self._vector_glw, self._vector_plot, self._vector_img, self._vector_bar = \
            _make_image_plot("|B_xz|（横=BX·平台X轴，纵=BZ·法向；X–Z 平面方向）",
                             bar_label="|B_xz| (Gs)")
        top.addWidget(self._score_holder)
        top.addWidget(self._vector_glw)
        top.setStretchFactor(0, 3)
        top.setStretchFactor(1, 2)

        self._overview_top = top

        # 截面
        sec_card, sec = create_card_section("选中热点截面")
        ctrl = QHBoxLayout()
        ctrl.setSpacing(8)
        ctrl.addWidget(QLabel("方向:"))
        self._section_dir = ComboBox()
        self._section_dir.addItems(["沿 X 截面", "沿 Y 截面"])
        self._section_dir.currentIndexChanged.connect(lambda _i: self._update_section())
        ctrl.addWidget(self._section_dir)
        self._section_info = QLabel("—")
        self._section_info.setStyleSheet("color:#555;")
        ctrl.addWidget(self._section_info, 1)
        sec.addLayout(ctrl)

        plots = QHBoxLayout()
        plots.setSpacing(6)
        self._sec_bz_plot = pg.PlotWidget()
        self._sec_bz_plot.setBackground("w")
        self._sec_bz_plot.showGrid(x=True, y=True, alpha=0.3)
        self._sec_bz_plot.setLabel("left", "BZ / BX (Gs)")
        self._sec_bz_plot.setLabel("bottom", "X (mm)")
        self._sec_bz_plot.setMinimumHeight(130)
        self._sec_bz_curve_bz = self._sec_bz_plot.plot(
            pen=pg.mkPen(BLUE, width=1.5), name="BZ")
        self._sec_bz_curve_bx = self._sec_bz_plot.plot(
            pen=pg.mkPen(ORANGE, width=1.5), name="BX")
        plots.addWidget(self._sec_bz_plot, 1)

        self._sec_score_plot = pg.PlotWidget()
        self._sec_score_plot.setBackground("w")
        self._sec_score_plot.showGrid(x=True, y=True, alpha=0.3)
        self._sec_score_plot.setLabel("left", "score")
        self._sec_score_plot.setLabel("bottom", "X (mm)")
        self._sec_score_plot.setMinimumHeight(130)
        self._sec_score_curve = self._sec_score_plot.plot(
            pen=pg.mkPen((120, 120, 120), width=1.5))
        self._sec_thr_line = pg.InfiniteLine(
            angle=0, pen=pg.mkPen((200, 60, 60), width=1,
                                  style=Qt.PenStyle.DashLine))
        self._sec_score_plot.addItem(self._sec_thr_line)
        plots.addWidget(self._sec_score_plot, 1)
        sec.addLayout(plots)

        # 热点表
        table_card, tc = create_card_section("异常热点")
        self._table = QTableWidget(0, 10)
        self._table.setHorizontalHeaderLabels(
            ["#", "X(mm)", "Y(mm)", "score", "面积(mm²)",
             "BZ 能量", "BX 能量", "通道提示", "长×宽(mm)", "深度"])
        self._table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        self._table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch)
        self._table.setMaximumHeight(210)
        tips = {
            3: "当前模式的峰值：联合异常为无量纲统计分数，矢量幅值为漏磁扰动幅值(Gs)。",
            4: "阈值分割出的异常区面积，随 k/平滑/分辨率变化，不等同缺陷实际尺寸。",
            5: "该异常区内 z_BZ² 的能量占比，不是缺陷类型。",
            6: "该异常区内 z_BX² 的能量占比，不是缺陷类型。",
            7: "该异常区哪个通道能量更强；受探头方向/提离/缺陷走向影响。",
            8: "信号等效长×宽：由阈值分割后的 score 分布估计，随 k/平滑/分辨率变化，"
               "不等同缺陷真实几何尺寸。",
            9: "深度：未加载标定时为相对指数（最强热点 100%，仅本次扫描内比较），"
               "括号内 Gs 是该热点的深度代理峰值（|BZ_corr| 或 |B_xz|，取绝对值）；"
               "加载深度标定后为估计深度(mm)，不是实测坑深。"
               "* = 超出标定范围（外推，不可信）。",
        }
        for col, tip in tips.items():
            item = self._table.horizontalHeaderItem(col)
            if item is not None:
                item.setToolTip(tip)
        self._table.itemSelectionChanged.connect(self._on_table_selected)
        tc.addWidget(self._table)

        vs = QSplitter(Qt.Orientation.Vertical)
        vs.setHandleWidth(2)
        vs.addWidget(top)
        vs.addWidget(sec_card)
        vs.addWidget(table_card)
        vs.setStretchFactor(0, 3)
        vs.setStretchFactor(1, 2)
        vs.setStretchFactor(2, 2)
        vs.setSizes([420, 200, 190])
        lay.addWidget(vs, 1)

        # 悬停读数
        self._score_proxy = pg.SignalProxy(
            self._score_plot.scene().sigMouseMoved,
            rateLimit=30, slot=self._on_score_mouse)
        return w

    def _create_compare_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(4)

        top = QSplitter(Qt.Orientation.Horizontal)
        top.setHandleWidth(2)
        self._bz_glw, self._bz_plot, self._bz_img, self._bz_bar = \
            _make_image_plot("BZ 去背景 (Gs)", bar_label="Gs", cmap=DIVERGING)
        self._bx_glw, self._bx_plot, self._bx_img, self._bx_bar = \
            _make_image_plot("BX 去背景 (Gs)", bar_label="Gs", cmap=DIVERGING)
        top.addWidget(self._bz_glw)
        top.addWidget(self._bx_glw)

        self._z_glw = pg.GraphicsLayoutWidget()
        self._z_glw.setBackground("w")
        self._z_plot = self._z_glw.addPlot(row=0, col=0)
        self._z_plot.setTitle("z_BZ – z_BX 联合分布")
        self._z_plot.setLabel("bottom", "z_BZ")
        self._z_plot.setLabel("left", "z_BX")
        self._z_plot.showGrid(x=True, y=True, alpha=0.3)
        self._z_plot.setAspectLocked(True)
        self._z_img = pg.ImageItem()
        self._z_img.setOpts(axisOrder="row-major")
        self._z_plot.addItem(self._z_img)
        self._z_bar = pg.ColorBarItem(values=(0.0, 1.0), colorMap=INFERNO,
                                      label="log 计数", width=16)
        z_dummy = pg.ImageItem()
        z_dummy.setImage(np.zeros((2, 2)))
        self._z_bar.setImageItem(z_dummy)
        self._z_glw.addItem(self._z_bar, row=0, col=1)
        self._z_circle = QGraphicsEllipseItem()
        self._z_circle.setPen(pg.mkPen((220, 60, 60), width=1.5,
                                       style=Qt.PenStyle.DashLine))
        self._z_circle.setBrush(pg.mkBrush(0, 0, 0, 0))
        self._z_plot.vb.addItem(self._z_circle)
        self._z_circle.setVisible(False)
        self._z_peaks = pg.ScatterPlotItem(
            size=11, pen=pg.mkPen("w", width=1),
            brush=pg.mkBrush(255, 200, 0, 230))
        self._z_plot.addItem(self._z_peaks)
        self._z_peak_labels: list[pg.TextItem] = []

        metrics_card, mc = create_card_section("通道统计")
        self._metrics_label = BodyLabel("")
        self._metrics_label.setWordWrap(True)
        mc.addWidget(self._metrics_label)
        mc.addStretch(1)

        bottom = QSplitter(Qt.Orientation.Horizontal)
        bottom.setHandleWidth(2)
        bottom.addWidget(self._z_glw)
        bottom.addWidget(metrics_card)
        bottom.setStretchFactor(0, 3)
        bottom.setStretchFactor(1, 2)

        vs = QSplitter(Qt.Orientation.Vertical)
        vs.setHandleWidth(2)
        vs.addWidget(top)
        vs.addWidget(bottom)
        vs.setStretchFactor(0, 1)
        vs.setStretchFactor(1, 1)
        lay.addWidget(vs, 1)
        return w

    # ==================== 参数 / 启用状态 ====================

    def _read_params(self) -> FusionParams:
        mode = MODE_JOINT if self._mode_combo.currentIndex() == 0 else MODE_MAG
        return FusionParams(
            baseline_enabled=self._baseline_cb.isChecked(),
            baseline_order=int(self._order_combo.currentText()),
            baseline_robust=self._robust_cb.isChecked(),
            mode=mode,
            smooth=self._smooth_cb.isChecked(),
            threshold_k=float(self._k_spin.value()),
            min_area_mm2=float(self._min_area_spin.value()),
            edge_mm=float(self._edge_spin.value()),
            merge_gap_mm=float(self._merge_spin.value()),
            depth_calibration=self._depth_cal,
        )

    def _set_data_enabled(self, enabled: bool) -> None:
        self._params_card.setEnabled(enabled)
        self._copy_btn.setEnabled(enabled)

    def _set_result_enabled(self, enabled: bool) -> None:
        for btn in (self._export_grid_btn, self._export_hot_btn, self._export_png_btn):
            btn.setEnabled(enabled)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        if busy:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        else:
            QApplication.restoreOverrideCursor()

    # ==================== 数据源 ====================

    def _on_import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "导入 CSV", str(Path.home()), "CSV文件 (*.csv);;所有文件 (*)")
        if not path:
            return
        self._load_csv_path(path)

    def _load_csv_path(self, path: str) -> bool:
        try:
            data = read_csv_columns(path)
            cols = resolve_field_columns(data.columns)
            if data.n_rows == 0:
                notify_warning(self, "无数据", "CSV 只有表头，没有数据行。")
                return False
            if cols["x"] is None or cols["y"] is None or cols["bz"] is None:
                notify_error(
                    self, "缺少必需列",
                    "融合分析需要 X、Y、BZ（旧列名 B）列；BX 可选。\n"
                    f"识别到的列: {', '.join(data.columns.keys())}")
                return False
            x = data.columns[cols["x"]]
            y = data.columns[cols["y"]]
            bz = data.columns[cols["bz"]]
            bx = (data.columns[cols["bx"]] if cols["bx"] is not None
                  else np.full_like(x, np.nan))
            z = data.columns[cols["z"]] if cols["z"] is not None else None
            g = points_to_grid(x, y, bz, bx, z, source=Path(path).name)
            if cols["bx"] is None:
                g.warnings.append("CSV 没有 BX 列：按 BZ 单通道分析")
            if cols["bz_is_corrected"] or cols["bx_is_corrected"]:
                self._baseline_cb.blockSignals(True)
                self._baseline_cb.setChecked(False)
                self._baseline_cb.blockSignals(False)
                self._baseline_cb.setEnabled(False)
                g.warnings.append("CSV 只有校正列，已关闭本页去背景")
            else:
                # 从“只有校正列”的 CSV 切回原始列时恢复默认“去背景”
                if not self._baseline_cb.isEnabled():
                    self._baseline_cb.blockSignals(True)
                    self._baseline_cb.setChecked(True)
                    self._baseline_cb.blockSignals(False)
                self._baseline_cb.setEnabled(True)

            self._grid = g
            self._features = None
            self._result = None
            self._source_label = Path(path).name
            self._file_info = (
                f"{Path(path).name}\n{data.n_rows} 行 × {data.n_cols} 列 · "
                f"{g.shape[0]}×{g.shape[1]} 网格")
            self._file_label.setText(self._file_info)
            self._file_label.setVisible(True)
            self._set_data_enabled(True)
            self._set_result_enabled(False)
            self._hint_label.setVisible(False)
            self._run_stage_a()
            return True
        except Exception as e:
            logger.exception("Fusion CSV import failed")
            notify_error(self, "导入失败", str(e))
            return False

    def _on_use_live(self) -> None:
        try:
            x, y, gb, gbx = self._data_store.get_heatmap_data_pair()
            if x.size < 2 or y.size < 2:
                notify_warning(
                    self, "当前扫描不可用",
                    "当前扫描不足两行/两列，无法做 2D 融合。")
                return
            g = grid_from_arrays(
                x, y, gb, gbx,
                source=f"当前扫描 ({self._data_store.scan_count} 点)")
            self._grid = g
            self._features = None
            self._result = None
            self._source_label = f"当前扫描 ({self._data_store.scan_count} 点)"
            self._file_label.setVisible(False)
            if not self._baseline_cb.isEnabled():
                self._baseline_cb.blockSignals(True)
                self._baseline_cb.setChecked(True)
                self._baseline_cb.blockSignals(False)
            self._baseline_cb.setEnabled(True)
            self._set_data_enabled(True)
            self._set_result_enabled(False)
            self._hint_label.setVisible(False)
            self._run_stage_a()
        except Exception as e:
            logger.exception("Fusion live import failed")
            notify_error(self, "读取当前扫描失败", str(e))

    # ==================== 分析 ====================

    def _schedule_a(self) -> None:
        if self._grid is None:
            return
        self._timer_a.stop()
        self._timer_a.start(300)

    def _schedule_b(self) -> None:
        if self._features is None:
            return
        self._timer_b.stop()
        self._timer_b.start(120)

    def _run_stage_a(self) -> None:
        if self._grid is None or self._busy:
            return
        p = self._read_params()
        self._set_busy(True)
        self._status_label.setText("分析中…（去背景 + 特征）")
        QApplication.processEvents()
        try:
            t_a = time.perf_counter()
            f = prepare_features(self._grid, p)
            self._stage_a_ms = (time.perf_counter() - t_a) * 1000.0
            self._features = f
            r = analyze(self._grid, p, features=f)
            self._apply_result(r)
        except Exception as e:
            logger.exception("Fusion stage A failed")
            notify_error(self, "分析失败", str(e))
        finally:
            self._set_busy(False)

    def _run_stage_b(self) -> None:
        if self._grid is None or self._features is None or self._busy:
            return
        p = self._read_params()
        fp = self._features.params
        if (p.baseline_enabled != fp.baseline_enabled
                or p.baseline_order != fp.baseline_order
                or p.baseline_robust != fp.baseline_robust):
            # 基线参数已变但 Stage A 还没跑：以 Stage A 为准
            self._run_stage_a()
            return
        self._set_busy(True)
        self._status_label.setText("重新检测…")
        QApplication.processEvents()
        try:
            r = analyze(self._grid, p, features=self._features)
            self._apply_result(r)
        except Exception as e:
            logger.exception("Fusion stage B failed")
            notify_error(self, "检测失败", str(e))
        finally:
            self._set_busy(False)

    def _on_smooth_toggled(self, checked: bool) -> None:
        if checked and self._min_area_spin.value() < 5.0:
            self._min_area_spin.blockSignals(True)
            self._min_area_spin.setValue(5.0)
            self._min_area_spin.blockSignals(False)
        self._schedule_b()

    def _on_calibration_changed(self, calibration) -> None:
        """3D 视图加载/清除深度标定 → 回写参数并重跑检测。

        FusionResult.geometry 是权威口径，所以标定变更必须重算 Stage B，
        让表格新列、热点 CSV 与结论和 3D 视图保持一致。
        """
        self._depth_cal = calibration
        if self._grid is None:
            return
        if self._busy:
            # 正好在分析中：_run_stage_a/_run_stage_b 的 busy 保护会静默跳过，
            # 本轮结束后再补跑一次，保证标定不会被吞掉。
            QTimer.singleShot(0, self._rerun_stages)
            return
        self._rerun_stages()

    def _rerun_stages(self) -> None:
        if self._features is not None:
            self._run_stage_b()
        else:
            self._run_stage_a()

    def _apply_result(self, r: FusionResult) -> None:
        self._result = r
        self._selected_id = r.hotspots[0].id if r.hotspots else None
        self._conclusion_label.setText("\n".join(r.conclusion))
        self._quality_label.setText(self._quality_text(r))
        self._status_label.setText(self._status_text(r))
        self._update_score_plot()
        self._update_vector_plot()
        self._update_compare_plots()
        self._update_table()
        self._update_section()
        try:
            self._view3d.set_result(r)
            self._view3d.set_selected(self._selected_id)
        except Exception:
            # 3D 重建失败不能拖垮分析：表格/结论/导出仍按 2D 结果可用
            logger.exception("3D 视图更新失败（2D 结果不受影响）")
        try:
            self._butterfly.set_result(r)
        except Exception:
            # 蝶形图重建失败不能吞掉后续高亮：两段各自隔离，异常绝不外抛
            logger.exception("蝶形图更新失败（2D 结果不受影响）")
        try:
            self._butterfly.set_selected(self._selected_id)
        except Exception:
            logger.exception("蝶形图选中同步失败（2D 结果不受影响）")
        self._set_result_enabled(True)

    def _quality_text(self, r: FusionResult) -> str:
        g, f = r.grid, r.features
        lines = [
            f"网格 {g.shape[0]}×{g.shape[1]} · 分辨率 {g.dx_mm:g}×{g.dy_mm:g} mm",
            f"覆盖率 BZ {g.coverage_bz * 100:.1f}% / BX {g.coverage_bx * 100:.1f}% / "
            f"双通道 {g.coverage_both * 100:.1f}%",
        ]
        for label, info in (("BZ", f.baseline_bz), ("BX", f.baseline_bx)):
            if info.applied:
                lines.append(
                    f"去背景 {label}: R²={info.r_squared:.3f}  RMS={info.rms_residual:.3g} Gs")
            else:
                lines.append(f"去背景 {label}: {info.message or '已关闭'}")
        extra = []
        if g.n_duplicate:
            extra.append(f"重复点 {g.n_duplicate}")
        if g.n_invalid:
            extra.append(f"无效坐标 {g.n_invalid}")
        if g.binned:
            extra.append("已分箱")
        if extra:
            lines.append(" · ".join(extra))
        critical = [w for w in r.warnings if any(
            k in w for k in ("BX 无有效", "BZ 无有效", "覆盖率仅", "分箱", "去背景跳过",
                             "基线可能吸收"))]
        for w in critical[:3]:
            lines.append(f"⚠ {w}")
        return "\n".join(lines)

    def _status_text(self, r: FusionResult) -> str:
        unit = " Gs" if r.mode == MODE_MAG else ""
        g = r.grid
        return (
            f"{self._source_label} | {g.shape[0]}×{g.shape[1]} | "
            f"覆盖 BZ {g.coverage_bz * 100:.1f}% / BX {g.coverage_bx * 100:.1f}% | "
            f"{MODE_LABELS.get(r.mode, r.mode)} | T={r.threshold:.3g}{unit} | "
            f"热点 {len(r.hotspots)} | "
            f"耗时 {self._stage_a_ms:.0f}+{r.elapsed_s * 1000:.0f} ms")

    # ==================== 绘图 ====================

    def _update_score_plot(self) -> None:
        r = self._result
        if r is None:
            return
        g = r.grid
        xd, yd, sd = resample_for_display(g.x, g.y, r.score, 400)
        self._disp = (xd, yd, sd)
        finite = sd[np.isfinite(sd)]
        vmax = float(np.percentile(finite, 99.5)) if finite.size else 0.0
        if np.isfinite(r.threshold):
            vmax = max(vmax, float(r.threshold) * 1.5)
        if vmax <= 0:
            vmax = 1.0
        rgba = _rgba(INFERNO_R, sd, 0.0, vmax)
        self._score_img.setImage(rgba, rect=grid_rect(xd, yd))
        try:
            self._score_bar.setLevels((0.0, vmax), update_items=False)
        except TypeError:
            self._score_bar.setLevels((0.0, vmax))
        self._score_bar.axis.setLabel(
            "|B_xz| (Gs)" if r.mode == MODE_MAG else "score")
        self._score_plot.setTitle(f"融合分数 · {MODE_LABELS.get(r.mode, r.mode)}")
        rect = grid_rect(xd, yd)
        self._score_plot.setRange(
            xRange=(rect[0], rect[0] + rect[2]),
            yRange=(rect[1], rect[1] + rect[3]), padding=0.02)
        self._rebuild_score_overlays()

    def _clear_score_overlays(self) -> None:
        for kind, item in self._score_overlays:
            try:
                if kind == "vb":
                    self._score_plot.vb.removeItem(item)
                else:
                    self._score_plot.removeItem(item)
            except Exception:
                pass
        self._score_overlays.clear()

    def _rebuild_score_overlays(self) -> None:
        self._clear_score_overlays()
        r = self._result
        if r is None:
            return
        g = r.grid
        edge = max(r.params.edge_mm, g.dx_mm)
        if edge > 0:
            rect_item = QGraphicsRectItem(
                float(g.x[0] + edge), float(g.y[0] + edge),
                float(g.x[-1] - g.x[0] - 2 * edge),
                float(g.y[-1] - g.y[0] - 2 * edge))
            rect_item.setPen(pg.mkPen((160, 160, 160), width=1,
                                      style=Qt.PenStyle.DashLine))
            rect_item.setBrush(pg.mkBrush(0, 0, 0, 0))
            self._score_plot.vb.addItem(rect_item)
            self._score_overlays.append(("vb", rect_item))

        for h in r.hotspots[: max(1, r.params.label_top)]:
            rad = float(np.sqrt(max(h.area_mm2, 1e-6) / np.pi))
            selected = h.id == self._selected_id
            color = (220, 50, 50) if selected else (0, 229, 255)
            halo = QGraphicsEllipseItem(
                h.x_mm - rad, h.y_mm - rad, 2 * rad, 2 * rad)
            halo.setPen(pg.mkPen("w", width=3.5 if selected else 2.5))
            halo.setBrush(pg.mkBrush(0, 0, 0, 0))
            self._score_plot.vb.addItem(halo)
            self._score_overlays.append(("vb", halo))
            ring = QGraphicsEllipseItem(
                h.x_mm - rad, h.y_mm - rad, 2 * rad, 2 * rad)
            ring.setPen(pg.mkPen(color, width=2.0 if selected else 1.3))
            ring.setBrush(pg.mkBrush(0, 0, 0, 0))
            self._score_plot.vb.addItem(ring)
            self._score_overlays.append(("vb", ring))
            label = pg.TextItem(html=f"<b>{h.id}</b>", color="w", anchor=(0.5, 1))
            label.setPos(h.x_mm, h.y_mm + rad + 0.5)
            self._score_plot.addItem(label)
            self._score_overlays.append(("plot", label))

    def _update_vector_plot(self) -> None:
        r = self._result
        if r is None:
            return
        g, f = r.grid, r.features
        xd, yd, md = resample_for_display(g.x, g.y, f.mag, 400)
        finite = md[np.isfinite(md)]
        vmax = float(np.percentile(finite, 99.5)) if finite.size else 1.0
        if vmax <= 0:
            vmax = 1.0
        self._vector_img.setImage(_rgba(INFERNO_R, md, 0.0, vmax),
                                  rect=grid_rect(xd, yd))
        try:
            self._vector_bar.setLevels((0.0, vmax), update_items=False)
        except TypeError:
            self._vector_bar.setLevels((0.0, vmax))
        self._vector_bar.axis.setLabel("|B_xz| (Gs)")
        rect = grid_rect(xd, yd)
        self._vector_plot.setRange(
            xRange=(rect[0], rect[0] + rect[2]),
            yRange=(rect[1], rect[1] + rect[3]), padding=0.02)

        for item in self._vector_overlays:
            try:
                self._vector_plot.removeItem(item)
            except Exception:
                pass
        self._vector_overlays.clear()

        mag_valid = np.isfinite(f.mag)
        if not mag_valid.any():
            return
        mv = f.mag[mag_valid]
        med = float(np.median(mv))
        noise = med + 1.4826 * float(np.median(np.abs(mv - med)))
        ny, nx = f.mag.shape
        step = max(1, int(np.ceil(max(nx, ny) / 24.0)))
        for ri in range(0, ny, step):
            for ci in range(0, nx, step):
                if not (f.valid_bz[ri, ci] and f.valid_bx[ri, ci]):
                    continue
                bzv = f.bz_corr[ri, ci]
                bxv = f.bx_corr[ri, ci]
                if not np.isfinite(bzv) or not np.isfinite(bxv):
                    continue
                m = float(np.hypot(bzv, bxv))
                if m <= noise or m <= 1e-9:
                    continue
                angle = float(np.degrees(np.arctan2(bzv, bxv)) + 180.0)
                arrow = pg.ArrowItem(
                    pos=(float(g.x[ci]), float(g.y[ri])),
                    angle=angle, headLen=7, tipAngle=28,
                    tailLen=5, tailWidth=1.4,
                    brush=(255, 255, 255, 235), pen=(30, 30, 30, 200),
                    pxMode=True)
                self._vector_plot.addItem(arrow)
                self._vector_overlays.append(arrow)

    def _update_compare_plots(self) -> None:
        r = self._result
        if r is None:
            return
        g, f = r.grid, r.features
        for glw_title, img, bar, values, title in (
            ("bz", self._bz_img, self._bz_bar, f.bz_corr,
             "BZ 去背景 (Gs)" if r.params.baseline_enabled else "BZ 原始 (Gs)"),
            ("bx", self._bx_img, self._bx_bar, f.bx_corr,
             "BX 去背景 (Gs)" if r.params.baseline_enabled else "BX 原始 (Gs)"),
        ):
            xd, yd, gd = resample_for_display(g.x, g.y, values, 400)
            finite = gd[np.isfinite(gd)]
            if finite.size:
                vmax = max(abs(float(np.percentile(finite, 2))),
                           abs(float(np.percentile(finite, 98))))
            else:
                vmax = 1.0
            if vmax <= 0:
                vmax = 1.0
            img.setImage(_rgba(DIVERGING, gd, -vmax, vmax),
                         rect=grid_rect(xd, yd))
            try:
                bar.setLevels((-vmax, vmax), update_items=False)
            except TypeError:
                bar.setLevels((-vmax, vmax))
            bar.axis.setLabel("Gs")
            plot = self._bz_plot if glw_title == "bz" else self._bx_plot
            plot.setTitle(title)
            rect = grid_rect(xd, yd)
            plot.setRange(xRange=(rect[0], rect[0] + rect[2]),
                          yRange=(rect[1], rect[1] + rect[3]), padding=0.02)

        # z 散点
        valid = f.valid_bz & f.valid_bx & np.isfinite(f.z_bz) & np.isfinite(f.z_bx)
        zb = f.z_bz[valid]
        zx = f.z_bx[valid]
        if zb.size >= 3:
            hist, xe, ye = np.histogram2d(zb, zx, bins=120)
            logh = np.log1p(hist.T)
            hmax = float(np.max(logh)) if logh.size else 1.0
            if hmax <= 0:
                hmax = 1.0
            z_rect = (float(xe[0]), float(ye[0]),
                      float(xe[-1] - xe[0]), float(ye[-1] - ye[0]))
            self._z_img.setImage(_rgba(INFERNO, logh, 0.0, hmax), rect=z_rect)
            try:
                self._z_bar.setLevels((0.0, hmax), update_items=False)
            except TypeError:
                self._z_bar.setLevels((0.0, hmax))
            xlo, xhi = np.percentile(zb, [1, 99])
            ylo, yhi = np.percentile(zx, [1, 99])
            if xhi - xlo < 1e-9:
                xlo, xhi = xlo - 1.0, xhi + 1.0
            if yhi - ylo < 1e-9:
                ylo, yhi = ylo - 1.0, yhi + 1.0
            self._z_plot.setRange(
                xRange=(float(xlo), float(xhi)),
                yRange=(float(ylo), float(yhi)), padding=0.05)
        else:
            self._z_img.clear()

        self._z_circle.setVisible(bool(
            r.mode == MODE_JOINT and np.isfinite(r.threshold) and r.threshold > 0))
        if self._z_circle.isVisible():
            t = float(r.threshold)
            self._z_circle.setRect(-t, -t, 2 * t, 2 * t)

        px, py = [], []
        for h in r.hotspots:
            if np.isfinite(h.z_bz) and np.isfinite(h.z_bx):
                px.append(h.z_bz)
                py.append(h.z_bx)
        self._z_peaks.setData(px, py)
        for item in self._z_peak_labels:
            try:
                self._z_plot.removeItem(item)
            except Exception:
                pass
        self._z_peak_labels.clear()
        for h in r.hotspots[:10]:
            if not (np.isfinite(h.z_bz) and np.isfinite(h.z_bx)):
                continue
            lab = pg.TextItem(html=f"<b>{h.id}</b>", color=(255, 210, 0),
                              anchor=(0.5, 1))
            lab.setPos(h.z_bz, h.z_bx)
            self._z_plot.addItem(lab)
            self._z_peak_labels.append(lab)

        rtxt = "—" if f.r is None else f"{f.r:.3f}"
        self._metrics_label.setText(
            f"全图线性相关 r = {rtxt}\n（描述性，不作诊断）\n\n"
            f"覆盖 BZ {g.coverage_bz * 100:.1f}% / BX {g.coverage_bx * 100:.1f}%\n"
            f"噪声尺度 BZ {f.noise_bz:.3g} Gs / BX {f.noise_bx:.3g} Gs\n\n"
            f"z = (值 − 中位数) / (1.4826×MAD)\n"
            f"联合分数 = √(z_BZ² + z_BX²)\n"
            f"幅值图为 |B_xz| = √(BZ² + BX²)：仅 BZ+BX 合成，无 BY 分量，\n"
            f"不是三维矢量模。BX 敏感轴沿平台 X 轴，\n"
            f"故箭头给出 X–Z 竖直平面内的方向。\n"
            f"背景云团在原点附近；单通道异常落在坐标轴方向，\n"
            f"双通道异常落在对角线尾部。\n"
            f"（热点峰值可能超出本图范围，见表格）")

    # ==================== 表格 / 截面 ====================

    def _update_table(self) -> None:
        r = self._result
        self._table.blockSignals(True)
        self._table.setRowCount(0)
        if r is not None:
            self._table.setRowCount(len(r.hotspots))
            for row, h in enumerate(r.hotspots):
                size_text, depth_text = self._geometry_cells(r.geometry.get(h.id))
                vals = [
                    str(h.id), f"{h.x_mm:.1f}", f"{h.y_mm:.1f}",
                    f"{h.peak_score:.3g}", f"{h.area_mm2:.1f}",
                    "—" if h.contrib_bz is None else f"{h.contrib_bz * 100:.0f}%",
                    "—" if h.contrib_bx is None else f"{h.contrib_bx * 100:.0f}%",
                    h.channel_hint, size_text, depth_text,
                ]
                for col, text in enumerate(vals):
                    item = QTableWidgetItem(text)
                    if col == 0:
                        item.setData(Qt.ItemDataRole.UserRole, h.id)
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignCenter
                        if col in (0, 5, 6, 7, 8, 9)
                        else Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    self._table.setItem(row, col, item)
        self._table.blockSignals(False)
        if r is not None and r.hotspots:
            self._table.selectRow(0)
        else:
            self._selected_id = None
            self._rebuild_score_overlays()
            self._update_section()

    @staticmethod
    def _geometry_cells(geo) -> tuple[str, str]:
        """热点表新增两列：信号等效 长×宽(mm) 与 深度(标定 mm / 相对 % + 代理峰值 Gs)。

        深度只有 depth_source 为 calibrated 且估计值存在时才给 mm，其余显示
        相对指数百分比并附带该热点的深度代理峰值(|BZ| 或 |B_xz|, 单位 Gs)；
        无 geometry 时两列都是占位符。
        """
        if geo is None:
            return "—", "—"
        if np.isfinite(geo.length_mm) and np.isfinite(geo.width_mm):
            size = f"{geo.length_mm:.1f}×{geo.width_mm:.1f}"
        else:
            size = "—"
        if geo.depth_source == DEPTH_CALIBRATED and geo.depth_mm_est is not None:
            depth = f"{float(geo.depth_mm_est):.1f} mm"
            if bool(getattr(geo, "extrapolated", False)):
                depth += "*"
        elif np.isfinite(geo.depth_index):
            index = float(geo.depth_index) * 100
            peak = float(getattr(geo, "peak_proxy_gs", float("nan")))
            depth = (f"{index:.0f}% ({peak:.1f}Gs)" if np.isfinite(peak)
                     else f"{index:.0f}%")
        else:
            depth = "—"
        return size, depth

    def _on_table_selected(self) -> None:
        if self._result is None:
            return
        item = self._table.item(self._table.currentRow(), 0)
        if item is None:
            return
        hid = item.data(Qt.ItemDataRole.UserRole)
        if hid is None:
            return
        self._selected_id = int(hid)
        self._rebuild_score_overlays()
        self._update_section()
        self._view3d.set_selected(self._selected_id)
        try:
            self._butterfly.set_selected(self._selected_id)
        except Exception:
            logger.exception("蝶形图选中同步失败（2D 结果不受影响）")

    def _selected_hotspot(self):
        if self._result is None or self._selected_id is None:
            return None
        for h in self._result.hotspots:
            if h.id == self._selected_id:
                return h
        return None

    def _update_section(self) -> None:
        r = self._result
        if r is None:
            self._sec_bz_curve_bz.setData([], [])
            self._sec_bz_curve_bx.setData([], [])
            self._sec_score_curve.setData([], [])
            self._section_info.setText("—")
            return
        g = r.grid
        along_x = self._section_dir.currentIndex() == 0
        # 索引轴与坐标轴不是同一根：along_x=True 固定 Y(索引取自 y, 横轴是 x),
        # along_x=False 固定 X(索引取自 x, 横轴是 y)。
        index_axis = np.asarray(g.y if along_x else g.x, dtype=np.float64)
        h = self._selected_hotspot()
        if h is not None:
            fixed = float(index_axis[
                _nearest_index(index_axis, h.y_mm if along_x else h.x_mm)])
            theta_txt = ("" if h.theta_deg is None
                         else f" · X–Z 倾角 θ={h.theta_deg:.0f}°")
            self._section_info.setText(
                f"选中 #{h.id} ({h.x_mm:.1f}, {h.y_mm:.1f})mm · "
                f"{'Y' if along_x else 'X'}={fixed:.1f}mm · "
                f"能量 {self._contrib_short(h)}{theta_txt}")
        else:
            fixed = float(index_axis[len(index_axis) // 2])
            self._section_info.setText(
                f"无热点，显示中间截面 · {'Y' if along_x else 'X'}={fixed:.1f}mm")

        xs, prof_bz, prof_bx, prof_score = profiles_at(r, along_x, fixed)
        self._sec_bz_curve_bz.setData(xs, prof_bz, connect="finite")
        self._sec_bz_curve_bx.setData(xs, prof_bx, connect="finite")
        self._sec_score_curve.setData(xs, prof_score, connect="finite")
        label = "X (mm)" if along_x else "Y (mm)"
        self._sec_bz_plot.setLabel("bottom", label)
        self._sec_score_plot.setLabel("bottom", label)
        if np.isfinite(r.threshold):
            self._sec_thr_line.setPos(float(r.threshold))
            self._sec_thr_line.setVisible(True)
        else:
            self._sec_thr_line.setVisible(False)
        self._sec_bz_plot.enableAutoRange(axis="y")
        self._sec_score_plot.enableAutoRange(axis="y")
        self._sec_bz_plot.setXRange(float(np.nanmin(xs)), float(np.nanmax(xs)),
                                    padding=0.02)
        self._sec_score_plot.setXRange(float(np.nanmin(xs)), float(np.nanmax(xs)),
                                       padding=0.02)

    @staticmethod
    def _contrib_short(h) -> str:
        if h.contrib_bz is not None and h.contrib_bx is not None:
            return f"BZ {h.contrib_bz * 100:.0f}% / BX {h.contrib_bx * 100:.0f}%"
        if h.contrib_bz is not None:
            return "仅 BZ"
        if h.contrib_bx is not None:
            return "仅 BX"
        return "—"

    # ==================== 交互 ====================

    def _on_score_mouse(self, evt) -> None:
        if self._disp is None or self._result is None:
            return
        pos = evt[0]
        if not self._score_plot.vb.sceneBoundingRect().contains(pos):
            return
        pt = self._score_plot.vb.mapSceneToView(pos)
        g = self._result.grid
        ci = _nearest_index(g.x, pt.x())
        ri = _nearest_index(g.y, pt.y())
        f = self._result.features
        self._status_label.setText(
            f"X={g.x[ci]:.1f} Y={g.y[ri]:.1f}mm · "
            f"BZ={f.bz_corr[ri, ci]:.3g} BX={f.bx_corr[ri, ci]:.3g} Gs · "
            f"|B_xz|={f.mag[ri, ci]:.3g} Gs · score={self._result.score[ri, ci]:.3g}")

    def _on_copy_conclusion(self) -> None:
        QApplication.clipboard().setText(self._conclusion_label.text())
        notify_info(self, "已复制", "结论文本已复制到剪贴板")

    # ==================== 当前扫描状态 ====================

    def _update_scan_state(self) -> None:
        n = self._data_store.scan_count
        scanning = self._data_store.is_scanning
        self._live_btn.setEnabled(n > 0 and not scanning)
        if scanning:
            self._live_label.setText(f"当前扫描：{n} 点（进行中…）")
        elif n > 0:
            self._live_label.setText(f"当前扫描：{n} 点（可读取）")
        else:
            self._live_label.setText("当前扫描：无数据")

    def _on_store_scan_completed(self) -> None:
        self._update_scan_state()
        if self.isVisible():
            notify_info(self, "当前扫描已更新",
                        f"{self._data_store.scan_count} 点，可点击「使用当前扫描数据」")

    def _on_store_scan_changed(self) -> None:
        self._update_scan_state()

    def showEvent(self, event) -> None:
        self._update_scan_state()
        super().showEvent(event)

    # ==================== 导出 ====================

    def _default_dir(self) -> Path:
        d = Path.home() / "磁场数据"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _stamp(self) -> str:
        t = datetime.now()
        return f"{t.year}.{t.month:02d}.{t.day:02d}.{t.hour:02d}.{t.minute:02d}.{t.second:02d}"

    def _on_export_grid(self) -> None:
        if self._result is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出融合网格 CSV",
            str(self._default_dir() / f"融合网格_{self._stamp()}.csv"),
            "CSV文件 (*.csv);;所有文件 (*)")
        if not path:
            return
        try:
            n = export_grid_csv(path, self._result)
            notify_success(self, "导出完成", f"融合网格 {n} 行 → {path}")
        except Exception as e:
            logger.exception("Export fused grid failed")
            notify_error(self, "导出失败", str(e))

    def _on_export_hotspots(self) -> None:
        if self._result is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出热点 CSV",
            str(self._default_dir() / f"融合热点_{self._stamp()}.csv"),
            "CSV文件 (*.csv);;所有文件 (*)")
        if not path:
            return
        try:
            n = export_hotspots_csv(path, self._result)
            notify_success(self, "导出完成", f"{n} 个热点 → {path}")
        except Exception as e:
            logger.exception("Export hotspots failed")
            notify_error(self, "导出失败", str(e))

    def _on_export_png(self) -> None:
        if self._result is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出融合图 PNG",
            str(self._default_dir() / f"融合图_{self._stamp()}.png"),
            "PNG图片 (*.png);;所有文件 (*)")
        if not path:
            return
        try:
            pix = self._overview_top.grab()
            if not pix.save(path):
                raise RuntimeError("图片保存失败")
            notify_success(self, "导出完成", path)
        except Exception as e:
            logger.exception("Export fusion PNG failed")
            notify_error(self, "导出失败", str(e))
