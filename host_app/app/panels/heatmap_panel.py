from typing import Optional
import numpy as np

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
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
        self._info_label.setWordWrap(True)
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

    def _apply_grid(self, tag: str, grid: np.ndarray, rect: tuple,
                    img_item: pg.ImageItem, colorbar: pg.ColorBarItem,
                    quality: Optional[dict]) -> Optional[str]:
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

        # row-major 下数组行即数据 y，flip 会令图像相对 mm 坐标垂直倒置（同 CSV 页已修）
        img_item.setImage(grid, rect=rect)
        img_item.setLevels((vmin, vmax))
        colorbar.setLevels((vmin, vmax))

        text = (f"{tag}: 点数 {valid.size} | "
                f"{float(np.nanmin(grid)):.2f} ~ {float(np.nanmax(grid)):.2f} Gs")
        if quality and quality.get("r_squared", 0) > 0:
            text += f" | R²={quality['r_squared']:.3f}"
        return text

    def update_heatmaps(self, x: np.ndarray, y: np.ndarray,
                        grid_b: np.ndarray, grid_bx: np.ndarray,
                        quality_b: Optional[dict] = None,
                        quality_bx: Optional[dict] = None) -> None:
        """双窗格刷新:B=主(BZ),BX=新。"""
        if x.size == 0 or y.size == 0:
            return
        rect = self._rect_for(x, y)
        text_b = self._apply_grid("BZ", grid_b, rect, self._img_item,
                                  self._colorbar, quality_b)
        text_bx = self._apply_grid("BX", grid_bx, rect, self._img_item_bx,
                                   self._colorbar_bx, quality_bx)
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

    def clear(self) -> None:
        self._img_item.clear()
        self._img_item_bx.clear()
        self._current_data = None
        self._current_data_bx = None
        self._info_label.setText("等待扫描数据...")

    def _on_order_changed(self, text: str) -> None:
        try:
            self.order_changed.emit(int(text))
        except ValueError:
            pass
