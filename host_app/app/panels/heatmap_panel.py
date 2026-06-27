from typing import Optional
import numpy as np

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QCheckBox, QComboBox,
    QListView,
)
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QFont, QColor, QPalette

import pyqtgraph as pg

from app.utils.logger import logger


class _ReadableComboBox(QComboBox):
    """QComboBox 子类 — 重写 showPopup 修复 qt-material light 主题下弹出列表文字不可见。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setView(QListView())

    def showPopup(self) -> None:
        v = self.view()
        v.setStyleSheet("""
            QListView {
                color: #212121;
                background-color: #FFFFFF;
            }
            QListView::item {
                color: #212121;
                padding: 4px 8px;
            }
            QListView::item:selected {
                color: #FFFFFF;
                background-color: #1976D2;
            }
        """)
        p = v.palette()
        p.setColor(QPalette.ColorRole.Text, QColor("#212121"))
        p.setColor(QPalette.ColorRole.Base, QColor("#FFFFFF"))
        p.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
        p.setColor(QPalette.ColorRole.Highlight, QColor("#1976D2"))
        v.setPalette(p)
        super().showPopup()


class HeatmapPanel(QWidget):
    baseline_toggled = pyqtSignal(bool)
    robust_toggled = pyqtSignal(bool)
    order_changed = pyqtSignal(int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._current_data: Optional[tuple[np.ndarray, np.ndarray, np.ndarray]] = None
        self._fit_quality: Optional[dict] = None
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)

        title = QLabel("磁场热力图")
        f = QFont()
        f.setBold(True)
        f.setPointSize(10)
        title.setFont(f)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_row.addWidget(title)

        self._baseline_cb = QCheckBox("基线校正")
        self._baseline_cb.setToolTip(
            "2D 多项式曲面拟合消除金属块残余磁性导致的 X/Y 双向基准漂移"
        )
        self._baseline_cb.toggled.connect(self.baseline_toggled.emit)
        title_row.addWidget(self._baseline_cb)

        self._order_combo = _ReadableComboBox()
        self._order_combo.addItems(["1", "2", "3", "4"])
        self._order_combo.setCurrentText("3")
        self._order_combo.setToolTip(
            "多项式阶数: 1=平面 2=二次曲面 3=三次曲面(默认) 4=四次曲面"
        )
        self._order_combo.currentTextChanged.connect(self._on_order_changed)
        title_row.addWidget(self._order_combo)

        self._robust_cb = QCheckBox("鲁棒")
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

        self._plot_item = self._plot_widget.addPlot()
        self._plot_item.setLabel("left", "Y (mm)")
        self._plot_item.setLabel("bottom", "X (mm)")
        self._plot_item.showGrid(x=True, y=True, alpha=0.3)
        self._plot_item.setAspectLocked(True)

        self._img_item = pg.ImageItem()
        self._img_item.setOpts(axisOrder="row-major")
        self._plot_item.addItem(self._img_item)

        cmap = pg.colormap.get("inferno")
        self._colorbar = pg.ColorBarItem(
            values=(-1, 1),
            colorMap=cmap,
            label="磁场 (Gs)",
            width=16,
        )
        self._colorbar.setImageItem(self._img_item)
        self._plot_widget.addItem(self._colorbar)

        layout.addWidget(self._plot_widget, 1)

        self._info_label = QLabel("等待扫描数据...")
        self._info_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._info_label)

        scene = self._img_item.scene()
        if scene is not None:
            self._proxy = pg.SignalProxy(
                scene.sigMouseMoved,
                rateLimit=30,
                slot=self._on_mouse_moved,
            )

    def update_heatmap(self, x: np.ndarray, y: np.ndarray, grid: np.ndarray) -> None:
        if grid.size == 0 or x.size == 0 or y.size == 0:
            return
        self._current_data = (x, y, grid)

        dx = float(np.mean(np.diff(x))) if len(x) > 1 else 1.0
        dy = float(np.mean(np.diff(y))) if len(y) > 1 else 1.0

        half_dx = dx / 2.0
        half_dy = dy / 2.0
        rect = (
            float(x[0]) - half_dx,
            float(y[0]) - half_dy,
            float(x[-1]) - float(x[0]) + dx,
            float(y[-1]) - float(y[0]) + dy,
        )

        valid = grid[~np.isnan(grid)]
        if valid.size == 0:
            return

        vmin = float(np.percentile(valid, 2))
        vmax = float(np.percentile(valid, 98))
        if vmax - vmin < 1e-9:
            vmax = vmin + 1.0

        self._img_item.setImage(np.flip(grid, axis=0), rect=rect)
        self._img_item.setLevels((vmin, vmax))
        self._colorbar.setLevels((vmin, vmax))

        base_text = (
            f"点数: {valid.size} | "
            f"范围: {float(np.nanmin(grid)):.2f} ~ {float(np.nanmax(grid)):.2f} Gs"
        )
        if self._fit_quality and self._fit_quality.get("r_squared", 0) > 0:
            base_text += f" | R²={self._fit_quality['r_squared']:.3f}"
        self._info_label.setText(base_text)

    def _on_mouse_moved(self, evt) -> None:
        pos = evt[0]
        if not self._img_item.sceneBoundingRect().contains(pos):
            return
        if self._current_data is None:
            return
        x_arr, y_arr, grid = self._current_data
        if x_arr.size == 0 or y_arr.size == 0:
            return

        mp = self._img_item.mapFromScene(pos)
        px, py = int(mp.x() + 0.5), int(mp.y() + 0.5)
        if 0 <= px < grid.shape[1] and 0 <= py < grid.shape[0]:
            val = grid[py, px]
            x_val = x_arr[px] if px < len(x_arr) else 0
            y_val = y_arr[py] if py < len(y_arr) else 0
            txt = f"X={x_val:.1f} Y={y_val:.1f}  磁场={val:.3f} Gs" if not np.isnan(val) else ""
            if txt:
                self._info_label.setText(txt)

    def clear(self) -> None:
        self._img_item.clear()
        self._current_data = None
        self._fit_quality = None
        self._info_label.setText("等待扫描数据...")

    def set_fit_quality(self, quality: Optional[dict]) -> None:
        """存储拟合质量指标，供下一次 update_heatmap 显示使用。"""
        self._fit_quality = quality

    def _on_order_changed(self, text: str) -> None:
        try:
            self.order_changed.emit(int(text))
        except ValueError:
            pass

