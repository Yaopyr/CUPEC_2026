"""3D 融合视图 — OpenGL 场景 + 剖面，无 GL 环境自动降级。

口径（不要过度解读）:
  - Z 轴向下为负: 凹坑视图把热点的相对/标定深度按显示尺度(默认 6mm, 仅显示)
    画成信号等效坑形, 边界归零, 不代表实测坑形。
  - 高度场视图把 score 归一化压成显示形状, 颜色仍是 score 原值, 不代表真实高度。
  - 文案沿用 fusion_scene3d 的场景说明; 不提供绝对深度, 标签不写成实测深度。

OpenGL 保护：离屏/最小化平台创建 GLViewWidget 会让进程直接崩溃（try/except 兜不住），
所以必须在创建前判断平台名与 CUPEC_DISABLE_GL；不可用时只放占位标签，剖面照常可用。

模块自检: PYTHONPATH=host_app python -c "import app.panels.fusion_3d"
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QImage, QVector3D
from PyQt6.QtWidgets import (
    QApplication, QFileDialog, QGridLayout, QHBoxLayout, QLabel,
    QSplitter, QVBoxLayout, QWidget,
)
from qfluentwidgets import ComboBox, DoubleSpinBox, PrimaryPushButton, PushButton

from app.models.fusion_geometry import (
    DEPTH_RELATIVE, DepthCalibration, compute_geometry, profiles_at,
)
from app.models.fusion_scene3d import (
    DEFAULT_DEPTH_MM, DEPTH_MODE_HEIGHTFIELD, MODE_HEIGHTFIELD, MODE_PITS,
    Scene3DOptions, build_scene_3d,
)
from app.notifications import notify_error, notify_success
from app.utils.logger import logger
from app.widgets import create_card_section

GL_DISABLE_ENV = "CUPEC_DISABLE_GL"
# 这些平台下创建 GLViewWidget 会崩溃（已在本机 offscreen 复现访问冲突）
GL_BLOCKED_PLATFORMS = ("offscreen", "minimal", "vnc")
HEIGHTFIELD_LABEL = "高度场"
PITS_LABEL = "凹坑视图"
BLUE = (25, 118, 210)
ORANGE = (255, 152, 0)
SCORE_COLOR = (120, 120, 120)
GRID_COLOR = QColor(150, 150, 150, 120)
TEXT_COLOR = QColor(45, 45, 45)
SELECTED_TEXT_COLOR = QColor(196, 30, 30)
HOTSPOT_COLOR = (0.0, 0.78, 0.90, 1.0)
SELECTED_COLOR = (0.95, 0.25, 0.25, 1.0)
ELLIPSE_SEGMENTS = 72
# 3D 文字标注/轮廓数量上限: 热点过多时全画会糊成一片, 只标前 N 个
MAX_HOTSPOT_MARKS = 10


def reversed_colormap(cmap):
    """反转色标：0 端亮、1 端暗，让正常区（低值）亮、异常区（高值）暗。

    pg.colormap.get() 返回缓存对象，不能原地 reverse()；ColorMap 构造色为 0–255。
    """
    return pg.ColorMap(
        (1.0 - np.asarray(cmap.pos))[::-1],
        np.round(np.asarray(cmap.color)[::-1] * 255.0))


VIRIDIS_R = reversed_colormap(pg.colormap.get("viridis"))
INFERNO_R = reversed_colormap(pg.colormap.get("inferno"))


# ==================== 环境与场景辅助 ====================

def _gl_available() -> bool:
    """判断当前环境能否创建 GLViewWidget；必须在创建前判断，不能依赖 try/except。"""
    if os.environ.get(GL_DISABLE_ENV, "").strip() == "1":
        return False
    app = QApplication.instance()
    if app is None:
        return False
    platform = str(app.platformName()).strip().lower()
    return platform not in GL_BLOCKED_PLATFORMS


def _hotspot_label_z(scene, hotspot) -> float:
    """热点文字高度：高度场取质心处曲面 z，凹坑视图放在坑口上方。"""
    if scene.depth_mode == DEPTH_MODE_HEIGHTFIELD:
        x = np.asarray(scene.x_mm, dtype=np.float64)
        y = np.asarray(scene.y_mm, dtype=np.float64)
        z = np.asarray(scene.z_mm, dtype=np.float64)
        ci = int(np.argmin(np.abs(x - float(hotspot.cx_mm))))
        ri = int(np.argmin(np.abs(y - float(hotspot.cy_mm))))
        return float(z[ri, ci])
    # 凹坑视图: 标签浮在坑口(z=0)之上, 避免被坑壁遮住
    z = np.asarray(scene.z_mm, dtype=np.float64)
    zmin = float(np.nanmin(z)) if z.size else 0.0
    return float(max(4.0, 0.5 * abs(zmin)))


def _ellipse_points(hotspot, z: float = 0.0) -> np.ndarray:
    """热点等效椭圆轮廓（闭合线）；z 为轮廓所在高度。"""
    t = np.linspace(0.0, 2.0 * np.pi, ELLIPSE_SEGMENTS, dtype=np.float64)
    a = max(float(hotspot.length_mm), 0.0) / 2.0
    b = max(float(hotspot.width_mm), 0.0) / 2.0
    th = np.radians(float(hotspot.angle_deg))
    u = a * np.cos(t)
    v = b * np.sin(t)
    x = float(hotspot.cx_mm) + u * np.cos(th) - v * np.sin(th)
    y = float(hotspot.cy_mm) + u * np.sin(th) + v * np.cos(th)
    return np.column_stack((x, y, np.full(t.size, float(z)))).astype(np.float32)


def _scene_colors(scene) -> np.ndarray:
    """场景颜色 → GL 顶点色 (Nv, 4)，float 0–1，顺序与 z.T 展平一致。

    smooth=False 时 GLMeshItem 会按面索引顶点色，必须是 (Nv, 4) 的扁平数组；
    传 (nx, ny, 4) 会在真实 GL 绘制时越界。
    """
    values = np.asarray(scene.color_values, dtype=np.float64)
    lo, hi = float(scene.color_range[0]), float(scene.color_range[1])
    span = hi - lo
    if not (np.isfinite(span) and span > 0.0):
        norm = np.zeros(values.shape, dtype=np.float64)
    else:
        norm = np.clip((values - lo) / span, 0.0, 1.0)
    cmap = INFERNO_R if scene.depth_mode == DEPTH_MODE_HEIGHTFIELD else VIRIDIS_R
    rgba = cmap.map(norm.ravel()).reshape(values.shape + (4,))
    rgba = rgba.astype(np.float64) / 255.0
    # color_values 是 (ny, nx)，GL 顶点是 (len(x), len(y))，需要转置后展平
    return np.ascontiguousarray(rgba.transpose(1, 0, 2).reshape(-1, 4))


def _grid_step(span: float) -> float:
    """网格间距取约 10 条线的 1/2/5 整数步长，避免 0.37 这类刻度。"""
    raw = max(float(span), 1.0) / 10.0
    base = 10.0 ** np.floor(np.log10(raw))
    for mult in (1.0, 2.0, 5.0, 10.0):
        if raw <= mult * base:
            return float(mult * base)
    return float(10.0 * base)


# ==================== 视图 ====================

class Fusion3DView(QWidget):
    """融合结果 3D 视图（含无 GL 降级与剖面）。"""

    calibration_changed = pyqtSignal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Fusion3DView")
        self._result = None
        self._geometry: dict = {}
        self._calibration: DepthCalibration | None = None
        self._calibration_error = ""
        self._selected_id: int | None = None
        self._scene = None
        self._dirty = False
        self._gl_ok = _gl_available()
        self._view = None
        self._surface = None
        self._scene_items: list = []
        self._mark_items: list = []
        self._placeholder: QWidget | None = None
        self._mode = MODE_HEIGHTFIELD

        self._setup_ui()
        self._update_actions()

    # ==================== 对外接口 ====================

    def is_gl_available(self) -> bool:
        """当前环境是否能创建 3D 视图；实际 GL 视图在首次 refresh 时才创建。"""
        return self._gl_ok

    @property
    def scene(self):
        """最近一次构建的场景数据（未刷新过时为 None）。"""
        return self._scene

    @property
    def calibration(self) -> DepthCalibration | None:
        return self._calibration

    def prepare_gl(self) -> None:
        """在窗口显示前预创建 GL 控件。

        GLViewWidget 若等到窗口可见后才加入布局，Qt 会把顶层窗口撑到内容尺寸
        （实测 1294×1493，1280×720 屏上变成竖长条）；提前创建可避免。
        """
        self._ensure_gl()

    def shutdown(self) -> None:
        """Release the OpenGL widget while QApplication is still alive."""
        self._gl_ok = False
        self._clear_gl_scene()
        if self._view is not None:
            view = self._view
            self._view = None
            view.hide()
            view.setParent(None)
            view.deleteLater()

    def set_result(self, result) -> None:
        """喂入融合结果；只标脏，真正重建在 refresh/showEvent。"""
        self._result = result
        hotspots = list(getattr(result, "hotspots", None) or [])
        self._selected_id = int(hotspots[0].id) if hotspots else None
        self._dirty = True
        self._update_actions()
        if self.isVisible():
            self.refresh()

    def set_selected(self, hotspot_id) -> None:
        """选中热点：只重建轮廓/标注与剖面，不重建整个 GL 场景。"""
        self._selected_id = None if hotspot_id is None else int(hotspot_id)
        if self._scene is None:
            return
        self._rebuild_hotspot_marks()
        self._update_profile()

    def refresh(self, force: bool = False) -> None:
        """重建场景与剖面；force=True 忽略脏标记（「更新 3D」按钮用）。

        3D 出错只降级为占位提示，绝不把异常抛给调用方（2D 分析/导出不受影响）。
        """
        if not force and not self._dirty:
            return
        self._dirty = False
        try:
            self._refresh_body()
        except Exception as e:
            logger.exception("3D 场景重建失败")
            self._scene = None
            try:
                self._clear_gl_scene()
            except Exception:
                logger.exception("清理 3D 场景失败（忽略）")
            self._reset_colorbar()
            message = f"3D 重建失败：{e}（2D 视图仍可用）"
            self._set_info(message)
            if self._view is None:
                # 还没有 GL 视图：显示状态文本代替画面；已有视图时保留它, 允许重试
                self._show_status(message)
            self._update_actions()

    def _refresh_body(self) -> None:
        if self._result is None:
            self._scene = None
            self._geometry = {}
            self._clear_gl_scene()
            self._reset_colorbar()
            self._update_profile()
            self._set_info(self._info_text(None))
            self._update_actions()
            return

        self._geometry = self._resolve_geometry()
        options = Scene3DOptions(
            mode=self._mode,
            depth_display_mm=float(self._depth_spin.value()),
            selected_id=self._selected_id,
        )
        self._scene = build_scene_3d(self._result, self._geometry, options)
        self._set_info(self._info_text(self._scene))
        self._update_colorbar(self._scene)
        self._update_profile()

        if self._gl_ok and self._ensure_gl():
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                self._rebuild_gl(self._scene)
            finally:
                QApplication.restoreOverrideCursor()
        self._update_actions()

    def export_png(self, path: str) -> bool:
        """导出当前 3D 画面；无 GL 时返回 False（剖面另有导出入口）。"""
        if not self._gl_ok or self._view is None:
            return False
        image = None
        try:
            image = self._view.grabFramebuffer()
        except Exception:
            logger.exception("抓取 3D 画面失败")
        if image is not None and not image.isNull():
            try:
                return bool(image.save(str(path)))
            except Exception:
                logger.exception("保存 3D 截图失败")
                return False
        try:
            width = max(int(self._view.width()), 1)
            height = max(int(self._view.height()), 1)
            array = self._view.renderToArray((width, height))
            if array is None or int(np.asarray(array).size) == 0:
                return False
            # renderToArray 默认 BGRA 字节序，与 Format_ARGB32 的内存布局一致
            image = QImage(
                array.data, array.shape[1], array.shape[0],
                QImage.Format.Format_ARGB32).copy()
            return bool(image.save(str(path)))
        except Exception:
            logger.exception("离屏渲染 3D 截图失败")
            return False

    def load_calibration(self, path: str) -> bool:
        """加载深度标定 JSON；失败时 notify_error 并保持原状态。"""
        try:
            calibration = DepthCalibration.from_json(path)
        except Exception as e:
            self._calibration_error = str(e)
            self._set_info(self._info_text(self._scene))
            notify_error(self, "标定加载失败", str(e))
            return False

        self._calibration = calibration
        self._calibration_error = ""
        self._update_actions()
        # 只标脏 + 更新信息条；真正重建等上游融合页重算 Stage B 后 set_result
        if self._result is not None:
            self._dirty = True
        self._set_info(self._info_text(self._scene))
        self.calibration_changed.emit(calibration)
        return True

    def clear_calibration(self) -> None:
        """清除标定，回到相对深度模式。"""
        self._calibration = None
        self._calibration_error = ""
        self._update_actions()
        if self._result is not None:
            self._dirty = True
        self._set_info(self._info_text(self._scene))
        self.calibration_changed.emit(None)

    # ==================== UI ====================

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(4)
        root.addLayout(self._create_toolbar())

        # 信息条：始终显示场景说明 + 口径提示 + 标定状态
        self._info_label = QLabel(self._info_text(None))
        self._info_label.setObjectName("fusion3dInfoLabel")
        self._info_label.setWordWrap(True)
        self._info_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self._info_label.setStyleSheet(
            "color:#444; background:#F7F7F7; border:1px solid #E0E0E0;"
            "padding:4px 8px;")
        root.addWidget(self._info_label)

        split = QSplitter(Qt.Orientation.Vertical)
        split.setHandleWidth(2)
        split.addWidget(self._create_gl_row())
        split.addWidget(self._create_section_card())
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([420, 200])
        root.addWidget(split, 1)

        if self._gl_ok:
            self._show_hint("点击「更新 3D」加载场景")
        else:
            self._show_fallback(
                "当前环境不支持 OpenGL（离屏/远程），3D 视图已降级；"
                "下方剖面仍可使用。")

    def _create_toolbar(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)

        self._update_btn = PrimaryPushButton("更新 3D")
        self._update_btn.setToolTip("按当前模式/显示尺度重建 3D 场景与剖面")
        self._update_btn.clicked.connect(lambda: self.refresh(force=True))
        row.addWidget(self._update_btn)

        row.addWidget(QLabel("显示模式"))
        self._mode_combo = ComboBox()
        self._mode_combo.setObjectName("fusion3dModeCombo")
        self._mode_combo.addItems([PITS_LABEL, HEIGHTFIELD_LABEL])
        # 默认高度场（index 1），与 Scene3DOptions.mode 默认一致；凹坑视图需手动切换
        self._mode_combo.setCurrentIndex(1)
        self._mode_combo.setToolTip(
            "凹坑视图：按热点等效椭圆画信号形状（边界归零）；\n"
            "高度场：score 归一化后的曲面，颜色仍为 score 原值。")
        row.addWidget(self._mode_combo)

        row.addWidget(QLabel("深度显示尺度"))
        self._depth_spin = DoubleSpinBox()
        self._depth_spin.setObjectName("fusion3dDepthSpin")
        self._depth_spin.setRange(0.2, 10.0)
        self._depth_spin.setDecimals(2)
        self._depth_spin.setSingleStep(0.1)
        self._depth_spin.setValue(DEFAULT_DEPTH_MM)
        self._depth_spin.setSuffix(" mm")
        self._depth_spin.setSymbolVisible(False)
        self._depth_spin.setToolTip(
            "只放大视觉高度，不是真实深度（默认 6 mm，仅显示用）：\n"
            "相对指数 × 该值得到显示深度；已标定的深度(mm)不再乘该值。")
        row.addWidget(self._depth_spin)

        self._reset_btn = PushButton("重置视角")
        self._reset_btn.setToolTip("恢复默认俯视角度")
        row.addWidget(self._reset_btn)

        self._export_btn = PushButton("导出 PNG")
        self._export_btn.setToolTip("导出当前 3D 视图（需要 OpenGL）")
        row.addWidget(self._export_btn)

        self._load_cal_btn = PushButton("加载深度标定")
        self._load_cal_btn.setToolTip(
            "载入深度标定 JSON：成功后可显示估计深度(mm)；失败保持相对模式。")
        row.addWidget(self._load_cal_btn)

        self._clear_cal_btn = PushButton("清除标定")
        self._clear_cal_btn.setToolTip("移除标定，回到相对深度显示")
        row.addWidget(self._clear_cal_btn)
        row.addStretch(1)

        self._mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self._depth_spin.valueChanged.connect(self._on_depth_changed)
        self._reset_btn.clicked.connect(self._apply_camera)
        self._export_btn.clicked.connect(self._on_export_clicked)
        self._load_cal_btn.clicked.connect(self._on_load_calibration_clicked)
        self._clear_cal_btn.clicked.connect(self.clear_calibration)
        return row

    def _create_gl_row(self) -> QWidget:
        row_widget = QWidget()
        row = QHBoxLayout(row_widget)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)

        self._holder = QWidget()
        self._holder.setObjectName("glHolder")
        self._holder_layout = QGridLayout(self._holder)
        self._holder_layout.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self._holder, 1)

        # 色标单独一个 GraphicsLayoutWidget，标签始终来自 scene.color_label
        self._cbar_glw = pg.GraphicsLayoutWidget()
        self._cbar_glw.setBackground("w")
        self._cbar_glw.setFixedWidth(120)
        self._cbar = pg.ColorBarItem(
            values=(0.0, 1.0), colorMap=VIRIDIS_R, label="—", width=16,
            interactive=False)
        dummy = pg.ImageItem()
        dummy.setImage(np.zeros((2, 2), dtype=np.float64))
        self._cbar.setImageItem(dummy)
        self._cbar_glw.addItem(self._cbar, row=0, col=0)
        row.addWidget(self._cbar_glw, 0)
        return row_widget

    def _create_section_card(self) -> QWidget:
        card, layout = create_card_section("剖面")

        ctrl = QHBoxLayout()
        ctrl.setSpacing(8)
        ctrl.addWidget(QLabel("方向:"))
        self._dir_combo = ComboBox()
        self._dir_combo.setObjectName("fusion3dDirCombo")
        self._dir_combo.addItems(["沿 X", "沿 Y"])
        self._dir_combo.setToolTip("沿 X：固定 Y 取 X 方向剖面；沿 Y：固定 X 取 Y 方向剖面")
        ctrl.addWidget(self._dir_combo)
        self._section_label = QLabel("—")
        self._section_label.setObjectName("fusion3dSectionLabel")
        self._section_label.setStyleSheet("color:#555;")
        ctrl.addWidget(self._section_label, 1)
        layout.addLayout(ctrl)

        self._profile_plot = pg.PlotWidget()
        self._profile_plot.setObjectName("fusion3dProfilePlot")
        self._profile_plot.setBackground("w")
        self._profile_plot.showGrid(x=True, y=True, alpha=0.3)
        self._profile_plot.setLabel("left", "BZ / BX (Gs)")
        self._profile_plot.setLabel("bottom", "X (mm)")
        self._profile_plot.setMinimumHeight(100)
        self._curve_bz = self._profile_plot.plot(
            pen=pg.mkPen(BLUE, width=1.5), name="BZ")
        self._curve_bx = self._profile_plot.plot(
            pen=pg.mkPen(ORANGE, width=1.5), name="BX")

        # score 是无量纲统计分数，单独挂右侧坐标轴，避免与 Gs 共用纵轴被压平
        self._score_view = pg.ViewBox()
        self._profile_plot.showAxis("right")
        self._profile_plot.scene().addItem(self._score_view)
        self._profile_plot.getAxis("right").linkToView(self._score_view)
        self._profile_plot.getAxis("right").setLabel("score")
        self._score_view.setXLink(self._profile_plot.getViewBox())
        self._curve_score = pg.PlotCurveItem(pen=pg.mkPen(SCORE_COLOR, width=1.5))
        self._score_view.addItem(self._curve_score)
        self._profile_plot.getViewBox().sigResized.connect(self._sync_score_view)
        layout.addWidget(self._profile_plot, 1)

        self._dir_combo.currentIndexChanged.connect(lambda _i: self._update_profile())
        return card

    def _sync_score_view(self, *_args) -> None:
        """把 score 的副坐标区对齐到主坐标区，并跟随 X 轴联动。"""
        if not hasattr(self, "_score_view"):
            return
        self._score_view.setGeometry(
            self._profile_plot.getViewBox().sceneBoundingRect())
        self._score_view.linkedViewChanged(
            self._profile_plot.getViewBox(), self._score_view.XAxis)

    # ==================== 降级 / GL 创建 ====================

    def _show_hint(self, text: str) -> None:
        self._hide_placeholder()
        label = QLabel(text)
        label.setObjectName("glHintLabel")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet("color:#999; background:transparent;")
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._holder_layout.addWidget(label, 0, 0)
        self._placeholder = label

    def _show_fallback(self, text: str) -> None:
        """降级为占位标签：绝不创建 GLViewWidget。"""
        self._gl_ok = False
        self._show_status(text)
        self._update_actions()

    def _show_status(self, text: str) -> None:
        """GL 容器内的状态/失败文本；不改 _gl_ok，失败后仍可按「更新 3D」重试。"""
        self._hide_placeholder()
        label = QLabel(text)
        label.setObjectName("glFallbackLabel")
        label.setWordWrap(True)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet(
            "color:#777; background:#FAFAFA; border:1px dashed #D0D0D0;")
        self._holder_layout.addWidget(label, 0, 0)
        self._placeholder = label

    def _hide_placeholder(self) -> None:
        if self._placeholder is not None:
            self._placeholder.setParent(None)
            self._placeholder.deleteLater()
            self._placeholder = None

    def _ensure_gl(self) -> bool:
        """首次创建 GLViewWidget；任何失败都降级为占位标签，不抛给调用方。"""
        if not self._gl_ok:
            return False
        if self._view is not None:
            return True
        try:
            import pyqtgraph.opengl as gl  # noqa: F401  (只在真正需要 GL 时导入)

            self._disable_mica()
            view = gl.GLViewWidget()
            view.setBackgroundColor("#ffffff")
            view.setMinimumSize(320, 120)
            self._hide_placeholder()
            self._holder_layout.addWidget(view, 0, 0)
            self._view = view
            return True
        except Exception:
            logger.exception("创建 OpenGL 视图失败，降级为占位提示")
            self._view = None
            self._show_fallback("OpenGL 初始化失败，3D 视图已降级；下方剖面仍可使用。")
            return False

    def _disable_mica(self) -> None:
        """首次建 GL 前尝试关掉 FluentWindow 的 Mica 效果（主窗已关，这里只兜底）。"""
        try:
            window = self.window()
            setter = getattr(window, "setMicaEffectEnabled", None)
            if callable(setter):
                setter(False)
        except Exception:
            logger.exception("关闭 Mica 效果失败（忽略）")

    # ==================== 场景 / GL 内容 ====================

    def _resolve_geometry(self) -> dict:
        """优先用结果自带的 geometry（Task 4 挂载），否则现场计算（含标定）。

        结果自带 geometry 时它是权威口径：视图不按 _calibration 自行重算，
        标定变更由融合页 Stage B 重算后 set_result 传入。
        """
        cached = getattr(self._result, "geometry", None)
        if isinstance(cached, dict):
            return cached
        return compute_geometry(self._result, self._calibration)

    def _rebuild_gl(self, scene) -> None:
        if self._view is None:
            return
        import pyqtgraph.opengl as gl

        self._clear_gl_scene()
        x = np.asarray(scene.x_mm, dtype=np.float64)
        y = np.asarray(scene.y_mm, dtype=np.float64)
        z = np.asarray(scene.z_mm, dtype=np.float64)
        zmin, zmax = self._z_bounds(z)
        span_x, span_y = self._xy_span(x, y)

        surface = gl.GLSurfacePlotItem(
            x=x, y=y, z=np.ascontiguousarray(z.T), colors=_scene_colors(scene),
            shader="shaded", computeNormals=True, smooth=False)
        self._view.addItem(surface)
        self._surface = surface
        self._scene_items.append(surface)

        grid = gl.GLGridItem()
        grid.setSize(x=max(span_x, 1.0), y=max(span_y, 1.0), z=1.0)
        step = _grid_step(max(span_x, span_y))
        grid.setSpacing(step, step, 1.0)
        grid.setColor(GRID_COLOR)
        # 参考网格放到最深面下方一点，避免和 z=0 平面共面产生闪烁
        z_floor = zmin - max(0.05 * (zmax - zmin), 0.05)
        grid.translate(0.5 * float(x[0] + x[-1]), 0.5 * float(y[0] + y[-1]), z_floor)
        self._view.addItem(grid)
        self._scene_items.append(grid)

        axis = gl.GLAxisItem()
        axis.setSize(x=max(span_x, 1.0), y=max(span_y, 1.0),
                     z=max(zmax - zmin, 1.0))
        axis.translate(float(x[0]), float(y[0]), zmin)
        self._view.addItem(axis)
        self._scene_items.append(axis)

        font = QFont("Microsoft YaHei", 11)
        if scene.depth_mode == DEPTH_MODE_HEIGHTFIELD:
            z_label = "显示高度（score 归一化，非深度）"
        elif scene.color_label == "估计深度 (mm)":
            z_label = scene.color_label
        else:
            z_label = "深度/相对深度"
        for text, pos in (
            ("X (mm)", (float(x[-1]), float(y[0]), zmax)),
            ("Y (mm)", (float(x[0]), float(y[-1]), zmax)),
            (z_label, (float(x[0]), float(y[0]), zmin)),
        ):
            item = gl.GLTextItem(pos=pos, text=text, color=TEXT_COLOR,
                                 font=font, glOptions="translucent")
            self._view.addItem(item)
            self._scene_items.append(item)

        self._rebuild_hotspot_marks()
        self._apply_camera()

    def _clear_gl_scene(self) -> None:
        self._clear_hotspot_marks()
        if self._view is not None:
            for item in self._scene_items:
                self._view.removeItem(item)
        self._scene_items.clear()
        self._surface = None

    def _rebuild_hotspot_marks(self) -> None:
        """只重建热点轮廓与深度标注（选中红色加粗）。"""
        self._clear_hotspot_marks()
        if self._view is None or self._scene is None:
            return
        import pyqtgraph.opengl as gl

        font = QFont("Microsoft YaHei", 10)
        for hotspot in self._scene.hotspots[:MAX_HOTSPOT_MARKS]:
            selected = hotspot.id == self._selected_id
            outline = gl.GLLinePlotItem(
                pos=_ellipse_points(hotspot, 0.0),
                color=SELECTED_COLOR if selected else HOTSPOT_COLOR,
                width=3.0 if selected else 1.6,
                antialias=True, mode="line_strip")
            self._view.addItem(outline)
            self._mark_items.append(outline)

            label = gl.GLTextItem(
                text=f"#{hotspot.id} {hotspot.depth_label}",
                pos=(float(hotspot.cx_mm), float(hotspot.cy_mm),
                     _hotspot_label_z(self._scene, hotspot)),
                color=SELECTED_TEXT_COLOR if selected else TEXT_COLOR,
                font=font, glOptions="translucent")
            self._view.addItem(label)
            self._mark_items.append(label)

    def _clear_hotspot_marks(self) -> None:
        if self._view is not None:
            for item in self._mark_items:
                self._view.removeItem(item)
        self._mark_items.clear()

    @staticmethod
    def _z_bounds(z: np.ndarray) -> tuple[float, float]:
        """显示高度范围；空网格返回 (0, 0)。"""
        if z.size == 0:
            return 0.0, 0.0
        return float(np.nanmin(z)), float(np.nanmax(z))

    @staticmethod
    def _xy_span(x: np.ndarray, y: np.ndarray) -> tuple[float, float]:
        """扫描范围（mm）；单点坐标按 1mm 兜底，避免除零/零尺寸。"""
        span_x = float(x[-1] - x[0]) if x.size > 1 else 1.0
        span_y = float(y[-1] - y[0]) if y.size > 1 else 1.0
        return max(span_x, 1e-6), max(span_y, 1e-6)

    def _apply_camera(self) -> None:
        if self._view is None or self._scene is None:
            return
        x = np.asarray(self._scene.x_mm, dtype=np.float64)
        y = np.asarray(self._scene.y_mm, dtype=np.float64)
        z = np.asarray(self._scene.z_mm, dtype=np.float64)
        zmin, zmax = self._z_bounds(z)
        span_x, span_y = self._xy_span(x, y)
        diagonal = float(np.sqrt(span_x ** 2 + span_y ** 2 + (zmax - zmin) ** 2))
        self._view.setCameraPosition(
            pos=QVector3D(0.5 * float(x[0] + x[-1]),
                          0.5 * float(y[0] + y[-1]),
                          zmin / 2.0),
            distance=max(diagonal * 1.35, 1.0),
            elevation=35.0,
            azimuth=-90.0)

    # ==================== 色标 / 信息条 ====================

    def _update_colorbar(self, scene) -> None:
        lo, hi = float(scene.color_range[0]), float(scene.color_range[1])
        if not (np.isfinite(lo) and np.isfinite(hi)) or hi <= lo:
            hi = lo + 1.0
        cmap = INFERNO_R if scene.depth_mode == DEPTH_MODE_HEIGHTFIELD else VIRIDIS_R
        self._cbar.setColorMap(cmap)
        self._cbar.setLevels((lo, hi))
        self._cbar.axis.setLabel(scene.color_label)

    def _reset_colorbar(self) -> None:
        self._cbar.setColorMap(VIRIDIS_R)
        self._cbar.setLevels((0.0, 1.0))
        self._cbar.axis.setLabel("—")

    def _set_info(self, text: str) -> None:
        self._info_label.setText(text)

    def _info_text(self, scene) -> str:
        lines: list[str] = []
        if scene is not None:
            lines.append(scene.note)
        lines.append(
            "热点几何为信号等效形状（不是实测缺陷），Z 轴向下为负（越负越深），"
            "显示深度不是绝对值。")
        anchor = self._relative_reference_line(scene)
        if anchor:
            lines.append(anchor)
        lines.append(self._calibration_line())
        if scene is not None and self._calibration is not None and any(
                "相对" in h.depth_label for h in scene.hotspots):
            lines.append("标注为「% (相对)」的热点未能套用标定，深度只能本次扫描内比较。")
        if scene is not None and len(scene.hotspots) > MAX_HOTSPOT_MARKS:
            lines.append(
                f"仅标注前 {MAX_HOTSPOT_MARKS} 个热点（共 {len(scene.hotspots)} 个）。")
        warnings = self._geometry_warnings()
        if warnings:
            lines.append(warnings)
        if scene is None:
            lines.append("暂无融合结果：请先运行融合分析，再点击「更新 3D」。")
        return "\n".join(lines)

    def _relative_reference_line(self, scene) -> str:
        """未标定场景的「相对基准」行：点名最强热点与当前热点的百分比。

        最强 = peak_proxy_gs 最大者(并列时取 depth_index 1.0), 基准单位按 depth_basis。
        """
        if scene is None or scene.depth_mode != DEPTH_RELATIVE or not scene.hotspots:
            return ""
        pairs = [(h, self._geometry.get(h.id)) for h in scene.hotspots]
        pairs = [(h, g) for h, g in pairs if g is not None]
        if not pairs:
            return ""
        strongest = None
        best = -np.inf
        for h, g in pairs:
            p = float(getattr(g, "peak_proxy_gs", np.nan))
            if np.isfinite(p) and p > best:
                strongest, best = (h, g), p
        if strongest is None:
            for h, g in pairs:
                if float(getattr(g, "depth_index", 0.0)) >= 1.0 - 1e-9:
                    strongest = (h, g)
                    break
        if strongest is None:
            return ""
        h, g = strongest
        peak = float(getattr(g, "peak_proxy_gs", np.nan))
        peak_txt = f"{peak:.1f}" if np.isfinite(peak) else "—"
        basis = {"bz": "BZ", "mag": "|B_xz|"}.get(
            str(getattr(g, "depth_basis", "")), "—")
        current = None
        if self._selected_id is not None:
            current = self._geometry.get(self._selected_id)
        if current is None:
            current = pairs[0][1]
        index = float(getattr(current, "depth_index", 0.0))
        return (f"相对基准：#{h.id} 为本次扫描最强异常，"
                f"峰值代理 {peak_txt} Gs（{basis}）对应 100%"
                f"（该热点 #{current.id} 为 {index * 100:.0f}%）。")

    def _geometry_warnings(self) -> str:
        """由当前几何生成用户可见的「注意：」行：外推/输入不匹配/动态范围不足。"""
        items: list[str] = []
        dynamic_range = False
        for hid in sorted(self._geometry):
            geo = self._geometry[hid]
            if bool(getattr(geo, "extrapolated", False)):
                items.append(f"#{hid} 超出标定范围（外推）")
            note = str(getattr(geo, "note", "") or "")
            if "标定输入不匹配" in note:
                items.append(f"#{hid} 标定输入不匹配")
            if "动态范围不足" in note:
                dynamic_range = True
        if dynamic_range:
            items.insert(0, "信号动态范围不足，深度指数不可靠")
        if not items:
            return ""
        if len(items) > 5:
            items = items[:5] + ["…"]
        return "注意：" + "；".join(items)

    def _calibration_line(self) -> str:
        if self._calibration_error:
            if self._calibration is not None:
                return (f"深度标定：新文件加载失败（{self._calibration_error}），"
                        f"仍使用 {self._calibration.describe()}")
            return f"深度标定：加载失败，保持相对模式（{self._calibration_error}）"
        if self._calibration is None:
            return "深度标定：未加载（深度为相对指数，仅本次扫描内比较，不是实测坑深）"
        return f"深度标定：{self._calibration.describe()}（估计值，非实测坑深）"

    # ==================== 剖面 ====================

    def _update_profile(self) -> None:
        result = self._result
        if result is None:
            self._curve_bz.setData([], [])
            self._curve_bx.setData([], [])
            self._curve_score.setData([], [])
            self._section_label.setText("—")
            return

        along_x = self._dir_combo.currentIndex() == 0
        fixed = self._fixed_mm(along_x)
        coord, bz, bx, score = profiles_at(result, along_x, fixed)
        self._curve_bz.setData(coord, bz, connect="finite")
        self._curve_bx.setData(coord, bx, connect="finite")
        self._curve_score.setData(coord, score, connect="finite")

        bottom = "X (mm)" if along_x else "Y (mm)"
        self._profile_plot.setLabel("bottom", bottom)
        self._profile_plot.setXRange(float(coord[0]), float(coord[-1]), padding=0.02)
        self._section_label.setText(self._section_text(along_x, fixed))

    def _fixed_mm(self, along_x: bool) -> float:
        """剖面固定坐标：优先选中热点几何质心，否则取扫描中心。"""
        geometry = None
        if self._selected_id is not None:
            geometry = self._geometry.get(self._selected_id)
        if geometry is not None:
            return float(geometry.cy_mm if along_x else geometry.cx_mm)
        coord = np.asarray(
            self._result.grid.y if along_x else self._result.grid.x,
            dtype=np.float64)
        return float(coord[len(coord) // 2])

    def _section_text(self, along_x: bool, fixed: float) -> str:
        direction = "沿 X" if along_x else "沿 Y"
        axis = "Y" if along_x else "X"
        text = f"{direction} · {axis}={fixed:.1f} mm"
        if self._selected_id is not None and self._selected_id in self._geometry:
            return f"{text} · 选中 #{self._selected_id}"
        return f"{text} · 扫描中心"

    # ==================== 工具栏动作 ====================

    def _update_actions(self) -> None:
        has_result = self._result is not None
        self._update_btn.setEnabled(has_result)
        self._export_btn.setEnabled(self._gl_ok and has_result)
        self._reset_btn.setEnabled(self._gl_ok and has_result)
        self._mode_combo.setEnabled(self._gl_ok)
        self._depth_spin.setEnabled(self._gl_ok)
        self._clear_cal_btn.setEnabled(self._calibration is not None)

    def _on_mode_changed(self, index: int) -> None:
        self._mode = MODE_HEIGHTFIELD if index == 1 else MODE_PITS
        if self._result is not None:
            self._dirty = True
            self.refresh(force=True)

    def _on_depth_changed(self, _value: float) -> None:
        if self._result is not None:
            self._dirty = True
            self.refresh(force=True)

    def _on_load_calibration_clicked(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "加载深度标定", str(Path.home()),
            "JSON文件 (*.json);;所有文件 (*)")
        if path:
            self.load_calibration(path)

    def _on_export_clicked(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 3D 视图 PNG", str(Path.home() / "融合3D.png"),
            "PNG图片 (*.png);;所有文件 (*)")
        if not path:
            return
        if self.export_png(path):
            notify_success(self, "导出完成", path)
        else:
            notify_error(self, "导出失败",
                         "当前没有可导出的 3D 画面（OpenGL 不可用或抓帧失败）")

    # ==================== 事件 ====================

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._dirty:
            self.refresh()
