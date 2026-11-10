"""热力图面板 — BZ/BX 双窗格热力图（各自独立色阶）+ 基线校正/阶数/鲁棒控件。"""

from typing import Optional
import numpy as np

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QSizePolicy,
)
from PyQt6.QtCore import Qt, pyqtSignal

import pyqtgraph as pg
from qfluentwidgets import CheckBox, ComboBox, SubtitleLabel


class HeatmapPanel(QWidget):
    """双传感器热力图:左 BZ(主) / 右 BX(新),两个各自独立色阶的并排子图。

    基线校正/阶数/鲁棒一组控件同时作用于两图(同参数对比)。
    """

    baseline_toggled = pyqtSignal(bool)
    robust_toggled = pyqtSignal(bool)
    order_changed = pyqtSignal(int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._current_data: Optional[tuple[np.ndarray, np.ndarray, np.ndarray]] = None     # BZ
        self._current_data_bx: Optional[tuple[np.ndarray, np.ndarray, np.ndarray]] = None  # BX
        # 色阶变化很小时不重复刷新色条（ColorBar 重绘比 ImageItem 设色阶贵得多）
        self._level_cache: dict[str, tuple[float, float]] = {}
        # 扫描范围已知时固定视图范围。原来每次 setImage 都触发 autoRange，
        # aspect lock 下整幅图会在每次刷新时缩放/平移，坐标轴随之重排 ——
        # 这是扫描中热力图“抖/卡”的主要来源。
        self._extent: Optional[tuple[float, float, float, float]] = None
        self._view_initialized = False
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)

        title = SubtitleLabel("磁场热力图")
        title_row.addWidget(title)

        self._baseline_cb = CheckBox("基线校正")
        self._baseline_cb.setToolTip(
            "2D 多项式曲面拟合消除金属块残余磁性导致的 X/Y 双向基准漂移（BZ/BX 各自独立拟合）"
        )
        self._baseline_cb.toggled.connect(self.baseline_toggled.emit)
        title_row.addWidget(self._baseline_cb)

        self._order_combo = ComboBox()
        self._order_combo.addItems(["1", "2", "3", "4"])
        self._order_combo.setCurrentText("3")
        self._order_combo.setToolTip(
            "多项式阶数: 1=平面 2=二次曲面 3=三次曲面(默认) 4=四次曲面"
        )
        self._order_combo.currentTextChanged.connect(self._on_order_changed)
        title_row.addWidget(self._order_combo)

        self._robust_cb = CheckBox("鲁棒")
        self._robust_cb.setChecked(True)
        self._robust_cb.setToolTip(
            "鲁棒迭代加权: 自动识别伤信号区域并降低其对基线拟合的影响"
        )
        self._robust_cb.toggled.connect(self.robust_toggled.emit)
        title_row.addWidget(self._robust_cb)
        title_row.addStretch()

        layout.addLayout(title_row)

        self._plot_widget = pg.GraphicsLayoutWidget()
        self._plot_widget.setBackground("w")

        # 两窗格并排:plot(0,0)+色条(0,1)=BZ 主;plot(0,2)+色条(0,3)=BX 新
        self._plot_item, self._img_item, self._colorbar = self._create_pane(
            0, 0, "BZ 主传感器")
        self._plot_item_bx, self._img_item_bx, self._colorbar_bx = self._create_pane(
            0, 2, "BX 新传感器")

        layout.addWidget(self._plot_widget, 1)

        self._info_label = QLabel("等待扫描数据...")
        self._info_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # 每次实时刷新（扫描中 250ms）换一次文本；允许换行会让 QLabel 的高度随字符串长度变化，
        # 进而触发热力图所在布局重排。固定单行 + Ignored 尺寸策略即可避免。
        self._info_label.setWordWrap(False)
        self._info_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout.addWidget(self._info_label)

        scene = self._img_item.scene()
        if scene is not None:
            self._proxy = pg.SignalProxy(
                scene.sigMouseMoved,
                rateLimit=30,
                slot=self._on_mouse_moved,
            )

    def _create_pane(self, row: int, col: int, title: str):
        """创建一个热力图窗格:plot(col) + ImageItem + 色条(col+1)。"""
        plot_item = self._plot_widget.addPlot(row=row, col=col)
        plot_item.setLabel("left", "Y (mm)")
        plot_item.setLabel("bottom", "X (mm)")
        plot_item.setTitle(title)
        plot_item.showGrid(x=True, y=True, alpha=0.3)
        plot_item.setAspectLocked(True)

        # 视图范围由 set_scan_extent/_ensure_view 显式管理：关掉自动量程，
        # 否则每个 setImage 都会按新的图像边界重新缩放（扫描中 250ms 一次）。
        plot_item.getViewBox().disableAutoRange()

        img_item = pg.ImageItem()
        img_item.setOpts(axisOrder="row-major")
        plot_item.addItem(img_item)

        colorbar = pg.ColorBarItem(
            values=(-1, 1),
            colorMap=pg.colormap.get("inferno"),
            label="Gs",
            width=16,
        )
        colorbar.setImageItem(img_item)
        self._plot_widget.addItem(colorbar, row=row, col=col + 1)
        return plot_item, img_item, colorbar

    @staticmethod
    def _rect_for(x: np.ndarray, y: np.ndarray) -> tuple:
        """ImageItem rect(两图共用:同源 x/y 轴,网格步距相同)。"""
        dx = float(np.mean(np.diff(x))) if len(x) > 1 else 1.0
        dy = float(np.mean(np.diff(y))) if len(y) > 1 else 1.0
        return (
            float(x[0]) - dx / 2.0,
            float(y[0]) - dy / 2.0,
            float(x[-1]) - float(x[0]) + dx,
            float(y[-1]) - float(y[0]) + dy,
        )

    # ── 视图范围 ──

    def set_scan_extent(self, x0: float, x1: float, y0: float, y1: float,
                        res_x: float = 1.0, res_y: float = 1.0) -> None:
        """扫描开始时设定固定视图范围（含半格边距），之后不再随数据增长缩放。"""
        dx = abs(float(res_x)) or 1.0
        dy = abs(float(res_y)) or 1.0
        self._extent = (
            min(x0, x1) - dx / 2.0, min(y0, y1) - dy / 2.0,
            max(x0, x1) + dx / 2.0, max(y0, y1) + dy / 2.0,
        )
        self._apply_view(self._extent)
        self._view_initialized = True

    def _apply_view(self, view: tuple[float, float, float, float]) -> None:
        x_lo, y_lo, x_hi, y_hi = view
        for plot in (self._plot_item, self._plot_item_bx):
            plot.setRange(xRange=(x_lo, x_hi), yRange=(y_lo, y_hi), padding=0)

    def _ensure_view(self, rect: tuple) -> None:
        """没有扫描范围时（少数测试/外部数据调用）才按数据范围扩展视图。"""
        if not self._view_initialized:
            self._apply_view(
                (rect[0], rect[1], rect[0] + rect[2], rect[1] + rect[3]))
            self._view_initialized = True
            return
        if self._extent is not None:
            return
        view_x, view_y = self._plot_item.viewRange()
        if (rect[0] < view_x[0] or rect[0] + rect[2] > view_x[1]
                or rect[1] < view_y[0] or rect[1] + rect[3] > view_y[1]):
            self._apply_view(
                (rect[0], rect[1], rect[0] + rect[2], rect[1] + rect[3]))

    def _apply_grid(self, tag: str, grid: np.ndarray, rect: tuple,
                    img_item: pg.ImageItem, colorbar: pg.ColorBarItem,
                    quality: Optional[dict],
                    n_points: Optional[int] = None,
                    force_levels: bool = False) -> Optional[str]:
        """把一幅网格刷到对应窗格,返回其摘要文本(无有效数据返回 None)。"""
        if grid.size == 0:
            return None
        valid = grid[~np.isnan(grid)]
        if valid.size == 0:
            img_item.clear()  # 整通道无效(如 BX 未接)→ 清空该窗格,不留旧图
            return None

        # 两图各自取 2/98 分位色阶 —— 两个分量量级不同,共用色阶会压扁其一
        vmin = float(np.percentile(valid, 2))
        vmax = float(np.percentile(valid, 98))
        if vmax - vmin < 1e-9:
            vmax = vmin + 1.0

        # row-major 下数组行即数据 y，flip 会令图像相对 mm 坐标垂直倒置（同 CSV 页已修）。
        # levels 直接随 setImage 传入：一次 render 完成，不再 setImage + setLevels
        # 各渲染一遍（浮点 NaN 网格每次渲染都要重算 NaN 掩码）。
        img_item.setImage(grid, rect=rect, levels=(vmin, vmax))
        # ColorBarItem 在 setImageItem 时会把初始色阶延迟到首帧之后应用，
        # 首帧会覆盖掉上面传入的 levels；这里只在确实不一致时补一次。
        if (img_item.levels is None
                or abs(float(img_item.levels[0]) - vmin) > 1e-9
                or abs(float(img_item.levels[1]) - vmax) > 1e-9):
            img_item.setLevels((vmin, vmax))
        prev = self._level_cache.get(tag)
        levels_changed = (
            force_levels
            or prev is None
            or abs(vmin - prev[0]) > max(1e-6, abs(prev[0]) * 1e-2)
            or abs(vmax - prev[1]) > max(1e-6, abs(prev[1]) * 1e-2)
        )
        if levels_changed:
            # update_items=False：只更新色条刻度范围。默认路径会再对绑定的
            # ImageItem 调一次 setLevels，等于把整幅图再渲染一遍。
            try:
                colorbar.setLevels((vmin, vmax), update_items=False)
            except TypeError:  # pyqtgraph <0.13.4 无 update_items 参数
                colorbar.setLevels((vmin, vmax))
            self._level_cache[tag] = (vmin, vmax)

        text = (f"{tag}: 点数 {n_points if n_points is not None else valid.size} | "
                f"{float(np.nanmin(grid)):.2f} ~ {float(np.nanmax(grid)):.2f} Gs")
        if quality and quality.get("r_squared", 0) > 0:
            text += f" | R²={quality['r_squared']:.3f}"
        return text

    def update_heatmaps(self, x: np.ndarray, y: np.ndarray,
                        grid_b: np.ndarray, grid_bx: np.ndarray,
                        quality_b: Optional[dict] = None,
                        quality_bx: Optional[dict] = None,
                        force_levels: bool = False) -> None:
        """双窗格刷新:B=主(BZ),BX=新。force_levels 用于扫描结束后的整帧对齐。"""
        if x.size == 0 or y.size == 0:
            return
        # 点数按抽稀前的真实网格统计，避免信息栏显示成显示网格的像素数
        n_b = int(np.count_nonzero(np.isfinite(grid_b))) if grid_b.size else 0
        n_bx = int(np.count_nonzero(np.isfinite(grid_bx))) if grid_bx.size else 0
        # 显示区只有约 230px；把 300~450 宽的网格降到 ≤256 再交给 ImageItem，
        # 避免每次 setImage 都重新分配/绘制大 QImage（扫描中热力图卡顿来源之一）。
        if (grid_b.size > 0 and grid_b.ndim == 2 and max(grid_b.shape) > 256
                and grid_bx.shape == grid_b.shape
                and x.size == grid_b.shape[1] and y.size == grid_b.shape[0]):
            ny, nx = grid_b.shape
            yi = np.linspace(0, ny - 1, min(ny, 256)).round().astype(int)
            xi = np.linspace(0, nx - 1, min(nx, 256)).round().astype(int)
            x = x[xi]
            y = y[yi]
            grid_b = grid_b[np.ix_(yi, xi)]
            grid_bx = grid_bx[np.ix_(yi, xi)]
        rect = self._rect_for(x, y)
        self._ensure_view(rect)
        text_b = self._apply_grid("BZ", grid_b, rect, self._img_item,
                                  self._colorbar, quality_b, n_b, force_levels)
        text_bx = self._apply_grid("BX", grid_bx, rect, self._img_item_bx,
                                   self._colorbar_bx, quality_bx, n_bx, force_levels)
        self._current_data = (x, y, grid_b) if text_b is not None else None
        self._current_data_bx = (x, y, grid_bx) if text_bx is not None else None
        texts = [t for t in (text_b, text_bx) if t]
        self._info_label.setText("    |    ".join(texts) if texts else "等待扫描数据...")

    def _on_mouse_moved(self, evt) -> None:
        pos = evt[0]
        for tag, img, data in (("BZ", self._img_item, self._current_data),
                               ("BX", self._img_item_bx, self._current_data_bx)):
            if data is None or not img.sceneBoundingRect().contains(pos):
                continue
            x_arr, y_arr, grid = data
            if x_arr.size == 0 or y_arr.size == 0:
                return
            mp = img.mapFromScene(pos)
            px, py = int(mp.x() + 0.5), int(mp.y() + 0.5)
            if 0 <= px < grid.shape[1] and 0 <= py < grid.shape[0]:
                val = grid[py, px]
                if not np.isnan(val):
                    x_val = x_arr[px] if px < len(x_arr) else 0
                    y_val = y_arr[py] if py < len(y_arr) else 0
                    self._info_label.setText(
                        f"[{tag}] X={x_val:.1f} Y={y_val:.1f}  {val:.3f} Gs")
            return  # 命中某一窗格即返回

    def set_baseline_enabled(self, enabled: bool) -> None:
        """扫描进行中禁用基线校正三控件(勾选值保持不变),扫描结束恢复。"""
        self._baseline_cb.setEnabled(enabled)
        self._order_combo.setEnabled(enabled)
        self._robust_cb.setEnabled(enabled)

    def clear(self) -> None:
        self._img_item.clear()
        self._img_item_bx.clear()
        self._current_data = None
        self._current_data_bx = None
        self._level_cache.clear()
        self._extent = None
        self._view_initialized = False
        self._info_label.setText("等待扫描数据...")

    def _on_order_changed(self, text: str) -> None:
        try:
            self.order_changed.emit(int(text))
        except ValueError:
            pass
