"""导入CSV离线分析窗口：极坐标图 + 热力图 + AI 分析"""

import os
import numpy as np

from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QTabWidget,
    QPushButton, QLabel, QFileDialog, QMessageBox,
    QComboBox,
)
from PyQt6.QtCore import Qt, pyqtSignal

from app.utils.protocol import ScanPoint, CsvImporter
from app.models.data_store import DataStore
from app.panels.ai_panel import AIPanel
from app.utils.logger import logger

from app.panels.polar_panel import PolarPanel
from app.panels.heatmap_panel import HeatmapPanel


class ImportViewerDialog(QDialog):
    """离线 CSV 导入分析对话框

    功能:
      - 导入 CUPEC 扫描数据 CSV 文件
      - 极坐标图标签页（复用 PolarPanel）
      - 热力图标签页（复用 HeatmapPanel）
      - AI 分析标签页（复用 AIPanel）
    """

    # 导入成功后发出（dict: points/defects/offsets/file_path）
    data_imported = pyqtSignal(object)

    def __init__(self, dark_theme: bool = True, parent=None):
        super().__init__(parent)
        self._dark_theme = dark_theme
        self._scan_points: list[ScanPoint] = []
        self._file_path: str = ""

        self.setWindowTitle("导入CSV分析")
        self.resize(1100, 780)
        self.setMinimumSize(800, 600)

        self._build_ui()
        self._apply_theme()

    # ── UI ──

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # ── 顶部工具栏 ──
        toolbar = QHBoxLayout()

        self._btn_import = QPushButton("导入 CSV")
        self._btn_import.setMinimumWidth(100)
        self._btn_import.clicked.connect(self._on_import)
        toolbar.addWidget(self._btn_import)

        self._lbl_file = QLabel("未加载文件")
        self._lbl_file.setStyleSheet("color: #888;")
        toolbar.addWidget(self._lbl_file, 1)

        self._lbl_info = QLabel("")
        toolbar.addWidget(self._lbl_info)

        root.addLayout(toolbar)

        # ── 标签页：极坐标图 / 热力图 / AI 分析 ──
        self._tabs = QTabWidget()

        self._polar = PolarPanel()
        self._tabs.addTab(self._polar, "极坐标图")

        self._heatmap = HeatmapPanel()
        self._tabs.addTab(self._heatmap, "热力图")

        # 热力图传感器选择 → 自动更新网格
        self._heatmap._sensor_sel.currentIndexChanged.connect(self._on_heatmap_sensor_changed)

        # AI 分析：独立 DataStore，导入 CSV 后填充
        self._ai_store = DataStore()
        self._ai_panel = AIPanel()
        self._ai_panel.set_data_store(self._ai_store)
        self._tabs.addTab(self._ai_panel, "智能体")

        root.addWidget(self._tabs, 1)

    def _apply_theme(self):
        if self._dark_theme:
            self.setStyleSheet("""
                QDialog, QWidget { background-color: #1a1a2e; color: #e0e0e0; }
                QTabWidget::pane { border: 1px solid #3a3a5c; background-color: #1a1a2e; }
                QTabBar::tab { background-color: #2a2a4a; border: 1px solid #3a3a5c; padding: 6px 16px; }
                QTabBar::tab:selected { background-color: #1a1a2e; border-bottom-color: #1a1a2e; }
                QPushButton { background-color: #2a2a4a; border: 1px solid #4a4a6a; border-radius: 3px; padding: 6px 16px; min-height: 24px; }
                QPushButton:hover { background-color: #3a3a5a; }
            """)
        self._polar.set_dark_theme(self._dark_theme)

    # ── CSV 导入 ──

    def _on_import(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "导入扫描数据 CSV", "",
            "CSV 文件 (*.csv);;所有文件 (*.*)"
        )
        if not path:
            return

        try:
            data = CsvImporter.parse(path)
            pts = data["points"]
        except Exception as e:
            logger.error(f"CSV 解析失败: {e}")
            QMessageBox.warning(self, "解析失败", f"无法解析文件:\n{e}")
            return

        if not pts:
            QMessageBox.information(self, "无数据", "CSV 中未找到扫描数据节 (SCAN DATA)。")
            return

        self._scan_points = pts
        self._file_path = path
        fname = os.path.basename(path)
        self._lbl_file.setText(f"文件: {fname}")
        self._lbl_info.setText(f"共 {len(pts)} 个采样点  |  "
                               f"角度 {self._angle_range(pts)}  |  "
                               f"丝杆 {self._screw_range(pts)}")

        # 喂数据给极坐标面板（自动触发异常检测和重绘）
        self._polar.set_scan_data(pts)

        # 喂数据给热力图
        self._update_heatmap()

        # 喂数据给 AI 分析面板（独立 DataStore）
        self._ai_panel.load_history_data(data, path)

        # 通知主界面刷新（极坐标图/热力图/缺陷列表同步）
        self.data_imported.emit(data)

    @staticmethod
    def _angle_range(pts: list[ScanPoint]) -> str:
        if not pts:
            return "-"
        angles = [p.angle for p in pts]
        return f"{min(angles):.0f}°~{max(angles):.0f}°"

    @staticmethod
    def _screw_range(pts: list[ScanPoint]) -> str:
        if not pts:
            return "-"
        screws = [p.screw_mm for p in pts]
        return f"{min(screws):.1f}~{max(screws):.1f}mm"

    # ── 热力图 ──

    def _on_heatmap_sensor_changed(self, _idx: int):
        if self._scan_points:
            self._update_heatmap()

    def _update_heatmap(self):
        pts = self._scan_points
        if not pts:
            return

        sensor_idx = self._heatmap.current_sensor
        field = f'b{sensor_idx}'

        angle_set = sorted(set(p.angle for p in pts))
        screw_set = sorted(set(p.screw_mm for p in pts))
        if not angle_set or not screw_set:
            return

        a_to_idx = {a: i for i, a in enumerate(angle_set)}
        s_to_idx = {s: i for i, s in enumerate(screw_set)}

        na, ns = len(angle_set), len(screw_set)
        grid = np.full((na, ns), np.nan)

        for p in pts:
            ai = a_to_idx.get(p.angle)
            si = s_to_idx.get(p.screw_mm)
            if ai is not None and si is not None:
                grid[ai, si] = getattr(p, field)

        self._heatmap.update_heatmap(
            np.array(angle_set),
            np.array(screw_set),
            grid,
        )

    # ── 公开方法 ──

    def clear(self):
        self._scan_points.clear()
        self._file_path = ""
        self._lbl_file.setText("未加载文件")
        self._lbl_info.setText("")
        self._polar.clear()
        self._heatmap.clear()
        self._ai_store.clear()
        self._ai_panel.clear_result()
