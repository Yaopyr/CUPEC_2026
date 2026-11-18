"""数据分析页：传感器选择 + 热力图 + 分析面板。"""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QSplitter, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, ComboBox, PushButton

from app.models.data_store import DataStore
from app.ui.panels.analysis_panel import AnalysisPanel
from app.ui.panels.heatmap_panel import HeatmapPanel


class DataAnalysisPage(QWidget):
    """数据分析页 — 持有唯一的传感器选择器，统一刷新热力图与统计。"""

    import_requested = pyqtSignal()
    sensor_changed = pyqtSignal(int)

    def __init__(self, store: DataStore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._store = store
        self._setup_ui()
        self._init_sensor_combo()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        toolbar.addWidget(BodyLabel("传感器"))
        self._sensor_combo = ComboBox()
        self._sensor_combo.addItems(["SEN1", "SEN2", "SEN3"])
        toolbar.addWidget(self._sensor_combo)

        self._btn_import = PushButton("导入 CSV")
        self._btn_import.clicked.connect(self.import_requested)
        toolbar.addWidget(self._btn_import)

        self._info_label = BodyLabel("暂无数据")
        toolbar.addWidget(self._info_label, 1)
        layout.addLayout(toolbar)

        self.heatmap = HeatmapPanel()
        self.analysis = AnalysisPanel()

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self.heatmap)
        splitter.addWidget(self.analysis)
        splitter.setStretchFactor(0, 60)
        splitter.setStretchFactor(1, 40)
        splitter.setSizes([700, 500])
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter, 1)

    def _init_sensor_combo(self) -> None:
        self._sensor_combo.blockSignals(True)
        self._sensor_combo.setCurrentIndex(self.analysis.sensor_index - 1)
        self._sensor_combo.blockSignals(False)
        self._sensor_combo.currentIndexChanged.connect(self._on_sensor_changed)

    # ── 外部接口 ──

    @property
    def sensor_index(self) -> int:
        """当前传感器索引 (1-based)"""
        return self._sensor_combo.currentIndex() + 1

    def refresh(self, defects: list | None = None) -> None:
        """按当前传感器刷新热力图、截面数据与统计指标。"""
        points = self._store.scan_points
        if not points:
            self.clear_views()
            return

        sensor = self.sensor_index
        grid, angles, screws, _, _ = self._store.get_heatmap_grid(sensor)
        self.heatmap.update_heatmap(screws, angles, grid)
        self.analysis.update_scan_data(points)
        self.analysis.update_stats(self._store.compute_stats(sensor))
        if defects is not None:
            self.analysis.update_defects(defects)
        self._info_label.setText(f"共 {len(points)} 个采样点")

    def clear_views(self) -> None:
        self.heatmap.clear()
        self.analysis.clear()
        self._info_label.setText("暂无数据")

    def set_calibration_result(self, result: dict) -> None:
        self.analysis.set_calibration_result(result)

    # ── 内部槽 ──

    def _on_sensor_changed(self, index: int) -> None:
        sensor = index + 1
        self.analysis.set_sensor_index(sensor)
        self.sensor_changed.emit(sensor)
        self.refresh()
