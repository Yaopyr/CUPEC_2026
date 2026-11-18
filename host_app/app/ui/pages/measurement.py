"""测量页：左侧控制面板滚动区 + 中间极坐标/波形视图 + 右侧分析面板。"""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QScrollArea, QSplitter, QWidget,
)

from app.ui.panels.analysis_panel import AnalysisPanel
from app.ui.panels.control_panel import ControlPanel
from app.ui.panels.polar_panel import PolarPanel
from app.ui.panels.waveform_panel import WaveformPanel
from app.ui.status_bar import StatusBar

CONTROL_WIDTH = 480
SCROLLBAR_WIDTH = 16
ANALYSIS_WIDTH = 480


class MeasurementPage(QWidget):
    """测量页 — 控制、极坐标/波形与分析面板组合。"""

    def __init__(self, status: StatusBar, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._status = status
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        self.control = ControlPanel()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(self.control)
        scroll.setMinimumWidth(CONTROL_WIDTH + SCROLLBAR_WIDTH)

        self.polar = PolarPanel()
        self.waveform = WaveformPanel()

        right = QSplitter(Qt.Orientation.Vertical)
        right.addWidget(self.polar)
        right.addWidget(self.waveform)
        right.setStretchFactor(0, 60)
        right.setStretchFactor(1, 40)
        right.setSizes([600, 400])
        right.setChildrenCollapsible(False)

        self.analysis = AnalysisPanel()
        self.analysis.setMinimumWidth(ANALYSIS_WIDTH)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(scroll)
        splitter.addWidget(right)
        splitter.addWidget(self.analysis)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes(
            [CONTROL_WIDTH + SCROLLBAR_WIDTH, 700, ANALYSIS_WIDTH])
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter)
